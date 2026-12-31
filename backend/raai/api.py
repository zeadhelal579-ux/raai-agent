# Composes the same-origin dashboard API and authenticates the local owner.
import logging
import os

from fastapi import APIRouter, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from raai import __version__, api_chat, api_library, api_operations
from raai.api_support import Services
from raai.config import PROJECT, Config, load_config
from raai.contracts import SessionRequest
from raai.db import Database, Problem, uid
from raai.knowledge import Knowledge
from raai.library import Library
from raai.security import COOKIE, OwnerSessions
from raai.storage import Storage
from raai.tasks import Tasks

logger = logging.getLogger(__name__)
PREFIX = "/api/v1"
SECURITY_HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
    "img-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Resource-Policy": "same-origin",
    "X-Frame-Options": "DENY",
}


def build_app(config: Config, launch_secret: str, model_factory=None) -> FastAPI:
    storage = Storage(config.workspace_root)
    db = Database(storage.root)
    db.initialize(storage.root)
    tasks = Tasks(db) if model_factory is None else Tasks(db, model_factory)
    bundle = Services(config, db, storage, Library(db, storage, config), Knowledge(db, storage), tasks)
    bundle.knowledge.file_operations.reconcile()
    sessions = OwnerSessions(launch_secret, config.api_port)
    app = FastAPI(title="RAAI Agent", version=__version__, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.services = bundle

    def problem_response(request: Request, error: Problem, details: list | None = None) -> JSONResponse:
        headers = {"Retry-After": "60"} if error.status == 429 else {}
        return JSONResponse(
            {
                "error": {
                    "code": error.code,
                    "message": str(error),
                    "details": details or [],
                    "request_id": request.state.request_id,
                }
            },
            status_code=error.status,
            headers=headers,
        )

    @app.middleware("http")
    async def local_owner(request: Request, call_next):
        request.state.request_id = uid()
        path = request.url.path
        method = request.method
        try:
            if request.headers.get("host") != sessions.host or (
                request.client and request.client.host != "127.0.0.1"
            ):
                raise Problem("HOST_DENIED", "Use the local RAAI address.", 403)
            if request.headers.get("sec-fetch-site") in {"cross-site", "same-site"}:
                raise Problem("ORIGIN_DENIED", "Use the app from its own local address.", 403)
            if path.startswith(PREFIX):
                if (
                    method not in {"GET", "HEAD", "OPTIONS"}
                    and request.headers.get("origin") != sessions.origin
                ):
                    raise Problem("ORIGIN_DENIED", "Use the app from its own local address.", 403)
                if not (path == PREFIX + "/session" and method == "POST"):
                    request.state.csrf = sessions.verify(request)
                if method in {"POST", "PATCH"}:
                    maximum = (
                        config.max_batch_mib * 1024**2 + 2 * 1024**2
                        if "multipart/form-data" in (request.headers.get("content-type", ""))
                        else 512 * 1024
                    )
                    length = request.headers.get("content-length", "")
                    if not length.isdecimal() or len(length) > 12:
                        raise Problem("LENGTH_REQUIRED", "Use a request with a known length.", 411)
                    if int(length) > maximum:
                        raise Problem("REQUEST_TOO_LARGE", "The request exceeds its size limit.", 413)
            response = await call_next(request)
        except Problem as error:
            response = problem_response(request, error)
        except Exception as error:
            logger.error("request_id=%s failure=%s", request.state.request_id, type(error).__name__)
            response = problem_response(
                request, Problem("INTERNAL_ERROR", "The local operation failed.", 500)
            )
        response.headers.update(SECURITY_HEADERS)
        response.headers["X-Request-ID"] = request.state.request_id
        return response

    @app.exception_handler(Problem)
    def domain_error(request: Request, error: Problem) -> JSONResponse:
        return problem_response(request, error)

    @app.exception_handler(RequestValidationError)
    def invalid_request(request: Request, error: RequestValidationError) -> JSONResponse:
        details = [
            {"field": ".".join(map(str, item["loc"])), "rule": item["type"]} for item in error.errors()
        ]
        return problem_response(request, Problem("INVALID_REQUEST", "Check the submitted fields."), details)

    @app.exception_handler(StarletteHTTPException)
    def framework_error(request: Request, error: StarletteHTTPException) -> JSONResponse:
        return problem_response(
            request, Problem("HTTP_ERROR", "This request could not be served.", error.status_code)
        )

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok", "version": __version__}

    routes = APIRouter(prefix=PREFIX)

    @routes.post("/session")
    def login(body: SessionRequest, response: Response) -> dict:
        token, csrf = sessions.create(body.launch_secret)
        response.set_cookie(COOKIE, token, httponly=True, samesite="strict", max_age=12 * 3600, path="/")
        return {"csrf_token": csrf}

    @routes.get("/session")
    def session(request: Request) -> dict:
        return {"csrf_token": request.state.csrf}

    @routes.delete("/session", status_code=204)
    def logout(request: Request) -> Response:
        sessions.close(request)
        response = Response(status_code=204)
        response.delete_cookie(COOKIE, path="/", httponly=True, samesite="strict")
        return response

    @routes.get("/openapi.json", include_in_schema=False)
    def schema() -> dict:
        return app.openapi()

    routes.include_router(api_library.router(bundle))
    routes.include_router(api_chat.router(bundle))
    routes.include_router(api_operations.router(bundle))
    app.include_router(routes)

    dist = PROJECT / "frontend" / "dist"
    if (dist / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="dashboard-assets")

    @app.get("/")
    @app.get("/chat")
    @app.get("/chat/{chat_id}")
    @app.get("/library")
    @app.get("/review")
    @app.get("/settings")
    def dashboard():
        if not (dist / "index.html").is_file():
            return PlainTextResponse("Dashboard build is missing. Run scripts/setup.ps1.", status_code=503)
        return FileResponse(dist / "index.html")

    return app


def create_app() -> FastAPI:
    secret = os.environ.get("RAAI_LAUNCH_SECRET")
    if not secret or len(secret) < 24:
        raise RuntimeError("Use the local launcher to generate a one-time session secret.")
    return build_app(load_config(), secret)

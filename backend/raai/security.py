# Enforces loopback access, same-origin writes and short-lived local owner sessions.
import hmac
import secrets
import threading
import time

from fastapi import Request

from raai.db import Problem

COOKIE = "raai_owner"


class OwnerSessions:
    def __init__(self, secret: str, port: int) -> None:
        self.secret = secret
        self.host = f"127.0.0.1:{port}"
        self.origin = f"http://{self.host}"
        self.expiry = time.monotonic() + 3600
        self.sessions: dict[str, tuple[str, float]] = {}
        self.failures: list[float] = []
        self.lock = threading.Lock()

    def create(self, launch_secret: str) -> tuple[str, str]:
        stamp = time.monotonic()
        with self.lock:
            self.failures = [failure for failure in self.failures if stamp - failure < 60]
            if len(self.failures) >= 10:
                raise Problem("RATE_LIMITED", "Wait a minute before trying to sign in again.", 429)
            if stamp >= self.expiry or not hmac.compare_digest(launch_secret.encode(), self.secret.encode()):
                self.failures.append(stamp)
                raise Problem("INVALID_SESSION", "Enter the launch code shown in the project terminal.", 401)
            token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
            self.sessions = {key: value for key, value in self.sessions.items() if value[1] > stamp}
            self.sessions[token] = (csrf, stamp + 12 * 3600)
            return token, csrf

    def verify(self, request: Request) -> str:
        token = request.cookies.get(COOKIE, "")
        with self.lock:
            session = self.sessions.get(token)
        if not session or time.monotonic() >= session[1]:
            raise Problem("SESSION_REQUIRED", "Sign in to the local workspace.", 401)
        if request.method not in {"GET", "HEAD", "OPTIONS"} and not hmac.compare_digest(
            request.headers.get("X-CSRF-Token", "").encode(), session[0].encode()
        ):
            raise Problem("INVALID_CSRF", "Refresh this page before trying again.", 403)
        return session[0]

    def close(self, request: Request) -> None:
        with self.lock:
            self.sessions.pop(request.cookies.get(COOKIE, ""), None)

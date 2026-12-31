# Serves a disposable real API and worker to Playwright, with a deterministic model adapter.
import json
import os
import shutil
import threading
import uuid
from pathlib import Path

import uvicorn

from raai.api import build_app
from raai.config import PROJECT, Config
from raai.model import Claim, Draft
from raai.worker import Worker


class TestModel:
    def __init__(self, profile) -> None:
        self.profile = profile

    def identify(self) -> dict:
        return {"model_tag": "browser-test", "model_digest": "1" * 64, "runtime_version": "test"}

    def generate(self, prompt, cancel) -> Draft:
        cancel()
        evidence = json.loads(prompt)["evidence"][0]
        return Draft(
            claims=[Claim(answer=evidence["excerpt"], quote=evidence["excerpt"], evidence_id=evidence["id"])],
            unknowns=[],
        )


def main() -> None:
    root = PROJECT / ".scratch" / f"e2e-{uuid.uuid4().hex}"
    config = Config(workspace_root=root, api_port=8769)
    secret = os.environ["RAAI_E2E_SECRET"]
    app = build_app(config, secret, TestModel)
    services = app.state.services
    worker = Worker(services.library, services.knowledge, services.tasks)
    done = threading.Event()

    def work() -> None:
        while not done.is_set():
            if not worker.run_once():
                done.wait(0.1)

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    try:
        uvicorn.run(app, host="127.0.0.1", port=8769, access_log=False)
    finally:
        done.set()
        thread.join(8)
        if root.is_dir() and root.is_relative_to(Path(PROJECT) / ".scratch"):
            shutil.rmtree(root)


if __name__ == "__main__":
    main()

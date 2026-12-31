# Supplies isolated real API and worker fixtures with a deterministic model adapter.
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from raai.api import build_app
from raai.config import Config
from raai.model import Claim, Draft
from raai.worker import Worker

ORIGIN = "http://127.0.0.1:8765"
SECRET = "test-workspace-launch-secret"


class EvidenceModel:
    def __init__(self, profile) -> None:
        self.profile = profile

    def identify(self) -> dict:
        return {"model_tag": "fixture", "model_digest": "1" * 64, "runtime_version": "test"}

    def generate(self, prompt, cancel) -> Draft:
        import json

        cancel()
        evidence = json.loads(prompt)["evidence"][0]
        excerpt = evidence["excerpt"]
        return Draft(claims=[Claim(answer=excerpt, quote=excerpt, evidence_id=evidence["id"])], unknowns=[])


@pytest.fixture
def workspace(tmp_path: Path):
    config = Config(workspace_root=tmp_path / "workspace")
    app = build_app(config, SECRET, EvidenceModel)
    services = app.state.services
    worker = Worker(services.library, services.knowledge, services.tasks)

    # Newer Starlette accepts the client parameter. Set the ASGI peer for the pinned version at the wrapper.
    async def local_app(scope, receive, send):
        await app({**scope, "client": ("127.0.0.1", 53000)}, receive, send)

    with TestClient(local_app, base_url=ORIGIN) as client:
        yield client, worker, services


@pytest.fixture
def owner(workspace):
    client, worker, services = workspace
    logged = client.post("/api/v1/session", json={"launch_secret": SECRET}, headers={"Origin": ORIGIN})
    assert logged.status_code == 200, logged.text
    client.headers.update({"Origin": ORIGIN, "X-CSRF-Token": logged.json()["csrf_token"]})
    return client, worker, services


def run_worker(worker: Worker) -> None:
    for _ in range(30):
        if not worker.run_once():
            return
    pytest.fail("Worker did not drain")


def import_text(owner, filename="overview.txt", text="Validation included 12 farms in Ismailia."):
    import json

    client, worker, _ = owner
    response = client.post(
        "/api/v1/imports",
        data={"manifest": json.dumps({"files": [{}]})},
        files={"files": (filename, text.encode(), "text/plain")},
    )
    assert response.status_code == 202, response.text
    run_worker(worker)
    batch = client.get(f"/api/v1/imports/{response.json()['batch_id']}").json()
    assert batch["state"] == "completed", batch
    return batch["items"][0]


def apply_change(owner, identifier: str):
    client, _, _ = owner
    change = client.get(f"/api/v1/changes/{identifier}").json()
    for item in change["items"]:
        response = client.patch(
            f"/api/v1/changes/{identifier}/items/{item['item_id']}",
            json={"decision": "approve", "expected_row_version": item["row_version"]},
        )
        assert response.status_code == 200, response.text
        change = response.json()
    payload = {
        "selected_ids": [item["item_id"] for item in change["items"]],
        "expected_snapshot_id": change["base_snapshot_id"],
        "plan_version": change["plan_version"],
    }
    response = client.post(f"/api/v1/changes/{identifier}/apply", json=payload)
    assert response.status_code == 200, response.text
    assert client.post(f"/api/v1/changes/{identifier}/apply", json=payload).json() == response.json()
    return response.json()["snapshot_id"]

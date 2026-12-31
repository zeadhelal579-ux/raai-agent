# Verifies session enforcement, job recovery and checked backups.
from conftest import ORIGIN, SECRET, apply_change, import_text, run_worker
from raai.db import Database
from raai.maintenance import restore


def test_session_origin_csrf_and_logout(workspace):
    client, _, _ = workspace
    assert client.get("/api/v1/workspace").status_code == 401
    assert client.post("/api/v1/session", json={"launch_secret": SECRET}).status_code == 403
    login = client.post("/api/v1/session", json={"launch_secret": SECRET}, headers={"Origin": ORIGIN})
    assert login.status_code == 200
    assert "httponly" in login.headers["set-cookie"].lower()
    assert client.post("/api/v1/chats", json={}, headers={"Origin": ORIGIN}).status_code == 403
    assert (
        client.delete(
            "/api/v1/session", headers={"Origin": ORIGIN, "X-CSRF-Token": login.json()["csrf_token"]}
        ).status_code
        == 204
    )
    assert client.get("/api/v1/workspace").status_code == 401


def test_interrupted_job_retry(owner):
    client, worker, services = owner
    queued = client.post("/api/v1/scans", json={}).json()
    with services.db.connect(write=True) as cx:
        cx.execute(
            "UPDATE jobs SET state='running',lease_until=0,lease_token='old' WHERE job_id=?",
            (queued["job_id"],),
        )
    assert not worker.run_once()
    assert client.get(f"/api/v1/jobs/{queued['job_id']}").json()["state"] == "interrupted"
    retry = client.post(f"/api/v1/jobs/{queued['job_id']}/retry", json={})
    assert retry.status_code == 202, retry.text
    run_worker(worker)
    assert client.get(f"/api/v1/scans/{queued['scan_id']}").json()["state"] == "completed"


def test_backup_restore(owner, tmp_path):
    client, worker, services = owner
    item = import_text(owner)
    snapshot = apply_change(owner, item["change_set_id"])
    response = client.post("/api/v1/backups", json={})
    assert response.status_code == 202
    backup = response.json()["backup_id"]
    run_worker(worker)
    assert client.get("/api/v1/backups").json()["items"][0]["state"] == "completed"
    clone = tmp_path / "restored"
    restore(services.storage.file(f"backups/{backup}"), clone)
    assert (clone / "sources" / "overview.txt").read_text(encoding="utf-8").startswith("Validation")
    with Database(clone).connect() as cx:
        assert cx.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert cx.execute("SELECT active_snapshot_id FROM workspace_settings").fetchone()[0] == snapshot

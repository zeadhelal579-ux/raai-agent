# Exercises source and fact snapshots, stale proposals and reversible owner decisions.
from conftest import apply_change, import_text, run_worker


def test_old_snapshot_and_current_blocking(owner):
    client, worker, _ = owner
    item = import_text(owner)
    snapshot = apply_change(owner, item["change_set_id"])
    evidence = client.get("/api/v1/search?query=Ismailia").json()["items"][0]
    archive = client.post(
        "/api/v1/changes", json={"operation": "archive", "values": {"document_id": item["document_id"]}}
    ).json()
    archived_snapshot = apply_change(owner, archive["change_set_id"])
    assert archived_snapshot != snapshot
    assert not client.get("/api/v1/search?query=Ismailia").json()["items"]
    found = client.get("/api/v1/search?query=Ismailia&historical=true").json()["items"]
    assert found and not found[0]["current_source"]
    with worker.db.connect() as cx:
        assert cx.execute("SELECT count(*) FROM current_evidence_fts").fetchone()[0] == 0
        assert cx.execute("SELECT count(*) FROM evidence_fts").fetchone()[0] > 0
    assert client.get("/api/v1/search", params={"query": "Ismailia", "snapshot_id": snapshot}).json()["items"]
    undo = client.post(
        "/api/v1/changes", json={"operation": "undo", "values": {"change_set_id": archive["change_set_id"]}}
    ).json()
    apply_change(owner, undo["change_set_id"])
    assert client.get("/api/v1/search?query=Ismailia").json()["items"]
    blocking = client.post(
        "/api/v1/changes",
        json={
            "operation": "distribution",
            "values": {"document_id": item["document_id"], "distribution": "blocked"},
        },
    ).json()
    apply_change(owner, blocking["change_set_id"])
    run_worker(worker)
    assert client.get(evidence["preview_url"]).status_code == 410
    assert not client.get("/api/v1/search", params={"query": "Ismailia", "snapshot_id": snapshot}).json()[
        "items"
    ]


def test_decimal_fact_proposal_and_master(owner):
    client, worker, _ = owner
    item = import_text(owner)
    apply_change(owner, item["change_set_id"])
    evidence = client.get("/api/v1/search?query=Ismailia").json()["items"][0]
    fact = {
        "fact_key": "Farm count",
        "scope_key": "Ismailia pilot",
        "value": "12.0",
        "unit": "farms",
        "period": "2026",
        "category": "06-surveys-validation",
        "effective_date": "2026-01-01",
        "evidence_id": evidence["evidence_id"],
    }
    draft = client.post("/api/v1/changes", json={"operation": "edit_fact", "values": fact})
    assert draft.status_code == 201, draft.text
    apply_change(owner, draft.json()["change_set_id"])
    run_worker(worker)
    approved = client.get("/api/v1/knowledge").json()
    assert approved["facts"][0]["value"] == "12", approved
    assert "golden" in {master["category_id"] for master in approved["masters"]}


def test_stale_review_refresh_prevents_silent_apply(owner):
    client, _, _ = owner
    first = import_text(owner, "first.txt", "First independent source.")
    second = import_text(owner, "second.txt", "Second independent source.")
    second_change = client.get(f"/api/v1/changes/{second['change_set_id']}").json()
    apply_change(owner, first["change_set_id"])
    response = client.post(
        f"/api/v1/changes/{second['change_set_id']}/apply",
        json={
            "selected_ids": [second_change["items"][0]["item_id"]],
            "expected_snapshot_id": second_change["base_snapshot_id"],
            "plan_version": second_change["plan_version"],
        },
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "STALE_BASE"
    rebase = client.post(f"/api/v1/changes/{second['change_set_id']}/rebase", json={})
    assert rebase.status_code == 200
    apply_change(owner, second["change_set_id"])


def test_move_and_restart_reconcile(owner):
    import os

    from raai.storage import digest

    client, _, services = owner
    imported = import_text(owner)
    apply_change(owner, imported["change_set_id"])
    original = services.storage.source("overview.txt")
    previous = digest(original)
    proposed = client.post(
        "/api/v1/changes",
        json={
            "operation": "rename",
            "values": {"document_id": imported["document_id"], "name": "renamed.txt"},
        },
    )
    assert proposed.status_code == 201, proposed.text
    change_id = proposed.json()["change_set_id"]
    plan = client.get(f"/api/v1/changes/{change_id}").json()
    item = plan["items"][0]
    operations = services.knowledge.file_operations
    with services.db.connect(write=True) as cx:
        interrupted = operations.prepare(cx, change_id, item)
    target = services.storage.source("renamed.txt")
    os.link(original, target)
    operations.reconcile(interrupted)
    assert original.is_file() and not target.exists()
    apply_change(owner, change_id)
    assert not original.exists() and digest(target) == previous
    undo = client.post(
        "/api/v1/changes", json={"operation": "undo", "values": {"change_set_id": change_id}}
    ).json()
    apply_change(owner, undo["change_set_id"])
    assert digest(original) == previous and not target.exists()


def test_open_conflict_is_flagged_on_approved_evidence(owner):
    client, worker, _ = owner
    before = import_text(owner, "first.txt", "Ismailia farm count was 12 farms.")
    apply_change(owner, before["change_set_id"])
    after = import_text(owner, "second.txt", "Ismailia farm count was 18 farms.")
    apply_change(owner, after["change_set_id"])
    references = client.get("/api/v1/search?query=Ismailia").json()["items"]
    keyed = {item["document_id"]: item["evidence_id"] for item in references}
    values = {
        "fact_key": "Farm Count",
        "scope_key": "Ismailia pilot",
        "value": "12",
        "unit": "farms",
        "period": "2026",
        "category": "06-surveys-validation",
        "effective_date": "2026-01-01",
        "evidence_id": keyed[before["document_id"]],
    }
    selected = client.post("/api/v1/changes", json={"operation": "edit_fact", "values": values}).json()
    apply_change(owner, selected["change_set_id"])
    new_value = {**values, "value": "18", "evidence_id": keyed[after["document_id"]]}
    assert (
        client.post("/api/v1/changes", json={"operation": "edit_fact", "values": new_value}).status_code
        == 201
    )
    chat = client.post("/api/v1/chats", json={}).json()
    started = client.post(f"/api/v1/chats/{chat['chat_id']}/tasks", json={"message": "Ismailia farm count"})
    run_worker(worker)
    result = client.get(f"/api/v1/tasks/{started.json()['task_id']}").json()["result"]
    assert result["result_status"] == "needs_review"
    assert result["coverage"]["sections"][0]["state"] == "conflicting"


def test_selective_revision_retains_omitted_sections_and_replaces_updated_sections(owner):
    import json

    client, worker, _ = owner
    first = import_text(
        owner,
        "plan.md",
        "# Plan\n## Pricing\nPreviousprice was 20 EGP.\n## Outreach\nKeep outreach in Ismailia.",
    )
    baseline = apply_change(owner, first["change_set_id"])
    batch = client.post(
        "/api/v1/imports",
        data={
            "manifest": json.dumps(
                {"files": [{"document_id": first["document_id"], "retain_missing_sections": True}]}
            )
        },
        files={"files": ("plan-update.md", b"# Plan\n## Pricing\nCurrentprice is 30 EGP.")},
    )
    assert batch.status_code == 202, batch.text
    run_worker(worker)
    update = client.get(f"/api/v1/imports/{batch.json()['batch_id']}").json()["items"][0]
    assert update["state"] == "parsed" and update["retained_sections"] == ["plan / outreach"], update
    publish = apply_change(owner, update["change_set_id"])
    assert publish != baseline
    assert client.get("/api/v1/search?query=Currentprice").json()["items"]
    assert not client.get("/api/v1/search?query=Previousprice").json()["items"]
    assert client.get("/api/v1/search?query=Ismailia").json()["items"]
    undo = client.post(
        "/api/v1/changes", json={"operation": "undo", "values": {"change_set_id": update["change_set_id"]}}
    ).json()
    apply_change(owner, undo["change_set_id"])
    assert not client.get("/api/v1/search?query=Currentprice").json()["items"]
    assert client.get("/api/v1/search?query=Previousprice").json()["items"]


def test_recorded_video_phrase_rescues_bilingual_retrieval(owner):
    client, _, _ = owner
    distractor = import_text(owner, "runtime.txt", "Inference latency and runtime for a live stream.")
    apply_change(owner, distractor["change_set_id"])
    measurement = import_text(
        owner, "prototype.txt", "Recorded-video test on the console: inference time was 90.90 ms."
    )
    apply_change(owner, measurement["change_set_id"])

    result = client.get(
        "/api/v1/search",
        params={"query": "زمن الاستدلال في تجربة الفيديو المسجل", "limit": 1},
    ).json()["items"]
    assert result[0]["document_id"] == measurement["document_id"]

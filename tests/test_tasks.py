# Verifies task replay, citations, numeric checks and draft/final boundaries.
from conftest import apply_change, import_text, run_worker
from raai.contracts import Scope
from raai.model import Claim, Draft
from raai.verification import verify_draft


def test_wrong_evidence_cannot_justify_a_number():
    requirement = {"requirement_id": "r1", "label": "Price", "required": True}
    sources = [
        {"evidence_id": "a", "excerpt": "Price is 10 EGP.", "typed_data": {}},
        {"evidence_id": "b", "excerpt": "Price is 20 EGP.", "typed_data": {}},
    ]
    generated = Draft(
        claims=[Claim(answer="Price is 20 EGP.", quote="Price is 10 EGP.", evidence_id="a")], unknowns=[]
    )
    result = verify_draft(generated, sources, requirement)
    assert result["state"] == "missing"
    assert result["issues"] == ["UNSUPPORTED_NUMBER"]


def test_full_chat_edit_and_export(owner):
    client, worker, _ = owner
    imported = import_text(owner)
    published = apply_change(owner, imported["change_set_id"])
    chat = client.post("/api/v1/chats", json={}).json()
    address = f"/api/v1/chats/{chat['chat_id']}/tasks"
    headers = {"Idempotency-Key": "same-task"}
    body = {"message": "What did Validation include?", "review_requirements": True}
    response = client.post(address, json=body, headers=headers)
    assert response.status_code == 202
    accepted = response.json()
    assert client.post(address, json=body, headers=headers).json() == accepted
    assert client.post(address, json={**body, "message": "Different"}, headers=headers).status_code == 409
    task_url = f"/api/v1/tasks/{accepted['task_id']}"
    assert client.get(task_url).json()["state"] == "awaiting_task_review"
    assert client.post(task_url + "/run", json={}).status_code == 202
    run_worker(worker)
    task = client.get(task_url).json()
    assert task["snapshot_id"] == published
    result = task["result"]
    assert result["result_status"] == "ready", task
    export = {"result_revision_id": result["result_revision_id"]}
    assert client.post("/api/v1/exports", json=export).status_code == 409
    final = client.post(
        task_url + "/result/finalize", json={"expected_result_revision": result["result_revision_id"]}
    )
    assert final.status_code == 200, final.text
    exported = client.post("/api/v1/exports", json=export)
    retrieved = client.get(exported.json()["download_url"])
    assert "12 farms" in retrieved.text and "overview.txt" in retrieved.text
    updated = client.patch(
        task_url + "/result",
        json={
            "expected_result_revision": result["result_revision_id"],
            "markdown": result["markdown"].replace("12 farms", "13 farms"),
        },
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["result_status"] == "needs_review"
    rejected = client.post(
        task_url + "/result/finalize",
        json={
            "expected_result_revision": updated.json()["result_revision_id"],
            "acknowledge_paraphrases": True,
        },
    )
    assert rejected.status_code == 409


def test_missing_evidence_needs_no_ollama(owner):
    client, worker, _ = owner
    chat = client.post("/api/v1/chats", json={}).json()
    response = client.post(f"/api/v1/chats/{chat['chat_id']}/tasks", json={"message": "Missing datum?"})
    run_worker(worker)
    task = client.get(f"/api/v1/tasks/{response.json()['task_id']}").json()
    assert task["result"]["result_status"] == "insufficient_evidence"


def test_task_surfaces_both_sources_in_linked_conflict(owner):
    client, worker, services = owner
    slide = import_text(owner, "proposal.txt", "SaaS annual price is 30,000 EGP.")
    apply_change(owner, slide["change_set_id"])
    model = import_text(owner, "forecast.txt", "The annual license forecast uses 24,000 EGP.")
    snapshot = apply_change(owner, model["change_set_id"])

    anchor = client.get("/api/v1/search?query=SaaS").json()["items"][0]["evidence_id"]
    peer = client.get("/api/v1/search?query=forecast").json()["items"][0]["evidence_id"]
    note = "The 30,000 EGP proposal and 24,000 EGP forecast are separate assumptions."
    with services.db.connect(write=True) as cx:
        cx.execute("INSERT INTO evidence_conflicts VALUES (?,?,?)", (anchor, peer, note))

    requirement = {"requirement_id": "price", "label": "SaaS", "required": False}
    spec = {"message": "SaaS", "scope": Scope().model_dump(), "attachment_ids": []}
    assert {item["evidence_id"] for item in services.tasks.find_sources(snapshot, spec, requirement)} == {
        anchor,
        peer,
    }
    reverse = {**requirement, "label": "forecast"}
    assert {item["evidence_id"] for item in services.tasks.find_sources(snapshot, spec, reverse)} == {
        anchor,
        peer,
    }
    scoped = {**spec, "scope": Scope(document_id=slide["document_id"]).model_dump()}
    scoped_evidence = services.tasks.find_sources(snapshot, scoped, requirement)
    assert [item["evidence_id"] for item in scoped_evidence] == [anchor]
    assert not scoped_evidence[0]["conflict_note"]

    chat = client.post("/api/v1/chats", json={}).json()
    started = client.post(
        f"/api/v1/chats/{chat['chat_id']}/tasks",
        json={"message": "SaaS", "requirements": [requirement]},
    )
    assert started.status_code == 202, started.text
    run_worker(worker)
    task_url = f"/api/v1/tasks/{started.json()['task_id']}"
    result = client.get(task_url).json()["result"]
    section = result["coverage"]["sections"][0]
    assert result["result_status"] == "needs_review"
    assert section["state"] == "conflicting"
    assert section["conflict_notes"] == [note]
    assert set(section["evidence_ids"]) == {anchor, peer}
    rejected = client.post(
        task_url + "/result/finalize",
        json={"expected_result_revision": result["result_revision_id"], "acknowledge_paraphrases": True},
    )
    assert rejected.status_code == 409, rejected.text


def test_writing_guide_builds_canvas_outline_and_respects_template(owner):
    import json

    client, worker, services = owner
    chat_id = client.post("/api/v1/chats", json={}).json()["chat_id"]
    base = f"/api/v1/chats/{chat_id}"
    task_request = {"message": "اعمل BMC لراعي", "review_requirements": True, "output_language": "ar"}
    start = client.post(base + "/tasks", json=task_request)
    assert start.status_code == 202, start.text
    task = client.get(f"/api/v1/tasks/{start.json()['task_id']}").json()
    spec = task["spec"]
    assert spec["writing_guide"]["key"] == "business-model-canvas"
    assert len(spec["requirements"]) == 9
    assert spec["requirements"][0]["label"] == "شرائح العملاء"
    assert spec["requirements"][-1]["label"] == "هيكل التكاليف"
    revenue = next(item for item in spec["requirements"] if item["label"] == "مصادر الإيرادات")
    prompt = json.loads(services.tasks.prompt(spec, revenue, []))
    assert prompt["language"] == "Arabic"
    assert "Report different source assumptions separately" in prompt["writing_guidance"]["section"]

    template = client.post(
        base + "/attachments",
        data={"role": "task_template"},
        files={"file": ("format.md", b"# Submission\n\n## Pilot Scope\n\n## Milestones\n", "text/markdown")},
    )
    assert template.status_code < 300, template.text
    run_worker(worker)
    start = client.post(
        base + "/tasks", json={**task_request, "attachment_ids": [template.json()["attachment_id"]]}
    )
    assert start.status_code == 202, start.text
    task = client.get(f"/api/v1/tasks/{start.json()['task_id']}").json()
    assert [item["label"] for item in task["spec"]["requirements"]] == ["Pilot Scope", "Milestones"]


def test_writing_guide_selects_document_requests_and_keeps_questions_narrow():
    from raai.writing import select_guide

    for message, key, count in [
        ("Write a business plan for RAAI", "business-plan", 8),
        ("Prepare a pitch deck", "pitch-deck", 8),
        ("اكتب ملخص تنفيذي", "executive-summary", 4),
        ("Market research report", "market-research", 5),
    ]:
        guide = select_guide(message)
        assert guide["key"] == key
        assert len(guide["sections"]) == count
    assert select_guide("What is the actual price in the business plan?") is None
    assert not select_guide("Write a BMC section on channels")["use_outline"]

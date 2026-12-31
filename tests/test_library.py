# Exercises intake, format-specific locators and original-file preservation.
import json
from pathlib import Path

import pytest

from conftest import apply_change, import_text, run_worker
from raai.db import Problem
from raai.storage import confined, digest, safe_name


@pytest.mark.parametrize("name", ["..", "CON.pdf", "bad\\path", "trailing.", "folder:stream"])
def test_windows_names(name):
    with pytest.raises(Problem):
        safe_name(name)


def test_scan_requires_review_and_keeps_original(owner):
    client, worker, services = owner
    path = services.storage.source("07-financials/seed.txt")
    path.write_text("Pricing is 25 EGP per farm.", encoding="utf-8")
    original = digest(path)
    started = client.post("/api/v1/scans", json={}).json()
    run_worker(worker)
    discovered = client.get(f"/api/v1/scans/{started['scan_id']}").json()["items"]
    assert len(discovered) == 1
    batch = client.post(
        "/api/v1/imports",
        files={"manifest": (None, json.dumps({"scan_item_ids": [discovered[0]["scan_item_id"]]}))},
    )
    assert batch.status_code == 202, batch.text
    run_worker(worker)
    assert client.get("/api/v1/search?query=pricing").json()["items"] == []
    item = client.get(f"/api/v1/imports/{batch.json()['batch_id']}").json()["items"][0]
    apply_change(owner, item["change_set_id"])
    assert client.get("/api/v1/search?query=pricing").json()["items"][0]["locator"].startswith("Lines 1")
    assert digest(path) == original


def test_formats_return_real_locations(owner, tmp_path: Path):
    from openpyxl import Workbook
    from pptx import Presentation
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    spreadsheet = tmp_path / "pricing.xlsx"
    book = Workbook()
    book.active.title = "Pricing"
    book.active.append(["License EGP"])
    book.active.append([25000])
    book.active.append(["=A2*2"])
    book.save(spreadsheet)

    slides = tmp_path / "project.pptx"
    deck = Presentation()
    deck.slides.add_slide(deck.slide_layouts[0]).shapes.title.text = "Unique field pilot"
    deck.save(slides)

    pdf = tmp_path / "study.pdf"
    writer = PdfWriter()
    source = writer.add_blank_page(width=300, height=200)
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    source[NameObject("/Resources")] = DictionaryObject(
        {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
    )
    stream = DecodedStreamObject()
    stream.set_data(b"BT /F1 12 Tf 25 100 Td (Feasibility memo) Tj ET")
    source[NameObject("/Contents")] = writer._add_object(stream)
    writer.write(pdf)

    client, worker, _ = owner
    file_paths = (spreadsheet, slides, pdf)
    imported = client.post(
        "/api/v1/imports",
        data={"manifest": '{"files":[{},{},{}]}'},
        files=[("files", (path.name, path.read_bytes())) for path in file_paths],
    )
    assert imported.status_code == 202, imported.text
    run_worker(worker)
    batch = client.get(f"/api/v1/imports/{imported.json()['batch_id']}").json()
    assert {item["state"] for item in batch["items"]} == {"parsed", "partial"}, batch
    assert len({item["change_set_id"] for item in batch["items"]}) == 1
    apply_change(owner, batch["change_set_id"])
    for query, expected in (("25000", "Pricing!A2"), ("pilot", "Slide 1"), ("Feasibility", "PDF page 1")):
        found = client.get("/api/v1/search", params={"query": query}).json()["items"]
        assert found[0]["locator"] == expected, found
    evidence = client.get("/api/v1/search?query=Feasibility").json()["items"][0]
    assert client.get(evidence["preview_url"] + "?image=true").headers["content-type"] == "image/png"


def test_exact_duplicate_is_reported(owner):
    first = import_text(owner)
    repeated = import_text(owner, filename="overview copy.txt")
    assert repeated["state"] == "duplicate"
    assert first["document_revision_id"] == repeated["document_revision_id"]


def test_confined_paths(tmp_path):
    with pytest.raises(Problem):
        confined(tmp_path, "../outside.txt")


def test_calculations_use_only_approved_explicit_rows(owner):
    client, _, _ = owner
    imported = import_text(owner, "accounts.csv", "Name,EGP\nAlpha,10.45\nBeta,20.55")
    assert client.get("/api/v1/search?query=EGP&historical=true").json()["items"] == []
    apply_change(owner, imported["change_set_id"])
    matches = client.get("/api/v1/search?query=EGP").json()["items"]
    evidence = [item["evidence_id"] for item in sorted(matches, key=lambda item: item["locator"])]
    request = {
        "operation": "sum",
        "evidence_ids": evidence,
        "record_field": "EGP",
        "unit": "EGP",
        "scope": "Two explicit CSV records",
    }
    calculated = client.post("/api/v1/knowledge/calculations", json=request)
    assert calculated.status_code == 200, calculated.text
    assert calculated.json()["value"] == "31"
    assert (
        client.post(
            "/api/v1/knowledge/calculations", json={**request, "evidence_ids": [evidence[0], evidence[0]]}
        ).status_code
        == 422
    )


def test_intake_routes_exact_and_covered_decks_before_review(owner):
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    client, worker, services = owner
    inbox = services.storage.file("input")
    inbox.mkdir()
    longer = inbox / "pitch full.pdf"
    shorter = inbox / "pitch short.pdf"
    alternate = inbox / "pitch with different slide.pdf"

    def write_deck(path, pages):
        writer = PdfWriter()
        for width in pages:
            page = writer.add_blank_page(width=width, height=200)
            page[NameObject("/Resources")] = DictionaryObject(
                {
                    NameObject("/Font"): DictionaryObject(
                        {
                            NameObject("/F1"): DictionaryObject(
                                {
                                    NameObject("/Type"): NameObject("/Font"),
                                    NameObject("/Subtype"): NameObject("/Type1"),
                                    NameObject("/BaseFont"): NameObject("/Helvetica"),
                                }
                            ),
                        }
                    ),
                }
            )
            content = DecodedStreamObject()
            content.set_data(f"BT /F1 12 Tf 25 100 Td (Slide evidence {width}) Tj ET".encode())
            page[NameObject("/Contents")] = writer._add_object(content)
        writer.write(path)

    write_deck(longer, [300, 310, 320])
    write_deck(shorter, [300, 320])
    write_deck(alternate, [300, 330])
    (inbox / "pitch full (1).pdf").write_bytes(longer.read_bytes())
    plan = client.get("/api/v1/intake").json()
    actions = {item["input_path"]: item for item in plan["items"]}
    assert actions["pitch short.pdf"]["unit_map"] == [1, 3]
    assert sorted(item["action"] for item in actions.values()) == [
        "covered",
        "duplicate",
        "organize",
        "organize",
    ]
    assert len(list(inbox.iterdir())) == 4
    stale = client.post("/api/v1/intake", json={"plan_token": "0" * 64})
    assert stale.status_code == 409
    applied = client.post("/api/v1/intake", json={"plan_token": plan["plan_token"]})
    assert applied.status_code == 202, applied.text
    receipt = applied.json()["receipt"]
    assert not list(inbox.iterdir())
    assert len(list(services.storage.file(f"backups/intake/{receipt}/duplicates").iterdir())) == 2
    run_worker(worker)
    batch = client.get(f"/api/v1/imports/{applied.json()['batch_id']}").json()
    assert len(batch["items"]) == 2
    assert client.get("/api/v1/search?query=pitch").json()["items"] == []

    apply_change(owner, batch["change_set_id"])
    write_deck(inbox / "pitch expanded.pdf", [300, 310, 320, 340])
    expanded = client.get("/api/v1/intake").json()
    assert expanded["items"][0]["covers"][0]["path"].endswith("/pitch full.pdf")
    imported = client.post("/api/v1/intake", json={"plan_token": expanded["plan_token"]}).json()
    run_worker(worker)
    parsed = client.get(f"/api/v1/imports/{imported['batch_id']}").json()
    new_change = parsed["change_set_id"]
    changes = client.get(f"/api/v1/changes/{new_change}").json()["items"]
    assert sum("replacement_revision" in item["after"] for item in changes) == 1
    apply_change(owner, new_change)
    current = client.get("/api/v1/documents?status=current").json()["items"]
    assert {item["display_name"] for item in current} == {
        "pitch expanded.pdf",
        "pitch with different slide.pdf",
    }
    archived = client.get("/api/v1/documents?status=archived").json()["items"]
    assert [item["display_name"] for item in archived] == ["pitch full.pdf"]

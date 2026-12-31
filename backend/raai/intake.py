"""Preview and route files from the owner's drop folder without overwriting originals."""

import os
import re
import threading
from pathlib import Path

from raai.config import DEFAULT_FOLDERS
from raai.db import Problem, encode, uid
from raai.document_features import deck_candidate, ordered_cover, signatures
from raai.storage import Storage, digest, is_link
from raai.taxonomy import suggest_folder

INTAKE_LOCK = threading.Lock()


def suggested_destination(name: str) -> str:
    title = re.sub(r"[_–-]+", " ", name.casefold())
    suffix = Path(name).suffix.lower()
    if re.search(r"(^\d{1,2}[_ .]|^screenshot|^new text document)", name.casefold()) and suffix in {
        ".png",
        ".txt",
    }:
        return "99-other/attachments" if suffix == ".png" else "99-other/notes"
    if suffix == ".mp4":
        return (
            "08-technical-architecture/videos"
            if "prototype" in title or "بروتوتايب" in title
            else "10-presentations/videos"
        )
    if suffix == ".html" or re.search(r"\.(js|css|html)\.txt$", title):
        return "08-technical-architecture/frontend-reference"
    if any(token in title for token in ("teams ids", "ownership", "ملكية المشروع")):
        return "13-team-and-impact/ownership"
    if any(token in title for token in ("financial worksheet", "financeworksheet", "one time haas")):
        return "07-financials"
    if any(
        token in title
        for token in ("nisgp", "tui41", "robodam", "icealex", "sabq", "حماية", "probosal", "ismailia")
    ):
        for event in ("nisgp", "tui41", "robodam", "icealex", "sabq", "ismailia"):
            if event in title:
                return f"11-competitions-and-incubators/{event}"
        return "11-competitions-and-incubators/applications"
    if "bmc canvas" in title or "business model canvas" in title:
        return "03-business-model"
    if "technical validation" in title or any(
        token in title
        for token in (
            "edge",
            "pipeline",
            "code structure",
            "system overview architecture",
            "data lifecycle",
            "infrastructure proposal",
            "spatial map",
            "eraser io",
            "prd.md",
        )
    ):
        return "08-technical-architecture"
    if any(
        token in title for token in ("performance report", "livestock behavioral analysis", "model lifecycle")
    ):
        return "09-ai-experiments"
    if "poster" in title or suffix == ".pptx":
        return "10-presentations"
    if "project metrics" in title:
        return "06-surveys-validation"
    if any(
        token in title
        for token in (
            "complete documentation",
            "project documentation",
            "complete report",
            "precision livestock",
            "project proposal",
            "food security",
        )
    ):
        return "01-project-overview"
    suggestion = suggest_folder(name)
    return suggestion["relative_path"] if suggestion else "99-other/reference"


def _files(root: Path) -> list[Path]:
    found = []
    for directory, subdirectories, files in os.walk(root, followlinks=False):
        current = Path(directory)
        subdirectories[:] = sorted(x for x in subdirectories if not is_link(current / x))
        found.extend(current / x for x in files if not is_link(current / x) and (current / x).is_file())
    return sorted(found, key=lambda p: (" (" in p.name, p.name.count("."), p.as_posix().casefold()))


def preview(storage: Storage, known: dict[str, str], catalog: dict[str, str]) -> list[dict]:
    inbox = storage.file("input")
    inbox.mkdir(exist_ok=True)
    by_hash = dict(known)
    paths = {p.relative_to(storage.source("")).as_posix().casefold() for p in _files(storage.source(""))}
    items = []
    for path in _files(inbox):
        relative = path.relative_to(inbox).as_posix()
        storage.file("input/" + relative)
        sha = digest(path)
        current = by_hash.get(sha)
        item = {"input_path": relative, "sha256": sha, "size": path.stat().st_size}
        if current:
            item.update(action="duplicate", destination=current)
        else:
            # Honor an explicit category selected by the owner in the inbox tree.
            parent = relative.rpartition("/")[0]
            directory = (
                parent if parent.split("/")[0] in DEFAULT_FOLDERS else suggested_destination(path.name)
            )
            destination = catalog.get(sha, f"{directory}/{path.name}")
            if destination.casefold() in paths:
                destination = f"{directory}/{path.stem} [{sha[:10]}]{path.suffix}"
            storage.source(destination)
            paths.add(destination.casefold())
            by_hash[sha] = destination
            item.update(action="organize", destination=destination)
        items.append(item)
    match_presentations(storage, items, known)
    return items


def match_presentations(storage: Storage, items: list[dict], known: dict[str, str]) -> None:
    candidates = [x for x in items if x["action"] == "organize" and deck_candidate(x["destination"])]
    if not candidates:
        return
    known_decks = [
        (sha, relative, signatures(storage.source(relative)))
        for sha, relative in sorted(known.items())
        if deck_candidate(relative)
    ]
    pending = [(item, signatures(storage.file("input/" + item["input_path"]))) for item in candidates]
    pending.sort(key=lambda pair: -len(pair[1]))
    for item, units in pending:
        if not units:
            continue
        suffix = Path(item["destination"]).suffix.casefold()
        for checksum, relative, other in known_decks:
            if Path(relative).suffix.casefold() != suffix or len(other) < len(units):
                continue
            match = ordered_cover(units, other)
            if match:
                former = item["destination"]
                item.update(action="covered", destination=relative, canonical_sha=checksum, unit_map=match)
                for duplicate in items:
                    if duplicate["action"] == "duplicate" and duplicate["destination"] == former:
                        duplicate.update(
                            action="covered", destination=relative, canonical_sha=checksum, unit_map=match
                        )
                break
        else:
            item["covers"] = [
                {"path": relative, "sha256": checksum}
                for checksum, relative, other in known_decks
                if Path(relative).suffix.casefold() == suffix
                and 0 < len(other) < len(units)
                and ordered_cover(other, units)
            ]
            known_decks.append((item["sha256"], item["destination"], units))


def execute(storage: Storage, items: list[dict]) -> str:
    """Use same-volume, no-clobber renames; keep a manifest for a manual undo."""
    batch_id = uid()
    receipt = f"backups/intake/{batch_id}/manifest.json"
    storage.write_text(receipt, encode(items))
    for item in sorted(items, key=lambda entry: entry["action"] != "organize"):
        original = storage.file("input/" + item["input_path"])
        canonical = storage.source(item["destination"])
        if not original.is_file() or digest(original) != item["sha256"]:
            raise Problem("STALE_INTAKE", "The inbox changed. Preview the files again.", 409)
        if item["action"] in {"duplicate", "covered"}:
            if not canonical.is_file() or digest(canonical) != item.get("canonical_sha", item["sha256"]):
                raise Problem("DUPLICATE_NOT_VERIFIED", "The matching source is unavailable.", 409)
            target = storage.file(f"backups/intake/{batch_id}/duplicates/{item['input_path']}")
        else:
            target = canonical
        target.parent.mkdir(parents=True, exist_ok=True)
        # A link creates the new name only if it is unused. A crash before unlink leaves both copies.
        os.link(original, target)
        original.unlink()
    return batch_id


def present_copies(storage: Storage, catalog: dict[str, str]) -> dict[str, str]:
    """Validate catalog locations on disk and detect unindexed existing exact copies."""
    sources = storage.source("")
    by_hash = {}
    for path in _files(sources):
        relative = path.relative_to(sources).as_posix()
        storage.source(relative)
        checksum = digest(path)
        if checksum not in by_hash or catalog.get(checksum) == relative:
            by_hash[checksum] = relative
    return by_hash

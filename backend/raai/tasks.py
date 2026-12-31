# Persists task requirements and executes one checked draft section at a time.
import json
import re
import sqlite3
from collections.abc import Callable

from raai.config import ModelProfile
from raai.contracts import TaskRequest
from raai.db import Database, Problem, active, encode, now, require, uid
from raai.jobs import Lease, enqueue
from raai.model import Claim, Draft, Ollama
from raai.prompts import VERSION
from raai.retrieval import conflict_peers, get_evidence, search, terms
from raai.verification import review_edit, verify_draft
from raai.writing import guide_section, select_guide


def schedule(cx: sqlite3.Connection, row: sqlite3.Row, retry_of: str | None = None) -> dict:
    run_id = uid()
    job_id = enqueue(cx, "task", {"task_id": row["task_id"], "run_id": run_id}, 5, retry_of)
    cx.execute(
        """INSERT INTO task_runs(run_id,task_id,job_id,snapshot_id,model_profile,prompt_version)
                  VALUES (?,?,?,?,?,?)""",
        (run_id, row["task_id"], job_id, row["snapshot_id"], row["model_profile"], VERSION),
    )
    cx.execute("UPDATE tasks SET latest_run_id=?,state='queued' WHERE task_id=?", (run_id, row["task_id"]))
    return {"task_id": row["task_id"], "job_id": job_id, "run_id": run_id}


def get_task(cx: sqlite3.Connection, task_id: str) -> sqlite3.Row:
    return require(cx.execute("SELECT * FROM tasks WHERE task_id=?", (task_id,)).fetchone())


def check_result_access(cx: sqlite3.Connection, result_id: str, *, export: bool = False) -> None:
    rows = cx.execute(
        """SELECT DISTINCT d.distribution FROM result_dependencies re JOIN evidence e USING(evidence_id)
        JOIN parse_units u USING(parse_unit_id) JOIN parse_runs p USING(parse_run_id)
        JOIN document_revisions dr USING(document_revision_id) JOIN documents d USING(document_id)
        WHERE re.result_revision_id=?""",
        (result_id,),
    )
    for row in rows:
        if row[0] == "blocked" or export and row[0] == "restricted":
            raise Problem("SOURCE_BLOCKED", "The owner restricted a source used by this result.", 410)


class Tasks:
    def __init__(self, db: Database, model_factory: Callable = Ollama) -> None:
        self.db = db
        self.model_factory = model_factory

    def create(
        self, cx: sqlite3.Connection, chat_id: str, request: TaskRequest, profile: ModelProfile
    ) -> dict:
        chat = require(cx.execute("SELECT * FROM chats WHERE chat_id=?", (chat_id,)).fetchone())
        if chat["archived"]:
            raise Problem("CHAT_ARCHIVED", "Restore this chat before starting a task.", 409)
        snapshot = request.snapshot_id or chat["snapshot_id"]
        require(cx.execute("SELECT 1 FROM snapshots WHERE snapshot_id=?", (snapshot,)).fetchone())
        spec = request.model_dump()
        if re.search(
            r"\b(historical|history of|all versions|older versions|compare versions|archive)\b"
            r"|الأرشيف|النسخ القديمة|كل الإصدارات|تاريخ التغييرات",
            request.message,
            re.IGNORECASE,
        ):
            spec["scope"]["historical"] = True
        recent = list(
            cx.execute(
                """SELECT body FROM messages WHERE chat_id=? AND role='user' ORDER BY rowid DESC LIMIT 2""",
                (chat_id,),
            )
        )
        spec["recent_requests"] = [entry[0][:450] for entry in reversed(recent)]
        if request.snapshot_id and request.snapshot_id == active(cx):
            cx.execute("UPDATE chats SET snapshot_id=? WHERE chat_id=?", (snapshot, chat_id))
        templates = []
        for attachment in request.attachment_ids:
            row = require(
                cx.execute(
                    "SELECT * FROM task_attachments WHERE attachment_id=? AND chat_id=?",
                    (attachment, chat_id),
                ).fetchone()
            )
            if row["status"] not in ("parsed", "partial"):
                raise Problem(
                    "ATTACHMENT_PENDING", "Wait for this attachment or remove it from the task.", 409
                )
            if row["role"] == "task_template":
                templates.extend(
                    cx.execute(
                        """SELECT e.source_text,e.locator_json FROM evidence e
                    JOIN parse_units u USING(parse_unit_id) WHERE u.parse_run_id=? ORDER BY e.rowid LIMIT 12""",
                        (row["parse_run_id"],),
                    )
                )
        guide = select_guide(spec["message"])
        if guide:
            spec["writing_guide"] = guide
        spec["requirements"] = spec["requirements"] or self.requirements(
            spec["message"], templates, guide, spec["output_language"]
        )
        identifier = uid()
        state = "awaiting_task_review" if request.review_requirements else "queued"
        cx.execute(
            """INSERT INTO tasks(task_id,chat_id,spec_json,state,snapshot_id,model_profile)
                      VALUES (?,?,?,?,?,?)""",
            (identifier, chat_id, encode(spec), state, snapshot, profile.model_dump_json()),
        )
        cx.execute(
            "INSERT INTO messages VALUES (?,?, 'user',?,?,?)",
            (uid(), chat_id, request.message, now(), identifier),
        )
        if chat["title"] == "New chat":
            cx.execute(
                "UPDATE chats SET title=? WHERE chat_id=?", (request.message.splitlines()[0][:80], chat_id)
            )
        result = {"task_id": identifier, "job_id": None}
        if not request.review_requirements:
            result = schedule(cx, get_task(cx, identifier))
        return result

    @staticmethod
    def requirements(
        message: str, templates: list[sqlite3.Row], guide: dict | None = None, language: str = "en"
    ) -> list[dict]:
        enumerated = re.compile(r"(?m)^\s*(?:\d{1,2}[.)]|[-*])\s+([^\n]{3,700})")
        headings = re.compile(r"(?m)^#{2,6}[ \t]+([^\n]{3,700})$")
        labels = [(match.strip(), None) for match in enumerated.findall(message)]
        for template in templates:
            labels.extend(
                (label.strip(), template["locator_json"])
                for label in (
                    headings.findall(template["source_text"]) or enumerated.findall(template["source_text"])
                )
            )
        if not labels and not templates and guide and guide["use_outline"]:
            labels = [(block[language], None) for block in guide["sections"]]
        if not labels:
            labels = [(message[:700], None)]
        return [
            {"label": label, "locator": locator, "requirement_id": uid(), "required": True}
            for label, locator in list(dict.fromkeys(labels))[:24]
        ]

    def details(self, cx: sqlite3.Connection, task_id: str) -> dict:
        row = dict(get_task(cx, task_id))
        row["spec"] = json.loads(row.pop("spec_json"))
        row.pop("model_profile")
        row["result"] = None
        row["job_id"] = None
        if row["latest_run_id"]:
            run = require(
                cx.execute("SELECT * FROM task_runs WHERE run_id=?", (row["latest_run_id"],)).fetchone()
            )
            row["job_id"] = run["job_id"]
            row["model"] = json.loads(run["runtime_json"])
            job = require(
                cx.execute(
                    "SELECT state,stage,error_code FROM jobs WHERE job_id=?", (run["job_id"],)
                ).fetchone()
            )
            row["job_status"] = dict(job)
            if job["state"] in ("interrupted", "stopped", "failed"):
                row["state"] = job["state"]
            result = cx.execute(
                "SELECT * FROM result_revisions WHERE run_id=? ORDER BY rowid DESC LIMIT 1", (run["run_id"],)
            ).fetchone()
            if result:
                prepared = dict(result)
                try:
                    check_result_access(cx, prepared["result_revision_id"])
                except Problem:
                    row["result"] = {"result_status": "source_blocked"}
                else:
                    prepared["coverage"] = json.loads(prepared.pop("coverage_json"))
                    if prepared["review_state"] == "final":
                        prepared["result_status"] = "ready"
                    row["result"] = prepared
        return row

    def execute(self, lease: Lease) -> None:
        task_id, run_id = lease.payload["task_id"], lease.payload["run_id"]
        with self.db.connect() as cx:
            lease.check(cx)
            run = require(cx.execute("SELECT * FROM task_runs WHERE run_id=?", (run_id,)).fetchone())
            spec = json.loads(get_task(cx, task_id)["spec_json"])
            job = require(
                cx.execute("SELECT checkpoint_json FROM jobs WHERE job_id=?", (lease.job_id,)).fetchone()
            )
            cached = json.loads(job[0])
        sections = cached.get("sections", [])
        model_info = cached.get("model")
        profile = ModelProfile.model_validate_json(run["model_profile"])
        model = self.model_factory(profile)

        def cancel() -> None:
            with self.db.connect() as cx:
                lease.check(cx)

        for position, requirement in enumerate(spec["requirements"]):
            if position < len(sections):
                continue
            lease.progress(self.db, "finding_sources", position, len(spec["requirements"]))
            evidence = self.find_sources(run["snapshot_id"], spec, requirement)
            literal_draft = self.requested_quote(spec, requirement, evidence)
            if literal_draft is not None:
                section = verify_draft(literal_draft, evidence, requirement)
            elif evidence:
                if model_info is None:
                    lease.progress(self.db, "loading_local_model")
                    model_info = model.identify()
                elif model.identify() != model_info:
                    raise Problem("MODEL_DIGEST_MISMATCH", "The model changed since the task began.", 409)
                lease.progress(self.db, "writing_answer", position, len(spec["requirements"]))
                draft = model.generate(self.prompt(spec, requirement, evidence), cancel)
                section = verify_draft(draft, evidence, requirement)
                if section["issues"] and any(
                    issue in section["issues"]
                    for issue in (
                        "REFERENCE_OR_QUOTE_MISMATCH",
                        "NUMERIC_CONTEXT_UNVERIFIED",
                        "UNSUPPORTED_NUMBER",
                    )
                ):
                    repair = model.generate(
                        self.prompt(spec, requirement, evidence)
                        + "\nPrevious response failed reference or number checks. "
                        "Use the same short verbatim span as answer and quote.",
                        cancel,
                    )
                    repaired = verify_draft(repair, evidence, requirement)
                    if repaired["state"] == "covered" or (not section["answer"] and repaired["answer"]):
                        section = repaired
            else:
                section = verify_draft(Draft(claims=[], unknowns=[]), [], requirement)
                section["issues"] = ["NO_MATCHING_EVIDENCE"]
            sections.append({**section, "dependencies": [item["evidence_id"] for item in evidence]})
            with self.db.connect(write=True) as cx:
                lease.check(cx)
                cx.execute(
                    "UPDATE jobs SET checkpoint_json=? WHERE job_id=?",
                    (encode({"sections": sections, "model": model_info}), lease.job_id),
                )
        lease.progress(self.db, "verifying_evidence")
        self.save_result(lease, run_id, spec, sections, model_info or {})

    def find_sources(self, snapshot: str, spec: dict, requirement: dict) -> list[dict]:
        guide = spec.get("writing_guide")
        label = requirement["label"]
        query = guide_section(guide, label).get("search", label) if guide else label
        with self.db.connect() as cx:
            scope = spec["scope"]
            matches = search(
                cx,
                query,
                snapshot,
                folder=scope["folder_id"],
                document=scope["document_id"],
                attachments=tuple(spec["attachment_ids"]),
                historical=scope["historical"],
                as_of_date=scope.get("as_of_date"),
                limit=9,
            )
            if not matches and query != spec["message"]:
                matches = search(
                    cx,
                    spec["message"],
                    snapshot,
                    folder=scope["folder_id"],
                    document=scope["document_id"],
                    attachments=tuple(spec["attachment_ids"]),
                    historical=scope["historical"],
                    as_of_date=scope.get("as_of_date"),
                    limit=7,
                )
            if not matches and spec.get("recent_requests"):
                matches = search(
                    cx,
                    " ".join([requirement["label"], *spec["recent_requests"]]),
                    snapshot,
                    folder=scope["folder_id"],
                    document=scope["document_id"],
                    attachments=tuple(spec["attachment_ids"]),
                    historical=scope["historical"],
                    as_of_date=scope.get("as_of_date"),
                    limit=7,
                )
            peers = {}
            if not any(scope.get(key) for key in ("folder_id", "document_id", "as_of_date")):
                peers = conflict_peers(cx, snapshot, [item["evidence_id"] for item in matches])
        selected = []
        remaining = 5200
        sources = set()
        used = set()
        # Reserve space for linked evidence before filling the rest of the retrieval budget.
        linked = [
            candidate
            for item in matches
            if item["evidence_id"] in peers
            for candidate in [item, *peers[item["evidence_id"]]]
        ]
        for item in [*linked, *matches]:
            identifier = item["evidence_id"]
            if identifier in used:
                continue
            excerpt = item["excerpt"][: min(1300, remaining)]
            if len(excerpt) < 8:
                continue
            group = item["document_id"] or item["attachment_id"]
            if (
                sum(entry["source_name"] == item["source_name"] for entry in selected) >= 3
                and len(sources) < 4
            ):
                continue
            selected.append({**item, "excerpt": excerpt})
            sources.add(group)
            used.add(identifier)
            remaining -= len(excerpt) + 160
            if remaining < 120:
                break
        return selected

    @staticmethod
    def requested_quote(spec: dict, requirement: dict, evidence: list[dict]) -> Draft | None:
        query = requirement["label"]
        if spec.get("output_language") != "en" or not spec["scope"].get("document_id"):
            return None
        if not re.search(r"\bquote\b.*\b(exact|verbatim)\b", query, re.IGNORECASE):
            return None
        literal = re.search(r"\b\d[\d,.]*\s+(?:ms|fps|EGP|USD|GB|MB)\b", query, re.IGNORECASE)
        if literal is None:
            return None
        anchors = re.findall(r'"([^"]+)"', terms(query))
        candidates = []
        for item in evidence:
            if item["unit_state"] != "ok" or item.get("open_conflict"):
                continue
            for segment in re.split(r"(?<=[.!?])\s+(?=[A-Z])", item["excerpt"]):
                sentence = " ".join(segment.split())
                if literal[0].casefold() not in sentence.casefold() or not 12 <= len(sentence) <= 320:
                    continue
                words = set(re.findall(r"\w+", sentence.casefold()))
                candidates.append(
                    (len(words.intersection(anchors)), -len(sentence), sentence, item["evidence_id"])
                )
        if not candidates:
            return None
        _, _, sentence, key = max(candidates)
        return Draft(claims=[Claim(answer=sentence, quote=sentence, evidence_id=key)], unknowns=[])

    @staticmethod
    def prompt(spec: dict, requirement: dict, evidence: list[dict]) -> str:
        language = "English" if spec["output_language"] == "en" else "Arabic"
        sources = [
            {
                "id": item["evidence_id"],
                "memory": "attachment"
                if item.get("attachment_id")
                else ("current" if item.get("current_source") else "historical"),
                "source": item["source_name"],
                "locator": item["locator"],
                "section": item.get("section_key"),
                "published_at": item.get("source_published_at"),
                "ledger": item.get("ledger_facts", []),
                "approved_fact": bool(item.get("approved_fact")),
                "conflict_note": item.get("conflict_note"),
                "excerpt": item["excerpt"],
            }
            for item in evidence
        ]
        guide = spec.get("writing_guide")
        writing = {}
        if guide:
            section = guide_section(guide, requirement["label"])
            writing = {
                "writing_guidance": {
                    "format": guide["title_en"],
                    "general": guide["instructions"],
                    "section": section.get("instructions"),
                }
            }
        return encode(
            {
                **writing,
                "language": language,
                "request_context": spec["message"][:1000],
                "recent_user_requests": spec.get("recent_requests", []),
                "requirement": requirement["label"],
                "max_total_words": spec["word_limit"],
                "as_of_date": spec["scope"].get("as_of_date"),
                "evidence": sources,
            }
        )

    def save_result(
        self, lease: Lease, run_id: str, spec: dict, sections: list[dict], model_info: dict
    ) -> None:
        guide = spec.get("writing_guide") or {}
        rendered = []
        for section in sections:
            answer = section["answer"]
            if not answer:
                continue
            if guide.get("style") == "bullets":
                answer = "\n\n".join(f"- {claim}" for claim in answer.split("\n\n"))
            if len(sections) > 1:
                answer = f"## {section['label']}\n\n{answer}"
            rendered.append(answer)
        text = "\n\n".join(rendered)
        ids = {
            identifier
            for section in sections
            for identifier in section.get("dependencies", section["evidence_ids"])
        }
        words = len(re.findall(r"\S+", re.sub(r"\[evidence:[a-f0-9]+\]", "", text)))
        issues = ["WORD_LIMIT_EXCEEDED"] if spec["word_limit"] and words > spec["word_limit"] else []
        status = outcome(text, sections, issues)
        coverage = {
            "sections": [
                {key: value for key, value in section.items() if key not in {"answer", "dependencies"}}
                for section in sections
            ],
            "issues": issues,
            "word_count": words,
            "word_limit": spec["word_limit"],
        }
        with self.db.connect(write=True) as cx:
            lease.check(cx)
            for identifier in ids:
                get_evidence(cx, identifier)
            cx.execute("UPDATE task_runs SET runtime_json=? WHERE run_id=?", (encode(model_info), run_id))
            result_id = add_result(cx, run_id, text, coverage, status)
            cx.executemany(
                "INSERT INTO result_dependencies VALUES (?,?)", [(result_id, item) for item in ids]
            )
            cx.executemany(
                "INSERT INTO result_evidence VALUES (?,?,?)",
                [
                    (result_id, identifier, section["requirement_id"])
                    for section in sections
                    for identifier in section["evidence_ids"]
                ],
            )
            cx.execute("UPDATE tasks SET state='completed' WHERE latest_run_id=?", (run_id,))
            cx.execute(
                "UPDATE jobs SET state='completed',stage='completed',updated_at=? WHERE job_id=?",
                (now(), lease.job_id),
            )

    def edit(self, cx: sqlite3.Connection, task_id: str, expected: str, markdown: str) -> dict:
        result = self.latest_result(cx, task_id, expected)
        evidence_rows = list(
            cx.execute("SELECT * FROM result_evidence WHERE result_revision_id=?", (expected,))
        )
        evidence = {row["evidence_id"]: get_evidence(cx, row["evidence_id"]) for row in evidence_rows}
        coverage = json.loads(result["coverage_json"])
        headings = {f"## {section['label']}" for section in coverage["sections"]}
        coverage["issues"] = review_edit(markdown, evidence, headings)
        used = set(re.findall(r"\[evidence:([a-f0-9]{32})\]", markdown))
        for section in coverage["sections"]:
            section["evidence_ids"] = [key for key in section["evidence_ids"] if key in used]
            if not section["evidence_ids"]:
                section["state"] = "missing"
                section["issues"] = ["REFERENCE_OR_QUOTE_MISMATCH"]
        coverage["word_count"] = len(re.findall(r"\S+", re.sub(r"\[evidence:[a-f0-9]+\]", "", markdown)))
        if coverage["word_limit"] and coverage["word_count"] > coverage["word_limit"]:
            coverage["issues"].append("WORD_LIMIT_EXCEEDED")
        if markdown != result["markdown"]:
            coverage["issues"].append("EDIT_REQUIRES_REVIEW")
        status = outcome(markdown, coverage["sections"], coverage["issues"])
        new_result = add_result(cx, result["run_id"], markdown, coverage, status, expected)
        cx.execute(
            """INSERT INTO result_dependencies SELECT ?,evidence_id FROM result_dependencies
                      WHERE result_revision_id=?""",
            (new_result, expected),
        )
        cx.executemany(
            "INSERT INTO result_evidence VALUES (?,?,?)",
            [
                (new_result, row["evidence_id"], row["requirement_id"])
                for row in evidence_rows
                if row["evidence_id"] in used
            ],
        )
        return {"result_revision_id": new_result, "result_status": status}

    def finalize(self, cx: sqlite3.Connection, task_id: str, expected: str, acknowledge: bool) -> dict:
        result = self.latest_result(cx, task_id, expected)
        coverage = json.loads(result["coverage_json"])
        if result["result_status"] != "ready":
            acceptable = {"PARAPHRASE_REQUIRES_REVIEW", "EDIT_REQUIRES_REVIEW"}
            if (
                not acknowledge
                or not set(coverage["issues"]) <= acceptable
                or any(
                    (section["required"] or (section["state"] == "conflicting" and section["evidence_ids"]))
                    and (
                        not section["evidence_ids"]
                        or not set(section["issues"]) <= acceptable
                        or section["state"] not in {"covered", "partial"}
                    )
                    for section in coverage["sections"]
                )
            ):
                raise Problem("PENDING_VERIFICATION", "Resolve missing evidence or failed checks first.", 409)
        check_result_access(cx, expected, export=True)
        cx.execute("UPDATE result_revisions SET review_state='final' WHERE result_revision_id=?", (expected,))
        return {"result_revision_id": expected, "result_status": "ready", "review_state": "final"}

    def latest_result(self, cx: sqlite3.Connection, task_id: str, expected: str) -> sqlite3.Row:
        task = get_task(cx, task_id)
        row = require(
            cx.execute(
                "SELECT * FROM result_revisions WHERE run_id=? ORDER BY rowid DESC LIMIT 1",
                (task["latest_run_id"],),
            ).fetchone()
        )
        if row["result_revision_id"] != expected:
            raise Problem("STALE_RESULT", "Refresh before editing this answer.", 409)
        check_result_access(cx, expected)
        return row


def outcome(text: str, sections: list[dict], issues: list[str]) -> str:
    if not text.strip():
        return "insufficient_evidence"
    return (
        "needs_review"
        if issues
        or any(
            (item["required"] and item["state"] != "covered")
            or (item["state"] == "conflicting" and item["evidence_ids"])
            for item in sections
        )
        else "ready"
    )


def add_result(
    cx: sqlite3.Connection, run_id: str, text: str, coverage: dict, status: str, supersedes: str | None = None
) -> str:
    identifier = uid()
    cx.execute(
        """INSERT INTO result_revisions(result_revision_id,run_id,markdown,coverage_json,result_status,
                  supersedes_id,created_at) VALUES (?,?,?,?,?,?,?)""",
        (identifier, run_id, text, encode(coverage), status, supersedes, now()),
    )
    return identifier

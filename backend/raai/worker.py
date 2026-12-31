# Runs a single durable job at a time outside the web application.
import logging
import signal
import sqlite3
import threading
import time
from pathlib import Path

from raai.config import ModelProfile, load_config
from raai.db import Database, Problem, active, encode, now, require
from raai.jobs import LEASE_SECONDS, Lease, claim
from raai.knowledge import Knowledge
from raai.library import Library, evidence_insert, proposal
from raai.maintenance import create_backup
from raai.model import Ollama
from raai.parsers import read_isolated
from raai.snapshots import membership, retain_sections
from raai.storage import Storage
from raai.tasks import Tasks

logger = logging.getLogger(__name__)


class Worker:
    def __init__(self, library: Library, knowledge: Knowledge, tasks: Tasks) -> None:
        self.library = library
        self.knowledge = knowledge
        self.tasks = tasks
        self.db = library.db

    def run_once(self) -> bool:
        lease = claim(self.db)
        if not lease:
            return False
        stop = threading.Event()
        heartbeat = threading.Thread(target=self.heartbeat, args=(lease, stop), daemon=True)
        heartbeat.start()
        state, error = "completed", None
        try:
            operation = {
                "scan": self.library.scan,
                "import": self.library.import_batch,
                "task": self.tasks.execute,
                "attachment": self.attachment,
                "master": self.knowledge.build_masters,
                "backup": self.backup,
                "model_test": self.model_test,
                "reprocess": self.reprocess,
            }[lease.kind]
            if operation(lease) is False:
                state = "queued"
        except Problem as issue:
            state, error = ("stopped" if issue.code == "CANCELLED" else "failed"), issue.code
        except Exception as issue:
            logger.error("job_id=%s failure=%s", lease.job_id, type(issue).__name__)
            state, error = "failed", "INTERNAL_JOB_ERROR"
        finally:
            stop.set()
            heartbeat.join(timeout=3)
        with self.db.connect(write=True) as cx:
            cur = cx.execute(
                """UPDATE jobs SET state=CASE WHEN cancel_requested=1 THEN 'stopped' ELSE ? END,
                         stage=CASE WHEN ?='queued' THEN 'paused_for_chat' ELSE stage END,error_code=?,
                         lease_until=NULL,lease_token=NULL,updated_at=?
                         WHERE job_id=? AND lease_token=? AND state='running' AND lease_until>?""",
                (state, state, error, now(), lease.job_id, lease.token, time.time()),
            )
            if cur.rowcount and state == "failed" and lease.kind == "attachment":
                cx.execute(
                    "UPDATE task_attachments SET status='failed' WHERE attachment_id=?",
                    (lease.payload["attachment_id"],),
                )
            if cur.rowcount and state != "completed" and lease.kind == "backup":
                cx.execute(
                    "UPDATE backup_runs SET state=? WHERE backup_id=?", (state, lease.payload["backup_id"])
                )
        return True

    def heartbeat(self, lease: Lease, stop: threading.Event) -> None:
        while not stop.wait(LEASE_SECONDS / 4):
            try:
                with self.db.connect(write=True) as cx:
                    current = time.time()
                    result = cx.execute(
                        """UPDATE jobs SET lease_until=?,updated_at=?
                      WHERE job_id=? AND state='running' AND lease_token=? AND lease_until>?""",
                        (current + LEASE_SECONDS, now(), lease.job_id, lease.token, current),
                    )
                if not result.rowcount:
                    return
            except (OSError, TimeoutError, sqlite3.OperationalError):
                logger.warning("Job heartbeat delayed for %s", lease.job_id)

    def attachment(self, lease: Lease) -> None:
        identifier = lease.payload["attachment_id"]
        with self.db.connect() as cx:
            row = require(
                cx.execute("SELECT * FROM task_attachments WHERE attachment_id=?", (identifier,)).fetchone()
            )
        lease.progress(self.db, "reading_attachment")
        parsed = read_isolated(
            self.library.storage.object(row["object_sha"]),
            Path(row["filename"]).suffix.lower(),
            self.library.config.ocr_language,
        )
        with self.db.connect(write=True) as cx:
            lease.check(cx)
            run = evidence_insert(cx, parsed, attachment=identifier)
            cx.execute(
                "UPDATE task_attachments SET status=?,parse_run_id=? WHERE attachment_id=?",
                (parsed["status"], run, identifier),
            )

    def reprocess(self, lease: Lease) -> None:
        revision = lease.payload["document_revision_id"]
        with self.db.connect() as cx:
            row = require(
                cx.execute(
                    """SELECT r.*,d.distribution FROM document_revisions r JOIN documents d
                                       USING(document_id) WHERE document_revision_id=?""",
                    (revision,),
                ).fetchone()
            )
        if row["distribution"] == "blocked":
            raise Problem("SOURCE_BLOCKED", "Review the source distribution before reprocessing.", 410)
        lease.progress(self.db, "reprocessing_source")
        parsed = read_isolated(
            self.library.storage.object(row["sha256"]), row["format"], self.library.config.ocr_language
        )
        with self.db.connect(write=True) as cx:
            lease.check(cx)
            run = evidence_insert(cx, parsed, revision=revision)
            if parsed["status"] not in {"parsed", "partial"}:
                return
            previous = membership(cx, active(cx), row["document_id"])
            after = {
                "document_id": row["document_id"],
                "document_revision_id": revision,
                "parse_run_id": run,
                "parse_status": parsed["status"],
                "relative_path": row["original_path"],
            }
            if previous.get("fallback_unit_ids") and previous.get("document_revision_id") == revision:
                after = retain_sections(cx, previous, {**after, "retain_missing_sections": True})
            proposal(cx, "source", previous, after)

    def backup(self, lease: Lease) -> None:
        backup_id = lease.payload["backup_id"]
        info = create_backup(self.db, self.library.storage, backup_id, lease)
        with self.db.connect(write=True) as cx:
            lease.check(cx)
            cx.execute(
                "UPDATE backup_runs SET state='completed',snapshot_id=? WHERE backup_id=?",
                (info["snapshot_id"], backup_id),
            )

    def model_test(self, lease: Lease) -> None:
        profile = ModelProfile.model_validate(lease.payload["profile"])
        model = Ollama(profile)
        lease.progress(self.db, "checking_model")
        identity = model.identify()

        def cancel() -> None:
            with self.db.connect() as cx:
                lease.check(cx)

        model.generate('Return {"claims":[],"unknowns":[]} exactly.', cancel)
        with self.db.connect(write=True) as cx:
            lease.check(cx)
            cx.execute("UPDATE jobs SET checkpoint_json=? WHERE job_id=?", (encode(identity), lease.job_id))


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    config = load_config()
    storage = Storage(config.workspace_root)
    database = Database(storage.root)
    database.initialize(storage.root)
    worker = Worker(Library(database, storage, config), Knowledge(database, storage), Tasks(database))
    stop = threading.Event()
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    while not stop.is_set():
        if not worker.run_once():
            with database.connect(write=True) as cx:
                cx.execute(
                    """INSERT INTO worker_heartbeat VALUES (1,?) ON CONFLICT(id)
                              DO UPDATE SET updated_at=excluded.updated_at""",
                    (time.time(),),
                )
            stop.wait(1)


if __name__ == "__main__":
    main()

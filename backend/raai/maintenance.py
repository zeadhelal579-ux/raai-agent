# Creates portable SQLite and object backups and restores them into a fresh directory.
import argparse
import json
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

from raai import __version__
from raai.config import load_config
from raai.db import Database, Problem, active, now, uid
from raai.jobs import Lease
from raai.storage import Storage, digest


def create_backup(db: Database, storage: Storage, backup_id: str, lease: Lease | None = None) -> dict:
    bundle = storage.file(f"backups/{backup_id}")
    bundle.mkdir(exist_ok=True)
    target = storage.file(f"backups/{backup_id}/workspace.sqlite3")
    manifest = storage.file(f"backups/{backup_id}/backup_manifest.json")
    if manifest.exists():
        return json.loads(manifest.read_text(encoding="utf-8"))
    with db.connect() as cx, closing(sqlite3.connect(target)) as copied:
        cx.backup(copied)
        snapshot = active(copied)
        rows = copied.execute("SELECT sha256,size FROM objects ORDER BY sha256").fetchall()
        documents = copied.execute("""SELECT relative_path,working_source_sha FROM documents
                                      WHERE working_source_sha IS NOT NULL ORDER BY relative_path""").fetchall()
    for position, (sha, _) in enumerate(rows):
        if lease is not None:
            lease.progress(db, "copying_backup_objects", position, len(rows))
        blob = storage.file(f"backups/{backup_id}/objects/{sha[:2]}/{sha}")
        blob.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(storage.object(sha), blob)
        if digest(blob) != sha:
            raise Problem("BACKUP_INTEGRITY", "An object failed backup verification.", 409)
    info = {
        "version": __version__,
        "backup_id": backup_id,
        "snapshot_id": snapshot,
        "created_at": now(),
        "database_sha256": digest(target),
        "objects": [dict(sha256=row[0], size=row[1]) for row in rows],
        "documents": [dict(relative_path=row[0], sha256=row[1]) for row in documents],
    }
    if lease:
        with db.connect() as cx:
            lease.check(cx)
    storage.write_text(f"backups/{backup_id}/backup_manifest.json", json.dumps(info, indent=2))
    return info


def restore(bundle: Path, destination: Path) -> None:
    if destination.exists() and (not destination.is_dir() or any(destination.iterdir())):
        raise Problem("RESTORE_TARGET_EXISTS", "Restore into a new empty workspace.", 409)
    manifest = json.loads((bundle / "backup_manifest.json").read_text(encoding="utf-8"))
    database = bundle / "workspace.sqlite3"
    if digest(database) != manifest["database_sha256"]:
        raise Problem("BACKUP_INTEGRITY", "Backup database failed verification.", 409)
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as checked:
        if checked.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise Problem("BACKUP_INTEGRITY", "Backup database integrity check failed.", 409)
        if checked.execute("PRAGMA foreign_key_check").fetchone():
            raise Problem("BACKUP_INTEGRITY", "Backup references failed integrity check.", 409)
        objects = dict(checked.execute("SELECT sha256,size FROM objects"))
        if objects != {item["sha256"]: item["size"] for item in manifest["objects"]}:
            raise Problem("BACKUP_INTEGRITY", "Manifest does not match the database.", 409)
    storage = Storage(destination)
    for sha, size in objects.items():
        target = storage.object(sha)
        source = bundle / "objects" / sha[:2] / sha
        if source.stat().st_size != size or digest(source) != sha:
            raise Problem("BACKUP_INTEGRITY", "Backup object failed verification.", 409)
        target.parent.mkdir(exist_ok=True)
        shutil.copyfile(source, target)
    for record in manifest["documents"]:
        target = storage.source(record["relative_path"])
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(storage.object(record["sha256"]), target)
    shutil.copyfile(database, Database(destination).path)
    with Database(destination).connect(write=True) as cx:
        cx.execute("UPDATE jobs SET state='interrupted',lease_token=NULL WHERE state IN ('running','queued')")
        cx.execute("DELETE FROM masters")


def main() -> None:
    parser = argparse.ArgumentParser()
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("check")
    actions.add_parser("backup")
    restore_cli = actions.add_parser("restore")
    restore_cli.add_argument("bundle", type=Path)
    restore_cli.add_argument("destination", type=Path)
    arguments = parser.parse_args()
    config = load_config()
    workspace = config.workspace_root.resolve()
    if arguments.action == "restore":
        destination = arguments.destination.resolve()
        if not destination.is_relative_to(workspace.parent) or destination == workspace:
            parser.error("Use a separate destination inside the workspace parent.")
        restore(arguments.bundle, destination)
        return
    storage = Storage(workspace)
    db = Database(workspace)
    db.initialize(workspace)
    if arguments.action == "backup":
        import sys

        sys.stdout.write(json.dumps(create_backup(db, storage, uid())) + "\n")
    else:
        with db.connect() as cx:
            if cx.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                parser.exit(1, "SQLite integrity check failed.\n")


if __name__ == "__main__":
    main()

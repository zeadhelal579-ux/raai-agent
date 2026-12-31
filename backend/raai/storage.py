# Keeps imported bytes in a content-addressed vault and confines workspace operations.
import hashlib
import os
import re
import stat
from pathlib import Path
from typing import BinaryIO

from raai.db import Problem, uid

DIRECTORIES = (
    "sources",
    "knowledge",
    "drafts",
    "exports",
    "backups",
    ".agent/db",
    ".agent/objects",
    ".agent/staging",
    ".agent/previews",
    ".agent/logs",
)
RESERVED = re.compile(r"^(CON|NUL|PRN|AUX|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9¹²³])$", re.I)


def safe_name(value: str) -> str:
    if not value or len(value) > 200 or value in {".", ".."} or value.endswith((".", " ")):
        raise Problem("INVALID_PATH", "Choose a valid Windows name.")
    if re.search(r'[<>:"/\\|?*\x00-\x1f]', value) or RESERVED.fullmatch(value.split(".")[0].rstrip()):
        raise Problem("INVALID_PATH", "Choose a valid Windows name.")
    return value


def is_link(path: Path) -> bool:
    try:
        metadata = path.lstat()
    except FileNotFoundError:
        return False
    return path.is_symlink() or bool(
        getattr(metadata, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    )


def confined(root: Path, path: str) -> Path:
    target = root
    for part in path.split("/") if path else ():
        target = target / safe_name(part)
        if is_link(target):
            raise Problem("INVALID_PATH", "Links and redirected folders are excluded.")
    if not target.resolve().is_relative_to(root.resolve()):
        raise Problem("INVALID_PATH", "The selected path is outside the workspace.")
    return target


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


class Storage:
    def __init__(self, root: Path) -> None:
        self.root = root.absolute()
        if any(is_link(part) for part in (self.root, *self.root.parents)):
            raise Problem("INVALID_PATH", "Choose a workspace on a local directory.")
        for directory in DIRECTORIES:
            confined(self.root, directory).mkdir(parents=True, exist_ok=True)

    def file(self, relative: str) -> Path:
        return confined(self.root, relative)

    def source(self, relative: str) -> Path:
        return self.file("sources/" + relative if relative else "sources")

    def object(self, sha: str) -> Path:
        if not re.fullmatch(r"[0-9a-f]{64}", sha):
            raise Problem("INVALID_OBJECT", "Invalid object identifier.")
        return self.file(f".agent/objects/{sha[:2]}/{sha}")

    def store(self, source: BinaryIO, byte_limit: int) -> tuple[str, int]:
        staging = self.file(f".agent/staging/{uid()}")
        checksum = hashlib.sha256()
        size = 0
        try:
            with staging.open("xb") as destination:
                while block := source.read(1024 * 1024):
                    size += len(block)
                    if size > byte_limit:
                        raise Problem("FILE_TOO_LARGE", "The file or batch exceeds its size limit.", 413)
                    checksum.update(block)
                    destination.write(block)
                destination.flush()
                os.fsync(destination.fileno())
            sha = checksum.hexdigest()
            blob = self.object(sha)
            blob.parent.mkdir(exist_ok=True)
            if blob.exists() and digest(blob) != sha:
                raise Problem("CORRUPT_OBJECT", "Stored object failed its integrity check.", 409)
            if not blob.exists():
                os.replace(staging, blob)
            return sha, size
        finally:
            staging.unlink(missing_ok=True)

    def write_text(self, relative: str, content: str) -> None:
        target = self.file(relative)
        target.parent.mkdir(parents=True, exist_ok=True)
        staging = self.file(f".agent/staging/{uid()}")
        try:
            staging.write_text(content, encoding="utf-8", newline="\n")
            os.replace(staging, target)
        finally:
            staging.unlink(missing_ok=True)

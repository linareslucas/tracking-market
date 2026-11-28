"""Immutable, content-addressed raw storage on the local filesystem.

Layout: <root>/<source>/<hash[0:2]>/<hash>.gz  — writes are idempotent (same content, same path),
so re-fetching never duplicates bytes and the whole tree can be rsynced to object storage.
"""

import gzip
import hashlib
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class StoredBlob:
    content_hash: str
    storage_path: str  # relative to the store root
    size_bytes: int
    created: bool  # False if the blob already existed


class RawStore:
    def __init__(self, root: Path | str):
        self.root = Path(root)

    @staticmethod
    def hash_content(content: bytes) -> str:
        return hashlib.sha256(content).hexdigest()

    def relative_path(self, source: str, content_hash: str) -> str:
        if not source or "/" in source or source.startswith("."):
            raise ValueError(f"invalid source name: {source!r}")
        return f"{source}/{content_hash[:2]}/{content_hash}.gz"

    def put(self, source: str, content: bytes) -> StoredBlob:
        content_hash = self.hash_content(content)
        rel = self.relative_path(source, content_hash)
        dest = self.root / rel
        if dest.exists():
            return StoredBlob(content_hash, rel, len(content), created=False)
        dest.parent.mkdir(parents=True, exist_ok=True)
        # Write atomically: temp file in the same directory, then rename.
        fd, tmp = tempfile.mkstemp(dir=dest.parent, prefix=".tmp-")
        try:
            with os.fdopen(fd, "wb") as fh, gzip.GzipFile(fileobj=fh, mode="wb", mtime=0) as gz:
                gz.write(content)
            os.replace(tmp, dest)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
        return StoredBlob(content_hash, rel, len(content), created=True)

    def get(self, storage_path: str) -> bytes:
        path = (self.root / storage_path).resolve()
        if not path.is_relative_to(self.root.resolve()):
            raise ValueError("storage path escapes the store root")
        with gzip.open(path, "rb") as gz:
            return gz.read()

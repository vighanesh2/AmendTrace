"""Files on disk, named by the SHA-256 of their contents."""

import hashlib
import json
import os
from pathlib import Path


class FileStore:
    def __init__(self, root: Path) -> None:
        self._files = root / "files"
        self._index_path = root / "index.json"
        self._files.mkdir(parents=True, exist_ok=True)
        self._index: dict[str, str] = (
            json.loads(self._index_path.read_text("utf-8")) if self._index_path.exists() else {}
        )

    def path_for(self, sha256: str) -> Path:
        return self._files / sha256

    def find(self, url: str) -> str | None:
        """Return the hash stored for a URL, or None if it is missing or damaged."""
        sha256 = self._index.get(url)
        if sha256 is None:
            return None
        path = self.path_for(sha256)
        if not path.exists() or hashlib.sha256(path.read_bytes()).hexdigest() != sha256:
            return None
        return sha256

    def save(self, url: str, content: bytes) -> str:
        sha256 = hashlib.sha256(content).hexdigest()
        _write_atomic(self.path_for(sha256), content)
        self._index[url] = sha256
        index = json.dumps(self._index, indent=2, sort_keys=True) + "\n"
        _write_atomic(self._index_path, index.encode("utf-8"))
        return sha256


def _write_atomic(path: Path, content: bytes) -> None:
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_bytes(content)
    os.replace(temporary, path)

"""Private file storage (resumes, trained models).

Local disk under STORAGE_DIR for now. Free hosts have ephemeral disks, so
Phase G swaps in a private cloud bucket behind this same interface.
"""
from pathlib import Path

from app.config.settings import settings


class LocalStorage:
    def __init__(self, root: Path | None = None):
        self.root = (root or settings.STORAGE_DIR).resolve()

    def _path(self, key: str) -> Path:
        path = (self.root / key).resolve()
        if self.root not in path.parents:          # no ../ escapes
            raise ValueError("Invalid storage key")
        return path

    def put(self, key: str, data: bytes) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(path)

    def get(self, key: str) -> bytes:
        return self._path(key).read_bytes()

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)

    def exists(self, key: str) -> bool:
        return self._path(key).exists()


def get_storage() -> LocalStorage:
    return LocalStorage()

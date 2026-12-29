import os
from pathlib import Path, PurePosixPath
from uuid import uuid4


class FileObjectStore:
    """Atomic local object storage for development and single-node deployments."""

    def __init__(self, root: Path) -> None:
        self.root = root.expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def put(self, key: str, payload: bytes) -> str:
        relative = PurePosixPath(key)
        if relative.is_absolute() or any(part in {"", ".", ".."} for part in relative.parts):
            raise ValueError("Object key must be a safe relative path")

        target = self.root.joinpath(*relative.parts).resolve()
        if not target.is_relative_to(self.root):
            raise ValueError("Object key escapes the storage root")

        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            return target.as_uri()

        temporary = target.with_name(f".{target.name}.{uuid4().hex}.tmp")
        try:
            temporary.write_bytes(payload)
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
        return target.as_uri()

"""Immutable content identity of a regular source file."""
from dataclasses import dataclass
import hashlib
from pathlib import Path
import re
import stat


@dataclass(frozen=True)
class SourceFingerprint:
    sha256: str
    size_bytes: int

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[0-9a-f]{64}", self.sha256):
            raise ValueError("sha256 must be 64 lowercase hex characters")
        if type(self.size_bytes) is not int or self.size_bytes < 0:
            raise ValueError("size_bytes must be a nonnegative integer")


def fingerprint(path: Path) -> SourceFingerprint:
    if not stat.S_ISREG(path.stat().st_mode):
        raise OSError("Source must be a regular file")
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
            size += len(chunk)
    return SourceFingerprint(digest.hexdigest(), size)

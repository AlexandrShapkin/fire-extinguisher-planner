from dataclasses import FrozenInstanceError
import hashlib

import pytest

from fire_planner.cad.fingerprint import SourceFingerprint, fingerprint


@pytest.mark.parametrize("content", [b"", b"abc", b"x" * (1024 * 1024 + 7)])
def test_fingerprint_content(tmp_path, content):
    a, b = tmp_path / "a.dwg", tmp_path / "b.bin"
    a.write_bytes(content)
    b.write_bytes(content)
    result = fingerprint(a)
    assert result.sha256 == hashlib.sha256(content).hexdigest()
    assert result.size_bytes == len(content)
    assert result == fingerprint(b)
    assert a.read_bytes() == content
    with pytest.raises(FrozenInstanceError):
        result.size_bytes = 1


def test_invalid_source(tmp_path):
    with pytest.raises(OSError):
        fingerprint(tmp_path / "missing")
    with pytest.raises(OSError):
        fingerprint(tmp_path)


@pytest.mark.parametrize("digest,size", [("BAD", 0), ("0"*64, -1), ("0"*64, True)])
def test_invalid_value(digest, size):
    with pytest.raises(ValueError):
        SourceFingerprint(digest, size)

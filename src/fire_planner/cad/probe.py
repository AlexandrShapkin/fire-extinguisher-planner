"""Bounded header recognition; never claims a full CAD parse."""
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
import re

from fire_planner.cad.diagnostics import CadFailure
from fire_planner.cad.fingerprint import SourceFingerprint, fingerprint


class SourceFormat(StrEnum):
    DWG = "dwg"
    DXF = "dxf"
    PDF = "pdf"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class SourceProbe:
    format: SourceFormat
    dwg_signature: str | None
    fingerprint: SourceFingerprint


# Common AutoCAD DWG signatures R12 through R2018. A known header does not
# establish that the file is intact or that a converter supports it.
_DWG_SIGNATURES = frozenset({
    b"AC1009", b"AC1012", b"AC1014", b"AC1015", b"AC1018",
    b"AC1021", b"AC1024", b"AC1027", b"AC1032",
})
_BINARY_DXF = b"AutoCAD Binary DXF\r\n\x1a\x00"
_ASCII_DXF = re.compile(rb"^[ \t\r\n]*0[ \t]*\r?\n[ \t]*SECTION[ \t]*\r?\n")


def probe(path: Path) -> SourceProbe:
    try:
        # Fingerprint checks that the source is a regular file first.
        identity = fingerprint(path)
        with path.open("rb") as source:
            header = source.read(4096)
    except OSError:
        raise CadFailure("SOURCE_READ_FAILED", "Cannot read source file") from None

    if re.match(rb"^%PDF-(?:1\.[0-7]|2\.0)(?:\r|\n|[ \t])", header):
        return SourceProbe(SourceFormat.PDF, None, identity)

    signature = header[:6]
    if signature in _DWG_SIGNATURES:
        return SourceProbe(SourceFormat.DWG, signature.decode("ascii"), identity)
    if header.startswith(_BINARY_DXF) or _ASCII_DXF.match(header.removeprefix(b"\xef\xbb\xbf")):
        return SourceProbe(SourceFormat.DXF, None, identity)
    return SourceProbe(SourceFormat.UNKNOWN, None, identity)

"""Contracts for safe, provenance-preserving CAD conversion."""
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from fire_planner.cad.diagnostics import CadFailure, Diagnostic, Severity
from fire_planner.cad.fingerprint import SourceFingerprint

UNKNOWN_CONVERTER_VERSION = "unknown"


@dataclass(frozen=True)
class ConversionResult:
    """A conversion result means readable output exists, never geometric fidelity."""

    output_path: Path
    converter_version: str
    source_fingerprint: SourceFingerprint
    output_fingerprint: SourceFingerprint
    diagnostics: tuple[Diagnostic, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.diagnostics, tuple) or not all(isinstance(d, Diagnostic) for d in self.diagnostics):
            raise CadFailure("CONVERSION_RESULT_INVALID", "Diagnostics must be a tuple of Diagnostic")
        if not isinstance(self.converter_version, str) or not self.converter_version.strip():
            raise CadFailure("CONVERTER_VERSION_INVALID", "Converter version is invalid")
        if self.converter_version.strip().lower() == UNKNOWN_CONVERTER_VERSION and not any(
            d.code == "CONVERTER_VERSION_UNKNOWN" and d.severity == Severity.WARNING
            for d in self.diagnostics if isinstance(d, Diagnostic)
        ):
            raise CadFailure("CONVERTER_VERSION_INVALID", "Unknown version requires a warning diagnostic")
        if not isinstance(self.output_path, Path) or not isinstance(self.source_fingerprint, SourceFingerprint) or not isinstance(self.output_fingerprint, SourceFingerprint):
            raise CadFailure("CONVERSION_RESULT_INVALID", "Conversion result fields are invalid")


class DwgConverter(Protocol):
    """Return a result meaning readable output exists, never geometric fidelity.

    Implementations never overwrite the original.
    """

    def convert(self, source: Path, output_dir: Path, *, timeout_s: float) -> ConversionResult:
        """Create readable output; this contract does not establish geometric fidelity."""
        ...

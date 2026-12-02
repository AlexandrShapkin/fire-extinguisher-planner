"""Stable diagnostic codes; messages must not expose private paths."""
from dataclasses import dataclass
from enum import StrEnum
import re


class Severity(StrEnum):
    INFO = "INFO"
    WARNING = "WARNING"
    BLOCKING = "BLOCKING"


def _validate_code(code: str) -> None:
    if not re.fullmatch(r"[A-Z][A-Z0-9_]*", code):
        raise ValueError("Invalid diagnostic code")


@dataclass(frozen=True)
class Diagnostic:
    code: str
    severity: Severity
    message: str
    entity_refs: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _validate_code(self.code)
        if (not isinstance(self.severity, Severity) or not isinstance(self.message, str) or
                not isinstance(self.entity_refs, tuple) or
                any(not isinstance(ref, str) for ref in self.entity_refs)):
            raise CadFailure("DIAGNOSTIC_INVALID", "Diagnostic fields have invalid types")


class CadFailure(Exception):
    def __init__(self, code: str, message: str):
        _validate_code(code)
        super().__init__(message)
        self.code = code
        self.message = message

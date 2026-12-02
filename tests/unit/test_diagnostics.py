from dataclasses import asdict, FrozenInstanceError
import json

import pytest

from fire_planner.cad.diagnostics import CadFailure, Diagnostic, Severity


def test_diagnostic():
    result = Diagnostic("MISSING_XREF", Severity.BLOCKING, "Missing reference", ("E1",))
    assert json.loads(json.dumps(asdict(result))) == {
        "code": "MISSING_XREF", "severity": "BLOCKING",
        "message": "Missing reference", "entity_refs": ["E1"],
    }
    assert {s.value for s in Severity} == {"INFO", "WARNING", "BLOCKING"}
    with pytest.raises(FrozenInstanceError):
        result.message = "Changed"


def test_failure():
    failure = CadFailure("SOURCE_READ_FAILED", "Cannot read source")
    assert failure.code == "SOURCE_READ_FAILED"
    assert failure.message == str(failure) == "Cannot read source"


@pytest.mark.parametrize("value", [["E1"], ("E1", 2)])
def test_diagnostic_rejects_invalid_entity_refs(value):
    with pytest.raises(CadFailure):
        Diagnostic("BAD_REF", Severity.INFO, "Message", value)


def test_diagnostic_rejects_string_severity():
    with pytest.raises(CadFailure):
        Diagnostic("BAD_SEVERITY", "INFO", "Message")


@pytest.mark.parametrize("code", ["", "bad code", " lowercase "])
def test_invalid_code(code):
    with pytest.raises(ValueError):
        Diagnostic(code, Severity.INFO, "Message")
    with pytest.raises(ValueError):
        CadFailure(code, "Message")

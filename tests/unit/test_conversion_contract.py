from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from fire_planner.cad.conversion_contract import ConversionResult, DwgConverter
from fire_planner.cad.diagnostics import CadFailure, Diagnostic, Severity
from fire_planner.cad.fingerprint import SourceFingerprint


def _result(version="1"):
    fp = SourceFingerprint("a" * 64, 1)
    return ConversionResult(Path("x.dxf"), version, fp, fp, ())


def test_result_is_frozen_and_protocol_shape():
    result = _result()
    with pytest.raises(FrozenInstanceError):
        result.output_path = Path("y")

    class Dummy:
        def convert(self, source, output_dir, *, timeout_s):
            return result

    converter: DwgConverter = Dummy()
    assert converter.convert(Path("a"), Path("b"), timeout_s=1) is result


@pytest.mark.parametrize("version", ["", "  "])
def test_empty_version_rejected(version):
    with pytest.raises(CadFailure) as exc:
        _result(version)
    assert exc.value.code == "CONVERTER_VERSION_INVALID"


def test_unknown_version_requires_warning():
    with pytest.raises(CadFailure):
        _result("unknown")
    fp = SourceFingerprint("a" * 64, 1)
    assert ConversionResult(
        Path("x"), "unknown", fp, fp,
        (Diagnostic("CONVERTER_VERSION_UNKNOWN", Severity.WARNING, "unknown"),),
    )


def test_bad_diagnostics_rejected():
    fp = SourceFingerprint("a" * 64, 1)
    with pytest.raises(CadFailure) as exc:
        ConversionResult(Path("x"), "1", fp, fp, [])
    assert exc.value.code == "CONVERSION_RESULT_INVALID"

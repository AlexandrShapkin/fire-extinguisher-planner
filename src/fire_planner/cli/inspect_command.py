"""Local CAD inventory command.

The inventory is not a metric model, and a layout is not a floor.
"""
from __future__ import annotations

import json
from pathlib import Path
import sys

from fire_planner.cad.diagnostics import CadFailure, Diagnostic, Severity
from fire_planner.cad.dxf_reader import read_dxf
from fire_planner.cad.fingerprint import SourceFingerprint
from fire_planner.cad.inventory import inspect_dxf
from fire_planner.cad.oda_command import OdaConfig
from fire_planner.cad.oda_converter import OdaConverter
from fire_planner.cad.probe import SourceFormat, probe


def _fingerprint(value: SourceFingerprint) -> dict[str, object]:
    return {"sha256": value.sha256, "size_bytes": value.size_bytes}


def _diagnostic(value: Diagnostic) -> dict[str, object]:
    return {
        "code": value.code,
        "severity": value.severity.value,
        "message": value.message,
        "entity_refs": list(value.entity_refs),
    }


def run_inspect(
    path: Path,
    *,
    oda_executable: Path | None = None,
    oda_version: str | None = None,
    output_dir: Path | None = None,
    timeout_s: float = 120.0,
) -> int:
    """Inspect CAD structure only; inventory is not a metric model and layout is not a floor."""
    try:
        source = probe(path)
        if source.format is SourceFormat.PDF:
            warning = Diagnostic(
                "INSPECT_USE_PDF_COMMAND", Severity.WARNING,
                "Use inspect-pdf for PDF inventory",
            )
            print(json.dumps({
                "command": "inspect", "format": source.format.value,
                "fingerprint": _fingerprint(source.fingerprint),
                "output_path": None, "conversion": None, "inventory": None,
                "diagnostics": [_diagnostic(warning)],
                "status": "unsupported_input",
            }, sort_keys=True, ensure_ascii=False, allow_nan=False))
            return 2
        if source.format is SourceFormat.UNKNOWN:
            raise CadFailure("SOURCE_FORMAT_UNSUPPORTED", "Source format is unsupported")

        conversion = None
        output_path: str | None = None
        if source.format is SourceFormat.DWG:
            if oda_executable is None or oda_version is None or output_dir is None:
                raise CadFailure("ODA_NOT_CONFIGURED", "ODA conversion is not configured")
            conversion = OdaConverter(
                OdaConfig(Path(oda_executable), oda_version)
            ).convert(path, Path(output_dir), timeout_s=timeout_s)
            dxf_path = conversion.output_path
            output_path = str(dxf_path)
        else:
            dxf_path = path
        inventory = inspect_dxf(read_dxf(dxf_path))
        if probe(path).fingerprint != source.fingerprint:
            raise CadFailure("SOURCE_CHANGED", "Source changed during inspection")
        diagnostics = [_diagnostic(item) for item in inventory.diagnostics]
        if conversion is not None:
            diagnostics.extend(_diagnostic(item) for item in conversion.diagnostics)
        diagnostics.sort(key=lambda item: (str(item["code"]), str(item["message"])))
        has_non_info = any(item["severity"] != Severity.INFO.value for item in diagnostics)
        result = {
            "command": "inspect",
            "format": source.format.value,
            "fingerprint": _fingerprint(source.fingerprint),
            "output_path": output_path,
            "conversion": None if conversion is None else {
                "output_path": str(conversion.output_path),
                "converter_version": conversion.converter_version,
                "source_fingerprint": _fingerprint(conversion.source_fingerprint),
                "output_fingerprint": _fingerprint(conversion.output_fingerprint),
                "diagnostics": [_diagnostic(item) for item in conversion.diagnostics],
            },
            "inventory": inventory.to_dict(),
            "diagnostics": diagnostics,
            "status": "partial" if has_non_info else "inventory_only",
        }
        print(json.dumps(result, sort_keys=True, allow_nan=False, ensure_ascii=False))
        return 2 if has_non_info else 0
    except CadFailure as failure:
        print(json.dumps({"code": failure.code, "message": failure.message},
                         sort_keys=True, ensure_ascii=False), file=sys.stderr)
        return 1

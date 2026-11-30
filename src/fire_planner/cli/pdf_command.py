"""Local PDF inspection command."""
from dataclasses import asdict
import json
from pathlib import Path
import sys

from fire_planner.cad.diagnostics import CadFailure
from fire_planner.cad.probe import SourceFormat, probe
from fire_planner.pdf.reader import inspect_pdf


def run_inspect_pdf(path: Path) -> int:
    try:
        source = probe(path)
        if source.format is not SourceFormat.PDF:
            raise CadFailure("PDF_FORMAT_REQUIRED", "Expected a PDF source")
        inventory = inspect_pdf(path)
        if probe(path).fingerprint != source.fingerprint:
            raise CadFailure("SOURCE_CHANGED", "Source changed during inspection")
    except CadFailure as failure:
        print(json.dumps({"code": failure.code, "message": failure.message}), file=sys.stderr)
        return 1
    print(json.dumps({
        "format": "pdf",
        "fingerprint": asdict(source.fingerprint),
        "inventory": asdict(inventory),
        "status": "inventory_only",
    }, sort_keys=True, allow_nan=False))
    return 0

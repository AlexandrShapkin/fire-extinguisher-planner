"""Thin CLI adapter, intentionally independent of ezdxf."""
from pathlib import Path
import json
import sys

from fire_planner.cad.diagnostics import CadFailure
from fire_planner.cad.probe import SourceFormat, probe


def run_probe(path: Path) -> int:
    try:
        result = probe(path)
    except CadFailure as failure:
        print(json.dumps({"code": failure.code, "message": failure.message}),
              file=sys.stderr)
        return 1

    print(json.dumps({
        "format": result.format.value,
        "dwg_signature": result.dwg_signature,
        "sha256": result.fingerprint.sha256,
        "size_bytes": result.fingerprint.size_bytes,
    }, sort_keys=True))
    return 2 if result.format is SourceFormat.UNKNOWN else 0

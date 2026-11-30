"""Explicit DXF reader boundary. No repair, conversion or geometry inference."""
from pathlib import Path

import ezdxf
from ezdxf.document import Drawing
from ezdxf.lldxf.const import DXFError

from fire_planner.cad.diagnostics import CadFailure


def read_dxf(path: Path) -> Drawing:
    try:
        result = ezdxf.readfile(path)
    except (OSError, DXFError, UnicodeError, ValueError):
        raise CadFailure("DXF_READ_FAILED", "Cannot read a valid DXF document") from None
    if not isinstance(result, Drawing):
        raise CadFailure("DXF_READ_FAILED", "Unexpected DXF parser result")
    return result

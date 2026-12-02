"""Small, non-shell subprocess boundary for converter execution."""
import math
from pathlib import Path
import subprocess
from collections.abc import Sequence

from fire_planner.cad.diagnostics import CadFailure


def run_conversion_process(argv: Sequence[str], *, timeout_s: float, cwd: Path) -> None:
    """Run a converter without a shell.

    Only the direct child is killed on timeout; grandchildren are not guaranteed
    to terminate, and this boundary provides no CPU or memory sandboxing.
    """
    if (isinstance(argv, (str, bytes)) or not isinstance(argv, Sequence) or
            not argv or any(not isinstance(arg, str) or not arg for arg in argv)):
        raise CadFailure("CONVERTER_ARGV_INVALID", "Converter argv is invalid")
    if (isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)) or
            not math.isfinite(timeout_s) or timeout_s <= 0):
        raise CadFailure("CONVERTER_TIMEOUT_INVALID", "Converter timeout is invalid")
    if not isinstance(cwd, Path) or not cwd.is_dir():
        raise CadFailure("CONVERTER_WORKDIR_INVALID", "Converter workdir is invalid")
    try:
        result = subprocess.run(
            list(argv), cwd=cwd, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=timeout_s, shell=False, check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise CadFailure("CONVERTER_TIMEOUT", "Converter timed out") from exc
    except OSError as exc:
        raise CadFailure("CONVERTER_UNAVAILABLE", "Converter executable unavailable") from exc
    if result.returncode != 0:
        raise CadFailure("CONVERTER_FAILED", f"converter exited with code {result.returncode}")

"""Resource-bounded PDF inventory.

The wall-clock timeout is the only parser resource limit. POSIX kills the
process group while Windows kills only the direct child; there is no RSS or
CPU cap. Result size is bounded, but parser memory is not sandboxed.
"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
from typing import Final

from fire_planner.cad.diagnostics import CadFailure
from fire_planner.cad.fingerprint import fingerprint
from fire_planner.pdf.inventory_types import PageContentKind, PdfInventory, PdfPageSummary
from fire_planner.pdf.reader import inspect_pdf

_MAX_RESULT_BYTES: Final = 8 * 1024 * 1024


def _build_worker_argv(path: Path, result_path: Path, max_pages: int,
                       max_file_bytes: int) -> list[str]:
    return [sys.executable, "-m", "fire_planner.pdf.bounded_inventory",
            str(path), str(result_path), str(max_pages), str(max_file_bytes)]


def _write_result(path: Path, value: dict[str, object]) -> None:
    payload = json.dumps(value, sort_keys=True, ensure_ascii=False,
                         allow_nan=False).encode("utf-8")
    if len(payload) > _MAX_RESULT_BYTES:
        payload = b'{"error":{"code":"PDF_RESULT_LIMIT","message":"result exceeds limit"}}'
    path.write_bytes(payload)


def _worker_main(args: list[str]) -> int:
    result_path = Path(args[1]) if len(args) >= 2 else Path("result")
    try:
        if len(args) != 4:
            raise CadFailure("PDF_WORKER_FAILED", "Invalid worker arguments")
        path, result_path = Path(args[0]), Path(args[1])
        max_pages, max_file_bytes = int(args[2]), int(args[3])
        inventory = inspect_pdf(path, max_pages=max_pages,
                                max_file_bytes=max_file_bytes)
        value = {
            "pages": [{
                "page_number": page.page_number,
                "width_pdf_units": page.width_pdf_units,
                "height_pdf_units": page.height_pdf_units,
                "rotation": page.rotation,
                "lines": page.lines,
                "rectangles": page.rectangles,
                "curves": page.curves,
                "images": page.images,
                "text_chars": page.text_chars,
                "content_kind": page.content_kind.value,
            } for page in inventory.pages],
            "scale_confirmed": inventory.scale_confirmed,
        }
        payload = json.dumps(value, sort_keys=True, ensure_ascii=False,
                             allow_nan=False).encode("utf-8")
        if len(payload) > _MAX_RESULT_BYTES:
            _write_result(result_path, {"error": {"code": "PDF_RESULT_LIMIT",
                                                  "message": "result exceeds limit"}})
            return 5
        result_path.write_bytes(payload)
        return 0
    except CadFailure as failure:
        _write_result(result_path, {"error": {"code": failure.code,
                                              "message": failure.message}})
        return 3
    except Exception as exc:
        _write_result(result_path, {"error": {"code": "PDF_WORKER_FAILED",
                                              "message": type(exc).__name__}})
        return 4


def _invalid(message: str) -> CadFailure:
    return CadFailure("PDF_RESULT_INVALID", message)


def _ensure_source_unchanged(path: Path, expected: object) -> None:
    try:
        changed = fingerprint(path) != expected
    except (OSError, ValueError):
        changed = True
    if changed:
        raise CadFailure("SOURCE_CHANGED", "Source changed during inspection")


def _decode_result(data: bytes) -> PdfInventory:
    try:
        value = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise _invalid("Worker result is not valid JSON") from None
    if not isinstance(value, dict) or set(value) != {"pages", "scale_confirmed"}:
        if isinstance(value, dict) and set(value) == {"error"}:
            error = value["error"]
            if (isinstance(error, dict) and set(error) == {"code", "message"} and
                    isinstance(error["code"], str) and
                    re.fullmatch(r"[A-Z][A-Z0-9_]*", error["code"]) and
                    isinstance(error["message"], str)):
                raise CadFailure(error["code"], error["message"])
            if isinstance(error, dict) and set(error) == {"code", "message"}:
                raise CadFailure("PDF_RESULT_INVALID", "invalid worker error payload")
        raise _invalid("Worker result shape is invalid")
    if type(value["scale_confirmed"]) is not bool or not isinstance(value["pages"], list):
        raise _invalid("Worker result types are invalid")
    pages = []
    fields = {"page_number", "width_pdf_units", "height_pdf_units", "rotation",
              "lines", "rectangles", "curves", "images", "text_chars",
              "content_kind"}
    for raw in value["pages"]:
        if not isinstance(raw, dict) or set(raw) != fields:
            raise _invalid("Worker page shape is invalid")
        ints = [raw[name] for name in ("page_number", "rotation", "lines",
                                       "rectangles", "curves", "images", "text_chars")]
        if any(type(item) is not int or item < 0 for item in ints):
            raise _invalid("Worker page counts are invalid")
        floats = [raw["width_pdf_units"], raw["height_pdf_units"]]
        if any(type(item) not in (int, float) or isinstance(item, bool) or
               not math.isfinite(item) or item <= 0 for item in floats):
            raise _invalid("Worker page dimensions are invalid")
        try:
            kind = PageContentKind(raw["content_kind"])
        except (ValueError, TypeError):
            raise _invalid("Worker content kind is invalid") from None
        pages.append(PdfPageSummary(
            ints[0], float(floats[0]), float(floats[1]), ints[1], *ints[2:],
            kind,
        ))
    return PdfInventory(tuple(pages), value["scale_confirmed"])


def inspect_pdf_bounded(path: Path, *, timeout_s: float,
                        max_pages: int = 100,
                        max_file_bytes: int = 50_000_000) -> PdfInventory:
    """Inspect a PDF in a separate process with bounded wall-clock/result resources."""
    if (isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)) or
            not math.isfinite(timeout_s) or timeout_s <= 0):
        raise CadFailure("PDF_TIMEOUT_INVALID", "PDF timeout is invalid")
    if type(max_pages) is not int or max_pages <= 0 or type(max_file_bytes) is not int or max_file_bytes <= 0:
        raise CadFailure("PDF_LIMIT_INVALID", "PDF limits are invalid")
    try:
        if not path.is_file():
            raise CadFailure("PDF_READ_FAILED", "Cannot read PDF source")
        if path.stat().st_size > max_file_bytes:
            raise CadFailure("PDF_FILE_LIMIT", "PDF exceeds input file size limit")
        before = fingerprint(path)
    except CadFailure:
        raise
    except (OSError, ValueError):
        raise CadFailure("PDF_READ_FAILED", "Cannot read PDF source") from None
    with tempfile.TemporaryDirectory(prefix="fire_planner_pdf_") as temp:
        result_path = Path(temp) / "result.json"
        argv = _build_worker_argv(path, result_path, max_pages, max_file_bytes)
        try:
            proc = subprocess.Popen(
                argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, start_new_session=(os.name != "nt"),
                env=os.environ.copy(),
            )
        except OSError as exc:
            raise CadFailure("PDF_WORKER_FAILED", "PDF worker could not start") from exc
        pid = proc.pid
        try:
            proc.communicate(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            try:
                if os.name != "nt":
                    os.killpg(pid, signal.SIGKILL)
                else:
                    proc.kill()
            except (ProcessLookupError, PermissionError, OSError):
                pass
            try:
                proc.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                pass
            raise CadFailure("PDF_TIMEOUT", "PDF inspection timed out") from None
        _ensure_source_unchanged(path, before)
        if not result_path.is_file() or result_path.stat().st_size == 0:
            raise CadFailure("PDF_WORKER_FAILED",
                             f"pdf worker exited with code {proc.returncode}")
        with result_path.open("rb") as result_file:
            data = result_file.read(_MAX_RESULT_BYTES + 1)
        if len(data) > _MAX_RESULT_BYTES:
            raise CadFailure("PDF_RESULT_LIMIT", "PDF worker result exceeds size limit")
        if proc.returncode != 0:
            _decode_result(data)
            raise CadFailure("PDF_WORKER_FAILED",
                             f"pdf worker exited with code {proc.returncode}")
        return _decode_result(data)


if __name__ == "__main__":
    raise SystemExit(_worker_main(sys.argv[1:]))

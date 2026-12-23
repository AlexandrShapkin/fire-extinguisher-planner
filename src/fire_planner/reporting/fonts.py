"""Cross-platform Cyrillic font discovery for PDF and diagram rendering.

No font binaries are redistributed with the project.  The renderer uses a
verified installed TrueType font and fails closed if no Cyrillic-capable
font can be found (important for frozen/clean machine acceptance).
"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from . import ReportError

_PDF_FONT_NAMES: tuple[tuple[str, bool], ...] = (
    ("ReportSerif", False),
    ("ReportSerif-Bold", True),
)


def _candidate_paths(bold: bool) -> list[Path]:
    system_fonts = (
        os.environ.get("WINDIR")
        or os.environ.get("SystemRoot")
        or r"C:\Windows"
    )
    win = Path(system_fonts) / "Fonts"
    names = (
        "timesbd.ttf" if bold else "times.ttf",
        "arialbd.ttf" if bold else "arial.ttf",
        "calibrib.ttf" if bold else "calibri.ttf",
    )
    candidates = [win / name for name in names]
    candidates.extend([
        Path("/usr/share/fonts/truetype/dejavu") / ("DejaVuSerif-Bold.ttf" if bold else "DejaVuSerif.ttf"),
        Path("/usr/share/fonts/truetype/dejavu") / ("DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"),
        Path("/usr/share/fonts/truetype/liberation") / (
            "LiberationSerif-Bold.ttf" if bold else "LiberationSerif-Regular.ttf"),
        Path("/usr/share/fonts/truetype/liberation2") / (
            "LiberationSerif-Bold.ttf" if bold else "LiberationSerif-Regular.ttf"),
        Path("/Library/Fonts/Times New Roman Bold.ttf" if bold else "/Library/Fonts/Times New Roman.ttf"),
        Path("/System/Library/Fonts/Supplemental/Times New Roman Bold.ttf"
             if bold else "/System/Library/Fonts/Supplemental/Times New Roman.ttf"),
        Path("/System/Library/Fonts/Supplemental/Arial Bold.ttf"
             if bold else "/System/Library/Fonts/Supplemental/Arial.ttf"),
    ])
    for directory in ("/usr/share/fonts/TTF", "/usr/share/fonts/dejavu", "/usr/share/fonts/liberation"):
        candidates.extend([
            Path(directory) / ("DejaVuSerif-Bold.ttf" if bold else "DejaVuSerif.ttf"),
            Path(directory) / ("DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"),
            Path(directory) / ("LiberationSerif-Bold.ttf" if bold else "LiberationSerif-Regular.ttf"),
        ])
    return candidates


def _has_cyrillic(path: Path) -> bool:
    try:
        from reportlab.pdfbase.ttfonts import TTFont
        face = TTFont("FontProbe", str(path)).face
        chars = getattr(face, "charToGlyph", None)
        return isinstance(chars, dict) and all(ord(ch) in chars for ch in "АЯЁёабвгд")
    except Exception:
        return False


@lru_cache(maxsize=8)
def find_font_path(bold: bool = False) -> Path:
    for path in _candidate_paths(bold):
        if path.is_file() and _has_cyrillic(path):
            return path
    raise ReportError(
        "CYRILLIC_FONT_MISSING: не найден установленный TrueType-шрифт с кириллицей "
        "(нужен Times New Roman/Arial/DejaVu Serif)"
    )


@lru_cache(maxsize=1)
def ensure_pdf_fonts() -> tuple[str, str]:
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    normal_name, bold_name = (name for name, _ in _PDF_FONT_NAMES)
    regular = find_font_path(False)
    bold = find_font_path(True)
    try:
        pdfmetrics.registerFont(TTFont(normal_name, str(regular)))
        pdfmetrics.registerFont(TTFont(bold_name, str(bold)))
        pdfmetrics.registerFontFamily(
            normal_name, normal=normal_name, bold=bold_name,
            italic=normal_name, boldItalic=bold_name,
        )
    except Exception as exc:
        raise ReportError("REPORT_FONT_REGISTRATION_FAILED: не удалось зарегистрировать шрифт отчёта") from exc
    return normal_name, bold_name

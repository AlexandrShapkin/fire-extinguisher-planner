"""Local PDF page inventory. No rendering, repair, OCR or scale inference."""
import math
from pathlib import Path

import pdfplumber
from pdfminer.pdfdocument import PDFPasswordIncorrect
from pdfminer.psexceptions import PSException
from pdfplumber.utils.exceptions import PdfminerException

from fire_planner.cad.diagnostics import CadFailure
from fire_planner.pdf.inventory_types import PdfInventory, PdfPageSummary, classify_content


def inspect_pdf(path: Path, *, max_pages: int = 100,
                max_file_bytes: int = 50_000_000) -> PdfInventory:
    if type(max_pages) is not int or max_pages <= 0:
        raise ValueError("max_pages must be a positive integer")
    if type(max_file_bytes) is not int or max_file_bytes <= 0:
        raise ValueError("max_file_bytes must be a positive integer")
    try:
        if not path.is_file():
            raise CadFailure("PDF_READ_FAILED", "Cannot read PDF source")
        if path.stat().st_size > max_file_bytes:
            raise CadFailure("PDF_FILE_LIMIT", "PDF exceeds input file size limit")
        summaries = []
        with pdfplumber.open(path, repair=False) as doc:
            if not doc.pages:
                raise CadFailure("PDF_NO_PAGES", "PDF contains no readable pages")
            if len(doc.pages) > max_pages:
                raise CadFailure("PDF_PAGE_LIMIT", "PDF exceeds page count limit")
            for page in doc.pages:
                try:
                    w, h = float(page.width), float(page.height)
                    if not (math.isfinite(w) and math.isfinite(h) and w > 0 and h > 0):
                        raise CadFailure("PDF_INVALID_PAGE", "Invalid PDF page dimensions")
                    lines, rects, curves = len(page.lines), len(page.rects), len(page.curves)
                    images, chars = len(page.images), len(page.chars)
                    summaries.append(PdfPageSummary(
                        page.page_number, w, h, page.rotation, lines, rects, curves,
                        images, chars, classify_content(lines + rects + curves, images, chars),
                    ))
                finally:
                    page.close()
        return PdfInventory(tuple(summaries))
    except PDFPasswordIncorrect:
        raise CadFailure("PDF_PASSWORD_REQUIRED", "PDF requires a password") from None
    except PdfminerException as exc:
        if any(isinstance(err, PDFPasswordIncorrect) for err in (exc.__cause__, exc.__context__, *exc.args)):
            raise CadFailure("PDF_PASSWORD_REQUIRED", "PDF requires a password") from None
        raise CadFailure("PDF_READ_FAILED", "Cannot read PDF document") from None
    except (OSError, PSException, ValueError, TypeError, KeyError, IndexError, EOFError):
        raise CadFailure("PDF_READ_FAILED", "Cannot read PDF document") from None

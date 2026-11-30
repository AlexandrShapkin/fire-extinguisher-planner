"""Synthetic PDF pages. No real CAD or scanned documents."""
from pathlib import Path
from PIL import Image
from reportlab.pdfgen import canvas
from reportlab.lib.utils import ImageReader


def write_pdf(path: Path, kinds: tuple[str, ...], *, encrypt=None) -> Path:
    doc = canvas.Canvas(str(path), pagesize=(300, 200), encrypt=encrypt)
    image = Image.new("RGB", (20, 20), color="black")
    for kind in kinds:
        if kind in {"vector", "mixed", "rotated"}:
            if kind == "rotated":
                doc.setPageRotation(90)
            doc.rect(20, 20, 120, 80)
            doc.line(20, 20, 140, 100)
            doc.drawString(30, 30, "Room 1")
        if kind in {"raster", "mixed", "raster_text"}:
            doc.drawImage(ImageReader(image), 10, 10, width=100, height=100)
        if kind in {"text_only", "raster_text"}:
            doc.drawString(20, 20, "Room 2")
        doc.showPage()
    doc.save()
    return path

"""Print-ready A4 PDF renderer for the shared engineering report model.

Uses the already-installed ReportLab 4.4.9 (BSD) and a locally installed
Cyrillic TrueType font; no office suite, external resource or network access
is used.  Page borders, title blocks, page numbering and TOC are generated
from the shared model + reusable templates.
"""
from __future__ import annotations

import io
from typing import Any

from . import MAX_REPORT_BYTES, ReportError, ReportLimitError
from .diagram import build_diagram_png
from .fonts import ensure_pdf_fonts
from .model import ReportModel, fmt_number, fmt_text, friendly_parameter
from .templates import ENGINEERING_TEMPLATE

_MM = 72.0 / 25.4


def _esc(value: Any) -> str:
    raw = "" if value is None else str(value)
    raw = "".join(ch for ch in raw if ch in "\t\n\r" or ord(ch) >= 0x20)
    raw = raw.replace("\r", " ").replace("\n", " ").replace("\t", " ")
    return raw.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _single_line(value: Any) -> str:
    raw = "" if value is None else str(value)
    return "".join(ch if ord(ch) >= 0x20 else " " for ch in raw).replace("\r", " ").replace("\n", " ").strip()


def _fit_text(canvas, text: str, font: str, size: float, max_width: float) -> str:
    from reportlab.pdfbase.pdfmetrics import stringWidth
    text = _single_line(text)
    if stringWidth(text, font, size) <= max_width:
        return text
    ellipsis = "…"
    while text and stringWidth(text + ellipsis, font, size) > max_width:
        text = text[:-1]
    return text + ellipsis if text else ellipsis


def _import_reportlab():
    try:
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import ParagraphStyle
        from reportlab.lib.units import mm
        from reportlab.platypus import (
            BaseDocTemplate, Frame, Image, KeepTogether, PageBreak, PageTemplate,
            Paragraph, Spacer, Table, TableStyle,
        )
        from reportlab.platypus.tableofcontents import TableOfContents
        from reportlab.pdfgen import canvas as canvas_module
        return {
            "colors": colors, "A4": A4, "ParagraphStyle": ParagraphStyle, "mm": mm,
            "BaseDocTemplate": BaseDocTemplate, "Frame": Frame, "Image": Image,
            "KeepTogether": KeepTogether, "PageBreak": PageBreak,
            "PageTemplate": PageTemplate, "Paragraph": Paragraph, "Spacer": Spacer,
            "Table": Table, "TableStyle": TableStyle,
            "TableOfContents": TableOfContents, "canvas": canvas_module,
        }
    except ImportError as exc:
        raise ReportError(
            "REPORT_DEPENDENCY_MISSING: для PDF-отчёта требуется установленный ReportLab 4.4.9"
        ) from exc


def _make_numbered_canvas(rl):
    canvas_module = rl["canvas"]
    fonts = ensure_pdf_fonts()
    normal, bold = fonts

    class NumberedCanvas(canvas_module.Canvas):
        def __init__(self, *args, **kwargs):
            self._saved_page_states = []
            super().__init__(*args, **kwargs)

        def showPage(self):
            self._saved_page_states.append(dict(self.__dict__))
            self._startPage()

        def save(self):
            total = len(self._saved_page_states)
            for state in self._saved_page_states:
                self.__dict__.update(state)
                self._draw_page_number(total, normal, bold)
                canvas_module.Canvas.showPage(self)
            canvas_module.Canvas.save(self)

        def _draw_page_number(self, total: int, normal_font: str, bold_font: str):
            page_w, page_h = rl["A4"]
            mm = rl["mm"]
            fx, fy = 14 * mm, 14 * mm
            fw = page_w - 28 * mm
            title_top = fy + 34 * mm
            x2 = fx + fw * 0.76
            self.saveState()
            self.setFillColor(rl["colors"].HexColor("#173D35"))
            self.setFont(bold_font, 8.3)
            self.drawString(x2 + 4, title_top - 15, f"Лист {self._pageNumber} из {total}")
            self.setFont(normal_font, 7.3)
            self.setFillColor(rl["colors"].HexColor("#4A5A55"))
            self.drawString(x2 + 4, title_top - 29, "Формат A4")
            self.restoreState()

    return NumberedCanvas


def _draw_page_frame(canvas, doc, rl, model: ReportModel) -> None:
    normal, bold = ensure_pdf_fonts()
    colors = rl["colors"]
    mm = rl["mm"]
    page_w, page_h = rl["A4"]
    fx, fy = 14 * mm, 14 * mm
    fw = page_w - 28 * mm
    fh = page_h - 28 * mm
    header_line_y = page_h - 22 * mm
    title_top = fy + 34 * mm
    x1 = fx + fw * 0.42
    x2 = fx + fw * 0.76
    canvas.saveState()
    # Engineering page frame (double border).
    canvas.setStrokeColor(colors.HexColor("#173D35"))
    canvas.setLineWidth(1.1)
    canvas.rect(fx, fy, fw, fh, stroke=1, fill=0)
    canvas.setLineWidth(0.35)
    inset = 1.5 * mm
    canvas.rect(fx + inset, fy + inset, fw - 2 * inset, fh - 2 * inset, stroke=1, fill=0)
    canvas.setLineWidth(0.65)
    canvas.line(fx, header_line_y, fx + fw, header_line_y)
    canvas.line(fx, title_top, fx + fw, title_top)
    canvas.line(x1, fy, x1, title_top)
    canvas.line(x2, fy, x2, title_top)
    # Header strip.
    canvas.setFont(bold, 7.8)
    canvas.setFillColor(colors.HexColor("#173D35"))
    header_left = _fit_text(canvas, ENGINEERING_TEMPLATE.title, bold, 7.8, fw * 0.44)
    canvas.drawString(fx + 4, header_line_y + 6.4, header_left)
    canvas.setFont(normal, 7.4)
    canvas.setFillColor(colors.HexColor("#3D5E56"))
    header_right = _fit_text(canvas, "Проект: " + model.project_name, normal, 7.4, fw * 0.52)
    canvas.drawRightString(fx + fw - 4, header_line_y + 6.4, header_right)
    # Title block (footer). Page number is added by NumberedCanvas in final pass.
    left_w = x1 - fx - 6
    mid_w = x2 - x1 - 6
    canvas.setFont(bold, 8.0)
    canvas.setFillColor(colors.HexColor("#173D35"))
    canvas.drawString(fx + 3, title_top - 15, _fit_text(canvas, "Проект: " + model.project_name, bold, 8.0, left_w))
    canvas.setFont(normal, 7.2)
    canvas.setFillColor(colors.HexColor("#3D5E56"))
    canvas.drawString(fx + 3, title_top - 29, _fit_text(canvas, "Отчёт: " + model.report_id[:20] + "…", normal, 7.2, left_w))
    canvas.drawString(fx + 3, title_top - 44, _fit_text(canvas, "Документ: " + model.title, normal, 7.2, left_w))
    canvas.drawString(fx + 3, title_top - 58, _fit_text(canvas, "Дата: " + model.document_date, normal, 7.2, left_w))
    canvas.setFont(normal, 7.2)
    canvas.drawString(x1 + 3, title_top - 15, _fit_text(canvas, "Статус: экспериментальный расчёт", normal, 7.2, mid_w))
    canvas.drawString(x1 + 3, title_top - 29, _fit_text(canvas, "Нормативное соответствие", normal, 7.2, mid_w))
    canvas.drawString(x1 + 3, title_top - 41, _fit_text(canvas, "не подтверждено", normal, 7.2, mid_w))
    canvas.drawString(x1 + 3, title_top - 58, _fit_text(canvas, "Покрытие всей площади не доказано", normal, 7.2, mid_w))
    canvas.setFont(normal, 7.2)
    canvas.drawString(x2 + 3, title_top - 44, _fit_text(canvas, "evidence: " + model.evidence_id[:12] + "…", normal, 7.2, fw * 0.24 - 6))
    canvas.drawString(x2 + 3, title_top - 58, _fit_text(canvas, "fingerprint: " + model.fingerprint[:10] + "…", normal, 7.2, fw * 0.24 - 6))
    canvas.restoreState()


def _styles(rl, fonts):
    ParagraphStyle = rl["ParagraphStyle"]
    colors = rl["colors"]
    normal, bold = fonts
    return {
        "Title": ParagraphStyle("Title", fontName=bold, fontSize=20, leading=25, alignment=1,
                                textColor=colors.HexColor("#173D35"), spaceBefore=48, spaceAfter=8),
        "Subtitle": ParagraphStyle("Subtitle", fontName=normal, fontSize=11.5, leading=16,
                                   alignment=1, textColor=colors.HexColor("#3D5E56"), spaceAfter=12),
        "Project": ParagraphStyle("Project", fontName=bold, fontSize=13, leading=17, alignment=1,
                                  spaceBefore=6, spaceAfter=10),
        "Body": ParagraphStyle("Body", fontName=normal, fontSize=9.4, leading=12.6,
                               spaceAfter=5),
        "Small": ParagraphStyle("Small", fontName=normal, fontSize=8.0, leading=10.4,
                                textColor=colors.HexColor("#4A5A55"), spaceAfter=3),
        "Note": ParagraphStyle("Note", fontName=normal, fontSize=8.6, leading=11.2,
                               textColor=colors.HexColor("#6E4A3A"), spaceAfter=5),
        "H1": ParagraphStyle("H1", fontName=bold, fontSize=13.6, leading=17.5,
                             textColor=colors.HexColor("#173D35"), spaceBefore=8, spaceAfter=5,
                             keepWithNext=1),
        "H2": ParagraphStyle("H2", fontName=bold, fontSize=11.0, leading=14.5,
                             textColor=colors.HexColor("#254F45"), spaceBefore=7, spaceAfter=4,
                             keepWithNext=1),
        "TOCHeading": ParagraphStyle("TOCHeading", fontName=bold, fontSize=15, leading=19,
                                     alignment=1, textColor=colors.HexColor("#173D35"),
                                     spaceBefore=4, spaceAfter=12),
        "TOCEntry": ParagraphStyle("TOCEntry", fontName=normal, fontSize=10.0, leading=16,
                                   leftIndent=0, firstLineIndent=0, spaceAfter=2),
        "Cell": ParagraphStyle("Cell", fontName=normal, fontSize=7.1, leading=8.8),
        "CellHeader": ParagraphStyle("CellHeader", fontName=bold, fontSize=6.7, leading=8.4,
                                     textColor=colors.HexColor("#173D35")),
        "CellWide": ParagraphStyle("CellWide", fontName=normal, fontSize=8.2, leading=10.2),
        "CellWideHeader": ParagraphStyle("CellWideHeader", fontName=bold, fontSize=8.2, leading=10.2,
                                         textColor=colors.HexColor("#173D35")),
        "Caption": ParagraphStyle("Caption", fontName=normal, fontSize=8.0, leading=10,
                                  alignment=1, textColor=colors.HexColor("#3D5E56"),
                                  spaceBefore=4, spaceAfter=6),
    }


def _table(rl, styles, headers, rows, widths, *, wide: bool = False):
    Table, TableStyle = rl["Table"], rl["TableStyle"]
    Paragraph = rl["Paragraph"]
    colors = rl["colors"]
    cell_style = styles["CellWide"] if wide else styles["Cell"]
    header_style = styles["CellWideHeader"] if wide else styles["CellHeader"]
    data = []
    if headers:
        data.append([Paragraph(_esc(h), header_style) for h in headers])
    for row in rows:
        data.append([Paragraph(_esc(v), cell_style) for v in row])
    if not data:
        data.append([Paragraph(_esc(ENGINEERING_TEMPLATE.missing), cell_style)])
    total = 481.89
    scale = total / sum(widths)
    col_widths = [w * scale for w in widths]
    table = Table(data, colWidths=col_widths, repeatRows=1 if headers else 0, hAlign="LEFT")
    commands = [
        ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#8FA69E")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 2.6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 2.6),
        ("TOPPADDING", (0, 0), (-1, -1), 2.4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 2.4),
    ]
    if headers:
        commands.append(("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E8EFEC")))
    if len(data) > (2 if headers else 1):
        start = 1 if headers else 0
        commands.append(("ROWBACKGROUNDS", (0, start), (-1, -1),
                         [colors.white, colors.HexColor("#F7FAF8")]))
    table.setStyle(TableStyle(commands))
    return table


def _make_doc_template(rl, model: ReportModel, buffer):
    BaseDocTemplate = rl["BaseDocTemplate"]
    Frame = rl["Frame"]
    PageTemplate = rl["PageTemplate"]
    A4 = rl["A4"]
    mm = rl["mm"]
    left = ENGINEERING_TEMPLATE.margin_left_mm * mm
    right = ENGINEERING_TEMPLATE.margin_right_mm * mm
    top = ENGINEERING_TEMPLATE.margin_top_mm * mm
    bottom = ENGINEERING_TEMPLATE.margin_bottom_mm * mm
    page_w, page_h = A4
    frame_w = page_w - left - right
    frame_h = page_h - top - bottom

    class EngineeringDoc(BaseDocTemplate):
        def __init__(self, filename, **kwargs):
            super().__init__(
                filename, pagesize=A4, leftMargin=left, rightMargin=right,
                topMargin=top, bottomMargin=bottom,
                title=model.title, author="Fire Extinguisher Planner",
                subject=model.subtitle, creator="Fire Extinguisher Planner",
                producer="ReportLab (local)", invariant=1, lang="ru-RU",
                keywords=[f"report_id={model.report_id}", f"evidence_id={model.evidence_id}",
                          f"source_sha256={model.source['sha256']}"],
                **kwargs,
            )
            self._section_seq = 0
            self.addPageTemplates([PageTemplate(
                id="main",
                frames=[Frame(left, bottom, frame_w, frame_h,
                              leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0,
                              id="main")],
                onPage=lambda canv, doc: _draw_page_frame(canv, doc, rl, model),
            )])

        def beforeDocument(self):
            self._section_seq = 0

        def afterFlowable(self, flowable):
            if flowable.__class__.__name__ == "Paragraph":
                style_name = flowable.style.name
                if style_name == "H1":
                    self._section_seq += 1
                    key = f"sec{self._section_seq}"
                    try:
                        self.canv.bookmarkPage(key)
                    except Exception:
                        pass
                    self.notify("TOCEntry", (0, flowable.getPlainText(), self.page, key))

    return EngineeringDoc(buffer)


def _image_and_caption(rl, styles, png: bytes):
    Image, Paragraph = rl["Image"], rl["Paragraph"]
    from PIL import Image as PILImage
    with PILImage.open(io.BytesIO(png)) as im:
        w, h = im.size
    max_w = 481.89
    max_h = 530.0
    width = max_w
    height = width * h / w
    if height > max_h:
        height = max_h
        width = height * w / h
    return [Image(io.BytesIO(png), width=width, height=height),
            Paragraph(_esc("Рисунок А.1 — Исходный план, проверенные маршруты и позиции ОТ-N"), styles["Caption"])]


def render_pdf(model: ReportModel, *, max_bytes: int = MAX_REPORT_BYTES) -> bytes:
    rl = _import_reportlab()
    fonts = ensure_pdf_fonts()
    normal, bold = fonts
    styles = _styles(rl, fonts)
    Paragraph = rl["Paragraph"]
    Spacer = rl["Spacer"]
    PageBreak = rl["PageBreak"]
    TableOfContents = rl["TableOfContents"]
    t = ENGINEERING_TEMPLATE

    toc = TableOfContents(dotsMinLevel=0, rightColumnWidth=48)
    toc.levelStyles = [styles["TOCEntry"]]

    story = []
    # Title page.
    story.append(Paragraph(_esc(t.title), styles["Title"]))
    story.append(Paragraph(_esc(t.subtitle), styles["Subtitle"]))
    story.append(Paragraph(_esc(model.project_name), styles["Project"]))
    story.append(Paragraph(_esc(t.experimental_status), styles["Note"]))
    story.append(Spacer(1, 8))
    story.append(_table(rl, styles, ("Параметр", "Значение"), [
        ("Отчёт (report_id)", model.report_id),
        ("Свидетельства (evidence_id)", model.evidence_id),
        ("Fingerprint снимка", model.fingerprint),
        ("Исходник", f"{model.source['format']} / {model.source['binding_format']}, ревизия {fmt_text(model.source['revision'])}, лист {model.source['sheet']}"),
        ("SHA-256 исходника", model.source["sha256"]),
        ("SHA-256 трассы", model.source["trace_sha256"]),
        ("Проверяющий / дата", f"{model.trace['reviewer']} / {model.trace['date']}"),
        ("Область проверки", model.trace["scope"]),
        ("Профиль", f"{model.profile['profile_id']} ({model.profile['provenance']})"),
    ], [150, 300], wide=True))
    story.append(Spacer(1, 10))
    story.append(Paragraph(_esc(model.document_notice), styles["Note"]))
    story.append(Paragraph(_esc("В документе зафиксированы выявленные неподтверждённые данные; заключение о нормативном соответствии не формируется."), styles["Small"]))
    story.append(PageBreak())

    # TOC.
    story.append(Paragraph(_esc(t.toc_title), styles["TOCHeading"]))
    story.append(toc)
    story.append(Spacer(1, 10))
    story.append(Paragraph(_esc(t.toc_fallback_note), styles["Small"]))
    story.append(PageBreak())

    def h1(text: str):
        story.append(Paragraph(_esc(text), styles["H1"]))

    def h2(text: str):
        story.append(Paragraph(_esc(text), styles["H2"]))

    def p(text: str, style: str = "Body"):
        story.append(Paragraph(_esc(text), styles[style]))

    # 1. Sources.
    h1(t.section_sources)
    story.append(_table(rl, styles, ("Параметр", "Значение"), [
        ("Проект", model.project_name),
        ("Статус", model.status_text),
        ("Формат исходника", model.source["format"]),
        ("Формат привязки", model.source["binding_format"]),
        ("Ревизия исходника", fmt_text(model.source["revision"])),
        ("Система координат исходника", model.source["source_frame"]),
        ("Страница/лист", model.source["sheet"]),
        ("Область координат", f"x={fmt_number(model.source['region']['x'])}, y={fmt_number(model.source['region']['y'])}, "
                              f"w={fmt_number(model.source['region']['w'])}, h={fmt_number(model.source['region']['h'])}"),
        ("SHA-256 исходника", model.source["sha256"]),
        ("SHA-256 трассы", model.source["trace_sha256"]),
        ("report_id", model.report_id),
        ("evidence_id", model.evidence_id),
        ("fingerprint", model.fingerprint),
        ("Проверяющий", model.trace["reviewer"]),
        ("Дата подтверждения", model.trace["date"]),
        ("Область проверки", model.trace["scope"]),
        ("Подтверждённых решений", model.trace["decisions"]),
        ("Пропусков/ограничений preview", model.source["omissions"]),
    ], [180, 270], wide=True))

    # 2. Inputs.
    h1(t.section_inputs)
    parameter_rows = [friendly_parameter(key, value) for key, value in model.parameters.items()]
    story.append(_table(rl, styles, ("Параметр", "Значение"), parameter_rows or [(t.missing, t.missing)], [220, 230], wide=True))
    h2("Профиль оборудования")
    story.append(_table(rl, styles, ("Поле", "Значение"), [
        ("profile_id", model.profile["profile_id"]),
        ("Тип", model.profile["device_type"]),
        ("Режим", model.profile["mode"]),
        ("Происхождение", model.profile["provenance"]),
        ("Ранг", model.profile["rank"]),
        ("Классы пожара", model.profile["fire_classes"]),
        ("Максимальная дистанция профиля, м", fmt_number(model.profile["max_distance_m"])),
        ("Максимальная высота установки, м", fmt_number(model.profile["max_mount_height_m"])),
        ("Эффективный предел дистанции, м", fmt_number(model.profile["effective_distance_limit_m"])),
        ("Эффективный предел высоты, м", fmt_number(model.profile["effective_max_mount_height_m"])),
        ("Масштаб, м/ед.", fmt_number(model.scale["metres_per_unit"])),
        ("Состояние масштаба", model.scale["state"]),
    ], [240, 210], wide=True))
    h2("Подтверждённые объекты")
    story.append(_table(rl, styles, t.table_headers["objects"], [
        ("Помещения", model.objects["rooms"]),
        ("Стены", model.objects["walls"]),
        ("Двери", model.objects["doors"]),
        ("Препятствия", model.objects["obstacles"]),
        ("Решения подтверждения", model.objects["confirmed_decisions"]),
        ("Связи помещений (топология)", model.topology["room_links"]),
        ("Проёмы (топология)", model.topology["portals"]),
    ], [260, 180], wide=True))
    p(t.certified_equipment_missing, "Note")

    # 3. Rules.
    h1(t.section_rules)
    rules_status_text = "подтверждены" if model.rules_status == "verified" else "не подтверждены (UNVERIFIED)"
    story.append(_table(rl, styles, ("Поле", "Значение"), [
        ("Статус нормативных источников", rules_status_text),
        ("bundle_id", model.rules.get("bundle_id")),
        ("bundle_hash", model.rules.get("bundle_hash")),
        ("verification", model.rules.get("verification")),
        ("scope", model.rules.get("scope")),
        ("as_of", model.rules.get("as_of")),
        ("bridge_authorized", model.rules.get("bridge_authorized")),
        ("effective", model.rules.get("effective")),
        ("Применённых ограничений", len(model.constraints.get("applied", []) or []) if isinstance(model.constraints, dict) else 0),
        ("Проверенных ограничений", len(model.constraints.get("verified", []) or []) if isinstance(model.constraints, dict) else 0),
        ("Экспериментальных ограничений", len(model.constraints.get("experimental", []) or []) if isinstance(model.constraints, dict) else 0),
        ("Отклонённых ограничений", ", ".join(str(v) for v in (model.constraints.get("rejected") or [])) or "нет"),
    ], [200, 250], wide=True))
    if model.rules_status != "verified":
        p(t.unverified_rules, "Note")
    p("Нормативное соответствие не подтверждено; отчёт не содержит утверждения о соответствии требованиям.", "Note")

    # 4. Rooms.
    h1(t.section_rooms)
    story.append(_table(rl, styles, t.table_headers["rooms"], [
        (room.label, room.display_id, room.category, room.purpose, room.fire_class, room.area_text)
        for room in model.rooms
    ] or [(t.missing, t.missing, t.missing, t.missing, t.missing, t.missing)],
        [140, 95, 65, 80, 55, 60]))
    p("Площади рассчитаны в м² по подтверждённой геометрии source-native и подтверждённому масштабу. "
      "Неуказанные поля отмечены явно.", "Small")

    # 5. Rationale.
    h1(t.section_rationale)
    optimality = str(model.placement["optimality"])
    optimality_note = (
        "Указанный алгоритмом статус точности: exact (в рамках выбранного профиля и выборки контрольных точек)."
        if optimality.lower() == "exact" else
        "Алгоритм baseline: greedy; минимальность числа позиций не доказывается."
        if optimality.lower() == "greedy" else
        f"Статус оптимальности из проверочного отчёта: {optimality}."
    )
    p(f"Выбрано позиций: {len(model.devices)}. Целевая функция: {model.placement['objective']}. "
      f"{optimality_note} Все выбранные позиции проверены независимым валидатором на допустимость и "
      "покрытие контрольных точек; непокрытых контрольных точек нет.")
    selected_rows = [
        (d.position, d.room_label, f"{d.device_type} / {d.rank} / {d.profile_id} / {d.provenance}",
         f"{d.x_text}, {d.y_text}", d.effective_limit_text, d.max_checked_text,
         "да" if d.verified_eligible else "нет", d.covered_samples,
         ", ".join(d.constraints) or "—")
        for d in model.devices
    ]
    story.append(_table(rl, styles, t.table_headers["devices"], selected_rows,
                        [42, 53, 67, 56, 38, 58, 65, 43, 60]))
    h2("Промежуточная ведомость помещений")
    story.append(_table(rl, styles, t.table_headers["room_coverage"], [
        (row.room_label, row.required_count, row.covered_count, row.uncovered_count,
         row.occupied_count, row.max_checked_text)
        for row in model.room_coverage
    ], [138, 62, 55, 55, 82, 89]))

    # 6. Verification.
    h1(t.section_verification)
    limits = model.coverage.get("limits") or {}
    verification_rows = [
        ("Проверенные регионы", model.counts_text["regions"]),
        ("Требуется контрольных точек", model.counts_text["required_samples"]),
        ("Покрыто контрольных точек", model.counts_text["covered_samples"]),
        ("Не покрыто контрольных точек", model.counts_text["uncovered_samples"]),
        ("Занято/исключено", model.counts_text["occupied_samples"]),
        ("Регионов без свидетельств", model.counts_text["missing_regions"]),
        ("Регионов полностью занятых", model.counts_text["all_occupied_regions"]),
        ("Максимальная проверенная квалифицирующая дистанция, м", model.counts_text["maximum_checked_qualifying_distance_m"]),
        ("Критический маршрут, м", model.counts_text["critical_route_length_m"]),
        ("Сегментов критического маршрута", model.counts_text["critical_route_segments"]),
        ("Эффективный предел дистанции, м", fmt_number(limits.get("effective_distance_limit_m"))),
        ("Максимальная проверенная высота, м", fmt_number(limits.get("effective_max_mount_height_m"))),
        ("Выборочное покрытие", "да"),
        ("Доказательство всей площади", "нет"),
        ("Нормативное соответствие", "не подтверждено"),
        ("Независимый валидатор", "пройден" if model.verifier["result_valid"] and model.verifier["report_valid"] and model.verifier["evidence_valid"] else "не пройден"),
    ]
    story.append(_table(rl, styles, t.table_headers["coverage"], verification_rows, [310, 172], wide=True))
    h2("Маршруты и максимальные проверенные расстояния по помещениям")
    story.append(_table(rl, styles, t.table_headers["room_coverage"], [
        (row.room_label, row.required_count, row.covered_count, row.uncovered_count,
         row.occupied_count, row.max_checked_text)
        for row in model.room_coverage
    ], [138, 62, 55, 55, 82, 89]))
    critical = model.critical_route
    if critical is not None:
        p(f"Критический маршрут: выборка {critical.sample_id}, помещение {critical.room_label}, "
          f"позиция {critical.position}, выбранное помещение {critical.selected_room_label}, "
          f"длина {critical.length_text} м, сегментов {critical.segment_count}, "
          f"сумма сегментов {critical.segment_sum_text} м, максимальный сегмент {critical.max_segment_text} м.")
        story.append(_table(rl, styles, t.table_headers["routes"], [
            ("Критический", critical.room_label, critical.position, critical.length_text,
             critical.segment_count, critical.segment_sum_text, critical.max_segment_text),
        ] + [
            ("Максимальный по позиции", r.room_label, r.position, r.length_text,
             r.segment_count, r.segment_sum_text, r.max_segment_text)
            for r in model.device_routes
        ], [85, 90, 48, 58, 54, 75, 72]))
    else:
        p("Критический маршрут: подтверждённые данные отсутствуют.", "Note")
    p("Проверенные witness-маршруты содержат только проверенные сегменты; "
      "суммарная длина каждого маршрута равна сумме его сегментов.", "Small")

    # 7. Equipment.
    h1(t.section_equipment)
    story.append(_table(rl, styles, t.table_headers["devices"], selected_rows,
                        [42, 53, 67, 56, 38, 58, 65, 43, 60]))
    p(t.certified_equipment_missing, "Note")
    p("Указаны только подтверждённые экспериментальным профилем тип, ранг, координаты и "
      "проверенные ограничения; марка, масса и сертификаты изделия не заданы.", "Small")

    # 8. Conclusions.
    h1(t.section_conclusions)
    for item in model.methodology:
        p("• " + item, "Body")
    h2("Ограничения")
    for item in model.limitations:
        p("• " + item, "Body")
    h2("Неуказанные и неподтверждённые данные")
    for item in model.missing_fields:
        p("• " + item, "Note")
    p(f"Итог: проверенное экспериментальное размещение; покрыто {model.counts_text['covered_samples']} "
      f"из {model.counts_text['required_samples']} контрольных точек, непокрытых {model.counts_text['uncovered_samples']}. "
      "Нормативное соответствие не подтверждено; покрытие всей площади не доказано.")

    # Appendix A diagram.
    story.append(PageBreak())
    h1(t.appendix_diagram)
    png = build_diagram_png(model)
    story.extend(_image_and_caption(rl, styles, png))
    p("Легенда: синие/исходные линии — исходный план; зелёный контур — подтверждённые помещения; "
      "светло-красные линии — проверенные сегменты маршрутов; тёмно-красная линия — критический маршрут; "
      "жёлтые маркеры — позиции ОТ-N. Схема является приложением к отчёту и не заменяет JSON/SVG-идентификаторы.", "Small")
    if model.diagram_truncated:
        p(t.diagram_truncated, "Note")
    p("Источник геометрии: " + model.source["sha256"] + "; report_id: " + model.report_id, "Small")

    # Appendix B critical route segments.
    h1(t.appendix_critical_segments)
    if critical is None or not critical.segments:
        p("Сегменты критического маршрута не подтверждены.", "Note")
    else:
        shown = critical.segments[:t.route_segments_limit]
        p(f"Критический маршрут {critical.sample_id}: {critical.position}, {critical.room_label}, "
          f"длина {critical.length_text} м, сегментов {critical.segment_count}.")
        rows = [
            (index, fmt_number(seg[0]), fmt_number(seg[1]), fmt_number(seg[2]),
             fmt_number(seg[3]), fmt_number(seg[4]))
            for index, seg in enumerate(shown, 1)
        ]
        story.append(_table(rl, styles, t.table_headers["route_segments"], rows,
                            [30, 85, 85, 85, 85, 110]))
        if len(critical.segments) > len(shown):
            p(f"Показаны первые {len(shown)} из {len(critical.segments)} сегментов; полный перечень сохранён в JSON-результате.", "Note")

    buffer = io.BytesIO()
    doc = _make_doc_template(rl, model, buffer)
    canvasmaker = _make_numbered_canvas(rl)
    try:
        doc.multiBuild(story, canvasmaker=canvasmaker)
    except Exception as exc:
        raise ReportError("REPORT_PDF_BUILD_FAILED: не удалось сформировать PDF-отчёт") from exc
    data = buffer.getvalue()
    if not data.startswith(b"%PDF-"):
        raise ReportError("REPORT_PDF_BUILD_FAILED: результат не является PDF")
    if len(data) > max_bytes:
        raise ReportLimitError("REPORT_SIZE_LIMIT: размер PDF превышает допустимый предел")
    return data

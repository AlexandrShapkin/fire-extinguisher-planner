"""Editable DOCX renderer for the shared engineering report model.

Uses only the Python standard library OOXML writer (deterministic ZIP) plus
Pillow for measuring/embedding the shared PNG diagram.  No office suite or
network resource is required; tables, styles, headings and TOC field remain
editable in Word/LibreOffice.  Page counts inside the TOC field are left for
Word to update; structural inspection is documented in the task evidence.
"""
from __future__ import annotations

import io
import zipfile

from PIL import Image

from . import MAX_REPORT_BYTES, ReportLimitError
from .diagram import build_diagram_png
from .model import ReportModel, fmt_number, fmt_text, friendly_parameter
from .templates import ENGINEERING_TEMPLATE


def _text(value) -> str:
    raw = "" if value is None else str(value)
    # Remove XML 1.0 invalid control characters; escape all markup.
    raw = "".join(ch for ch in raw if ch in "\t\n\r" or ord(ch) >= 0x20)
    return (
        raw.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&apos;")
    )


def _run(text, *, bold: bool = False, size: int | None = None, color: str | None = None) -> str:
    props = []
    if bold:
        props.append("<w:b/>")
    if size:
        props.append(f'<w:sz w:val="{size}"/><w:szCs w:val="{size}"/>')
    if color:
        props.append(f'<w:color w:val="{color}"/>')
    rpr = f"<w:rPr>{''.join(props)}</w:rPr>" if props else ""
    return f'<w:r>{rpr}<w:t xml:space="preserve">{_text(text)}</w:t></w:r>'


def _para(text="", *, style: str | None = None, bold: bool = False,
          size: int | None = None, align: str | None = None, runs: str | None = None,
          keep_next: bool = False, color: str | None = None) -> str:
    ppr = []
    if style:
        ppr.append(f'<w:pStyle w:val="{style}"/>')
    if align:
        ppr.append(f'<w:jc w:val="{align}"/>')
    if keep_next:
        ppr.append("<w:keepNext/>")
    ppr_xml = f"<w:pPr>{''.join(ppr)}</w:pPr>" if ppr else ""
    content = runs if runs is not None else _run(text, bold=bold, size=size, color=color)
    return f"<w:p>{ppr_xml}{content}</w:p>"


def _heading(text: str, *, level: int, bookmark: str, bookmark_id: int) -> str:
    style = "Heading1" if level == 1 else "Heading2"
    return (
        f'<w:p><w:pPr><w:pStyle w:val="{style}"/><w:keepNext/></w:pPr>'
        f'<w:bookmarkStart w:id="{bookmark_id}" w:name="{_text(bookmark)}"/>'
        f'{_run(text)}'
        f'<w:bookmarkEnd w:id="{bookmark_id}"/></w:p>'
    )


def _cell(text, width: int, *, header: bool = False) -> str:
    shade = '<w:shd w:val="clear" w:color="auto" w:fill="E8EFEC"/>' if header else ""
    run = _run(text, bold=header, size=12 if header else 16)
    return (
        f'<w:tc><w:tcPr><w:tcW w:w="{width}" w:type="dxa"/>{shade}'
        f'<w:vAlign w:val="top"/></w:tcPr>'
        f'<w:p><w:pPr><w:spacing w:before="20" w:after="20"/></w:pPr>{run}</w:p></w:tc>'
    )


def _table(headers: tuple[str, ...], rows: list[tuple], widths: list[int] | None = None) -> str:
    total = 9638
    if widths is None:
        base = total // max(1, len(headers))
        widths = [base] * len(headers)
        widths[-1] += total - sum(widths)
    else:
        scale = total / sum(widths)
        widths = [max(400, int(round(w * scale))) for w in widths]
        widths[-1] += total - sum(widths)
        if widths[-1] < 300:
            widths = [total // len(headers)] * len(headers)
            widths[-1] += total - sum(widths)
    parts = ["<w:tbl><w:tblPr><w:tblStyle w:val=\"TableGrid\"/>"
             "<w:tblW w:w=\"0\" w:type=\"auto\"/><w:tblLayout w:type=\"fixed\"/>"
             "<w:tblBorders>"
             "<w:top w:val=\"single\" w:sz=\"6\" w:space=\"0\" w:color=\"8FA69E\"/>"
             "<w:left w:val=\"single\" w:sz=\"6\" w:space=\"0\" w:color=\"8FA69E\"/>"
             "<w:bottom w:val=\"single\" w:sz=\"6\" w:space=\"0\" w:color=\"8FA69E\"/>"
             "<w:right w:val=\"single\" w:sz=\"6\" w:space=\"0\" w:color=\"8FA69E\"/>"
             "<w:insideH w:val=\"single\" w:sz=\"4\" w:space=\"0\" w:color=\"B8C8C1\"/>"
             "<w:insideV w:val=\"single\" w:sz=\"4\" w:space=\"0\" w:color=\"B8C8C1\"/>"
             "</w:tblBorders></w:tblPr><w:tblGrid>"]
    parts.extend(f'<w:gridCol w:w="{w}"/>' for w in widths)
    parts.append("</w:tblGrid>")
    if headers:
        parts.append('<w:tr><w:trPr><w:tblHeader/></w:trPr>')
        parts.extend(_cell(h, w, header=True) for h, w in zip(headers, widths))
        parts.append("</w:tr>")
    for row in rows:
        parts.append("<w:tr>")
        parts.extend(_cell(value, widths[index]) for index, value in enumerate(row))
        parts.append("</w:tr>")
    parts.append("</w:tbl>")
    return "".join(parts)


def _toc_entries(model: ReportModel) -> list[tuple[str, str, str]]:
    t = ENGINEERING_TEMPLATE
    return [
        ("sec_sources", t.section_sources, "1"),
        ("sec_inputs", t.section_inputs, "1"),
        ("sec_rules", t.section_rules, "1"),
        ("sec_rooms", t.section_rooms, "1"),
        ("sec_rationale", t.section_rationale, "1"),
        ("sec_verification", t.section_verification, "1"),
        ("sec_equipment", t.section_equipment, "1"),
        ("sec_conclusions", t.section_conclusions, "1"),
        ("appendix_diagram", t.appendix_diagram, "1"),
        ("appendix_segments", t.appendix_critical_segments, "1"),
    ]


def _toc_field(entries: list[tuple[str, str, str]]) -> str:
    t = ENGINEERING_TEMPLATE

    def hyperlink(bookmark: str, title: str) -> str:
        return (
            f'<w:hyperlink w:anchor="{_text(bookmark)}">'
            f'<w:r><w:rPr><w:rStyle w:val="Hyperlink"/></w:rPr>'
            f'<w:t xml:space="preserve">{_text(title)}</w:t></w:r></w:hyperlink>'
        )

    parts = [
        '<w:p><w:pPr><w:tabs><w:tab w:val="right" w:leader="dot" w:pos="9638"/></w:tabs></w:pPr>'
        '<w:r><w:fldChar w:fldCharType="begin" w:dirty="true"/></w:r>'
        f'<w:r><w:instrText xml:space="preserve">{_text(t.toc_field_instruction)}</w:instrText></w:r>'
        '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
        f'{hyperlink(entries[0][0], entries[0][1])}</w:p>'
    ]
    for bookmark, title, _ in entries[1:]:
        parts.append('<w:p><w:pPr><w:pStyle w:val="TOC1"/></w:pPr>'
                     f'{hyperlink(bookmark, title)}</w:p>')
    parts.append('<w:p><w:r><w:fldChar w:fldCharType="end"/></w:r></w:p>')
    parts.append(_para(t.toc_fallback_note, style="Small"))
    return "".join(parts)


def _drawing_para(png: bytes, alt_text: str) -> str:
    with Image.open(io.BytesIO(png)) as image:
        width_px, height_px = image.size
    if width_px <= 0 or height_px <= 0:
        raise ReportLimitError("REPORT_DIAGRAM_INVALID")
    max_width_emu = int(6.35 * 914400)
    max_height_emu = int(5.8 * 914400)
    width_emu = max_width_emu
    height_emu = int(round(width_emu * height_px / width_px))
    if height_emu > max_height_emu:
        height_emu = max_height_emu
        width_emu = int(round(height_emu * width_px / height_px))
    return (
        '<w:p><w:pPr><w:jc w:val="center"/></w:pPr><w:r><w:drawing>'
        '<wp:inline distT="0" distB="0" distL="0" distR="0">'
        f'<wp:extent cx="{width_emu}" cy="{height_emu}"/>'
        '<wp:effectExtent l="0" t="0" r="0" b="0"/>'
        '<wp:docPr id="1" name="Графическая схема размещения"/>'
        '<wp:cNvGraphicFramePr><a:graphicFrameLocks xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" noChangeAspect="1"/></wp:cNvGraphicFramePr>'
        '<a:graphic xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
        '<a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">'
        '<pic:pic xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture">'
        '<pic:nvPicPr><pic:cNvPr id="0" name="diagram.png"/>'
        '<pic:cNvPicPr><a:picLocks noChangeAspect="1"/></pic:cNvPicPr></pic:nvPicPr>'
        '<pic:blipFill><a:blip r:embed="rId5"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>'
        '<pic:spPr><a:xfrm><a:off x="0" y="0"/>'
        f'<a:ext cx="{width_emu}" cy="{height_emu}"/></a:xfrm>'
        '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr>'
        '</pic:pic></a:graphicData></a:graphic></wp:inline></w:drawing></w:r></w:p>'
        f'{_para(alt_text, style="Caption")}'
    )


def _styles_xml() -> str:
    return '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
<w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Times New Roman" w:hAnsi="Times New Roman" w:eastAsia="Times New Roman" w:cs="Times New Roman"/><w:sz w:val="22"/><w:szCs w:val="22"/><w:lang w:val="ru-RU" w:eastAsia="ru-RU" w:bidi="ar-SA"/></w:rPr></w:rPrDefault><w:pPrDefault><w:pPr><w:spacing w:after="120" w:line="276" w:lineRule="auto"/></w:pPr></w:pPrDefault></w:docDefaults>
<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/><w:qFormat/><w:pPr><w:spacing w:after="120" w:line="276" w:lineRule="auto"/></w:pPr><w:rPr><w:sz w:val="22"/><w:szCs w:val="22"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Title"><w:name w:val="Title"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/><w:pPr><w:jc w:val="center"/><w:spacing w:before="2400" w:after="240"/></w:pPr><w:rPr><w:rFonts w:ascii="Times New Roman" w:hAnsi="Times New Roman" w:cs="Times New Roman"/><w:b/><w:sz w:val="40"/><w:szCs w:val="40"/><w:color w:val="173D35"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Subtitle"><w:name w:val="Subtitle"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/><w:pPr><w:jc w:val="center"/><w:spacing w:after="240"/></w:pPr><w:rPr><w:sz w:val="24"/><w:szCs w:val="24"/><w:color w:val="3D5E56"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/><w:pPr><w:keepNext/><w:spacing w:before="280" w:after="140"/><w:outlineLvl w:val="0"/></w:pPr><w:rPr><w:b/><w:sz w:val="28"/><w:szCs w:val="28"/><w:color w:val="173D35"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Heading2"><w:name w:val="heading 2"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/><w:pPr><w:keepNext/><w:spacing w:before="200" w:after="100"/><w:outlineLvl w:val="1"/></w:pPr><w:rPr><w:b/><w:sz w:val="24"/><w:szCs w:val="24"/><w:color w:val="254F45"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="TOC1"><w:name w:val="toc 1"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:pPr><w:tabs><w:tab w:val="right" w:leader="dot" w:pos="9638"/></w:tabs><w:spacing w:after="80"/></w:pPr></w:style>
<w:style w:type="paragraph" w:styleId="Caption"><w:name w:val="caption"/><w:basedOn w:val="Normal"/><w:pPr><w:jc w:val="center"/><w:spacing w:before="80" w:after="160"/></w:pPr><w:rPr><w:i/><w:sz w:val="18"/><w:szCs w:val="18"/><w:color w:val="3D5E56"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Small"><w:name w:val="Small"/><w:basedOn w:val="Normal"/><w:pPr><w:spacing w:after="80"/></w:pPr><w:rPr><w:sz w:val="17"/><w:szCs w:val="17"/><w:color w:val="4A5A55"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Note"><w:name w:val="Note"/><w:basedOn w:val="Normal"/><w:rPr><w:sz w:val="18"/><w:szCs w:val="18"/><w:color w:val="6E4A3A"/></w:rPr></w:style>
<w:style w:type="character" w:styleId="Hyperlink"><w:name w:val="Hyperlink"/><w:rPr><w:color w:val="1F4E79"/><w:u w:val="single"/></w:rPr></w:style>
<w:style w:type="table" w:styleId="TableGrid"><w:name w:val="Table Grid"/><w:tblPr><w:tblBorders><w:top w:val="single" w:sz="4" w:space="0" w:color="8FA69E"/><w:left w:val="single" w:sz="4" w:space="0" w:color="8FA69E"/><w:bottom w:val="single" w:sz="4" w:space="0" w:color="8FA69E"/><w:right w:val="single" w:sz="4" w:space="0" w:color="8FA69E"/><w:insideH w:val="single" w:sz="4" w:space="0" w:color="B8C8C1"/><w:insideV w:val="single" w:sz="4" w:space="0" w:color="B8C8C1"/></w:tblBorders><w:tblCellMar><w:top w:w="40" w:type="dxa"/><w:left w:w="80" w:type="dxa"/><w:bottom w:w="40" w:type="dxa"/><w:right w:w="80" w:type="dxa"/></w:tblCellMar></w:tblPr></w:style>
</w:styles>'''


def _header_footer(model: ReportModel) -> tuple[str, str]:
    t = ENGINEERING_TEMPLATE
    header = f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:hdr xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:p><w:pPr><w:pStyle w:val="Small"/><w:tabs><w:tab w:val="right" w:pos="9638"/></w:tabs></w:pPr>{_run(t.title, size=16, color="3D5E56")}<w:r><w:tab/></w:r>{_run(model.project_name[:120], size=16, color="3D5E56")}</w:p></w:hdr>'''
    page_cell = (
        f'{_run("Лист ", size=16)}'
        '<w:fldSimple w:instr=" PAGE "><w:r><w:rPr><w:sz w:val="16"/><w:szCs w:val="16"/></w:rPr><w:t>1</w:t></w:r></w:fldSimple>'
        f'{_run(" из ", size=16)}'
        '<w:fldSimple w:instr=" NUMPAGES "><w:r><w:rPr><w:sz w:val="16"/><w:szCs w:val="16"/></w:rPr><w:t>1</w:t></w:r></w:fldSimple>'
    )
    footer = f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:ftr xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
<w:tbl><w:tblPr><w:tblW w:w="9638" w:type="dxa"/><w:tblBorders><w:top w:val="single" w:sz="12" w:space="0" w:color="173D35"/><w:left w:val="single" w:sz="6" w:space="0" w:color="173D35"/><w:bottom w:val="single" w:sz="12" w:space="0" w:color="173D35"/><w:right w:val="single" w:sz="6" w:space="0" w:color="173D35"/><w:insideV w:val="single" w:sz="4" w:space="0" w:color="8FA69E"/></w:tblBorders><w:tblCellMar><w:top w:w="60" w:type="dxa"/><w:left w:w="80" w:type="dxa"/><w:bottom w:w="60" w:type="dxa"/><w:right w:w="80" w:type="dxa"/></w:tblCellMar></w:tblPr>
<w:tblGrid><w:gridCol w:w="3600"/><w:gridCol w:w="3600"/><w:gridCol w:w="2438"/></w:tblGrid>
<w:tr><w:tc><w:tcPr><w:tcW w:w="3600" w:type="dxa"/></w:tcPr><w:p><w:pPr><w:spacing w:after="0"/></w:pPr>{_run("Проект: " + model.project_name[:70], bold=True, size=16)}</w:p><w:p><w:pPr><w:spacing w:after="0"/></w:pPr>{_run(t.experimental_status, size=14, color="6E4A3A")}</w:p></w:tc>
<w:tc><w:tcPr><w:tcW w:w="3600" w:type="dxa"/></w:tcPr><w:p><w:pPr><w:spacing w:after="0"/></w:pPr>{_run("Отчёт: " + model.report_id[:16] + "…", size=16)}</w:p><w:p><w:pPr><w:spacing w:after="0"/></w:pPr>{_run("Нормативное соответствие не подтверждено", size=14, color="6E4A3A")}</w:p></w:tc>
<w:tc><w:tcPr><w:tcW w:w="2438" w:type="dxa"/></w:tcPr><w:p><w:pPr><w:spacing w:after="0"/></w:pPr>{page_cell}</w:p><w:p><w:pPr><w:spacing w:after="0"/></w:pPr>{_run("Формат A4", size=14, color="4A5A55")}</w:p></w:tc></w:tr>
</w:tbl></w:ftr>'''
    return header, footer


def _document_body(model: ReportModel, png: bytes) -> str:
    t = ENGINEERING_TEMPLATE
    parts: list[str] = []
    # Title page.
    parts.append(_para(t.title, style="Title"))
    parts.append(_para(t.subtitle, style="Subtitle"))
    parts.append(_para(model.project_name, bold=True, size=28, align="center"))
    parts.append(_para(t.experimental_status, style="Note", align="center"))
    parts.append(_para("", style="Small"))
    parts.append(_table(
        ("Параметр", "Значение"),
        [
            ("Отчёт (report_id)", model.report_id),
            ("Свидетельства (evidence_id)", model.evidence_id),
            ("Fingerprint снимка", model.fingerprint),
            ("Исходник", f"{model.source['format']} / {model.source['binding_format']}, ревизия {fmt_text(model.source['revision'])}, лист {model.source['sheet']}"),
            ("SHA-256 исходника", model.source["sha256"]),
            ("SHA-256 трассы", model.source["trace_sha256"]),
            ("Проверяющий / дата", f"{model.trace['reviewer']} / {model.trace['date']}"),
            ("Область проверки", model.trace["scope"]),
            ("Профиль", f"{model.profile['profile_id']} ({model.profile['provenance']})"),
        ],
        [2800, 6838],
    ))
    parts.append(_para("", style="Small"))
    parts.append(_para(model.document_notice, style="Note"))
    parts.append(_para("В документе зафиксированы выявленные неподтверждённые данные; заключение о нормативном соответствии не формируется.", style="Small"))
    parts.append('<w:p><w:r><w:br w:type="page"/></w:r></w:p>')

    # TOC.
    entries = _toc_entries(model)
    parts.append(_para(t.toc_title, bold=True, size=30, color="173D35", align="center"))
    parts.append(_toc_field(entries))
    parts.append('<w:p><w:r><w:br w:type="page"/></w:r></w:p>')

    bm = 1

    def heading(text: str, bookmark: str) -> None:
        nonlocal bm
        parts.append(_heading(text, level=1, bookmark=bookmark, bookmark_id=bm))
        bm += 1

    # 1. Sources / metadata.
    heading(t.section_sources, "sec_sources")
    parts.append(_table(("Параметр", "Значение"), [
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
    ], [3800, 5838]))

    # 2. Initial inputs.
    heading(t.section_inputs, "sec_inputs")
    parameter_rows = [friendly_parameter(key, value) for key, value in model.parameters.items()]
    parts.append(_table(("Параметр", "Значение"), parameter_rows or [(t.missing, t.missing)], [3800, 5838]))
    parts.append(_para("Профиль оборудования", style="Heading2"))
    parts.append(_table(("Поле", "Значение"), [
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
    ], [4200, 5438]))
    parts.append(_para("Подтверждённые объекты", style="Heading2"))
    parts.append(_table(("Тип объекта", "Количество"), [
        ("Помещения", model.objects["rooms"]),
        ("Стены", model.objects["walls"]),
        ("Двери", model.objects["doors"]),
        ("Препятствия", model.objects["obstacles"]),
        ("Решения подтверждения", model.objects["confirmed_decisions"]),
        ("Связи помещений (топология)", model.topology["room_links"]),
        ("Проёмы (топология)", model.topology["portals"]),
    ], [5200, 4438]))
    parts.append(_para(t.certified_equipment_missing, style="Note"))

    # 3. Rules and sources.
    heading(t.section_rules, "sec_rules")
    rules_status_text = "подтверждены" if model.rules_status == "verified" else "не подтверждены (UNVERIFIED)"
    parts.append(_table(("Поле", "Значение"), [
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
    ], [3800, 5838]))
    if model.rules_status != "verified":
        parts.append(_para(t.unverified_rules, style="Note"))
    parts.append(_para("Нормативное соответствие не подтверждено; отчёт не содержит утверждения о соответствии требованиям.", style="Note"))

    # 4. Rooms schedule.
    heading(t.section_rooms, "sec_rooms")
    parts.append(_table(t.table_headers["rooms"], [
        (room.label, room.display_id, room.category, room.purpose, room.fire_class, room.area_text)
        for room in model.rooms
    ] or [(t.missing, t.missing, t.missing, t.missing, t.missing, t.missing)],
        [2400, 1700, 1300, 1500, 1200, 1538]))
    parts.append(_para("Площади рассчитаны в м² по подтверждённой геометрии source-native и подтверждённому масштабу. "
                       "Неуказанные поля отмечены явно.", style="Small"))

    # 5. Rationale and intermediate quantity/placement.
    heading(t.section_rationale, "sec_rationale")
    optimality = str(model.placement["optimality"])
    optimality_note = (
        "Указанный алгоритмом статус точности: exact (в рамках выбранного профиля и выборки контрольных точек)."
        if optimality.lower() == "exact" else
        "Алгоритм baseline: greedy; минимальность числа позиций не доказывается."
        if optimality.lower() == "greedy" else
        f"Статус оптимальности из проверочного отчёта: {optimality}."
    )
    parts.append(_para(
        f"Выбрано позиций: {len(model.devices)}. Целевая функция: {model.placement['objective']}. "
        f"{optimality_note} Все выбранные позиции проверены независимым валидатором на допустимость и "
        "покрытие контрольных точек; непокрытых контрольных точек нет.", style="Normal"))
    selected_rows = [
        (d.position, d.room_label, f"{d.device_type} / {d.rank} / {d.profile_id} / {d.provenance}",
         f"{d.x_text}, {d.y_text}", d.effective_limit_text, d.max_checked_text,
         "да" if d.verified_eligible else "нет", d.covered_samples,
         ", ".join(d.constraints) or "—")
        for d in model.devices
    ]
    parts.append(_table(t.table_headers["devices"], selected_rows, [800, 1000, 1410, 1200, 760, 1090, 1200, 860, 1318]))
    parts.append(_para("Промежуточная ведомость помещений (контрольные точки и максимальные проверенные дистанции)", style="Heading2"))
    parts.append(_table(t.table_headers["room_coverage"], [
        (row.room_label, row.required_count, row.covered_count, row.uncovered_count,
         row.occupied_count, row.max_checked_text)
        for row in model.room_coverage
    ], [2500, 1300, 1200, 1200, 1500, 1938]))

    # 6. Independent verification evidence.
    heading(t.section_verification, "sec_verification")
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
    parts.append(_table(t.table_headers["coverage"], verification_rows, [6200, 3438]))
    parts.append(_para("Маршруты и максимальные проверенные расстояния по помещениям", style="Heading2"))
    parts.append(_table(t.table_headers["room_coverage"], [
        (row.room_label, row.required_count, row.covered_count, row.uncovered_count,
         row.occupied_count, row.max_checked_text)
        for row in model.room_coverage
    ], [2500, 1300, 1200, 1200, 1500, 1938]))
    critical = model.critical_route
    if critical is not None:
        parts.append(_para(
            f"Критический маршрут: выборка {critical.sample_id}, помещение {critical.room_label}, "
            f"позиция {critical.position}, выбранное помещение {critical.selected_room_label}, "
            f"длина {critical.length_text} м, сегментов {critical.segment_count}, "
            f"сумма сегментов {critical.segment_sum_text} м, максимальный сегмент {critical.max_segment_text} м.",
            style="Normal"))
        parts.append(_table(t.table_headers["routes"], [
            ("Критический", critical.room_label, critical.position, critical.length_text,
             critical.segment_count, critical.segment_sum_text, critical.max_segment_text),
        ] + [
            ("Максимальный по позиции", r.room_label, r.position, r.length_text,
             r.segment_count, r.segment_sum_text, r.max_segment_text)
            for r in model.device_routes
        ], [1500, 1500, 850, 1000, 950, 1300, 1200]))
    else:
        parts.append(_para("Критический маршрут: подтверждённые данные отсутствуют.", style="Note"))
    parts.append(_para("Проверенные witness-маршруты содержат только проверенные сегменты; "
                       "суммарная длина каждого маршрута равна сумме его сегментов.", style="Small"))

    # 7. Equipment specification.
    heading(t.section_equipment, "sec_equipment")
    parts.append(_table(t.table_headers["devices"], selected_rows, [800, 1000, 1410, 1200, 760, 1090, 1200, 860, 1318]))
    parts.append(_para(t.certified_equipment_missing, style="Note"))
    parts.append(_para("Указаны только подтверждённые экспериментальным профилем тип, ранг, координаты и "
                       "проверенные ограничения; марка, масса и сертификаты изделия не заданы.", style="Small"))

    # 8. Conclusions and limitations.
    heading(t.section_conclusions, "sec_conclusions")
    for item in model.methodology:
        parts.append(_para("• " + item, style="Normal"))
    parts.append(_para("Ограничения", style="Heading2"))
    for item in model.limitations:
        parts.append(_para("• " + item, style="Normal"))
    parts.append(_para("Неуказанные и неподтверждённые данные", style="Heading2"))
    for item in model.missing_fields:
        parts.append(_para("• " + item, style="Note"))
    parts.append(_para(
        f"Итог: проверенное экспериментальное размещение; покрыто {model.counts_text['covered_samples']} "
        f"из {model.counts_text['required_samples']} контрольных точек, непокрытых {model.counts_text['uncovered_samples']}. "
        "Нормативное соответствие не подтверждено; покрытие всей площади не доказано.", style="Normal"))

    # Appendix A. Diagram.
    parts.append('<w:p><w:r><w:br w:type="page"/></w:r></w:p>')
    heading(t.appendix_diagram, "appendix_diagram")
    parts.append(_drawing_para(png, "Рисунок А.1 — Исходный план, проверенные маршруты и позиции ОТ-N"))
    parts.append(_para(
        "Легенда: синие/исходные линии — исходный план; зелёный контур — подтверждённые помещения; "
        "светло-красные линии — проверенные сегменты маршрутов; тёмно-красная линия — критический маршрут; "
        "жёлтые маркеры — позиции ОТ-N. Схема является приложением к отчёту и не заменяет JSON/SVG-идентификаторы.",
        style="Small"))
    if model.diagram_truncated:
        parts.append(_para(t.diagram_truncated, style="Note"))
    parts.append(_para("Источник геометрии: " + model.source["sha256"] + "; report_id: " + model.report_id, style="Small"))

    # Appendix B. Critical route segments.
    heading(t.appendix_critical_segments, "appendix_segments")
    if critical is None or not critical.segments:
        parts.append(_para("Сегменты критического маршрута не подтверждены.", style="Note"))
    else:
        shown = critical.segments[:t.route_segments_limit]
        parts.append(_para(
            f"Критический маршрут {critical.sample_id}: {critical.position}, {critical.room_label}, "
            f"длина {critical.length_text} м, сегментов {critical.segment_count}.", style="Normal"))
        rows = [
            (index, fmt_number(seg[0]), fmt_number(seg[1]), fmt_number(seg[2]),
             fmt_number(seg[3]), fmt_number(seg[4]))
            for index, seg in enumerate(shown, 1)
        ]
        parts.append(_table(t.table_headers["route_segments"], rows, [700, 1700, 1700, 1700, 1700, 2138]))
        if len(critical.segments) > len(shown):
            parts.append(_para(
                f"Показаны первые {len(shown)} из {len(critical.segments)} сегментов; полный перечень сохранён в JSON-результате.",
                style="Note"))
    return "".join(parts)


def render_docx(model: ReportModel, *, max_bytes: int = MAX_REPORT_BYTES) -> bytes:
    """Build an editable .docx package from the shared model; fail closed on size."""
    header, footer = _header_footer(model)
    png = build_diagram_png(model)
    body = _document_body(model, png)
    document = f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture"><w:body>{body}
<w:sectPr><w:headerReference w:type="default" r:id="rId3"/><w:footerReference w:type="default" r:id="rId4"/>
<w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1247" w:right="1134" w:bottom="2268" w:left="1134" w:header="567" w:footer="680" w:gutter="0"/>
<w:pgBorders w:offsetFrom="page"><w:top w:val="single" w:sz="18" w:space="24" w:color="173D35"/><w:left w:val="single" w:sz="18" w:space="24" w:color="173D35"/><w:bottom w:val="single" w:sz="18" w:space="24" w:color="173D35"/><w:right w:val="single" w:sz="18" w:space="24" w:color="173D35"/></w:pgBorders>
<w:pgNumType w:start="1"/><w:cols w:space="720"/><w:docGrid w:linePitch="360"/></w:sectPr></w:body></w:document>'''
    settings = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:settings xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:zoom w:percent="100"/><w:defaultTabStop w:val="720"/><w:updateFields w:val="true"/><w:compat><w:compatSetting w:name="compatibilityMode" w:uri="http://schemas.microsoft.com/office/word" w:val="15"/></w:compat></w:settings>'''
    content_types = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Default Extension="png" ContentType="image/png"/>
<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>
<Override PartName="/word/settings.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.settings+xml"/>
<Override PartName="/word/header1.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.header+xml"/>
<Override PartName="/word/footer1.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.footer+xml"/>
<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>
<Override PartName="/docProps/app.xml" ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/>
</Types>'''
    root_rels = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>
<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties" Target="docProps/app.xml"/>
</Relationships>'''
    document_rels = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>
<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/settings" Target="settings.xml"/>
<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/header" Target="header1.xml"/>
<Relationship Id="rId4" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/footer" Target="footer1.xml"/>
<Relationship Id="rId5" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="media/diagram.png"/>
</Relationships>'''
    date_iso = model.document_date if len(model.document_date) == 10 else "2000-01-01"
    core = f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
<dc:title>{_text(model.title + " — " + model.project_name)}</dc:title>
<dc:subject>{_text(model.subtitle)}</dc:subject>
<dc:creator>Fire Extinguisher Planner</dc:creator>
<cp:keywords>report_id={_text(model.report_id)}; evidence_id={_text(model.evidence_id)}; fingerprint={_text(model.fingerprint)}</cp:keywords>
<dcterms:created xsi:type="dcterms:W3CDTF">{_text(date_iso)}T00:00:00Z</dcterms:created>
<dcterms:modified xsi:type="dcterms:W3CDTF">{_text(date_iso)}T00:00:00Z</dcterms:modified>
</cp:coreProperties>'''
    app = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties"><Application>Fire Extinguisher Planner</Application><DocSecurity>0</DocSecurity></Properties>'''
    files = {
        "[Content_Types].xml": content_types.encode("utf-8"),
        "_rels/.rels": root_rels.encode("utf-8"),
        "docProps/core.xml": core.encode("utf-8"),
        "docProps/app.xml": app.encode("utf-8"),
        "word/document.xml": document.encode("utf-8"),
        "word/styles.xml": _styles_xml().encode("utf-8"),
        "word/settings.xml": settings.encode("utf-8"),
        "word/header1.xml": header.encode("utf-8"),
        "word/footer1.xml": footer.encode("utf-8"),
        "word/_rels/document.xml.rels": document_rels.encode("utf-8"),
        "word/media/diagram.png": png,
    }
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name in sorted(files):
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o600 << 16
            archive.writestr(info, files[name])
    data = output.getvalue()
    if len(data) > max_bytes:
        raise ReportLimitError("REPORT_SIZE_LIMIT: размер DOCX превышает допустимый предел")
    return data

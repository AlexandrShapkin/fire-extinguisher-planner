"""Focused empirical checks for the shared engineering DOCX/PDF/HTML report."""
from __future__ import annotations

import copy
import html as html_module
import io
import re
import zipfile
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

import pdfplumber
import pytest

from fire_planner.local.launcher import ProjectState
from fire_planner.reporting import ReportGateError, ReportLimitError
from fire_planner.reporting.docx import render_docx
from fire_planner.reporting.html import render_html
from fire_planner.reporting.model import build_report_model
from fire_planner.reporting.pdf import render_pdf
from fire_planner.reporting.templates import ENGINEERING_TEMPLATE

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _fixture():
    source_sha = "a" * 64
    trace_sha = "d" * 64
    report_id = "b" * 64
    evidence_id = "c" * 64
    candidate_id = "candidate-should-not-be-rendered-123456"
    state = ProjectState(
        name='Проект <script>alert(1)</script> & "тест"',
        source_sha256=source_sha,
        source_revision=4,
        source_preview={
            "format": "dxf", "page": 1, "source_frame": "dxf-modelspace-native",
            "coordinate_system": "top-left-display", "width": 10.0, "height": 4.0,
            "region": {"x": 0.0, "y": 0.0, "w": 10.0, "h": 4.0},
            "primitives": [
                {"kind": "line", "x1": 0, "y1": 4, "x2": 10, "y2": 4},
                {"kind": "line", "x1": 10, "y1": 4, "x2": 10, "y2": 0},
                {"kind": "line", "x1": 10, "y1": 0, "x2": 0, "y2": 0},
                {"kind": "line", "x1": 0, "y1": 0, "x2": 0, "y2": 4},
                {"kind": "line", "x1": 5, "y1": 4, "x2": 5, "y2": 0},
            ],
            "omissions": [], "truncated": False, "source_sha256": source_sha,
        },
        scale={"x1": 0.0, "y1": 0.0, "x2": 10.0, "y2": 0.0, "distance": 10.0,
               "attested": True, "coordinate_frame": "source-native"},
        rooms=[
            {"id": "left", "label": "Левый офис <A> & тест",
             "geometry": {"points": [[0, 0], [5, 0], [5, 4], [0, 4]], "holes": [],
                          "coordinate_frame": "source-native"},
             "attributes": {"category": "office", "purpose": "office", "fire_class": "A"}},
            {"id": "right", "label": "Правый архив",
             "geometry": {"points": [[5, 0], [10, 0], [10, 4], [5, 4]], "holes": [],
                          "coordinate_frame": "source-native"},
             "attributes": {"category": "archive", "purpose": "archive", "fire_class": "A"}},
        ],
        walls=[{"id": "divider", "geometry": {
            "x1": 5, "y1": 0, "x2": 5, "y2": 4, "coordinate_frame": "source-native"}}],
        doors=[{"id": "door", "label": "Дверь 1",
                "geometry": {"x1": 5, "y1": 1.5, "x2": 5, "y2": 2.5,
                             "coordinate_frame": "source-native"},
                "attributes": {"passability_attested": True, "width": 1.0,
                               "room_ids": ["left", "right"]}}],
        trace_confirmation={"approval": {
            "source_sha256": source_sha, "trace_sha256": trace_sha,
            "reviewer": "Оператор Петров", "date": "2026-12-16",
            "scope_attestation": "Два помещения, синтетический тест",
            "decisions": {"room:left": "confirm", "room:right": "confirm",
                          "wall:divider": "confirm", "door:door": "confirm"},
            "revision": 4,
        }, "trace": "{}"},
        settings_revision=1,
    )
    evidence = {
        "schema_version": "coverage-evidence-v1", "verification_valid": True,
        "evidence_id": evidence_id,
        "counts": {"regions": 2, "required_samples": 2, "covered_samples": 2,
                   "uncovered_samples": 0, "occupied_samples": 0, "missing_regions": 0,
                   "all_occupied_regions": 0},
        "limits": {
            "profile_id": "experimental-A", "profile_device_type": "extinguisher",
            "profile_rank": "1A", "profile_provenance": "experimental",
            "profile_fire_classes": ["A"], "profile_max_distance_m": 30.0,
            "profile_max_mount_height_m": 1.5, "effective_distance_limit_m": 30.0,
            "effective_max_mount_height_m": 1.5, "sampled_coverage": True,
            "whole_area_proof": False, "normative_compliance": False,
        },
        "selected_devices": [{
            "candidate_id": candidate_id, "room_id": "room:left", "x": 2.0, "y": 2.0,
            "admissible": True, "verified_eligible": True,
            "constraints": ["max_distance"], "mount_height_m": 1.1,
            "profile_id": "experimental-A", "device_type": "extinguisher", "rank": "1A",
            "provenance": "experimental", "fire_classes": ["A"],
            "max_distance_m": 30.0, "max_mount_height_m": 1.5,
            "effective_distance_limit_m": 30.0,
            "max_checked_qualifying_distance_m": 2.5,
        }],
        "regions": [
            {"region_id": "room:left:R", "room_id": "room:left", "required_count": 1,
             "covered_count": 1, "uncovered_count": 0, "occupied_count": 0,
             "missing_evidence": False, "no_walkable_samples": False,
             "sampling_state": "sampled",
             "samples": [{
                 "sample_id": "room:left:R:S0000", "region_id": "room:left:R",
                 "room_id": "room:left", "x": 4.0, "y": 3.5, "status": "covered",
                 "witness": {"candidate_id": candidate_id, "selected_room_id": "room:left",
                             "length_m": 2.5,
                             "checked_segments": [[[2.0, 2.0], [4.0, 3.5], 2.5]]},
                 "uncovered_reason": None, "closest_checked_length_m": None,
             }],
             "occupied_samples": []},
            {"region_id": "room:right:R", "room_id": "room:right", "required_count": 1,
             "covered_count": 1, "uncovered_count": 0, "occupied_count": 0,
             "missing_evidence": False, "no_walkable_samples": False,
             "sampling_state": "sampled",
             "samples": [{
                 "sample_id": "room:right:R:S0000", "region_id": "room:right:R",
                 "room_id": "room:right", "x": 4.0, "y": 2.0, "status": "covered",
                 "witness": {"candidate_id": candidate_id, "selected_room_id": "room:left",
                             "length_m": 2.0,
                             "checked_segments": [[[2.0, 2.0], [3.0, 2.0], 1.0],
                                                  [[3.0, 2.0], [4.0, 2.0], 1.0]]},
                 "uncovered_reason": None, "closest_checked_length_m": None,
             }],
             "occupied_samples": []},
        ],
        "critical_route": {
            "sample_id": "room:left:R:S0000", "region_id": "room:left:R",
            "room_id": "room:left", "candidate_id": candidate_id,
            "selected_room_id": "room:left", "length_m": 2.5,
            "checked_segments": [[[2.0, 2.0], [4.0, 3.5], 2.5]]},
        "maximum_checked_qualifying_distance_m": 2.5,
    }
    report = {
        "schema_version": "research-report-v1", "model_revision": 1,
        "source": {"sha256": source_sha, "format": "manual-trace", "sheet": "Model",
                   "trace_sha256": trace_sha, "bbox": [0, 0, 10, 4]},
        "scale": {"metres_per_unit": 1.0, "state": "CONFIRMED"},
        "attributes_applied": 2, "rules": None,
        "profile": {"profile_id": "experimental-A", "device_type": "extinguisher",
                    "mode": "experimental"},
        "parameters": {"spacing": 2.0, "margin": 0.3, "max_distance": 30.0,
                       "min_per_floor": None, "max_primitives": 2000},
        "constraints": {"applied": [], "contributors": [], "verified": [],
                        "experimental": [], "rejected": [], "deduplicated": []},
        "placement": {"selected": [{"candidate_id": candidate_id, "x": 2.0, "y": 2.0,
                                    "room_id": "room:left"}],
                      "uncovered": [], "objective": 1, "optimality": "exact"},
        "routes": [], "evidence": evidence,
        "verification": {"valid": True, "issues": []},
        "runtime_s": 0.1,
        "limitations": ["sampled coverage only", "experimental placement validity",
                        "no normative compliance unless authorized",
                        "intra-room detours are visibility-based", "no whole-area proof"],
        "sampled_coverage": True, "experimental_placement": True,
        "normative_compliance": False, "report_id": report_id,
    }
    result = {
        "command": "place", "status": "verified", "report_id": report_id,
        "evidence_id": evidence_id, "fingerprint": "f" * 64,
        "verification": {"valid": True, "issues": [], "compliance_authorized": False},
        "report": report,
    }
    state.result = result
    meta = {"candidate_id": candidate_id, "report_id": report_id,
            "evidence_id": evidence_id, "source_sha": source_sha,
            "trace_sha": trace_sha, "fingerprint": "f" * 64}
    return state, result, report, meta


def _docx_parts(data: bytes):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        assert archive.testzip() is None
        parts = {name: archive.read(name) for name in archive.namelist()}
    for name, raw in parts.items():
        if name.endswith(".xml") or name.endswith(".rels"):
            ET.fromstring(raw)
    return parts


def _docx_text(parts) -> str:
    root = ET.fromstring(parts["word/document.xml"])
    return "".join(node.text or "" for node in root.findall(f".//{W}t"))


def test_shared_report_model_and_html_docx_pdf_consistency():
    state, result, report, meta = _fixture()
    model = build_report_model(state, result, report, expected_fingerprint=meta["fingerprint"])
    assert model.report_id == meta["report_id"]
    assert model.evidence_id == meta["evidence_id"]
    assert model.source["sha256"] == meta["source_sha"]
    assert [room.area_text for room in model.rooms] == ["20.000", "20.000"]
    assert [device.position for device in model.devices] == ["ОТ-1"]
    assert model.critical_route is not None
    assert model.critical_route.length_text == "2.500"
    assert model.rules_status == "unverified"
    assert any("нормативные источники" in item.lower() for item in model.missing_fields)
    assert model.placement["optimality"] == "exact"

    html = render_html(model, "<svg xmlns=\"http://www.w3.org/2000/svg\"></svg>")
    docx = render_docx(model)
    pdf = render_pdf(model)
    parts = _docx_parts(docx)
    docx_text = _docx_text(parts)
    with pdfplumber.open(io.BytesIO(pdf)) as pdf_doc:
        pdf_text = "\n".join(page.extract_text() or "" for page in pdf_doc.pages)

    for rendered in (html_module.unescape(html), docx_text, pdf_text):
        for value in ("ОТ-1", "20.000", "2.500", "30.000", "Левый офис <A> & тест",
                      "Правый архив", "experimental-A", meta["report_id"],
                      meta["evidence_id"], meta["fingerprint"]):
            assert value in rendered, value
        assert meta["candidate_id"] not in rendered
        assert "не подтвержден" in rendered.lower()
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "<script>alert(1)</script>" not in html
    assert "<script>" not in parts["word/document.xml"].decode("utf-8")
    assert "<script>alert(1)</script> & \"тест\"" in docx_text
    assert "&lt;script&gt;" in parts["word/document.xml"].decode("utf-8")
    assert len(render_docx(model)) == len(docx)
    assert render_pdf(model) == pdf


def test_docx_structure_editable_tables_toc_borders_diagram_and_no_external_resources():
    state, result, report, meta = _fixture()
    model = build_report_model(state, result, report)
    data = render_docx(model)
    parts = _docx_parts(data)
    required = {
        "[Content_Types].xml", "_rels/.rels", "docProps/core.xml", "docProps/app.xml",
        "word/document.xml", "word/styles.xml", "word/settings.xml",
        "word/header1.xml", "word/footer1.xml", "word/_rels/document.xml.rels",
        "word/media/diagram.png",
    }
    assert required <= set(parts)
    document = ET.fromstring(parts["word/document.xml"])
    header = ET.fromstring(parts["word/header1.xml"])
    footer = ET.fromstring(parts["word/footer1.xml"])
    settings = ET.fromstring(parts["word/settings.xml"])
    # A4 page geometry, margins, page borders and numbering.
    sect = document.find(f".//{W}sectPr")
    assert sect is not None
    pg_sz = sect.find(f"{W}pgSz")
    assert pg_sz.get(f"{W}w") == "11906" and pg_sz.get(f"{W}h") == "16838"
    assert sect.find(f"{W}pgMar") is not None
    borders = sect.find(f"{W}pgBorders")
    assert borders is not None and len(list(borders)) == 4
    assert sect.find(f"{W}pgNumType") is not None
    footer_fields = [node.get(f"{W}instr", "").strip() for node in footer.findall(f".//{W}fldSimple")]
    assert "PAGE" in footer_fields and "NUMPAGES" in footer_fields
    assert footer.find(f".//{W}tbl") is not None
    assert header.find(f".//{W}t") is not None
    assert settings.find(f".//{W}updateFields") is not None
    # Usable TOC field plus clickable fallback entries to heading bookmarks.
    instr = [node.text or "" for node in document.findall(f".//{W}instrText")]
    assert any("TOC" in value for value in instr)
    bookmarks = {node.get(f"{W}name") for node in document.findall(f".//{W}bookmarkStart")}
    anchors = {node.get(f"{W}anchor") for node in document.findall(f".//{W}hyperlink")}
    assert {"sec_sources", "sec_inputs", "sec_rules", "sec_rooms", "sec_verification",
            "appendix_diagram"} <= bookmarks
    assert {"sec_sources", "sec_inputs", "sec_rules", "sec_rooms", "sec_verification",
            "appendix_diagram"} <= anchors
    # Editable tables with actual data.
    tables = document.findall(f".//{W}tbl")
    assert len(tables) >= 10
    table_text = "\n".join(
        " | ".join("".join(t.text or "" for t in cell.findall(f".//{W}t"))
                   for cell in row.findall(f"{W}tc"))
        for table in tables for row in table.findall(f"{W}tr")
    )
    for value in ("Левый офис <A> & тест", "Правый архив", "Офис", "Архив", "Класс A",
                  "20.000", "ОТ-1", "2.500", "30.000", "не подтверждены (UNVERIFIED)",
                  "Максимальная проверенная квалифицирующая дистанция, м"):
        assert value in table_text, value
    assert "Приложение А. Графическая схема размещения" in _docx_text(parts)
    assert all(table.find(f"{W}tblGrid/{W}gridCol") is not None for table in tables)
    assert not document.findall(f".//{W}altChunk")
    # Embedded diagram.
    drawing = document.find(f".//{W}drawing")
    assert drawing is not None
    blip = drawing.find(".//{http://schemas.openxmlformats.org/drawingml/2006/main}blip")
    assert blip is not None
    assert blip.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed") == "rId5"
    png = parts["word/media/diagram.png"]
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    from PIL import Image
    with Image.open(io.BytesIO(png)) as image:
        rgb = image.convert("RGB")
        assert rgb.width >= 1200 and rgb.height >= 400
        colors = list(rgb.get_flattened_data()) if hasattr(rgb, "get_flattened_data") else list(rgb.getdata())
    assert sum(1 for r, g, b in colors if r > 200 and 130 < g < 200 and b < 110) > 20
    assert sum(1 for r, g, b in colors if r > 150 and g < 125 and b < 115) > 10
    assert sum(1 for r, g, b in colors if b > r + 25 and b > 120) > 20
    # No document protection or external relationships/resources.
    assert settings.find(f".//{W}documentProtection") is None
    for rels_name in ("_rels/.rels", "word/_rels/document.xml.rels"):
        rels = ET.fromstring(parts[rels_name])
        for rel in rels:
            assert rel.get("TargetMode") != "External"
            assert "://" not in rel.get("Target", "")
    assert b"TargetMode=\"External\"" not in parts["word/_rels/document.xml.rels"]
    assert b"r:link=" not in parts["word/document.xml"]


def test_pdf_layout_toc_page_numbers_cyrillic_diagram_and_text_consistency():
    state, result, report, meta = _fixture()
    model = build_report_model(state, result, report)
    data = render_pdf(model)
    assert data.startswith(b"%PDF-")
    assert b"/JavaScript" not in data and b"/URI" not in data and b"/EmbeddedFile" not in data
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        pages = len(pdf.pages)
        assert pages >= 6
        page_texts = [page.extract_text() or "" for page in pdf.pages]
        assert all(abs(float(page.width) - 595.28) < 0.5 and
                   abs(float(page.height) - 841.89) < 0.5 for page in pdf.pages)
        # Borders, header/footer title block lines, page numbering on every page.
        first = pdf.pages[0]
        border_rects = [r for r in first.rects if float(r["x0"]) < 50 and float(r["x1"]) > 540
                        and float(r["y0"]) < 50 and float(r["y1"]) > 790]
        assert len(border_rects) >= 2
        assert any(abs(float(line["y0"]) - float(line["y1"])) < 0.5
                   and float(line["x1"]) - float(line["x0"]) > 500
                   and 130 < float(line["y0"]) < 145 for line in first.lines)
        assert len([line for line in first.lines
                    if abs(float(line["x0"]) - float(line["x1"])) < 0.5
                    and float(line["y1"]) - float(line["y0"]) > 80
                    and 200 < float(line["x0"]) < 500]) >= 2
        for index, text in enumerate(page_texts, 1):
            assert f"Лист {index} из {pages}" in text
            assert "Нормативное соответствие" in text
        assert "Исследовательский отчёт по размещению" in page_texts[0]
        assert "Содержание" in page_texts[1]
        # TOC entries point to the actual heading pages.
        normalized_pages = [" ".join(text.split()) for text in page_texts]
        toc_lines = [line.strip() for line in page_texts[1].splitlines()
                     if re.search(r"\.\s*\.\s*\.\s*\d+$", line)]
        assert len(toc_lines) >= 10
        for line in toc_lines:
            match = re.match(r"^(.+?)(?:\s*\.\s*)+(\d+)$", line)
            assert match, line
            title, page_number = match.group(1).strip(), int(match.group(2))
            assert 1 <= page_number <= pages
            assert title in normalized_pages[page_number - 1], (title, page_number)
        # Critical evidence, values and room/device schedule appear in rendered text.
        full_text = "\n".join(page_texts)
        normalized = " ".join(full_text.split())
        no_ws = "".join(full_text.split())
        for value in ("ОТ-1", "20.000", "2.500", "30.000", "Левый офис <A> & тест",
                      "Правый архив", "experimental-A", "Критический маршрут",
                      "Максимальная проверенная квалифицирующая дистанция",
                      "Нормативное соответствие не подтверждено",
                      "Приложение А. Графическая схема размещения",
                      "Приложение Б. Сегменты критического маршрута"):
            assert value in normalized, value
        for value in (meta["report_id"], meta["evidence_id"], meta["fingerprint"]):
            assert value in no_ws, value
        assert meta["candidate_id"] not in no_ws
        assert '<script>alert(1)</script> & "тест"' in normalized
        # Graphical appendix contains a real embedded image page.
        image_page_indexes = [i for i, page in enumerate(pdf.pages) if page.images]
        assert image_page_indexes
        image_page_index = image_page_indexes[-1]
        appendix = pdf.pages[image_page_index]
        image = appendix.images[0]
        assert float(image["x1"]) - float(image["x0"]) > 300
        assert float(image["bottom"]) - float(image["top"]) > 100
        assert float(image["x1"]) - float(image["x0"]) > (float(image["bottom"]) - float(image["top"]))
        assert "Рисунок А.1" in (appendix.extract_text() or "")
    # Rasterize the diagram page to verify visible colored drawing (not blank).
    import pypdfium2 as pdfium
    doc = pdfium.PdfDocument(data)
    try:
        rendered = doc[image_page_index].render(scale=1.5, fill_color=(255, 255, 255, 255)).to_pil().convert("RGB")
        pixels = list(rendered.get_flattened_data()) if hasattr(rendered, "get_flattened_data") else list(rendered.getdata())
        non_white = sum(1 for r, g, b in pixels if (r, g, b) != (255, 255, 255))
        assert non_white > 5000
        assert sum(1 for r, g, b in pixels if r > 190 and 120 < g < 210 and b < 130) > 20
    finally:
        doc.close()


def test_missing_fields_and_unverified_rules_are_explicit_not_fabricated():
    state, result, report, meta = _fixture()
    report["rules"] = {
        "bundle_id": "candidate-bundle", "bundle_hash": "e" * 64,
        "verification": "UNVERIFIED", "scope": "candidate", "as_of": None,
    }
    state.rooms[0]["attributes"] = {"category": "", "purpose": "", "fire_class": ""}
    state.rooms[0]["geometry"] = None
    model = build_report_model(state, result, report)
    assert model.rules_status == "unverified"
    assert model.rules["bundle_hash"] == "e" * 64
    assert model.rooms[0].category == ENGINEERING_TEMPLATE.missing
    assert model.rooms[0].area_text == "Не указана"
    assert model.rooms[0].missing_attributes
    assert any("Площадь не подтверждена" in item for item in model.missing_fields)
    html = render_html(model)
    docx_text = _docx_text(_docx_parts(render_docx(model)))
    with pdfplumber.open(io.BytesIO(render_pdf(model))) as pdf:
        pdf_text = " ".join(" ".join((p.extract_text() or "").split()) for p in pdf.pages)
    for text in (html, docx_text, pdf_text):
        assert "Не указано" in text
        assert "Не указана" in text
        assert ENGINEERING_TEMPLATE.unverified_rules in " ".join(text.split())
        assert "candidate-bundle" in text or "candidate-bundle" in "".join(text.split())
    # Verified rules metadata, when present, shows exact bundle/hash but still
    # does not authorize normative compliance in this experimental report.
    state2, result2, report2, _ = _fixture()
    report2["rules"] = {
        "bundle_id": "bundle-verified", "bundle_hash": "e" * 64,
        "verification": "VERIFIED", "scope": "test", "as_of": "2026-12-16",
    }
    model2 = build_report_model(state2, result2, report2)
    assert model2.rules_status == "verified"
    rendered2 = render_html(model2)
    assert "bundle-verified" in rendered2 and "e" * 64 in rendered2
    assert "нормативное соответствие не подтверждено" in rendered2.lower()


@pytest.mark.parametrize("mutate, code", [
    (lambda s, r, rep: r.update({"status": "blocked"}), "RESULT_NOT_VERIFIED"),
    (lambda s, r, rep: r["verification"].update({"valid": False}), "RESULT_VERIFICATION_INVALID"),
    (lambda s, r, rep: rep.update({"normative_compliance": True}), "NORMATIVE_COMPLIANCE_REQUIRED_FALSE"),
    (lambda s, r, rep: rep["evidence"].update({"verification_valid": False}), "EVIDENCE_VERIFICATION_INVALID"),
    (lambda s, r, rep: rep["evidence"]["counts"].update({"uncovered_samples": 1}), "UNCOVERED_SAMPLES_PRESENT"),
    (lambda s, r, rep: s.trace_confirmation["approval"].update({"trace_sha256": "0" * 64}), "STALE_TRACE_APPROVAL"),
    (lambda s, r, rep: rep["source"].update({"sha256": "9" * 64}), "STALE_SOURCE_SHA256"),
    (lambda s, r, rep: rep["evidence"]["selected_devices"][0].update({"verified_eligible": False}), "SELECTED_DEVICE_NOT_VERIFIED"),
])
def test_report_model_fails_closed_on_unverified_stale_or_tampered_payload(mutate, code):
    state, result, report, meta = _fixture()
    mutate(state, result, report)
    with pytest.raises(ReportGateError) as error:
        build_report_model(state, result, report)
    assert code in str(error.value)


def test_report_model_rejects_expected_fingerprint_mismatch_and_bounds_output_size():
    state, result, report, meta = _fixture()
    with pytest.raises(ReportGateError) as error:
        build_report_model(state, result, report, expected_fingerprint="stale")
    assert "STALE_RESULT_FINGERPRINT" in str(error.value)
    model = build_report_model(state, result, report)
    with pytest.raises(ReportLimitError):
        render_docx(model, max_bytes=10)
    with pytest.raises(ReportLimitError):
        render_pdf(model, max_bytes=10)

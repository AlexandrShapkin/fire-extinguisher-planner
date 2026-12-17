"""HTML renderer for the shared verified engineering report model."""
from __future__ import annotations

import html

from .model import ReportModel, fmt_number, fmt_text, friendly_parameter
from .templates import ENGINEERING_TEMPLATE


def _esc(value) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def render_html(model: ReportModel, svg_markup: str = "") -> str:
    t = ENGINEERING_TEMPLATE
    room_rows = "".join(
        f"<tr><td>{_esc(room.label)}</td><td>{_esc(room.display_id)}</td>"
        f"<td>{_esc(room.category)}</td><td>{_esc(room.purpose)}</td>"
        f"<td>{_esc(room.fire_class)}</td><td>{_esc(room.area_text)}</td></tr>"
        for room in model.rooms
    ) or f'<tr><td colspan="6">{_esc(t.missing)}</td></tr>'
    source_rows = "".join(
        f"<tr><th>{_esc(label)}</th><td>{_esc(value)}</td></tr>"
        for label, value in (
            ("Проект", model.project_name),
            ("Формат исходника", model.source["format"]),
            ("Привязка", model.source["binding_format"]),
            ("Ревизия исходника", fmt_text(model.source["revision"])),
            ("Система координат", model.source["source_frame"]),
            ("Страница/лист", model.source["sheet"]),
            ("SHA-256 исходника", model.source["sha256"]),
            ("SHA-256 трассы", model.source["trace_sha256"]),
            ("report_id", model.report_id),
            ("evidence_id", model.evidence_id),
            ("fingerprint", model.fingerprint),
            ("Проверяющий", model.trace["reviewer"]),
            ("Дата подтверждения", model.trace["date"]),
            ("Область проверки", model.trace["scope"]),
            ("Профиль", f"{model.profile['profile_id']} ({model.profile['provenance']})"),
            ("Масштаб, м/ед.", fmt_number(model.scale["metres_per_unit"])),
        )
    )
    parameters = "".join(
        f"<dt>{_esc(label)}</dt><dd>{_esc(value)}</dd>"
        for label, value in (friendly_parameter(key, value) for key, value in model.parameters.items())
    )
    rules_rows = "".join(
        f"<tr><th>{_esc(label)}</th><td>{_esc(value)}</td></tr>"
        for label, value in (
            ("Статус нормативных источников", "подтверждены" if model.rules_status == "verified" else "не подтверждены"),
            ("bundle_id", model.rules.get("bundle_id")),
            ("bundle_hash", model.rules.get("bundle_hash")),
            ("verification", model.rules.get("verification")),
            ("scope", model.rules.get("scope")),
            ("as_of", model.rules.get("as_of")),
        )
    )
    coverage_rows = "".join(
        f"<tr><td>{_esc(room_label)}</td><td>{_esc(required)}</td><td>{_esc(covered)}</td>"
        f"<td>{_esc(uncovered)}</td><td>{_esc(occupied)}</td><td>{_esc(max_distance)}</td></tr>"
        for room_label, required, covered, uncovered, occupied, max_distance in (
            (row.room_label, row.required_count, row.covered_count, row.uncovered_count,
             row.occupied_count, row.max_checked_text)
            for row in model.room_coverage
        )
    )
    device_rows = "".join(
        f"<tr><td>{_esc(d.position)}</td><td>{_esc(d.room_label)}</td><td>{_esc(d.device_type)}</td>"
        f"<td>{_esc(d.rank)}</td><td>{_esc(d.profile_id)}</td><td>{_esc(d.provenance)}</td>"
        f"<td>{_esc(d.x_text)}</td><td>{_esc(d.y_text)}</td><td>{_esc(d.effective_limit_text)}</td>"
        f"<td>{_esc(d.max_checked_text)}</td><td>{_esc('да' if d.verified_eligible else 'нет')}</td>"
        f"<td>{_esc(d.covered_samples)}</td><td>{_esc(', '.join(d.constraints) or '—')}</td></tr>"
        for d in model.devices
    )
    selected_list = "".join(
        f"<li><strong>{_esc(d.position)}</strong> — {_esc(d.room_label)}; "
        f"{_esc(d.device_type)}; координаты плана: {_esc(d.x_text)}, {_esc(d.y_text)}</li>"
        for d in model.devices
    )
    critical = model.critical_route
    critical_text = (
        f"{_esc(critical.length_text)} м ({_esc(critical.segment_count)} сегм.; "
        f"позиция {_esc(critical.position)}; выборка {_esc(critical.sample_id)})"
        if critical else _esc(t.not_confirmed)
    )
    missing = "".join(f"<li>{_esc(item)}</li>" for item in model.missing_fields)
    limitations = "".join(f"<li>{_esc(item)}</li>" for item in model.limitations)
    methodology = "".join(f"<li>{_esc(item)}</li>" for item in model.methodology)
    legend_caption = (
        "Жёлтый круг — позиция ОТ-N; красный пунктир — только проверенные сегменты маршрута."
    )
    svg_block = (
        f"<figure><h2>{_esc(t.html_plan)}</h2>{svg_markup}"
        f"<figcaption>{_esc(legend_caption)}</figcaption></figure>"
        if svg_markup else ""
    )
    limitations_note = (
        "Граф топологии и расстояния взяты из проверочного отчёта. "
        "Прямые линии вместо проверенных сегментов не рисуются. Контур всей площади не доказывается."
    )
    return f"""<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="result-fingerprint" content="{_esc(model.fingerprint)}">
<meta name="report-id" content="{_esc(model.report_id)}">
<meta name="evidence-id" content="{_esc(model.evidence_id)}">
<title>{_esc(t.title)} — {_esc(model.project_name)}</title>
<style>body{{font:16px system-ui;max-width:1100px;margin:2rem auto;color:#17201d;padding:0 1rem;overflow-wrap:anywhere}}table{{border-collapse:collapse}}td,th{{border:1px solid #bbc8c1;padding:.45rem;text-align:left}}svg{{max-width:100%;height:auto;border:1px solid #bbc8c1}}.selected{{fill:#e2a84a;stroke:#173d35;stroke-width:.2}}.checked-route{{stroke:#b14a3b;stroke-width:.3;stroke-dasharray:1 1}}.source{{stroke:#3d6fa3;fill:none;stroke-width:.2}}.device-label{{fill:#173d35;font-weight:700}}figure{{margin:1rem 0}}figure svg{{display:block;width:100%;max-height:48vh;background:#fafafa}}figure .source,figure .checked-route,figure .selected{{vector-effect:non-scaling-stroke;stroke-width:2px}}figure .checked-route{{stroke-dasharray:6 4}}@media(min-width:900px){{figure{{float:right;width:44%;margin:0 0 1rem 2rem}}}}h1{{font-size:1.7rem}}code{{font-size:.9em}}</style></head><body>
<h1>{_esc(t.html_title)}</h1>
<p><b>Проект:</b> {_esc(model.project_name)}</p>
<p><b>Статус проверки:</b> {_esc(model.status_text)}.</p>
<p>{_esc(model.document_notice)}</p>
{svg_block}
<h2>{_esc(t.section_sources)}</h2>
<table>{source_rows}</table>
<h2>{_esc(t.section_rules)}</h2>
<table>{rules_rows}</table>
<p><b>{_esc(model.rules_status == "verified" and "Нормативные источники подтверждены" or t.unverified_rules)}</b></p>
<h2>{_esc(t.html_rooms)}</h2>
<table><tr><th>Помещение</th><th>ID</th><th>Категория</th><th>Назначение</th><th>Класс пожара</th><th>Площадь, м²</th></tr>{room_rows}</table>
<h2>{_esc(t.html_result)}</h2>
<p>Позиции: {_esc(len(model.devices))}; непокрытые области: {_esc(len(model.placement["uncovered"]))}; масштаб: {_esc(fmt_number(model.scale["metres_per_unit"]))} м/ед.</p>
<p>Контрольные точки: обязательных {_esc(model.counts_text["required_samples"])}; покрыто {_esc(model.counts_text["covered_samples"])}; не покрыто {_esc(model.counts_text["uncovered_samples"])}; занято/исключено {_esc(model.counts_text["occupied_samples"])}. Максимальная проверенная квалифицирующая дистанция: {_esc(model.counts_text["maximum_checked_qualifying_distance_m"])} м; критический маршрут: {critical_text}.</p>
<p>Профиль: {_esc(model.profile["profile_id"])}; режим: {_esc(model.profile["mode"])}; оборудование: {_esc(model.profile["device_type"])}.</p>
<h3>Параметры расчёта</h3><dl>{parameters}</dl>
<h2>{_esc(t.section_rationale)}</h2>
<p>Целевая функция: {_esc(model.placement["objective"])}; признак оптимальности: {_esc(model.placement["optimality"])}. Выбрано позиций: {_esc(len(model.devices))}.</p>
<ul>{selected_list}</ul>
<p>Экспериментальный расчёт: {_esc(t.certified_equipment_missing)}</p>
<h2>{_esc(t.section_equipment)}</h2>
<table><tr><th>Позиция</th><th>Помещение</th><th>Тип</th><th>Ранг</th><th>Профиль</th><th>Происхождение</th><th>X, м</th><th>Y, м</th><th>Предел, м</th><th>Макс. дистанция, м</th><th>Подтверждена</th><th>Точек</th><th>Ограничения</th></tr>{device_rows}</table>
<h2>{_esc(t.section_verification)}</h2>
<table><tr><th>Помещение</th><th>Требуется</th><th>Покрыто</th><th>Не покрыто</th><th>Занято</th><th>Макс. дистанция, м</th></tr>{coverage_rows}</table>
<h2>{_esc(t.section_conclusions)}</h2>
<ul>{methodology}</ul>
<h3>Не указанные и неподтверждённые данные</h3><ul>{missing}</ul>
<h2>{_esc(t.html_topology)}</h2>
<p>Статус готовности: {_esc(model.topology["status"])}; связи помещений: {_esc(model.topology["room_links"])}; проёмы: {_esc(model.topology["portals"])}; объектов: помещения {_esc(model.objects["rooms"])}, стены {_esc(model.objects["walls"])}, двери {_esc(model.objects["doors"])}, препятствия {_esc(model.objects["obstacles"])}.</p>
<h2>{_esc(t.html_limitations)}</h2>
<ul>{limitations}</ul>
<p>{_esc(limitations_note)}</p>
</body></html>"""

"""Reusable Russian engineering-report template text and layout constants.

Only presentation labels and methodology wording live here. Object-specific
values, identifiers, geometry and calculated results are supplied by the
shared report model; renderers must not embed project content in templates.
"""
from __future__ import annotations

from dataclasses import dataclass

TEMPLATE_VERSION = "engineering-report-template-v1"


@dataclass(frozen=True)
class EngineeringTemplate:
    title: str
    subtitle: str
    experimental_status: str
    title_page_notice: str
    toc_title: str
    toc_field_instruction: str
    toc_fallback_note: str
    section_sources: str
    section_inputs: str
    section_rules: str
    section_rooms: str
    section_rationale: str
    section_verification: str
    section_equipment: str
    section_conclusions: str
    appendix_diagram: str
    appendix_critical_segments: str
    html_title: str
    html_plan: str
    html_rooms: str
    html_result: str
    html_topology: str
    html_limitations: str
    missing: str
    not_specified: str
    not_confirmed: str
    unverified_rules: str
    certified_equipment_missing: str
    methodology: tuple[str, ...]
    limitation_translations: dict[str, str]
    attribute_labels: dict[str, str]
    parameter_labels: dict[str, tuple[str, str]]
    table_headers: dict[str, tuple[str, ...]]
    profile_types: dict[str, str]
    status_labels: dict[str, str]
    legend: tuple[str, ...]
    diagram_unavailable: str
    diagram_truncated: str
    route_segments_limit: int
    diagram_segment_limit: int
    page_width_mm: float
    page_height_mm: float
    margin_left_mm: float
    margin_right_mm: float
    margin_top_mm: float
    margin_bottom_mm: float
    title_block_height_mm: float


ENGINEERING_TEMPLATE = EngineeringTemplate(
    title="Исследовательский отчёт по размещению",
    subtitle="Инженерный расчёт размещения переносных огнетушителей (экспериментальный профиль)",
    experimental_status="Экспериментальный расчёт; нормативное соответствие не подтверждено",
    title_page_notice=(
        "Документ сформирован из проверенного экспериментального результата. "
        "Выборочная проверка контрольных точек не является доказательством покрытия всей площади "
        "и не является нормативным заключением."
    ),
    toc_title="Содержание",
    toc_field_instruction=' TOC \\o "1-3" \\h \\z \\u ',
    toc_fallback_note="Оглавление обновляется полем TOC при открытии документа в Word.",
    section_sources="1. Общие сведения и исходные данные",
    section_inputs="2. Исходные параметры и подтверждение",
    section_rules="3. Нормативная база и источники",
    section_rooms="4. Ведомость помещений",
    section_rationale="5. Обоснование выбора и промежуточный расчёт",
    section_verification="6. Проверка расстояний и маршрутов",
    section_equipment="7. Спецификация оборудования",
    section_conclusions="8. Выводы и ограничения",
    appendix_diagram="Приложение А. Графическая схема размещения",
    appendix_critical_segments="Приложение Б. Сегменты критического маршрута",
    html_title="Исследовательский отчёт по размещению",
    html_plan="Исходный план и легенда",
    html_rooms="Помещения и атрибуты",
    html_result="Результат",
    html_topology="Топология",
    html_limitations="Ограничения",
    missing="Не указано",
    not_specified="Не задано",
    not_confirmed="Не подтверждено",
    unverified_rules=(
        "Применимые нормативные источники и их редакции не подтверждены; "
        "нормативное соответствие в этом отчёте не заявляется."
    ),
    certified_equipment_missing=(
        "Конкретная сертифицированная модель, масса, ранг изделия и паспортные характеристики "
        "не заданы: используется только экспериментальный профиль."
    ),
    methodology=(
        "Расчёт выполнен детерминированным алгоритмом выбора позиций; результат независимо проверен "
        "отдельным валидатором по контрольным точкам, геометрии и проходимым маршрутам.",
        "Выборочное покрытие контрольных точек не доказывает покрытие всей площади помещения.",
        "Маршруты пройдены по подтверждённым проёмам и допустимому пространству; прямые линии через стены "
        "и препятствия не используются.",
    ),
    limitation_translations={
        "sampled coverage only": "Проверка только по контрольным точкам (выборочное покрытие), не доказательство всей площади",
        "experimental placement validity": "Экспериментальная валидность размещения; нормативное соответствие не подтверждено",
        "no normative compliance unless authorized": "Нормативное соответствие не подтверждено",
        "intra-room detours are visibility-based": "Обходы внутри помещения построены по прямой видимости",
        "no whole-area proof": "Гарантия покрытия всей площади отсутствует",
    },
    attribute_labels={
        "office": "Офис",
        "archive": "Архив",
        "warehouse": "Склад",
        "production": "Производственное помещение",
        "A": "Класс A",
        "B": "Класс B",
        "C": "Класс C",
        "D": "Класс D",
        "E": "Класс E",
    },
    parameter_labels={
        "spacing": ("Шаг размещения", "м"),
        "margin": ("Отступ от границы", "м"),
        "max_distance": ("Максимальная проверяемая дистанция", "м"),
        "min_per_floor": ("Минимум на этаж", "шт."),
        "max_primitives": ("Максимум примитивов", "шт."),
    },
    table_headers={
        "source": ("Параметр", "Значение"),
        "rooms": ("Помещение", "ID", "Категория", "Назначение", "Класс пожара", "Площадь, м²"),
        "coverage": ("Показатель", "Значение"),
        "room_coverage": (
            "Помещение", "Точек требуется", "Покрыто", "Не покрыто", "Занято/исключено",
            "Макс. проверенная дистанция, м",
        ),
        "devices": (
            "Позиция", "Помещение", "Тип / ранг / профиль / происхождение",
            "Координаты X, Y, м", "Предел, м", "Макс. проверенная дистанция, м",
            "Подтверждена", "Покрыто точек", "Ограничения",
        ),
        "routes": (
            "Маршрут", "Помещение", "Позиция", "Длина, м", "Сегментов",
            "Сумма сегментов, м", "Макс. сегмент, м",
        ),
        "route_segments": ("№", "X1, м", "Y1, м", "X2, м", "Y2, м", "Длина, м"),
        "objects": ("Тип объекта", "Количество"),
    },
    profile_types={"extinguisher": "огнетушитель"},
    status_labels={
        "verified": "проверено",
        "sample_coverage": "выборочное покрытие контрольных точек",
        "no_whole_area": "покрытие всей площади не доказано",
        "no_normative": "нормативное соответствие не подтверждено",
        "confirmed": "подтверждено",
        "not_confirmed": "не подтверждено",
        "experimental": "экспериментальный",
    },
    legend=(
        "Исходный план",
        "Проверенные сегменты маршрутов",
        "Критический маршрут",
        "Позиции ОТ-N (экспериментально)",
    ),
    diagram_unavailable="Графическая схема недоступна: исходный preview отсутствует или не содержит области.",
    diagram_truncated="Часть примитивов/сегментов не показана на схеме из-за ограничения отображения; полные данные сохранены в JSON.",
    route_segments_limit=200,
    diagram_segment_limit=5000,
    page_width_mm=210.0,
    page_height_mm=297.0,
    margin_left_mm=20.0,
    margin_right_mm=20.0,
    margin_top_mm=22.0,
    margin_bottom_mm=48.0,
    title_block_height_mm=34.0,
)

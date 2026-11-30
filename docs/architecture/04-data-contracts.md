# 04 — Внутренняя модель здания и контракты

## Принцип

Исходный файл, CAD-примитивы, предположения и подтверждённые факты — разные сущности. Модель всегда имеет версию схемы и ссылку на неизменный оригинал.

## Основные структуры

- Project: id, owner, source hashes, floors, versions.
- CadSource: sha256, format, layouts, units, dependencies, import diagnostics.
- Floor: id, metric CRS/units, scale verification, boundaries, model_status.
- Room: id, polygon_m, area_m2, origin_ref, fire_classes, category, purpose, aupt, review_state.
- Door: id, geometry, room_from, room_to, traversable, review_state.
- Obstacle: polygon/segment, physical classification, confidence.
- RouteEdge: from/to, length_m, traversability, restrictions, evidence_ref.
- RuleBundle: version, effective dates, source citation, approved_by, content_hash.
- ExtinguisherCatalogItem: certified model identifiers, extinguishing ranks, type, constraints.
- Placement: device type, point, mounting constraints, protected set, decision_trace.
- CalculationRun: model_revision, rule_bundle_hash, catalogue_version, solver_params, results, warnings.

## Пример упрощённого JSON

См. [пример модели](../../examples/building-model.example.json). Координаты в метрах; все сомнительные входы имеют review_state, а не неявный bool «готово».

## Состояния

IMPORTED → CANDIDATES → REVIEW_REQUIRED → CONFIRMED → CALCULABLE. Переход в CALCULABLE запрещён при неизвестных единицах, недостающих обязательных атрибутах или неподтверждённых доступных маршрутах. Ручная правка порождает новую ревизию и инвалидирует зависящие расчёты.

## Соглашение о координатах

Единственный внутренний метрический формат; сохраняется матрица преобразования из исходного CAD и обратное отображение для экспорта. Не использовать округление координат при восстановлении связей без фиксированного допуска и теста.

## Договор API

Ошибки типизированы: INVALID_INPUT, SCALE_UNCERTAIN, GEOMETRY_AMBIGUOUS, TOPOLOGY_INCOMPLETE, RULESET_UNVERIFIED, PLACEMENT_INVALID. Ответ содержит issue_id, message, related_object_ids, stage и рекомендацию по исправлению.

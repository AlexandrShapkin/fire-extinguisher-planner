# 16 — Общий контракт сырой геометрии

**Статус:** спецификация следующей волны, выведенная из реализованного слоя импорта (главы 14–15); ещё не реализована. Из этого контракта не следуют выводы о помещениях, масштабе или нормативном соответствии.

## Зачем общий контракт

DWG/DXF проходят через ODA+ezdxf, а PDF — через pdfplumber. Оба пути обязаны выдавать один сопоставимый набор примитивов. Ни один адаптер не передаёт дальше `Drawing` или `pdfplumber.Page`. Формат источника остаётся видимым в provenance, как и лист, объект, способ извлечения и цепочка преобразований.

## SourceId и Provenance

Контракт идентичности и происхождения:

```text
SourceId(format: SourceFormat, sha256: str, sheet_ref: str)
Provenance(source_format: SourceFormat, source_sha256: str, sheet_ref: str,
           entity_ref: str | None, layer: str | None,
           transform_chain: tuple[Transform, ...], extraction_method: str,
           confidence: Confidence)
Confidence: EXACT | DERIVED | APPROXIMATED
```

`entity_ref` — handle DXF либо идентификатор PDF-объекта/страницы. `extraction_method` называет путь к коду и его версию. `confidence` не повышается молча. Provenance обязателен у каждого примитива; примитив без provenance отвергается при конструировании.

## Примитивы

Это tagged set frozen-типов, и каждый тип несёт `provenance`:

```text
RawSegment(start, end, provenance)
RawPolyline(points, closed, provenance)
RawArc(center, radius, start_angle_deg, end_angle_deg, provenance)
RawCircle(center, radius, provenance)
RawFlattenedCurve(points, flattening_tolerance, provenance)
RawBoundaryLoop(points, is_outer, provenance)
RawTextAnchor(bbox, text, provenance)
RawImageRef(bbox, image_ref, provenance)
ExtractionResult(primitives: tuple[RawPrimitive,...],
                 omissions: tuple[Omission,...],
                 diagnostics: tuple[Diagnostic,...])
Omission(dxftype_or_pdf_kind, count, reason)
```

`RawFlattenedCurve` всегда хранит допуск уплощения. Штриховка или заполненная стена — не линия; она представляется `RawBoundaryLoop` и не должна быть превращена в линейную стену без отдельного правила.

Для результата реконструкции используется `RoomReconstructionResult(rooms: tuple[RoomCandidate, ...], unresolved_loops: tuple[tuple[tuple[float,float], ...], ...])`; незамкнутые loops не входят в `rooms`.

## Transform

`Transform(m11, m12, m21, m22, tx, ty)` — аффинное преобразование с `apply(point)`, `compose(other)` и `determinant`. Коэффициенты должны быть конечными, determinant не равен нулю. Порядок композиции фиксирован: `a.compose(b)` сначала применяет `b`, затем `a`. Отражение записывается в provenance, как и соглашение об оси Y для каждого источника. Неявное snapping запрещено.

## Инварианты

1. Метрическое преобразование запрещено до `ScaleResolution.state == CONFIRMED`.
2. Координаты остаются в единицах источника.
3. Каждый примитив воспроизводим из `SourceId`, extraction method и версии кода.
4. Неподдержанный контент становится `Omission`, а не молча отбрасывается.
5. Выдуманная геометрия (замыкание зазоров, snapping, слияние) требует записанного допуска и состояния review `proposed`.
6. Дедупликация между разными `source_sha256` запрещена.
7. Нефинитные координаты отвергаются.
8. Порядок примитивов и diagnostics детерминирован.
9. Layout или page не являются этажом.
10. Успешный parse не доказывает геометрическую точность.

## Порядок следующей волны

| Задача | Зависимости | Назначение | Независимый ожидаемый результат |
|---|---|---|---|
| RAW-01-001 | CAD-03-013, PDF-01-006 | Типы сырых примитивов и provenance | Два ручных примитива дают точную JSON-структуру; невалидные значения отвергаются. |
| RAW-01-002 | RAW-01-001, CAD-03-013 | Выбор области плана и этажа | Много-плановый лист даёт две предложенные области, а пустая область — ни одной. |
| RAW-01-003 | RAW-01-001 | Нормализация координат и порядок transforms | Ручной пример композиции и identity дают ожидаемые координаты и идемпотентность. |
| RAW-01-004 | RAW-01-001 | Извлечение CAD-примитивов DXF | Синтетический DXF даёт точные counts/coordinates, а proxy становится omission. |
| RAW-01-005 | RAW-01-001, RAW-01-004 | Разворачивание INSERT | Ручной rotated+scaled+translated блок совпадает с вычисленными координатами; цикл фиксируется как omission. |
| RAW-01-006 | RAW-01-001, PDF-01-006 | Пути PDF в общий контракт | Синтетический vector PDF даёт точные counts, tolerance кривой записан, область вне страницы отвергнута. |
| RAW-01-007 | RAW-01-004, RAW-01-005, RAW-01-006 | Фикстуры геометрической верности | Аналитические случаи проходят с относительным допуском 1e-9, а неверный transform проваливается. |
| GEO-01-001 | RAW-01-004, RAW-01-005, RAW-01-007 | Кандидаты стен | Два коллинеарных отрезка с допустимым gap сливаются, настоящий gap остаётся разделённым. |
| GEO-02-001 | GEO-01-001 | Кандидаты дверей и проёмов | Gap в диапазоне становится proposed-кандидатом, но имя блока без геометрии не подтверждает дверь. |
| GEO-01-002 | GEO-01-001, GEO-02-001, CAD-01-004 | Реконструкция помещений | Замкнутый прямоугольник даёт одну комнату, открытый контур — unresolved loop без комнаты. |

## Что запрещено в этой волне

- OCR/CV/ML в обязательном пути.
- Преобразование raster-to-vector.
- Комнаты без замкнутых границ.
- Площади или расстояния без `CONFIRMED` scale.
- Предположение, что блок с именем `door` или `дверь` является дверью.
- Фабрикация стен только по именам слоёв.

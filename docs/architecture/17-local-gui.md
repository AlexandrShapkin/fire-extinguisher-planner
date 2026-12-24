# Локальный GUI (UI-01 / DIST-01)

GUI запускается только на loopback командой `python -m fire_planner.local.launcher`. Встроенные русские HTML/CSS/JS и SVG не обращаются к сети. Записи требуют per-launch nonce и допустимый Origin. Состояние является черновиком до явного подтверждения источника, двухточечного масштаба и manual-trace-v1 digest.

Каждая новая ревизия исходника, изменение геометрии, атрибутов или настроек сбрасывает результат. Результат experimental содержит fingerprint, позиции, проверенные маршруты, sampled uncovered regions и ограничения; он не является нормативным заключением. Исходные байты PDF/DXF сохраняются по SHA-256, а координаты preview обратимо переводятся из рабочей области SVG в указанный frame выбранной области. Загрузка другой ревизии сбрасывает геометрию и масштаб. DWG не поддержан.

Оператор явно сохраняет исследовательский профиль 1A (класс A, 30 м), вводит проверяющего и область проверки, отмечает каждый объект. Сервер сохраняет сериализованный manual-trace-v1 и привязанное к его байтам подтверждение. При наличии совместимого CLI отдельный процесс `place` получает путь к исходнику, `--trace`, `--trace-review`, `--attributes-json`, `--profile-json`. Тайм-аут — 30 с. Без модуля трассировки расчёт и все три формата экспорта блокируются. Только успешный отчёт с независимой проверкой, совпадающими SHA-256 источника и трассы и пустым списком непокрытых областей допускает экспорт. SVG показывает позиции в метрах; его metadata, HTML и JSON содержат один и тот же результат. Это не доказательство покрытия всей площади.

Для PDF подложкой редактора и отчёта служит отрисованная выбранная область страницы. Извлечённые векторы могут включать отсечённое содержимое: их диагностический слой по умолчанию выключен, не участвует в привязке и не экспортируется. Для DXF отображаются исходные контуры и текстовые метки. Область задаётся целиком в координатах страницы PDF или modelspace DXF; пустые поля означают весь источник, ноль является координатой. Точки вне области отклоняются до привязки.

Инвентаризация PDF, разбор и растеризация выполняются внутри одного процесса preview с общим предельным временем 45 с, в том числе в Windows-сборке. Перед публикацией проверяются размер ответа, SHA-256, формат, страница, область, система координат и ограничения вложенных данных. После изменения снимка редактор получает данные выбранного объекта заново по ID; повторная калибровка требует нового подтверждения проходимости.

Проверка совместимости с предварительным деревом `7645295c` не включает импортёр в поставку GUI. В окружении с Playwright/Chromium проверка воспроизводится без изменения рабочих деревьев:

```sh
overlay=$(mktemp -d /tmp/opencode/placement-overlay-XXXXXX)
git archive 7645295c src/fire_planner | tar -x -C "$overlay"
cp -r src/fire_planner/local "$overlay/src/fire_planner/"
mkdir -p "$overlay/tests"; cp -r tests/gui "$overlay/tests/"
PYTHONPATH="$overlay/src" python -m pytest -q "$overlay/tests/gui"
```

## Route evidence display 2026-12-16

HTML/SVG exports and the local GUI result overlay consume verifier witness
routes (`evidence.regions[].samples[].witness.checked_segments`) rather than
optimizer state or same-room route filters. Displayed routes and metrics
therefore match independently checked cross-room portal paths and the
maximum checked qualifying distance/critical route; aggregate segment sums
are not used as coverage metrics. HTML room names resolve canonical
`room:<editor-id>` IDs to confirmed editor labels when the verified ID
matches, without replacing a matched room by an unconfirmed fallback.

## Precision editor and polygonal obstacles 2026-12-16 (UI-01-008)

The editor stores explicit **source-native** geometry independent of SVG
rendering. For a preview region `{x,y,w,h}` (source bbox
`[x, y, x+w, y+h]`, PDF `pdf-page-y-up` / DXF `dxf-modelspace-native`):

- room: `{points: [[x,y],...], holes: [[[...]]], coordinate_frame: "source-native"}`;
- wall/door: `{x1,y1,x2,y2, coordinate_frame: "source-native"}`;
- obstacle rectangle: `{x,y,w,h, shape: "rectangle", coordinate_frame: "source-native"}`;
- obstacle polygon: `{points: [[x,y],...], holes: [], shape: "polygon", coordinate_frame: "source-native"}`;
- confirmed scale: `{x1,y1,x2,y2, distance, attested: true, coordinate_frame: "source-native"}`.

Coordinates are validated inside the selected source region and stored as
finite simple positive-area polygons (3–1024 vertices) with hole containment;
self-intersections/duplicate vertices fail closed with HTTP 422. Old saved
projects lacking `coordinate_frame` are migrated deterministically from the
fitted 1000×600 viewport to source-native coordinates on load, including
legacy rectangle obstacles and calibration endpoints. Manual-trace obstacle
schema retains rectangular `bbox` and accepts closed polygonal `shell`/`points`;
building model, routing domain/detour, placement occupancy and independent
verifier consume the actual polygon loop (no bbox substitution).

The SVG viewport is only a display transform (fit 936×536 inside 1000×600).
Snapping is computed in source-native coordinates against trusted DXF source
vertices/edges/intersections (DXF only — PDF diagnostic vectors are never snap
targets) and user-marked vertices/edges/intersections; visible toggles,
screen-space indicator, and orthogonal drawing (toggle or Shift) are exposed.
Vertex handles move individual room/polygon-obstacle vertices; double-click on
an edge inserts a vertex; `Удалить вершину`/Delete removes it. Handles and
strokes are screen-space stable, source indices capped for large plans
(1200 segments / 3000 vertices / 260 intersection segments / 3000 intersection
points; visible ограничение indicator), and source rendering is cached.

Calibration endpoints, line, distance label and coordinates are visible;
selected objects show source-frame areas/edge lengths, and metric values are
shown only after confirmed scale with explicit `ед./ед.²` labels otherwise.
Selected device labels are short `ОТ-1`, `ОТ-2` consistently in GUI/SVG/HTML.
Technical JSON diagnostics remain collapsed behind a details control and PDF
page/region/diagnostic controls are hidden for DXF sources.

Geometry changes clear result/readiness/trace confirmation and invalidate
affected door attestations (adjacent room/wall/obstacle/scale changes) without
silently reapproving; attribute-only room edits with identical geometry keep
explicit door attestation. Stale exports fail with 409 until re-verified.

For the next report stage (OUT-01-006), consume the shared verified report/evidence
data model (`coverage-evidence-v1`, stable sample/room/device IDs, checked
routes, `report_id`/`evidence_id`) plus these source-native geometry
identities; do not derive report geometry from rendered SVG or optimizer
matrices. Limitations: no obstacle holes/spline editing, no PDF raster
snapping, no DOCX/PDF generation or review in this increment; independent
review remains pending.

## Engineering report DOCX/PDF 2026-12-16 (OUT-01-006)

The primary Russian engineering calculation report is now generated from the
same verified payload as HTML/JSON/SVG through one shared model:

- `fire_planner/reporting/model.py` strictly validates the verified result,
  report verification, evidence verification, `report_id`/`evidence_id`,
  snapshot fingerprint, source/trace SHA-256 and approval revision, confirmed
  scale, selected-device/evidence identity and positions, witness segment
  sums, maximum/critical-route consistency, coverage counts and source
  preview before building `ReportModel`. Room/obstacle areas are calculated
  from confirmed source-native geometry and the confirmed metric scale, never
  from SVG rendering or optimizer matrices. Unverified normative rules and
  missing attributes/areas remain explicitly labelled; no compliance
  conclusion or certified equipment specification is fabricated.
- `fire_planner/reporting/templates.py` holds reusable Russian section,
  table, methodology and layout text; object-specific values and IDs live
  only in `ReportModel`.
- `fire_planner/reporting/html.py` renders the existing HTML export from the
  same model plus the preserved source SVG. `_source_svg` keeps exact
  source/evidence identities (`data-fingerprint`, `data-source-sha256`,
  `data-report-id`, `data-evidence-id`) and JSON remains the full verified
  result payload.
- `fire_planner/reporting/docx.py` writes an editable OOXML `.docx` using only
  the Python standard library ZIP/XML writer and Pillow for measuring the
  embedded PNG: A4 portrait, page borders, header/footer title blocks with
  `PAGE`/`NUMPAGES` fields, title page, TOC field (`TOC ...`) with clickable
  bookmark fallback entries and `updateFields`, heading styles, real editable
  tables, escaped user content, embedded shared diagram, and no external
  relationships/resources or document protection. Output is deterministic and
  bounded by `MAX_REPORT_BYTES` (25 MB).
- `fire_planner/reporting/pdf.py` renders A4 print layout with ReportLab
  4.4.9 using a verified installed Cyrillic TrueType font (DejaVu Serif on
  this Linux environment; Times New Roman/Arial fallbacks on Windows). It
  draws a double page border, header strip and three-cell engineering title
  block, `Лист X из Y` numbering on every page, a real TOC with page numbers
  matching headings via `multiBuild`, escaped Cyrillic text/tables, the same
  embedded diagram, a bounded critical-route segment appendix (first 200
  segments with explicit remainder note), deterministic metadata and a 25 MB
  size/limit gate.
- `fire_planner/reporting/diagram.py` produces one deterministic PNG from the
  shared model: source preview raster/primitives, reviewed source-native room
  outlines, verified witness/critical route segments, `ОТ-N` positions and
  Cyrillic legend, with explicit caps (12 000 source primitives, 5 000 route
  segments) and a truncation note. No external resource is fetched and no
  project data is uploaded.
- `/api/export/docx` and `/api/export/pdf` are exposed alongside unchanged
  JSON/HTML/SVG links. Stale/unverified snapshots and provenance mismatches
  return 409; oversized output returns 413; missing ReportLab/font returns a
  fail-closed 503 without emitting a report.

### Dependencies, frozen packaging and licence boundary

No office suite is installed or assumed. The implementation adds no
`python-docx` dependency and bundles no font binaries. DOCX uses only stdlib
OOXML; PDF uses the already-installed `reportlab==4.4.9` (BSD licence), which
requires `pillow` (already installed 13.0.0, MIT-CMU/HPND, also a runtime
transitive dependency through `pdfplumber`). `templates.py` is Python code, so
no extra package-data hook is needed.

DIST-01-003 promoted `reportlab==4.4.9` into the runtime dependency set,
added `fire_planner.reporting` to the PyInstaller spec hidden imports, made
the Windows build reject `pyproject.toml`/`VERSION.txt` version mismatches,
and extended the smoke checks for the packaged version and frozen-browser
coverage of all five export formats (JSON, SVG, HTML, DOCX, PDF). The local
`scripts/collect_licenses.py` run emitted ReportLab 4.4.9 and Pillow 13.0.0
notices; a local Linux one-folder frozen build exported and verified all five
formats in Chromium. That is not Windows evidence: the Windows rebuild,
PSScriptAnalyzer gate, and clean-VM check remain `NOT_RUN` until the runner
builds the candidate. Fonts remain system-provided (Times New Roman/Arial on
Windows; DejaVu Serif on this Linux environment) and fail closed with an
explicit 503 if missing; ReportLab absence likewise fails closed. DOCX/HTML/SVG/JSON
remain distinct formats, with Pillow required for DOCX diagram embedding.
The generated editable DOCX was structurally inspected (OOXML/ZIP/tables/TOC
field/embedded PNG) but not opened in a real office application in this
environment; office visual/pagination/print-preview inspection remains an
explicit external blocker for acceptance.

### Empirically inspected and remaining acceptance

Focused unit tests actually built and inspected the DOCX ZIP/XML (all XML
parts parse, 14 editable tables, TOC field + bookmark hyperlinks, page
borders/title block fields, deterministic bytes, embedded colored PNG, no
external relationships/protection) and PDF with `pdfplumber`/`pypdfium2`
(8 A4 pages, border/title-block geometry, `Лист X из Y` on every page, TOC
entry page numbers verified against actual heading pages, extracted Cyrillic,
embedded diagram page with colored rendered pixels, numerical/evidence/ID
consistency with HTML/DOCX/PDF, escaping of user content, stale/tampered/
resource gates). Focused browser tests downloaded real DOCX/PDF/HTML/SVG/JSON
from a verified synthetic two-room plan and verified 409 after geometry
invalidation.

Not empirically inspected: opening the DOCX in Microsoft Word or LibreOffice
(Word must update the TOC field on open; `updateFields` is set and fallback
hyperlinks are present), Word pagination/line-wrap and print preview of the
DOCX, Windows/clean-VM frozen artifact with system Times New Roman/Arial,
office print dialog/paper output, and PDF/A or digital-signature compliance
(not claimed). These remain acceptance items for DIST-01-003.

## MVP v0.1.3 editor and acceptance regressions (2026-12-23)

The GUI editor supplies actual browser pointer and keyboard behavior verified
through integrated Playwright regressions:

- Noninteractive selected-object measurement overlays hide while any drawing
  tool is active, while the selected panel, fields and values remain unchanged.
- Rectangle obstacles accept the two opposite diagonal corners without
  orthogonal clamping; walls, doors, rooms and polygon obstacles keep explicit
  orthogonality relative to the previous point. Snapping and ortho toggles are
  verified together for rectangles and polygons.
- `Delete` removes an explicitly selected vertex first, otherwise the selected
  object; it is ignored in text/form controls and during active drawing.
- The mouse wheel zooms around the pointer, preserving an in-progress draft,
  active snapping, pan with the middle button, zoom buttons and `Вписать`.
- Readiness distinguishes unconfirmed portal traversability
  (`PORTAL_NOT_TRAVERSABLE`, portal reported not traversable), disconnected
  topology (`ROOMS_DISCONNECTED`), and input/snap/boundary causes with explicit
  corrective hints. Failure to attest passability never fabricates a
  traversable portal or model.
- A small room whose admissible area cannot yield sampled evidence blocks
  calculation explicitly (`REGION_SAMPLING_MISSING`) rather than guessing scale
  or emitting verified output.

Acceptance policy is recorded permanently in `AGENTS.md` and
`docs/operations.md`: real pointer/keyboard browser E2E with persisted geometry
and readable exports, baseline defect reproductions, complete synthetic PDF and
DXF workflows, exact versioned distributable acceptance in a clean environment,
explicit `NOT_RUN`/`BLOCKED` for missing evidence, and domain experts not used
as first-line testers.

## MVP v0.1.4: проёмы, адаптивная выборка и блокировки готовности (2026-12-24)

- В режиме двери ближайшее допустимое ребро помещения выбирается по фактическому расстоянию и не проигрывает более далёкой вершине или пересечению; концы проёма могут находиться в произвольных точках рёбер (не только в углах). В остальных режимах сохранено прежнее приоритетное поведение вершин.
- Редактор двери содержит явный выбор типа проёма: внутренний проём между двумя помещениями или наружный эвакуационный выход; тип выбирается до создания проёма и может быть изменён у выбранной двери. Сервер сохраняет `opening_kind` и явный `room_ids`, проверяет однозначность смежности и блокировку стеной/препятствием.
- `POST /api/readiness` до подтверждения снимка проверяет программное формирование кандидатов и контрольных точек тем же шагом, что и расчёт, и возвращает блокировки с названием помещения и фактической причиной; блокировка не позволяет подтвердить снимок и запустить расчёт. Контрольные точки не вводятся вручную.
- Синтетические браузерные регрессии с реальными событиями указателя/клавиатуры покрывают конкуренцию привязки и узкие двери на раздельных контурах, толщину стены и подтверждение проходимости, наружный выход без межкомнатной связи, малые/узкие/вогнутые/частично занятые помещения, калибровку по эталону, занятые контрольные точки и согласованность готовности с расчётом и читаемыми экспортами.
- Обязательная локальная приёмка на авторизованном приватном плане требует полного рабочего процесса с проверенным эталоном масштаба и доменными атрибутами, подтверждёнными по самому плану или владельцем. Если такие данные отсутствуют у плана, полный приватный процесс фиксируется как `BLOCKED`; импорт-тест не считается его заменой.

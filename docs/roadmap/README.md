# Дорожная карта разработки

**Правило:** требования → архитектурные контракты → зависимости задач → доказательство результата. Готовность нельзя приписывать по одному наличию Markdown или картинке интерфейса.

## Порядок

```mermaid
flowchart TD
  D0[D0: архитектура] --> A[A: новый каркас, фикстуры]
  A --> CAD[CAD: масштаб, блоки, XREF, DWG]
  CAD --> GEO[GEO: комнаты, двери, редактор]
  GEO --> MODEL[MOD: подтверждённая BuildingModel]
  MODEL --> NORMS[NORM: правила и каталог]
  MODEL --> PATH[PATH: маршруты]
  NORMS --> PLACE[PLACE: покрытие и оптимизация]
  PATH --> PLACE
  PLACE --> OUT[OUT: схемы и ведомости]
  A --> EXP[EXP: корпус и методика]
  OUT --> FINAL[EXP: итоговое сравнение]
  EXP --> FINAL
  EXP --> AI[AI: ML vs geometry]
  NORMS --> RAG[RAG: поиск первоисточников]
```

## Этапы и критерии окончания

| Этап | Задачи | Проверяемый результат |
|---|---|---|
| D0 — архитектура | D0-01 | Согласованное описание инвариантов, контрактов и DAG |
| A — новый каркас | A-01, A-02 | Рабочая локальная установка, тесты, синтетические CAD |
| CAD — загрузка разнородных чертежей | CAD-01..03 | DWG первым (CAD-03), затем единицы, блоки и XREF |
| GEO — подтверждённая геометрия | GEO-01..03 | Комнаты, двери, редактор, измеримые ошибки |
| MOD — семантическая модель | MOD-01 | Валидация входных атрибутов и ревизий |
| NORM — нормы и устройства | NORM-01..02 | Экспертно проверенный RuleBundle и реальные изделия |
| PATH/PLACE — расчёт маршрутов и размещение | PATH-01, PLACE-01..02 | Геометрически допустимые варианты и независимый валидатор |
| OUT — результаты | OUT-01 | Схема, ведомость, протокол с точными источниками |
| EXP — научное исследование | EXP-01..02 | Экспертные метки, воспроизводимое сравнение |
| AI/RAG — дополнительные исследования | AI-01, RAG-01 | Отдельные оценки, без влияния на нормативное ядро |

## Текущий статус

[D0-01] подготовка документации — DONE. [A-01] и [A-02] — DONE: новый Python-проект, CLI, CI и синтетические фикстуры. [CAD-03] — IN_PROGRESS: выполнены распознавание формата, хэширование и граница чтения DXF; впереди конвертер и инвентаризация. 8 атомарных задач DONE на основании [33 прошедших тестов](https://github.com/AlexandrShapkin/fire-extinguisher-planner/actions/runs/46377916262). Остальные работы ожидают зависимости.

## Как работать

Рабочие пакеты [tasks.json](tasks.json) задают цели. Агент выбирает конкретный READY-инкремент в [атомарной очереди](atomic/README.md) с заранее указанными интерфейсами, файлами и тестами. После фактической проверки статус меняется с evidence (команда, результат, commit, artifacts). Сборка документации и тесты кода — разные проверки. Следующее зависимое задание открывается только после приёмки его предпосылок.

См. [полные рабочие пакеты](work-packages.md) и [матрицу требований](traceability.md). Исследовательские данные — [протокол эксперимента](../research/experiment-protocol.md).

## Исполняемый приватный pipeline

Команды выполняются из корня репозитория; результаты кладутся только в
`data/private/derived/` (исходники остаются в `data/private/inputs/`):

```bash
.venv/bin/python -m fire_planner inspect data/private/inputs/plan.dxf --output-dir data/private/derived/inspect
.venv/bin/python -m fire_planner geometry data/private/inputs/plan.dxf --semantic-filter --svg data/private/derived/plan.svg
.venv/bin/python -m fire_planner model data/private/inputs/plan.dxf --review data/private/derived/review.json --attributes-json data/private/derived/attributes.json --metres-per-unit 0.001
.venv/bin/python -m fire_planner rules validate data/private/derived/bundle.json
.venv/bin/python -m fire_planner rules evaluate data/private/derived/bundle.json data/private/derived/attributes.json
.venv/bin/python -m fire_planner place data/private/inputs/plan.dxf --review data/private/derived/review.json --attributes-json data/private/derived/attributes.json --profile-json data/private/derived/profile.json --metres-per-unit 0.001 --svg data/private/derived/place.svg
```

Для автономной проверки используйте `python scripts/demo_pipeline.py`; он
создаёт синтетический DXF во временном каталоге и удаляет его после запуска.



## Ветка PDF

PDF-01 — параллельная подготовка диагностики PDF, PDF-02 — реконструкция исходных примитивов после реального корпуса. Обе ветки CAD и PDF должны сходиться до BuildingModel; отсутствие реальных PDF не блокирует дальнейшую CAD-разработку. См. [PDF-контракт](../architecture/15-pdf-import.md) и [атомарные задачи](atomic/README.md).


Текущее дополнение: четыре атомарные задачи PDF-01-001..004 выполнены, 50 тестов прошли. PDF-01-005 разблокирована, первичный аудит частичный; требуется завершить проверку. Всего 12 из 31 атомарной задачи DONE; дальнейший CAD-конвейер не блокируется PDF.


## Приоритет после получения нового корпуса

PDF-01-006 — ограниченный по времени worker; PDF-02-004 — сравнение backend на плотных страницах; REF-01 — сопоставление исходников, схем и исторических расчётов. 12 из 36 атомарных задач DONE. PDF-01-005 IN_PROGRESS. Реальные DWG ещё требуют конвертера. См. [аудит](../research/pdf-corpus.md), [референсы](../research/reference-cases.md).

## GUI slice
UI-01-001..006 and DIST-01-001..002 are tracked as the local loopback slice. The first increment implements launcher, lifecycle, immutable source digest, draft editor, calibration, readiness and exports; manual verified execution remains an explicit integration boundary.

## MVP v0.1.2 — pre-review acceptance status (2026-12-16)

Pre-review candidate metadata is version `0.1.2`; runtime licensing includes
ReportLab 4.4.9 and Pillow notices, and the portable Windows workflow is wired
for the versioned artifact and frozen Chromium acceptance of all five export
formats (JSON, SVG, HTML, DOCX, PDF) plus the editor workflow. Local evidence:
**585 tests passed** (1 third-party Starlette deprecation warning) in Python
3.12.14 with real Chromium 134, including synthetic editor/obstacle/export
coverage and operator-supplied private PDF/DXF browser acceptance with
verified digests; actual synthetic DOCX/PDF were generated and all eight
rendered PDF pages were visually inspected (borders, title block, page
numbers, TOC links, tables, diagram, readable Cyrillic, consistent numbers and
evidence IDs). Local Linux frozen PyInstaller one-folder build exported all
five formats in browser tests. `scripts/release_security_check.py` and docs/
atomic checks passed locally.

Honest remaining gates: `PLACE-02-004`, `OUT-01-005`, `UI-01-007`,
`UI-01-008`, `OUT-01-006`, `DIST-01-002` and `DIST-01-003` remain
`IN_PROGRESS`, not `DONE`. Independent review is `NOT_RUN` (Architect to
dispatch Evaluator; stop before commit/push/main/release). DOCX opening and
visual pagination/print preview in a real office application are `NOT_RUN`
because no local office application is installed and system package
installation is prohibited (exact external blocker); only OOXML/ZIP structural
inspection was done. Windows runner build, PSScriptAnalyzer, frozen Windows
artifact and clean-VM acceptance are `NOT_RUN` until the candidate is pushed;
Linux frozen results are not substituted. Real DWG conversion and private
architectural-plan benchmark remain `BLOCKED`/`NOT_RUN` at the ODA converter.

## MVP v0.1.3 — stabilization status (2026-12-23)

Candidate metadata is version `0.1.3` (`pyproject.toml`,
`packaging/windows/VERSION.txt`, session `gui-v0.1.3`), with permanent
acceptance rules in `AGENTS.md`, `docs/operations.md` and
`docs/security-release.md`. Atomic additions: `UI-01-009` (IN_PROGRESS, defect
stabilization and browser regressions) and `DIST-01-004` (BLOCKED, exact
distributable and acceptance gate). All existing v0.1.2 roadmap statuses are
preserved rather than rewritten retroactively.

Local evidence: detached v0.1.2 `bd46e3c` failed all six new defect tests,
with attribution nuance — A/C/D/E are true behavioral reproductions, while B
improves readiness cause/diagnosis (not proof baseline fabricated a portal or
that the field-rejection failure has one confirmed cause) and F improves the
small-area diagnostic reason (baseline already blocked; no proven wrong-scale
defect). The full local suite is **590 passed, 2 skipped** (operator private
PDF/DXF env inputs absent) with 1 third-party Starlette warning, including
**14 passed / 2 skipped** actual pointer/keyboard Chromium browser tests for
synthetic PDF and DXF complete workflows, readable HTML/SVG/JSON/DOCX/PDF
exports and stale invalidation. `check_docs.py`, `check_atomic_tasks.py` (100
atomic tasks), `release_security_check.py`, `node --check` and `git diff
--check` pass locally. An actual 8-page synthetic PDF and an actual DOCX
rendered through LibreOffice headless to 8 A4 pages were visually inspected
(Cyrillic, borders/title block, page numbering, TOC, diagram, route table and
consistent numbers/IDs); Word-specific TOC update and print dialog remain
`NOT_RUN`. Independent Evaluator static code review: **PASS** (source/tests
static inspection only; no literal git diff and no independent baseline/suite
rerun).

Local continuation evidence: the existing private acceptance tests ran locally
with owner-provided PDF/DXF fixtures and their SHA-256 input contracts (**2
passed**), with evidence kept outside Git/CI and no private contents/digests
disclosed. Frozen-runtime proof asserts `runtime: frozen` and packaged version
from `/api/session` with `FIRE_PLANNER_FROZEN_EXE` required in release mode;
local source runs report `runtime: source`.

CI-first candidate push to `task/mvp-v0.1.3` was performed for acceptance.
Implementation commit `7d01f5b` passed Actions: Python tests (590 passed, 3
skipped in 93.27 s), Documentation integrity (links/atomic PASS) and Windows
portable package (supplementary-security PASS; native build/PSScriptAnalyzer
PASS with versioned ZIP/SHA upload; smoke PASS verifying exact archive/checksum,
frozen-runtime proof and 15 passed / 2 deselected browser acceptance on the
extracted frozen archive). The final documentation-only evidence commit must
pass the same required workflows on its final SHA before merge/publish. Merge to
`main` (prefer fast-forward), tag and prerelease use the exact accepted commit
and exact Windows ZIP/SHA-256 from the final successful run after verifying
downloadable bytes, without rebuild/repack. External acceptance items that
remain `NOT_RUN` (MS Word-specific TOC/print preview) are explicit; no task is
marked `DONE` absent completed dependencies, and candidate push does not itself
authorize an unaccepted main merge/tag/publication.

## MVP v0.1.4 — openings, adaptive sampling and readiness (2026-12-24)

Candidate metadata is version `0.1.4` (`pyproject.toml`,
`packaging/windows/VERSION.txt`, session `gui-v0.1.4`) with new atomic tasks
`UI-01-010` (IN_PROGRESS) and `DIST-01-005` (BLOCKED). Existing v0.1.3 roadmap
statuses are preserved.

Local baseline reproduction: 11/13 new focused unit regressions failed on
baseline `beca318` (separated-contour routing, wall blocking, adaptive
sampling, editor internal/external openings, pre-snapshot readiness sampling
blockers, occupied-room blocker, scale preflight); the new real-Chromium
separated-contour regression also failed on baseline at door save with HTTP 422
because a farther obstacle vertex beat the closer room edge. After fixes,
focused unit modules passed (177 passed), the new unit regression file passed
(15 passed), docs/atomic checks passed locally, and focused Chromium workflows
passed for separated contours with an internal opening plus explicit external
exit, small/narrow/concave/partially obstructed adaptive sampling with readable
JSON/HTML/DOCX/PDF exports, and pre-snapshot readiness blockers. No normative
rules changed.

CI-first candidate push to `task/mvp-v0.1.4` was performed for acceptance.
Implementation/test commit `981c75e` passed Actions: Python tests (609 passed,
3 skipped), Documentation integrity (links/atomic PASS) and Windows portable
package (supplementary-security, PSScriptAnalyzer build, exact artifact
SHA-256 verification and **19 passed, 2 deselected** browser acceptance on the
extracted frozen ZIP; downloaded `fire-planner-windows-x64-v0.1.4.zip` matched
its `.sha256` sidecar `9a3d819392cd12bd6dfce9fab2007bf54317d505b0340ab392d8f5ffc8a94748`).
A documentation-only evidence follow-up must pass the same required workflows
on its final SHA before merge/publish.

Mandatory complete local private-plan browser acceptance is **BLOCKED** pending
verified scale/domain inputs grounded in the authorized plan (the plan exposes
no verified scale reference and no room purpose/fire-class attributes; no
import-only test is substituted; only the existing SHA-256-bound import smoke
was run locally and is not counted as release acceptance). Merge to `main`
(prefer fast-forward), tag and prerelease remain gated on complete private
workflow PASS and independent Evaluator review; no merge/tag/publication was
performed.

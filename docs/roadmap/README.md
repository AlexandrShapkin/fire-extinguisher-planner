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

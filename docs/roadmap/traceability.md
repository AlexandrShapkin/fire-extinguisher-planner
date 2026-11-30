# Трассировка требований и этапов

Матрица связывает требования, архитектурные главы, задачи и ожидаемое доказательство, **не подтверждая факт выполнения**.

| Требования | Архитектура | Задачи | Доказательство |
|---|---|---|---|
| F-CAD-01..04 | [CAD](../architecture/02-cad-import.md) | CAD-01, CAD-02, CAD-03 | Геометрические CAD-фикстуры и диагностика |
| F-GEO-01..02 | [Geometry](../architecture/03-geometry.md) | GEO-01, GEO-02, GEO-03 | Экспертная разметка, IoU, accuracy дверей |
| F-MOD-01 | [Contracts](../architecture/04-data-contracts.md) | MOD-01 | Schema validation и запреты переходов |
| F-NORM-01..02 | [Norms](../architecture/05-normative-engine.md) | NORM-01, NORM-02 | Экспертные cases, rule trace |
| F-PATH-01, F-PLACE-01..02 | [Routes](../architecture/06-routing-placement.md) | PATH-01, PLACE-01, PLACE-02 | Матрица покрытия и независимый валидатор |
| F-OUT-01 | [Storage/API](../architecture/08-storage-api.md) | OUT-01 | Воспроизводимый отчёт |
| F-AI-01, F-RAG-01 | [AI/RAG](../architecture/07-intelligent-modules.md) | AI-01, RAG-01 | Измеренные metrics и независимый baseline |
| Качество эксперимента | [Verification](../architecture/11-verification.md) | EXP-01, EXP-02 | Замороженный корпус и сырые результаты |

Полный перечень требований: [requirements](../requirements/README.md). Полная структура задач: [tasks.json](tasks.json).

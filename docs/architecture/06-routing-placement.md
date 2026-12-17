# 06 — Маршруты и оптимизация размещения

## Цель

Построить проверяемую схему переносных огнетушителей с учётом реальной достижимости через проходы и нормативных ограничений. Минимальное геометрическое расстояние по прямой не равно длине доступного пути.

## Граф

Вершины: точки проходов, двери, повороты коридоров, кандидатные места установки и точки проверки защищаемых областей. Рёбра: только подтверждённые проходимые участки, вес — длина в метрах. Несоединённая дверь не создаёт связь автоматически. При пожарных преградах и ограничениях учитывается применимое правило.

## Покрытие

Определить защищаемые области и подходящую дискретизацию для проверки. Матрица `cover[risk_point, candidate, device_profile]` истинна лишь при допустимом устройстве, пути, расстоянии и остальных ограничениях. Проверить устойчивость к плотности дискретизации, особенно в углах и удалённых зонах.

## Размещение

Исходный baseline: жадное покрытие. Улучшение: MILP/set cover с ограничениями по минимальному числу, категориям, допустимым точкам и профилям устройств. Не считать оптимальным решение жадного алгоритма. Целевая функция: число позиций и эксплуатационные ограничения с явно документированными весами.

## Независимый валидатор

Не использует внутренние флаги оптимизатора: заново рассчитывает пути, проверяет все контрольные зоны, профили, расстояния, минимум и запреты установки. Любое нарушение выводится с координатой, требованием и причиной. Нет подтверждённого покрытия — нет статуса compliant.

## Протокол результатов

PlacementRun: версия BuildingModel, hash RuleBundle, версия каталога, решатель, seed/параметры, координаты позиций, матрица покрытия, непройденные ограничения, трасса объяснения. Неизвестные маршруты блокируют расчёт.

## Тесты

Две комнаты через коридор; запертая/отсутствующая дверь; недоступная зона за стеной; тупиковый коридор; лестница/этажный переход вне MVP; 20 м по пути против 5 м через стену; искусственно неверные результаты оптимизатора, отвергнутые независимым валидатором.
## Audit 2026-12-02

- Intra-room detours are modelled by a visibility graph over obstacle vertices within a single room.
- Cross-room routes still pass only through confirmed portals; each room leg remains independently segment-validated.

## Route evidence audit 2026-12-16

- The independent verifier emits `coverage-evidence-v1` together with its
  issues: per-region counts (`required`, `covered`, `uncovered`, `occupied`,
  missing/all-occupied states), stable sample IDs and coordinates, and one
  deterministic qualifying witness per covered required sample. Witness
  evidence contains the selected candidate ID, selected room, metric length,
  and ordered checked segments, including confirmed cross-room portal routes.
- Uncovered required samples retain machine reasons (`OVER_LIMIT`,
  `UNREACHABLE`, `INADMISSIBILITY`) and closest checked length where one was
  observed; missing/all-occupied regions carry explicit evidence flags. The
  verifier never consumes optimizer coverage matrices or coverage flags.
- Report JSON derives `routes`, coverage counts, `evidence_id`, and
  `report_id` from that evidence. HTML/SVG/local GUI routes use the same
  witnesses; displayed metric is the critical route / maximum checked
  qualifying distance, not an aggregate sum of segments.
- `EvidenceLimits(max_samples=2000, max_segments=20000,
  max_output_bytes=4000000)` fails closed with typed `EVIDENCE_LIMIT` when
  proof or output cannot fit; obligations are never silently dropped or
  truncated. Failed verification remains non-exportable.

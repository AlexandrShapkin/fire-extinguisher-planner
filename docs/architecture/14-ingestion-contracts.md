# 14 — Контракты первой волны: импорт и диагностика

**Статус:** выбранные контракты первого инкремента; не код. Приняты для новой реализации. Остальные типы модели здания из главы 04 остаются проектными до анализа конвертированных DWG. Не создавать общий framework, repository pattern, абстрактные фабрики и десятки пустых классов.

## Граница пакета

`src/fire_planner/`: Python 3.12, обычные функции и frozen dataclasses, pathlib, enum, hashlib, JSON, ezdxf. Тесты pytest. Core не зависит от FastAPI или файлов конвертера. CAD-адаптеры зависят от ezdxf, их результаты — стандартные типы. Одна CLI-точка композиции; отдельные папки по функциональности только когда есть код. Никакого глобального состояния. Модули-агрегаторы и __init__ без бизнес-логики.

## Типы и контракты

- `SourceFormat(StrEnum)`: DWG="dwg", DXF="dxf", PDF="pdf", UNKNOWN="unknown". Расширение — только подсказка.
- `SourceFingerprint(frozen)`: sha256: str (64 lowercase hex), size_bytes: int ≥0. Не хранит персональный путь.
- `SourceProbe(frozen)`: format: SourceFormat, dwg_signature: str|None, fingerprint: SourceFingerprint. Для DXF окончательная валидация — парсер. Невалидный заголовок не становится DWG по расширению.
- `Diagnostic(frozen)`: code: str, severity: Severity (INFO/WARNING/BLOCKING), message: str, entity_refs: tuple[str,...] = (). Код стабилен; текст локализуем. Не включать полный путь/секреты в публичные результаты.
- `CadFailure(Exception)`: code: str, message: str; операционные ошибки типизированы, не скрываются. Код возврата CLI: 0 успех объявленной стадии, 2 неполный/неопределённый результат, 1 ошибка ввода/исполнения. PASS этапа импорта не равно PASS геометрии.
- `ConversionResult(frozen)`: output_path: Path, converter_version: str, source_fingerprint: SourceFingerprint, output_fingerprint: SourceFingerprint, diagnostics: tuple[Diagnostic,...]. Результат создаётся только после подтверждения существования и читаемости выходного DXF; визуальная верность отдельно.
- `DwgConverter(Protocol)`: `convert(source: Path, output_dir: Path, *, timeout_s: float) -> ConversionResult`. Один реально нужный seam для фальшивого конвертера в тестах и потенциальной замены ODA. Не сохранять источник поверх себя.
- `CadInventory(frozen)`: dxf_version: str, insunits: int|None, layouts: tuple[LayoutSummary,...], layers: tuple[LayerSummary,...], block_refs: tuple[BlockSummary,...], diagnostics: tuple[Diagnostic,...]. Это инвентаризация, не метрическая модель. Summary содержат только устойчивые метаданные: LayoutSummary(name, entity_count, type_counts, viewport_count); LayerSummary(name, entity_count, is_off, is_frozen); BlockSummary(name, insert_count, is_xref, external_ref: str|None). type_counts — отсортированный tuple[tuple[str,int],...].
- `ScaleEvidence(frozen)`: source_ref: str, drawing_length: float, actual_length_m: float, origin: str, verified: bool; только конечные положительные длины. k = actual_length_m/drawing_length.
- `ScaleResolution(frozen)`: state: ScaleState (UNKNOWN/HINT/CONFLICT/CONFIRMED), metres_per_unit: float|None, evidence: tuple[ScaleEvidence,...], diagnostics: tuple[Diagnostic,...]. Только CONFIRMED разрешает метрические операции; HINT может содержать коэффициент, но не разрешает их. UNKNOWN/CONFLICT не имеют коэффициента. Политика: подтверждённое ручное свидетельство или согласованные независимые проверенные размерные свидетельства; несогласованный непроверенный заголовок требует явного разрешения конфликта. Допуск относительный, конфигурируемый, не норматив.

## Реализация адаптеров

ODA — внешняя зависимость, не pip-библиотека; использовать документированный CLI/ezdxf odafc, с изолированной временной входной папкой, содержащей только копию одного DWG, и отдельной выходной папкой. Не выполнять shell string; передавать список аргументов, лимит и таймаут, фиксировать версию, валидировать выход ezdxf. Проверить команду на реальной установленной версии, а не угадывать аргументы. Тесты через поддельный исполняемый процесс не заменяют проверку настоящего DWG. Отдельно проверить условия лицензии перед распространением конвертера; установщик не коммитить.

`read_dxf(path) -> Drawing` — единственная граница чтения ezdxf; не вызывает конвертер и не модифицирует файл. Inventory строится по прочитанному Drawing, сортирует все записи детерминированно; состояние слоёв не отбрасывает скрытые объекты, только описывает.

## Последовательность

Fingerprint → probe → validation/reader → optional conversion → inventory → local corpus audit → scale evidence/resolution. Нормализация координат и восстановление геометрии открываются следующей волной после проверки корпуса. Не замораживать подписи сущностей для полигонов, дверей и layout selection до анализа реальных примеров. CLI первой волны имеет команды `probe` и `inspect`; выход JSON и явные ошибки. Никаких нормативных выводов.


## Расширение входов: PDF

PDF использует независимый адаптер и существующий контракт fingerprint/probe. См. [контракты PDF](15-pdf-import.md); общая метрическая модель не зависит от формата.

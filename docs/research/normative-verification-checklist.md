# Нормативная проверка: чеклист до утверждения

Статус: **UNAPPROVED / NOT_RUN**. Это не юридическая проверка, не разрешение
на применение и не одобрение эксперта. Кандидатные значения ниже нельзя
подключать к `RuleBundle`.

## Обязательные поля

| Поле | Что записать |
|---|---|
| `source_citation` | URL/документ, редакция, страница или пункт |
| `clause` | точный проверяемый пункт/таблица |
| `effective_from` / `effective_until` | даты действия, если установлены |
| `candidate_value` / `unit` | значение и единица исходной системы |
| `uncertainty` | неизвестные область, округление, тип или применимость |
| `verification_status` | `NOT_RUN`, `CONFLICT` или `VERIFIED` после независимой проверки |
| `approval_status` / `approved_by` / `approved_at` | до решения эксперта: `UNAPPROVED`, пусто, пусто |

## Кандидатные записи

| candidate_value | source_citation / clause | effective dates | uncertainty | approval |
|---|---|---|---|---|
| ППР №1479, раздел XIX, пп. 395–409 | [ППР №1479](https://www.consultant.ru/document/cons_doc_LAW_363263/70db7cb621f41fb60b3a4e26124e21de759934cb/), редакция 03.02.2025 | требуется подтвердить редакцию и срок применимости | scope объекта и переходные положения не проверены | `NOT_RUN` / `UNAPPROVED` |
| Приложение 1: ранги | [Приложение 1](https://www.consultant.ru/document/cons_doc_LAW_363263/42a6113e8e435c167caaecfce04e1e53985c80c6/) | редакция и применимость к объекту не подтверждены | не универсальная площадь на один переносной огнетушитель | `NOT_RUN` / `UNAPPROVED` |
| Срок до 01.09.2028 включительно | [п. 2 постановления № 1479](https://www.consultant.ru/document/cons_doc_LAW_363263/92d969e26a4326c5d02fa79b8f9cf4994ee5633b/), [постановление № 1680](https://www.consultant.ru/document/cons_doc_LAW_550919/) | срок ППР №1479 действует до 01.09.2028 включительно; №1680 от 05.12.2026 опубликовано 07.12.2026, вступило в силу 15.12.2026; в `EffectiveInterval` end=2028-09-02 | юридические реквизиты срока проверены 16.12.2026 по тексту и официальному опубликованию; нормативные значения и применимость к объекту не утверждены | `NOT_RUN` / `UNAPPROVED` (только реквизиты срока проверены) |
| СП 9.13130.2009 | [сообщение МЧС об отмене](https://sufps70.organizations.mchs.gov.ru/deyatelnost/napravleniya-deyatelnosti/profilakticheskaya-rabota-i-nadzornaya-deyatelnost/informirovanie/sp-9-13130-2009-tehnika-pozharnaya-ognetushiteli-trebovaniya-k-ekspluatacii-utratit-silu-s-1-marta-2025-goda), утрата силы с 01.03.2025 | не применять как действующее правило после 01.03.2025 | исторический источник; формулы не переносить в текущий bundle | `CONFLICT` / `UNAPPROVED` |

## Gate

До независимой проверки источника, пункта, дат, scope объекта и ограничений
размещения результат блокируется; `compliant` не допускается. Демо-профиль
предназначен только для воспроизводимой интеграционной проверки и не является
нормативным одобрением.

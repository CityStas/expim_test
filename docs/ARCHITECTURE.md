# Архитектура и структура данных (Задание 1)

Документ отвечает на Задание 1 ТЗ: сущности и связи, структура БД, поток «поступление → FIFO → продажа → проводки → отчётность», интеграция с Ozon/WB, расширяемость, обоснование решений. DDL — в [`app/db/schema.sql`](../app/db/schema.sql) (источник истины по схеме; документ ему соответствует).

---

## 1. Назначение и границы

EXPIM — модуль управленческой аналитики товарного бизнеса: товарный учёт (партии закупок, продажи, возвраты, расходы) + финансовая аналитика (выручка, FIFO-себестоимость, прибыль, маржинальность, остатки) по Ozon и Wildberries.

Прототип — **модульный монолит**: один процесс FastAPI, SQLite, статический фронтенд. Интеграции с площадками спроектированы (слой `raw_events` → нормализация → домен), в прототипе имитируются данными из `data/seed.json`. Возвраты описаны схемой и правилом FIFO, реализация — P1.

---

## 2. Архитектура системы

```mermaid
flowchart LR
    subgraph Client["Клиент"]
        UI["Браузер<br/>дашборд: HTML + CSS + ES-модули<br/>графики — инлайновый SVG"]
    end

    subgraph App["FastAPI, один процесс"]
        API["Роутеры /api/*<br/>Pydantic-валидация на границе"]
        SVC["Сервисы<br/>fifo.py · reports.py · ledger"]
        SQL["queries/reports.sql<br/>агрегирующий SQL отчётности"]
    end

    subgraph Integrations["Интеграционный слой (проектно)"]
        CONN["Коннекторы Ozon / WB<br/>API + вебхуки, ключи из env"]
        NORM["Нормализатор<br/>raw_events → домен"]
    end

    DB[("SQLite<br/>data/expim.db<br/>raw SQL, FK ON, WAL")]

    UI -->|"fetch JSON"| API
    API --> SVC
    SVC --> SQL
    SVC --> DB
    API --> DB
    CONN --> DB
    NORM --> DB
    NORM --> SVC
    DB -.->|"статика app/static"| UI
```

Слои и правила:
- **Роуты тонкие** — только приём/валидация запроса и вызов сервиса.
- **Бизнес-логика** (FIFO, проводки, агрегаты) — в `app/services/*`, выполняется в транзакции с мутацией.
- **Отчётный SQL** — в `app/queries/reports.sql`, вызывается из `reports.py`.
- **Фронтенд** — статика без сборки; данные получает только через `/api`.

---

## 3. Основные сущности и связи

| Сущность | Таблица | Роль и связи |
|---|---|---|
| Товар | `products` | Внутренняя карточка: `sku` UNIQUE, `name`. Один товар — общая номенклатура для всех площадок; остаток и FIFO считаются по товару целиком. |
| Привязка к площадке | `marketplace_listings` | `product_id → products`, `marketplace ∈ {ozon, wb}`, `external_sku`. На Ozon и WB у одного товара разные SKU. `UNIQUE(marketplace, external_sku)` и `UNIQUE(product_id, marketplace)`. |
| Поступление (партия) | `purchases` | `product_id → products`, дата, кол-во, цена закупки. Каждая строка — **слой FIFO**. Один товар закупается многократно по разным ценам. |
| Продажа | `sales` | `product_id → products`, `marketplace`, дата, кол-во, цена. Списывает партии по FIFO; площадка на порядок списания не влияет. |
| Возврат (P1) | `returns` | `sale_id → sales`, дата, кол-во. Восстанавливает списанные слои в обратном порядке и уменьшает выручку/себестоимость продажи. |
| Расход | `expenses` | `sale_id → sales`, `kind ∈ {commission, logistics, ads, other}`, сумма. Привязан к конкретной продаже (упрощение ТЗ). |
| FIFO-списание | `fifo_consumptions` | `sale_id → sales`, `purchase_id → purchases`, кол-во, цена слоя. **Производная** детализация: какие партии ушли в какую продажу. `UNIQUE(sale_id, purchase_id)`. |
| Финансовая проводка | `ledger_entries` | Журнал: дата, счёт (`revenue/cogs/expense/inventory/cash/profit`), знаковая сумма, полиморфная ссылка `(ref_type, ref_id)` на операцию. **Производная** от доменных операций. |
| Сырое событие интеграции | `raw_events` | Первая точка приёма данных Ozon/WB: `source`, `external_id`, `event_type`, JSON `payload`, `payload_hash`, `received_at`, статус обработки. `UNIQUE(source, external_id, event_type)` — идемпотентность. |
| История версий события | `raw_event_history` | Аудит ретро-изменений: все полученные версии `payload` с хешами и временем. |
| Запуск синхронизации | `sync_runs` | `source`, период, `started_at/finished_at`, `status`, `rows_received/rows_applied`, `error` — контроль полноты и здоровья импорта. |

Ключевые связи:
- `products` 1 — N `marketplace_listings` (SKU на площадках), 1 — N `purchases`, 1 — N `sales`.
- `sales` 1 — N `returns`, 1 — N `expenses`, 1 — N `fifo_consumptions`; `purchases` 1 — N `fifo_consumptions`.
- `fifo_consumptions` — связующее звено между продажей и партиями (многие-ко-многим с количеством).
- `ledger_entries` ссылается на операцию полиморфно (`ref_type` + `ref_id`), поэтому не имеет FK; `raw_events` 1 — N `raw_event_history`.

---

## 4. ER-диаграмма

```mermaid
erDiagram
    products ||--o{ marketplace_listings : "SKU площадок"
    products ||--o{ purchases : "партии закупки"
    products ||--o{ sales : "продажи"
    sales ||--o{ returns : "возвраты"
    sales ||--o{ expenses : "расходы"
    sales ||--o{ fifo_consumptions : "списано слоёв"
    purchases ||--o{ fifo_consumptions : "израсходовано"
    purchases ||..o{ ledger_entries : "проводки ref_type=purchase"
    sales ||..o{ ledger_entries : "проводки ref_type=sale"
    raw_events ||--o{ raw_event_history : "версии payload"
    raw_events ||..o{ sales : "нормализация"

    products {
        INTEGER id PK
        TEXT sku UK
        TEXT name
        TEXT created_at
    }
    marketplace_listings {
        INTEGER id PK
        INTEGER product_id FK
        TEXT marketplace "ozon | wb"
        TEXT external_sku "SKU площадки"
        TEXT created_at
    }
    purchases {
        INTEGER id PK
        INTEGER product_id FK
        TEXT purchase_date "YYYY-MM-DD"
        INTEGER qty "> 0"
        INTEGER unit_cost_kop ">= 0"
        TEXT doc_no "номер документа"
        TEXT external_id "идемпотентность импорта"
        TEXT created_at
    }
    sales {
        INTEGER id PK
        INTEGER product_id FK
        TEXT marketplace "ozon | wb"
        TEXT sale_date "YYYY-MM-DD"
        INTEGER qty "> 0"
        INTEGER unit_price_kop ">= 0"
        TEXT external_id "идемпотентность импорта"
        TEXT created_at
    }
    returns {
        INTEGER id PK
        INTEGER sale_id FK
        TEXT return_date "YYYY-MM-DD"
        INTEGER qty "> 0"
        TEXT external_id
        TEXT created_at
    }
    expenses {
        INTEGER id PK
        INTEGER sale_id FK
        TEXT kind "commission|logistics|ads|other"
        INTEGER amount_kop ">= 0"
        TEXT external_id
        TEXT created_at
    }
    fifo_consumptions {
        INTEGER id PK
        INTEGER sale_id FK
        INTEGER purchase_id FK
        INTEGER qty "> 0"
        INTEGER unit_cost_kop "цена слоя"
    }
    ledger_entries {
        INTEGER id PK
        TEXT entry_date "YYYY-MM-DD"
        TEXT account "revenue|cogs|expense|inventory|cash|profit"
        INTEGER amount_kop "знак: + увеличение, - уменьшение"
        TEXT ref_type "purchase|sale|return|adjustment"
        INTEGER ref_id "полиморфная ссылка"
        TEXT memo "вид расхода и т.п."
        TEXT created_at
    }
    raw_events {
        INTEGER id PK
        TEXT source "ozon | wb"
        TEXT external_id
        TEXT event_type "sale|return|expense|..."
        TEXT payload "JSON"
        TEXT payload_hash "sha256"
        TEXT received_at
        TEXT status "new|applied|error"
        TEXT processed_at
        TEXT error
    }
    raw_event_history {
        INTEGER id PK
        INTEGER raw_event_id FK
        TEXT payload "JSON"
        TEXT payload_hash
        TEXT received_at
    }
    sync_runs {
        INTEGER id PK
        TEXT source "ozon | wb"
        TEXT started_at
        TEXT finished_at
        TEXT status "running|ok|failed|partial"
        TEXT period_from
        TEXT period_to
        INTEGER rows_received
        INTEGER rows_applied
        TEXT error
    }
```

Пунктирные связи (`..o{`) — логические: `ledger_entries` ссылается на операцию через `ref_type/ref_id` без FK (полиморфизм), `raw_events` связан с доменом через нормализатор.

---

## 5. Структура базы данных

### 5.1 Соглашения

| Аспект | Решение |
|---|---|
| Деньги | `INTEGER` в копейках (`*_kop`). Никаких `REAL`/`float` — нет ошибок округления. |
| Даты | `TEXT` `YYYY-MM-DD`; формат дополнительно проверяется `CHECK (... GLOB 'NNNN-NN-NN')`. |
| Время | `TEXT` ISO-8601 UTC (`2026-12-17T11:00:00.000Z`). |
| Идентификаторы | `INTEGER PRIMARY KEY AUTOINCREMENT` — id не переиспользуются (важно для полиморфных `ref_id` и истории). |
| Внешние ключи | `PRAGMA foreign_keys = ON` в `schema.sql` и на каждом соединении в `app/db.py`. |
| Версия схемы | `PRAGMA user_version = 1` — основа для миграций. |
| Применение DDL | `CREATE TABLE/INDEX IF NOT EXISTS` — идемпотентно при старте. |

### 5.2 Ключи, индексы и ограничения

| Таблица | Ключи и UNIQUE | Индексы | CHECK / особенности |
|---|---|---|---|
| `products` | PK `id`; `sku` UNIQUE | — | `name NOT NULL` |
| `marketplace_listings` | PK `id`; UNIQUE(`marketplace`,`external_sku`); UNIQUE(`product_id`,`marketplace`) | — | `marketplace IN ('ozon','wb')`; FK → `products` CASCADE |
| `purchases` | PK `id`; частичный UNIQUE(`external_id`) WHERE NOT NULL | `(product_id, purchase_date, id)` — порядок FIFO | `qty > 0`, `unit_cost_kop >= 0`, дата по GLOB |
| `sales` | PK `id`; частичный UNIQUE(`marketplace`,`external_id`) WHERE NOT NULL | `(product_id, sale_date, id)` — FIFO; `(marketplace, sale_date)` — отчёт по площадкам | `qty > 0`, `unit_price_kop >= 0`, `marketplace IN (...)`, дата по GLOB |
| `returns` | PK `id`; частичный UNIQUE(`external_id`) | `(sale_id)` | `qty > 0`; FK → `sales` CASCADE |
| `expenses` | PK `id`; частичный UNIQUE(`external_id`) | `(sale_id)`, `(kind)` | `amount_kop >= 0`, `kind IN (...)`; FK → `sales` CASCADE |
| `fifo_consumptions` | PK `id`; UNIQUE(`sale_id`,`purchase_id`) | `(purchase_id)`; UNIQUE покрывает выборки по `sale_id` (левый префикс) | `qty > 0`, `unit_cost_kop >= 0`; FK → `sales` CASCADE, `purchases` RESTRICT |
| `ledger_entries` | PK `id` | `(ref_type, ref_id)` — пересборка проводок операции; `(entry_date, account)` — агрегаты по счёту/периоду | `account IN (...)`, `ref_type IN (...)`; полиморфная ссылка без FK |
| `raw_events` | PK `id`; UNIQUE(`source`,`external_id`,`event_type`) | `(status, received_at)` — очередь обработки | `source IN ('ozon','wb')`, `json_valid(payload)`, `status IN ('new','applied','error')` |
| `raw_event_history` | PK `id` | `(raw_event_id, received_at)` | FK → `raw_events` CASCADE, `json_valid(payload)` |
| `sync_runs` | PK `id` | `(source, started_at)` | `status IN (...)`, `finished_at >= started_at`, счётчики `>= 0` |

Частичные UNIQUE-индексы `WHERE external_id IS NOT NULL` дают идемпотентность импорта, не мешая ручным операциям с `external_id = NULL`.

### 5.3 Политика удаления

- `sales` → `returns`, `expenses`, `fifo_consumptions`: `ON DELETE CASCADE` (производные и дочерние строки уходят вместе с продажей).
- `products` → `marketplace_listings`: `CASCADE`; `products` → `purchases`/`sales`: `RESTRICT` (нельзя удалить товар с историей).
- `purchases` → `fifo_consumptions`: `RESTRICT` (партия с историей списаний не удаляется молча; сначала пересчёт).
- `ledger_entries` — производные: удаляются/пересобираются сервисом по `(ref_type, ref_id)` в той же транзакции, что и мутация.

### 5.4 Производные данные

`fifo_consumptions` и `ledger_entries` — материализованные производные. Любая мутация (поступление, продажа, возврат, расход) в одной транзакции пересчитывает FIFO затронутого товара и проводки затронутой операции. Обе таблицы можно пересобрать с нуля из доменных операций — это свойство используется в тестах и при ретро-изменениях.

---

## 6. Поток данных: поступление → FIFO → продажа → проводки → отчётность

### 6.1 Схема потока

```mermaid
flowchart LR
    P["Поступление<br/>purchases<br/>дата · кол-во · цена"] --> B["Партия FIFO<br/>слой = строка purchases<br/>порядок: purchase_date, id"]
    S["Продажа<br/>sales"] --> F["FIFO-движок<br/>app/services/fifo.py"]
    B --> F
    F --> C["Списание слоёв<br/>fifo_consumptions<br/>sale_id → purchase_id · qty · unit_cost_kop"]
    C --> COGS["COGS продажи<br/>Σ qty × unit_cost_kop"]
    P --> L["Журнал проводок<br/>ledger_entries"]
    S --> L
    E["Расходы<br/>expenses"] --> L
    COGS --> L
    C --> ST["Остатки на дату D<br/>партии − списания продаж ≤ D"]
    ST --> R["Отчётность<br/>reports.py + reports.sql"]
    L --> R
    R --> OUT["API / дашборд<br/>KPI · товары · площадки · остатки"]
```

Правила расчёта (эталон — `SPEC.md` §2.2–2.3):
1. **FIFO по товару.** Партии — `purchases` товара в порядке `(purchase_date, id)`. Продажи товара — в порядке `(sale_date, id)`. Каждая продажа списывает партии с остатком в порядке поступления; результат — строки `fifo_consumptions`.
2. **Отрицательный остаток запрещён.** Если на дату продажи не хватает партий — бизнес-ошибка, HTTP 409, транзакция откатывается.
3. **Период отчёта** применяется к `sale_date`. Себестоимость продажи считается с учётом всех поступлений до даты продажи, независимо от начала периода.
4. **Остатки** на дату `to` — по партиям: `остаток = qty − Σ списаний продажами с sale_date ≤ to`; стоимость = `Σ остаток × unit_cost_kop`.
5. **Возврат (P1)** восстанавливает списанные слои в обратном порядке (последний списанный — первым) и уменьшает выручку/себестоимость соответствующей продажи.

### 6.2 Проводки (`ledger_entries`)

Каждая доменная операция порождает сбалансированный набор проводок; `amount_kop` — знаковое изменение счёта (`+` увеличение, `−` уменьшение):

| Операция | Проводки |
|---|---|
| Поступление (партия `qty × unit_cost_kop = X`) | `inventory +X`, `cash −X` |
| Продажа (`R = qty × unit_price_kop`) | `revenue +R`; `cogs −COGS`; `inventory −COGS`; `cash +R`; по строке `expense −amount` и `cash −amount` на каждый вид расхода (вид — в `memo`); `profit +(R − COGS − расходы)` |
| Возврат (P1) | обратные проводки: `revenue −возврат`, `cogs +восстановленная себестоимость`, `inventory +…`, `cash −…`, `expense +сторно`, `profit −…` |
| Корректировка | `ref_type = 'adjustment'` — ручные/сверочные проводки |

Инварианты журнала:
- по продаже: `profit = revenue + cogs + Σ expense` (с учётом знаков);
- по поступлению: `inventory + cash = 0`;
- сальдо `inventory` = стоимость остатков по FIFO;
- сальдо `profit` за период = `revenue + cogs + expense` = чистая прибыль отчёта.

### 6.3 Пример на демо-данных (`data/seed.json`, суммы в ₽ для читаемости; в БД — копейки)

| Операция | `inventory` | `cash` | `revenue` | `cogs` | `expense` | `profit` |
|---|---:|---:|---:|---:|---:|---:|
| Поступление 01.12 A 1 × 800 | +800 | −800 | | | | |
| Поступление 03.12 A 3 × 1 000 | +3 000 | −3 000 | | | | |
| Поступление 04.12 B 5 × 600 | +3 000 | −3 000 | | | | |
| Продажа 05.12 Ozon A 2 × 1 500 | | | +3 000 | −1 800 | −550 | +650 |
| Продажа 06.12 WB A 1 × 1 500 | | | +1 500 | −1 000 | −300 | +200 |
| Продажа 07.12 Ozon B 2 × 1 200 | | | +2 400 | −1 200 | −440 | +760 |
| **Сальдо** | **2 800** | **−1 190** | **6 900** | **−4 000** | **−1 290** | **1 610** |

Сальдо `inventory` 2 800 ₽ = стоимость остатков (A: 1 × 1 000 + B: 3 × 600); сальдо `profit` 1 610 ₽ = `6 900 − 4 000 − 1 290` — совпадает с эталоном `SPEC.md` §7.

---

## 7. Интеграция с Ozon и Wildberries

### 7.1 Слои приёма

```mermaid
flowchart LR
    subgraph SRC["Ozon / Wildberries"]
        MAPI["REST API: заказы, возвраты,<br/>отчёты о реализации, услуги"]
        WH["Вебхуки (если доступны)"]
    end

    MAPI --> CONN["Коннектор площадки<br/>ключи из env · пагинация · ретраи с backoff · rate limit"]
    WH --> CONN
    CONN --> RAW["raw_events<br/>source · external_id · event_type<br/>payload JSON · payload_hash · received_at<br/>UNIQUE(source, external_id, event_type)"]
    RAW -->|"payload_hash изменился"| HIST["raw_event_history<br/>предыдущая версия payload"]
    RAW --> NORM["Нормализатор<br/>валидация типов/сумм · маппинг SKU<br/>через marketplace_listings"]
    NORM -->|"SKU не сопоставлен / невалидно"| ERR["status = error + error<br/>алерт, ручной разбор"]
    NORM --> DOM["Доменные таблицы<br/>sales · returns · expenses · purchases<br/>(upsert по external_id)"]
    DOM --> RECALC["Пересчёт FIFO затронутых товаров<br/>+ ledger_entries"]
    RECALC --> REP["Отчёты и дашборд"]
    CONN -.-> RUNS["sync_runs<br/>период · rows_received/applied · status"]
    REP --> RECON["Сверка агрегатов<br/>с отчётом площадки за период"]
    RUNS --> RECON
```

1. **Приём.** Планировщик (или вебхук) запускает коннектор площадки. Коннектор аутентифицируется ключами из env, забирает данные за период (с запасом на ретро-изменения) и **сначала** пишет каждое событие в `raw_events` как есть — сырой JSON, без потерь. Ключи и токены в БД и логи не попадают.
2. **Нормализация.** Отдельный шаг читает `raw_events` со статусом `new`, валидирует поля (типы, `qty > 0`, суммы `>= 0`, даты, валюта), маппит внешний SKU → `product_id` через `marketplace_listings` (несопоставленные — `status='error'` и алерт, без «тихой» потери), после чего делает upsert в доменные таблицы (`sales`/`returns`/`expenses`/`purchases`) по `(source, external_id)`.
3. **Пересчёт.** Для затронутых товаров FIFO пересчитывается с самой ранней затронутой даты, проводки пересобираются для затронутых операций; отчёты читают уже актуальные доменные таблицы.

### 7.2 Идемпотентность

- Ключ идемпотентности приёма — `UNIQUE(source, external_id, event_type)` в `raw_events`. Повторная доставка того же события сравнивает `payload_hash = sha256(канонизированный JSON)`: хеш совпал — no-op.
- Ключ идемпотентности домена — частичные UNIQUE-индексы `(marketplace, external_id)` на `sales`/`returns`/`expenses` и `(external_id)` на `purchases`. Повторный импорт обновляет ту же строку, а не создаёт дубль.
- Ручные операции (`external_id IS NULL`) ограничению не подвержены.

### 7.3 Ретро-изменения

Маркетплейсы меняют данные задним числом (уточнение комиссии, отмена/возврат заказа, корректировка отчёта о реализации). Механика:
1. Событие с тем же `(source, external_id, event_type)`, но другим `payload_hash` — это новая версия. Предыдущий `payload` копируется в `raw_event_history`, строка `raw_events` обновляется, `status='new'`, `processed_at=NULL`.
2. Нормализатор применяет новую версию к доменной таблице (upsert по `external_id`), при необходимости меняя дату/кол-во/сумму.
3. Затронутый товар пересчитывается по FIFO **с минимальной из затронутых дат** (продажа могла изменить порядок списания партий), проводки операций пересобираются. Агрегаты не хранятся — отчёты сразу видят новое состояние, инвалидация кэша не требуется.
4. Если исправление меняет закрытый период — это видно по `raw_event_history` и `ledger_entries` (дата проводки = дата операции), а в отчёте — через фильтр периода.

### 7.4 Контроль полноты

- **`sync_runs`** — по каждому запуску: `source`, период, `started_at/finished_at`, `status` (`running/ok/failed/partial`), `rows_received` vs `rows_applied`, `error`. Зависшие `running` и `partial` — сигнал алерта; коннектор ретраит с backoff, пагинация фиксирует число страниц.
- **Сверка агрегатов** — периодическая задача сравнивает агрегаты домена за период с отчётом площадки (выручка, количество, комиссия): расхождение сверх допуска → алерт и запись корректировки (`ledger_entries.ref_type='adjustment'`) после разбора.
- **Очередь `raw_events`** — число `status='new'` старше N минут и `status='error'` — метрики здоровья; ошибки не теряются, а разбираются вручную.

### 7.5 Надёжность и безопасность интеграций

- Сырые данные — недоверенный ввод: валидация на границе, `json_valid(payload)` в БД, никакого исполнения содержимого.
- Вебхуки принимаются только с проверкой подписи; ключи API — только из env, не в логах и не в ответах.
- Ретраи и rate limit — на стороне коннектора; падение одной площадки не блокирует вторую (`source` изолирован).

---

## 8. Расширяемость: подключение новых модулей без переработки основы

Основа — **общие справочники + доменные операции + единый журнал проводок + интеграционный слой**. Новый модуль (закупочное планирование, склад/мультисклад, сверка с площадками, AI-ассистент) добавляется как:

1. **Свои таблицы** (новые сущности) + миграция `PRAGMA user_version` → N+1. Чужие таблицы не изменяются.
2. **Свой сервис** в `app/services/<module>.py`, который читает общие справочники (`products`, `marketplace_listings`, при необходимости — общий справочник контрагентов) и доменные операции, а пишет только в свои таблицы и в общий журнал проводок через сервис проводок (свой `ref_type`).
3. **Свои роуты** `/api/<module>/*`; фронтенд подключает новый блок/страницу, используя тот же API-контракт (int-копейки, `*_kop`).
4. **События/исходящий слой** (по мере роста): доменные события (outbox-таблица) вместо прямых вызовов между модулями — модули не пишут в чужие таблицы напрямую.

Что уже заложено под это:
- **Общий журнал проводок** с полиморфной ссылкой `(ref_type, ref_id)` — новый модуль добавляет свой `ref_type` без изменения схемы журнала (для нового `ref_type` — расширение CHECK в миграции).
- **Общие справочники** товаров и привязок к площадкам; новая площадка = расширение `marketplace` в CHECK + строки в `marketplace_listings` + коннектор, доменные таблицы не переделываются.
- **Производные слои пересобираемы** — новый модуль может строить свои витрины из доменных операций и не ломать FIFO/проводки.
- **Интеграционный слой** универсален: новый источник = новое значение `source` + коннектор + нормализатор, приём и аудит общие.
- **AI-ассистент** подключается как отдельный сервис, читающий данные только через сервисы/API (read-only), без прямой записи в доменные таблицы.

---

## 9. Обоснование технических решений

| Решение | Альтернатива | Почему так |
|---|---|---|
| SQLite (`data/expim.db`), stdlib `sqlite3`, raw SQL | PostgreSQL + ORM | Ноль инфраструктуры для прототипа; SQL нагляден и проверяем; один файл БД легко пересоздать. Схема и запросы переносимы на PostgreSQL с минимальными правками. |
| FastAPI + Pydantic | Flask/Django | Валидация входа из коробки (`extra="forbid"`, типы, enum), автодокументация, один процесс с раздачей статики. |
| Статический фронт (HTML/CSS/ES-модули, инлайновый SVG) | React/Vite | Нет Node и сборки; работает офлайн; один процесс `uvicorn`; графики на SVG без внешних библиотек. |
| Деньги — `INTEGER` в копейках | `REAL`/`Decimal` | Исключает ошибки округления float; целочисленная арифметика в SQL и Python точна; форматирование `1 500 ₽` — только в UI. |
| FIFO-слои материализуются (`fifo_consumptions`) | Пересчёт «на лету» в каждом отчёте | Отчётность читает готовые списания (быстро и просто), есть прослеживаемость «продажа → партии» для детализации, таблица производная и пересобирается с нуля в транзакции. |
| Проводки (`ledger_entries`) — производный журнал | Считать прибыль только в отчётах | Единый слой финансовых операций для всех модулей и контрольные инварианты (сальдо `inventory` = стоимость остатков, `profit` = выручка − COGS − расходы); пересобираемость исключает рассинхрон. |
| Даты — `TEXT` `YYYY-MM-DD` | Unix timestamp / `DATE` | Однозначное лексикографическое сравнение и диапазоны в SQLite; период `[from, to]` включительно — простые `BETWEEN`. |
| Частичные UNIQUE-индексы по `external_id` | Отдельная таблица связей импорта | Компактная идемпотентность импорта без усложнения ручных операций (`NULL` не конфликтуют). |
| Идемпотентность `raw_events` + `raw_event_history` | Хранить только доменные строки | Сырые события — аудит и возможность повторной нормализации; история версий фиксирует ретро-изменения. |
| Один пользователь, без auth | Роли/сессии | Вне объёма прототипа (локальный запуск); при выносе в сеть — аутентификация и проверка владельца на каждом объекте. |

---

## 10. Соответствие требованиям ТЗ (чек-лист Задания 1)

| Пункт «Необходимо» | Где в документе |
|---|---|
| 1. Основные сущности системы и их взаимосвязи | §3 (таблица сущностей и связей), §4 (ER-диаграмма) |
| 2. Структура базы данных | §5 (ключи, индексы, ограничения, политика удаления) + DDL `app/db/schema.sql` |
| 3. Связи поступлений, товаров, продаж и финансовых операций | §6 (схема потока, проводки, пример на демо-данных, инварианты) |
| 4. Интеграция с API Ozon и Wildberries | §7 (слои приёма, идемпотентность, ретро-изменения, контроль полноты) |
| 5. Подключение дополнительных модулей без переработки основы | §8 (модули, общие справочники, единый журнал проводок, события) |
| Ожидаемый результат: схема архитектуры | §2 (Mermaid flowchart), §6.1, §7.1 |
| Ожидаемый результат: схема взаимосвязей / SQL-описание БД | §4 (Mermaid erDiagram) + `app/db/schema.sql` |
| Ожидаемый результат: краткое обоснование решений | §9 |

---

## 11. Ограничения прототипа

- Реальные коннекторы Ozon/WB не реализованы — спроектированы и имитируются `data/seed.json`.
- Возвраты: схема и правило FIFO описаны, UI/API — P1.
- Нет налогов, общехозяйственных расходов, закупок в пути, валют, мультисклада.
- Нет авторизации и многопользовательского режима.
- Счёт `cash` — управленческий (по операциям), без учёта сроков выплат площадок.

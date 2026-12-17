-- ============================================================================
-- EXPIM — схема БД (SQLite 3, Задание 1)
-- ----------------------------------------------------------------------------
-- Соглашения:
--   * деньги  — INTEGER в копейках (никаких REAL/float);
--   * даты    — TEXT 'YYYY-MM-DD'; время — TEXT ISO-8601 UTC ('...Z');
--   * id      — INTEGER PRIMARY KEY AUTOINCREMENT: идентификаторы не переиспользуются
--               (на них ссылаются полиморфные ledger_entries.ref_id и история);
--   * внешние ключи включены (PRAGMA foreign_keys = ON) на каждом соединении;
--   * DDL идемпотентен (IF NOT EXISTS) — применяется при старте приложения.
--
-- Применение: app/db.py -> executescript(Path('app/db/schema.sql').read_text()).
-- Версия схемы хранится в PRAGMA user_version (см. конец файла).
-- ============================================================================

PRAGMA foreign_keys = ON;

-- ----------------------------------------------------------------------------
-- 1. Справочники
-- ----------------------------------------------------------------------------

-- Карточка товара. Один товар — одна внутренняя номенклатура (sku).
CREATE TABLE IF NOT EXISTS products (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    sku        TEXT    NOT NULL UNIQUE,
    name       TEXT    NOT NULL,
    created_at TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

-- Привязка товара к площадке: на Ozon и WB у одного товара разные внешние SKU.
-- UNIQUE(product_id, marketplace) — один товар = один листинг на площадке (в прототипе).
CREATE TABLE IF NOT EXISTS marketplace_listings (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id   INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    marketplace  TEXT    NOT NULL CHECK (marketplace IN ('ozon', 'wb')),
    external_sku TEXT    NOT NULL,
    created_at   TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (marketplace, external_sku),
    UNIQUE (product_id, marketplace)
);

-- ----------------------------------------------------------------------------
-- 2. Доменные операции
-- ----------------------------------------------------------------------------

-- Поступление = партия закупки (слой FIFO). Один товар может закупаться
-- несколько раз по разным ценам. external_id — ключ идемпотентности импорта
-- (NULL для ручных операций; частичный UNIQUE не мешает множеству NULL).
CREATE TABLE IF NOT EXISTS purchases (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id    INTEGER NOT NULL REFERENCES products(id) ON DELETE RESTRICT,
    purchase_date TEXT    NOT NULL CHECK (purchase_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    qty           INTEGER NOT NULL CHECK (qty > 0),
    unit_cost_kop INTEGER NOT NULL CHECK (unit_cost_kop >= 0),
    doc_no        TEXT,
    external_id   TEXT,
    created_at    TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

-- Порядок списания FIFO: (purchase_date, id) в разрезе товара.
CREATE INDEX IF NOT EXISTS idx_purchases_fifo
    ON purchases (product_id, purchase_date, id);

CREATE UNIQUE INDEX IF NOT EXISTS ux_purchases_external
    ON purchases (external_id) WHERE external_id IS NOT NULL;

-- Продажа. Остаток по товару общий: площадка на FIFO не влияет.
CREATE TABLE IF NOT EXISTS sales (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id     INTEGER NOT NULL REFERENCES products(id) ON DELETE RESTRICT,
    marketplace    TEXT    NOT NULL CHECK (marketplace IN ('ozon', 'wb')),
    sale_date      TEXT    NOT NULL CHECK (sale_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    qty            INTEGER NOT NULL CHECK (qty > 0),
    unit_price_kop INTEGER NOT NULL CHECK (unit_price_kop >= 0),
    external_id    TEXT,
    created_at     TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

-- FIFO-пересчёт: продажи товара в порядке (sale_date, id).
CREATE INDEX IF NOT EXISTS idx_sales_product_date
    ON sales (product_id, sale_date, id);

-- Отчётность по площадкам за период.
CREATE INDEX IF NOT EXISTS idx_sales_marketplace_date
    ON sales (marketplace, sale_date);

-- Идемпотентность импорта: одна продажа площадки = один external_id в рамках source.
CREATE UNIQUE INDEX IF NOT EXISTS ux_sales_marketplace_external
    ON sales (marketplace, external_id) WHERE external_id IS NOT NULL;

-- Возврат (P1: схема обязательна, UI/API — в следующих итерациях).
-- Инвариант qty <= sale.qty проверяется сервисом (межтабличный CHECK в SQLite невозможен).
CREATE TABLE IF NOT EXISTS returns (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    sale_id     INTEGER NOT NULL REFERENCES sales(id) ON DELETE CASCADE,
    return_date TEXT    NOT NULL CHECK (return_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    qty         INTEGER NOT NULL CHECK (qty > 0),
    external_id TEXT,
    created_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_returns_sale
    ON returns (sale_id);

CREATE UNIQUE INDEX IF NOT EXISTS ux_returns_external
    ON returns (external_id) WHERE external_id IS NOT NULL;

-- Расход, отнесённый на конкретную продажу (комиссия, логистика, реклама, прочее).
CREATE TABLE IF NOT EXISTS expenses (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    sale_id     INTEGER NOT NULL REFERENCES sales(id) ON DELETE CASCADE,
    kind        TEXT    NOT NULL CHECK (kind IN ('commission', 'logistics', 'ads', 'other')),
    amount_kop  INTEGER NOT NULL CHECK (amount_kop >= 0),
    external_id TEXT,
    created_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_expenses_sale
    ON expenses (sale_id);

CREATE INDEX IF NOT EXISTS idx_expenses_kind
    ON expenses (kind);

CREATE UNIQUE INDEX IF NOT EXISTS ux_expenses_external
    ON expenses (external_id) WHERE external_id IS NOT NULL;

-- ----------------------------------------------------------------------------
-- 3. Производные (пересобираемые) слои
-- ----------------------------------------------------------------------------

-- Детализация FIFO: какие партии и в каком объёме списаны в продажу.
-- Полностью производная таблица: удаляется и пересобирается для товара
-- при любой мутации (поступления/продажи/возврата) в той же транзакции.
-- unit_cost_kop — снимок цены партии на момент списания.
-- UNIQUE(sale_id, purchase_id) обслуживает выборки по sale_id (левый префикс),
-- поэтому отдельный индекс по sale_id не нужен; idx по purchase_id — для
-- обратных выборок «где использована партия» и расчёта остатков.
CREATE TABLE IF NOT EXISTS fifo_consumptions (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    sale_id       INTEGER NOT NULL REFERENCES sales(id) ON DELETE CASCADE,
    purchase_id   INTEGER NOT NULL REFERENCES purchases(id) ON DELETE RESTRICT,
    qty           INTEGER NOT NULL CHECK (qty > 0),
    unit_cost_kop INTEGER NOT NULL CHECK (unit_cost_kop >= 0),
    UNIQUE (sale_id, purchase_id)
);

CREATE INDEX IF NOT EXISTS idx_fifo_consumptions_purchase
    ON fifo_consumptions (purchase_id);

-- Журнал финансовых операций (проводки). Формируется из доменных операций
-- и пересобирается для затронутой операции (ref_type, ref_id) в той же
-- транзакции, что и мутация. Знак amount_kop: '+' — увеличение счёта,
-- '-' — уменьшение. Счета:
--   inventory — товарные остатки по себестоимости (сальдо = стоимость остатков);
--   cash      — денежный поток: закупка (-), выручка (+), расход (-);
--   revenue   — выручка продажи (+);
--   cogs      — себестоимость продажи по FIFO (-);
--   expense   — расходы продажи (-, по строке на каждый вид; вид — в memo);
--   profit    — результат операции: revenue + cogs + expense (контрольный инвариант).
-- ref_type/ref_id — полиморфная ссылка (покупка/продажа/возврат/корректировка),
-- поэтому FK здесь нет; целостность обеспечивает сервисный слой.
CREATE TABLE IF NOT EXISTS ledger_entries (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    entry_date TEXT    NOT NULL CHECK (entry_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    account    TEXT    NOT NULL CHECK (account IN ('revenue', 'cogs', 'expense', 'inventory', 'cash', 'profit')),
    amount_kop INTEGER NOT NULL,
    ref_type   TEXT    NOT NULL CHECK (ref_type IN ('purchase', 'sale', 'return', 'adjustment')),
    ref_id     INTEGER NOT NULL,
    memo       TEXT,
    created_at TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_ledger_ref
    ON ledger_entries (ref_type, ref_id);

CREATE INDEX IF NOT EXISTS idx_ledger_date_account
    ON ledger_entries (entry_date, account);

-- ----------------------------------------------------------------------------
-- 4. Интеграционный слой (Ozon / WB)
-- ----------------------------------------------------------------------------

-- Сырые события интеграций: первая точка приёма, append-only по смыслу,
-- аудит и возможность повторной нормализации. Идемпотентность —
-- UNIQUE(source, external_id, event_type): повтор с тем же payload_hash
-- игнорируется; при изменившемся payload (ретро-изменение) предыдущая
-- версия уходит в raw_event_history, а строка обновляется и переобрабатывается.
-- payload — валидный JSON (TEXT), payload_hash — sha256 канонизированного JSON.
CREATE TABLE IF NOT EXISTS raw_events (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    source       TEXT    NOT NULL CHECK (source IN ('ozon', 'wb')),
    external_id  TEXT    NOT NULL,
    event_type   TEXT    NOT NULL,
    payload      TEXT    NOT NULL CHECK (json_valid(payload)),
    payload_hash TEXT    NOT NULL,
    received_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    status       TEXT    NOT NULL DEFAULT 'new' CHECK (status IN ('new', 'applied', 'error')),
    processed_at TEXT,
    error        TEXT,
    UNIQUE (source, external_id, event_type)
);

CREATE INDEX IF NOT EXISTS idx_raw_events_status
    ON raw_events (status, received_at);

-- История версий сырого события: каждая полученная версия payload
-- (включая первую) — для аудита ретро-изменений и разбора расхождений.
CREATE TABLE IF NOT EXISTS raw_event_history (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    raw_event_id INTEGER NOT NULL REFERENCES raw_events(id) ON DELETE CASCADE,
    payload      TEXT    NOT NULL CHECK (json_valid(payload)),
    payload_hash TEXT    NOT NULL,
    received_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_raw_event_history_event
    ON raw_event_history (raw_event_id, received_at);

-- Запуск синхронизации с площадкой: контроль полноты и здоровья импорта.
CREATE TABLE IF NOT EXISTS sync_runs (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    source        TEXT    NOT NULL CHECK (source IN ('ozon', 'wb')),
    started_at    TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    finished_at   TEXT,
    status        TEXT    NOT NULL DEFAULT 'running' CHECK (status IN ('running', 'ok', 'failed', 'partial')),
    period_from   TEXT    CHECK (period_from IS NULL OR period_from GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    period_to     TEXT    CHECK (period_to IS NULL OR period_to GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    rows_received INTEGER NOT NULL DEFAULT 0 CHECK (rows_received >= 0),
    rows_applied  INTEGER NOT NULL DEFAULT 0 CHECK (rows_applied >= 0),
    error         TEXT,
    CHECK (finished_at IS NULL OR finished_at >= started_at)
);

CREATE INDEX IF NOT EXISTS idx_sync_runs_source_started
    ON sync_runs (source, started_at);

-- ----------------------------------------------------------------------------
-- 5. Версия схемы (для будущих миграций: сравнение PRAGMA user_version)
-- ----------------------------------------------------------------------------
PRAGMA user_version = 1;

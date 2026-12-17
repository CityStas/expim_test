-- ============================================================================
-- EXPIM — SQL отчётности (Задание 2)
-- ----------------------------------------------------------------------------
-- Деньги — целые копейки. Период [date_from, date_to] включительно
-- применяется к дате продажи (sale_date); NULL = без границы.
-- Себестоимость (COGS) — сумма fifo_consumptions по продажам периода:
-- FIFO-слои уже учитывают все поступления до даты продажи, независимо от date_from.
--
-- Формат файла: запросы разделяются маркером "-- name: <имя>";
-- загрузчик — app/services/reports.py (_load_queries).
-- ============================================================================

-- name: summary
WITH sales_agg AS (
    SELECT
        COUNT(*)                               AS sales_count,
        COALESCE(SUM(qty), 0)                  AS qty_sold,
        COALESCE(SUM(qty * unit_price_kop), 0) AS revenue_kop
    FROM sales
    WHERE (:date_from IS NULL OR sale_date >= :date_from)
      AND (:date_to IS NULL OR sale_date <= :date_to)
),
cogs_agg AS (
    SELECT
        COALESCE(SUM(fc.qty * fc.unit_cost_kop), 0) AS cogs_kop
    FROM fifo_consumptions fc
    JOIN sales s ON s.id = fc.sale_id
    WHERE (:date_from IS NULL OR s.sale_date >= :date_from)
      AND (:date_to IS NULL OR s.sale_date <= :date_to)
),
expenses_agg AS (
    SELECT
        COALESCE(SUM(CASE WHEN e.kind = 'commission' THEN e.amount_kop ELSE 0 END), 0) AS commission_kop,
        COALESCE(SUM(CASE WHEN e.kind = 'logistics'  THEN e.amount_kop ELSE 0 END), 0) AS logistics_kop,
        COALESCE(SUM(CASE WHEN e.kind = 'ads'        THEN e.amount_kop ELSE 0 END), 0) AS ads_kop,
        COALESCE(SUM(CASE WHEN e.kind = 'other'      THEN e.amount_kop ELSE 0 END), 0) AS other_kop,
        COALESCE(SUM(e.amount_kop), 0)                                                 AS expenses_kop
    FROM expenses e
    JOIN sales s ON s.id = e.sale_id
    WHERE (:date_from IS NULL OR s.sale_date >= :date_from)
      AND (:date_to IS NULL OR s.sale_date <= :date_to)
),
purchases_agg AS (
    SELECT COUNT(*) AS purchases_count
    FROM purchases
    WHERE (:date_from IS NULL OR purchase_date >= :date_from)
      AND (:date_to IS NULL OR purchase_date <= :date_to)
)
SELECT
    sa.sales_count       AS sales_count,
    sa.qty_sold          AS qty_sold,
    sa.revenue_kop       AS revenue_kop,
    ca.cogs_kop          AS cogs_kop,
    ea.commission_kop    AS commission_kop,
    ea.logistics_kop     AS logistics_kop,
    ea.ads_kop           AS ads_kop,
    ea.other_kop         AS other_kop,
    ea.expenses_kop      AS expenses_kop,
    pa.purchases_count   AS purchases_count
FROM sales_agg sa, cogs_agg ca, expenses_agg ea, purchases_agg pa;

-- name: by_product
WITH sales_agg AS (
    SELECT
        product_id,
        SUM(qty)                  AS qty_sold,
        SUM(qty * unit_price_kop) AS revenue_kop
    FROM sales
    WHERE (:date_from IS NULL OR sale_date >= :date_from)
      AND (:date_to IS NULL OR sale_date <= :date_to)
    GROUP BY product_id
),
cogs_agg AS (
    SELECT
        s.product_id                        AS product_id,
        SUM(fc.qty * fc.unit_cost_kop)      AS cogs_kop
    FROM fifo_consumptions fc
    JOIN sales s ON s.id = fc.sale_id
    WHERE (:date_from IS NULL OR s.sale_date >= :date_from)
      AND (:date_to IS NULL OR s.sale_date <= :date_to)
    GROUP BY s.product_id
),
expenses_agg AS (
    SELECT
        s.product_id           AS product_id,
        SUM(e.amount_kop)      AS expenses_kop
    FROM expenses e
    JOIN sales s ON s.id = e.sale_id
    WHERE (:date_from IS NULL OR s.sale_date >= :date_from)
      AND (:date_to IS NULL OR s.sale_date <= :date_to)
    GROUP BY s.product_id
)
SELECT
    p.id                            AS product_id,
    p.sku                           AS sku,
    p.name                          AS name,
    COALESCE(sa.qty_sold, 0)        AS qty_sold,
    COALESCE(sa.revenue_kop, 0)     AS revenue_kop,
    COALESCE(ca.cogs_kop, 0)        AS cogs_kop,
    COALESCE(ea.expenses_kop, 0)    AS expenses_kop,
    COALESCE(sa.revenue_kop, 0) - COALESCE(ca.cogs_kop, 0) - COALESCE(ea.expenses_kop, 0) AS profit_kop
FROM products p
LEFT JOIN sales_agg sa    ON sa.product_id = p.id
LEFT JOIN cogs_agg ca     ON ca.product_id = p.id
LEFT JOIN expenses_agg ea ON ea.product_id = p.id
ORDER BY profit_kop DESC, p.id;

-- name: by_marketplace
WITH marketplaces AS (
    SELECT marketplace FROM sales
    UNION
    SELECT marketplace FROM marketplace_listings
),
sales_agg AS (
    SELECT
        marketplace,
        SUM(qty)                  AS qty_sold,
        SUM(qty * unit_price_kop) AS revenue_kop
    FROM sales
    WHERE (:date_from IS NULL OR sale_date >= :date_from)
      AND (:date_to IS NULL OR sale_date <= :date_to)
    GROUP BY marketplace
),
cogs_agg AS (
    SELECT
        s.marketplace                   AS marketplace,
        SUM(fc.qty * fc.unit_cost_kop)  AS cogs_kop
    FROM fifo_consumptions fc
    JOIN sales s ON s.id = fc.sale_id
    WHERE (:date_from IS NULL OR s.sale_date >= :date_from)
      AND (:date_to IS NULL OR s.sale_date <= :date_to)
    GROUP BY s.marketplace
),
expenses_agg AS (
    SELECT
        s.marketplace AS marketplace,
        SUM(CASE WHEN e.kind = 'commission' THEN e.amount_kop ELSE 0 END) AS commission_kop,
        SUM(CASE WHEN e.kind = 'logistics'  THEN e.amount_kop ELSE 0 END) AS logistics_kop,
        SUM(CASE WHEN e.kind = 'ads'        THEN e.amount_kop ELSE 0 END) AS ads_kop,
        SUM(CASE WHEN e.kind = 'other'      THEN e.amount_kop ELSE 0 END) AS other_kop,
        SUM(e.amount_kop)                                                 AS expenses_kop
    FROM expenses e
    JOIN sales s ON s.id = e.sale_id
    WHERE (:date_from IS NULL OR s.sale_date >= :date_from)
      AND (:date_to IS NULL OR s.sale_date <= :date_to)
    GROUP BY s.marketplace
)
SELECT
    m.marketplace                              AS marketplace,
    COALESCE(sa.qty_sold, 0)                   AS qty_sold,
    COALESCE(sa.revenue_kop, 0)                AS revenue_kop,
    COALESCE(ca.cogs_kop, 0)                   AS cogs_kop,
    COALESCE(ea.commission_kop, 0)             AS commission_kop,
    COALESCE(ea.logistics_kop, 0)              AS logistics_kop,
    COALESCE(ea.ads_kop, 0)                    AS ads_kop,
    COALESCE(ea.other_kop, 0)                  AS other_kop,
    COALESCE(ea.expenses_kop, 0)               AS expenses_kop,
    COALESCE(sa.revenue_kop, 0) - COALESCE(ca.cogs_kop, 0) - COALESCE(ea.expenses_kop, 0) AS profit_kop
FROM marketplaces m
LEFT JOIN sales_agg sa    ON sa.marketplace = m.marketplace
LEFT JOIN cogs_agg ca     ON ca.marketplace = m.marketplace
LEFT JOIN expenses_agg ea ON ea.marketplace = m.marketplace
ORDER BY m.marketplace;

-- name: list_products
SELECT id, sku, name
FROM products
ORDER BY sku, id;

-- name: list_purchases
SELECT
    pu.id              AS id,
    pu.product_id      AS product_id,
    pr.sku             AS sku,
    pr.name            AS product_name,
    pu.purchase_date   AS purchase_date,
    pu.qty             AS qty,
    pu.unit_cost_kop   AS unit_cost_kop,
    pu.qty * pu.unit_cost_kop AS total_kop,
    pu.doc_no          AS doc_no,
    pu.external_id     AS external_id,
    pu.created_at      AS created_at
FROM purchases pu
JOIN products pr ON pr.id = pu.product_id
WHERE (:date_from IS NULL OR pu.purchase_date >= :date_from)
  AND (:date_to IS NULL OR pu.purchase_date <= :date_to)
  AND (:product_id IS NULL OR pu.product_id = :product_id)
ORDER BY pu.purchase_date DESC, pu.id DESC;

-- name: list_sales
SELECT
    s.id               AS id,
    s.product_id       AS product_id,
    pr.sku             AS sku,
    pr.name            AS product_name,
    s.marketplace      AS marketplace,
    s.sale_date        AS sale_date,
    s.qty              AS qty,
    s.unit_price_kop   AS unit_price_kop,
    s.qty * s.unit_price_kop AS revenue_kop,
    COALESCE((
        SELECT SUM(fc.qty * fc.unit_cost_kop)
        FROM fifo_consumptions fc WHERE fc.sale_id = s.id
    ), 0)              AS cogs_kop,
    COALESCE((
        SELECT SUM(e.amount_kop)
        FROM expenses e WHERE e.sale_id = s.id
    ), 0)              AS expenses_kop,
    s.external_id      AS external_id,
    s.created_at       AS created_at
FROM sales s
JOIN products pr ON pr.id = s.product_id
WHERE (:date_from IS NULL OR s.sale_date >= :date_from)
  AND (:date_to IS NULL OR s.sale_date <= :date_to)
  AND (:product_id IS NULL OR s.product_id = :product_id)
  AND (:marketplace IS NULL OR s.marketplace = :marketplace)
ORDER BY s.sale_date DESC, s.id DESC;

-- name: list_expenses
SELECT
    e.id             AS id,
    e.sale_id        AS sale_id,
    e.kind           AS kind,
    e.amount_kop     AS amount_kop,
    s.sale_date      AS sale_date,
    s.marketplace    AS marketplace,
    s.product_id     AS product_id,
    pr.sku           AS sku,
    pr.name          AS product_name,
    e.external_id    AS external_id,
    e.created_at     AS created_at
FROM expenses e
JOIN sales s ON s.id = e.sale_id
JOIN products pr ON pr.id = s.product_id
WHERE (:date_from IS NULL OR s.sale_date >= :date_from)
  AND (:date_to IS NULL OR s.sale_date <= :date_to)
  AND (:product_id IS NULL OR s.product_id = :product_id)
  AND (:marketplace IS NULL OR s.marketplace = :marketplace)
ORDER BY s.sale_date DESC, e.id DESC;

-- name: sale_detail
SELECT
    s.id              AS id,
    s.product_id      AS product_id,
    pr.sku            AS sku,
    pr.name           AS product_name,
    s.marketplace     AS marketplace,
    s.sale_date       AS sale_date,
    s.qty             AS qty,
    s.unit_price_kop  AS unit_price_kop,
    s.qty * s.unit_price_kop AS revenue_kop,
    s.external_id     AS external_id,
    s.created_at      AS created_at
FROM sales s
JOIN products pr ON pr.id = s.product_id
WHERE s.id = :sale_id;

-- name: sale_expenses
SELECT id, kind, amount_kop, external_id, created_at
FROM expenses
WHERE sale_id = :sale_id
ORDER BY id;

-- name: sale_fifo_layers
SELECT
    fc.purchase_id    AS purchase_id,
    pu.purchase_date  AS purchase_date,
    pu.doc_no         AS doc_no,
    fc.qty            AS qty,
    fc.unit_cost_kop  AS unit_cost_kop,
    fc.qty * fc.unit_cost_kop AS cost_kop
FROM fifo_consumptions fc
JOIN purchases pu ON pu.id = fc.purchase_id
WHERE fc.sale_id = :sale_id
ORDER BY pu.purchase_date, pu.id;

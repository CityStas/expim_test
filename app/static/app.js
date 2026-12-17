/* EXPIM — дашборд управленческой аналитики.
 * Без сборки: ES-модуль, fetch к /api, инлайновые SVG-графики.
 * Пользовательские данные попадают в DOM только через createElement/textContent.
 */

const $ = (id) => document.getElementById(id);

const KIND_LABELS = {
  commission: "Комиссия",
  logistics: "Логистика",
  ads: "Реклама",
  other: "Прочее",
};
const KIND_COLORS = {
  commission: "#2f5fe0",
  logistics: "#0f8a7a",
  ads: "#c47a12",
  other: "#8b94a3",
};
const MP_LABELS = { ozon: "Ozon", wb: "Wildberries" };
const MP_COLORS = { ozon: "#2f5fe0", wb: "#0f8a7a" };

const state = {
  from: "",
  to: "",
  productFilter: null,
  products: [],
  summary: null,
  byProduct: [],
  byMarketplace: [],
  stock: null,
  sales: [],
  purchases: [],
  lastFocus: null,
};

/* ---------- Форматирование ---------- */

const numberFmt = new Intl.NumberFormat("ru-RU");

function formatKop(kop) {
  if (kop === null || kop === undefined) return "—";
  const sign = kop < 0 ? "−" : "";
  const abs = Math.abs(kop);
  const rub = Math.floor(abs / 100);
  const rest = abs % 100;
  let text = numberFmt.format(rub);
  if (rest !== 0) text += "," + String(rest).padStart(2, "0");
  return sign + text + " ₽";
}

function formatMargin(value) {
  if (value === null || value === undefined) return "—";
  return value.toFixed(2).replace(".", ",") + "%";
}

function formatDate(iso) {
  if (!iso) return "";
  const [year, month, day] = iso.split("-");
  return `${day}.${month}.${year}`;
}

function plural(n, one, few, many) {
  const mod10 = n % 10;
  const mod100 = n % 100;
  if (mod10 === 1 && mod100 !== 11) return `${n} ${one}`;
  if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) return `${n} ${few}`;
  return `${n} ${many}`;
}

function todayIso() {
  const now = new Date();
  const month = String(now.getMonth() + 1).padStart(2, "0");
  const day = String(now.getDate()).padStart(2, "0");
  return `${now.getFullYear()}-${month}-${day}`;
}

/* ---------- DOM-хелперы ---------- */

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

const SVG_NS = "http://www.w3.org/2000/svg";

function svgEl(tag, attrs = {}) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, String(value));
  return node;
}

function svgText(x, y, text, attrs = {}) {
  const node = svgEl("text", { x, y, ...attrs });
  node.textContent = text;
  return node;
}

function signedText(value, text) {
  return el("span", value < 0 ? "neg" : "", text);
}

function mpBadge(marketplace) {
  const wrap = el("span", "mp");
  const dot = el("span", "mp-dot");
  dot.style.background = MP_COLORS[marketplace] || "#8b94a3";
  wrap.appendChild(dot);
  wrap.appendChild(el("span", "", MP_LABELS[marketplace] || marketplace));
  return wrap;
}

/* ---------- API ---------- */

async function api(path, { method = "GET", body } = {}) {
  const init = { method, headers: {} };
  if (body !== undefined) {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(body);
  }
  const response = await fetch(path, init);
  let data = null;
  try {
    data = await response.json();
  } catch {
    data = null;
  }
  if (!response.ok) {
    const detail = data && typeof data.detail === "string" ? data.detail : `Ошибка запроса (${response.status})`;
    throw new Error(detail);
  }
  return data;
}

function listQuery() {
  const params = new URLSearchParams();
  if (state.from) params.set("from", state.from);
  if (state.to) params.set("to", state.to);
  if (state.productFilter) params.set("product_id", String(state.productFilter.id));
  const qs = params.toString();
  return qs ? `?${qs}` : "";
}

function periodQuery() {
  const params = new URLSearchParams();
  if (state.from) params.set("from", state.from);
  if (state.to) params.set("to", state.to);
  const qs = params.toString();
  return qs ? `?${qs}` : "";
}

function showGlobalError(message) {
  const node = $("global-error");
  node.textContent = message;
  node.hidden = false;
}

function hideGlobalError() {
  $("global-error").hidden = true;
}

function showFormError(node, message) {
  node.textContent = message;
  node.hidden = false;
}

function hideFormError(node) {
  node.textContent = "";
  node.hidden = true;
}

/* ---------- Загрузка данных ---------- */

async function refreshAll() {
  try {
    const period = periodQuery();
    const list = listQuery();
    const stockQuery = state.to ? `?as_of=${encodeURIComponent(state.to)}` : "";
    const [summary, byProduct, byMarketplace, stock, sales, purchases] = await Promise.all([
      api(`/api/summary${period}`),
      api(`/api/by-product${period}`),
      api(`/api/by-marketplace${period}`),
      api(`/api/stock${stockQuery}`),
      api(`/api/sales${list}`),
      api(`/api/purchases${list}`),
    ]);
    Object.assign(state, { summary, byProduct, byMarketplace, stock, sales, purchases });
    hideGlobalError();
    renderAll();
  } catch (err) {
    showGlobalError(err.message);
  }
}

async function refreshLists() {
  try {
    const list = listQuery();
    const [sales, purchases] = await Promise.all([
      api(`/api/sales${list}`),
      api(`/api/purchases${list}`),
    ]);
    state.sales = sales;
    state.purchases = purchases;
    renderSalesTable();
    renderPurchasesTable();
  } catch (err) {
    showGlobalError(err.message);
  }
}

function renderAll() {
  renderKpi();
  renderCharts();
  renderProductsTable();
  renderMarketplacesTable();
  renderStock();
  renderSalesTable();
  renderPurchasesTable();
  renderProductFilterBanner();
}

/* ---------- Таблица (общий рендер) ---------- */

function renderTable(table, columns, rows, options = {}) {
  const { onRowClick, rowClass, emptyText = "Нет данных за выбранный период" } = options;
  table.replaceChildren();

  const thead = el("thead");
  const headRow = el("tr");
  for (const col of columns) {
    const th = el("th", col.numeric ? "num" : "", col.label);
    th.scope = "col";
    headRow.appendChild(th);
  }
  thead.appendChild(headRow);
  table.appendChild(thead);

  const tbody = el("tbody");
  if (rows.length === 0) {
    const tr = el("tr");
    const td = el("td", "empty-cell", emptyText);
    td.colSpan = columns.length;
    tr.appendChild(td);
    tbody.appendChild(tr);
  } else {
    for (const row of rows) {
      const tr = el("tr");
      if (onRowClick) {
        tr.classList.add("row-click");
        tr.tabIndex = 0;
        tr.setAttribute("role", "button");
        tr.addEventListener("click", () => onRowClick(row));
        tr.addEventListener("keydown", (event) => {
          if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            onRowClick(row);
          }
        });
      }
      const extraClass = rowClass ? rowClass(row) : "";
      if (extraClass) tr.classList.add(extraClass);

      for (const col of columns) {
        const td = el("td", col.numeric ? "num" : "");
        const value = col.render(row);
        if (value instanceof Node) {
          td.appendChild(value);
        } else {
          td.textContent = value === null || value === undefined ? "—" : String(value);
        }
        tr.appendChild(td);
      }
      tbody.appendChild(tr);
    }
  }
  table.appendChild(tbody);
}

/* ---------- KPI ---------- */

function renderKpi() {
  const grid = $("kpi-grid");
  grid.replaceChildren();
  const s = state.summary;
  if (!s) return;

  const kinds = s.expenses_by_kind_kop;
  const cards = [
    {
      label: "Выручка",
      value: formatKop(s.revenue_kop),
      sub: `${plural(s.sales_count, "продажа", "продажи", "продаж")} · ${s.qty_sold} шт`,
    },
    {
      label: "Себестоимость (FIFO)",
      value: formatKop(s.cogs_kop),
      sub: `валовая прибыль ${formatKop(s.gross_profit_kop)}`,
    },
    {
      label: "Расходы",
      value: formatKop(s.expenses_kop),
      sub: `комиссия ${formatKop(kinds.commission)} · логистика ${formatKop(kinds.logistics)} · реклама ${formatKop(kinds.ads)}`,
    },
    {
      label: "Прибыль",
      value: formatKop(s.net_profit_kop),
      sub: `маржа ${formatMargin(s.net_margin)}`,
      featured: true,
      negative: s.net_profit_kop < 0,
    },
    {
      label: "Маржинальность",
      value: formatMargin(s.net_margin),
      sub: `валовая ${formatMargin(s.gross_margin)}`,
    },
    {
      label: "Стоимость остатков",
      value: formatKop(s.stock_value_kop),
      sub: state.to ? `на ${formatDate(state.to)}` : "на все данные",
    },
  ];

  for (const card of cards) {
    const node = el("article", "card kpi" + (card.featured ? " kpi-featured" : ""));
    node.appendChild(el("p", "kpi-label", card.label));
    node.appendChild(el("p", "kpi-value" + (card.negative ? " neg" : ""), card.value));
    node.appendChild(el("p", "kpi-sub", card.sub));
    grid.appendChild(node);
  }
}

/* ---------- Графики (SVG) ---------- */

function emptyChart(container, text = "Нет данных за выбранный период") {
  container.replaceChildren();
  container.appendChild(el("p", "chart-empty", text));
}

function renderCharts() {
  renderProductProfitChart();
  renderExpensesChart();
  renderMarketplaceRevenueChart();
}

function renderProductProfitChart() {
  const container = $("chart-product-profit");
  const rows = state.byProduct;
  if (!rows.length) {
    emptyChart(container);
    return;
  }
  const maxAbs = Math.max(...rows.map((row) => Math.abs(row.profit_kop)), 0);
  if (maxAbs === 0) {
    emptyChart(container);
    return;
  }

  const W = 340;
  const rowH = 46;
  const H = rows.length * rowH + 4;
  const svg = svgEl("svg", {
    viewBox: `0 0 ${W} ${H}`,
    role: "img",
    "aria-label": "Прибыль по товарам",
  });

  rows.forEach((row, index) => {
    const top = index * rowH;
    const negative = row.profit_kop < 0;
    svg.appendChild(svgText(0, top + 14, row.name, { "font-size": 12, fill: "#47505f" }));
    svg.appendChild(
      svgText(W, top + 14, formatKop(row.profit_kop), {
        "font-size": 12,
        "font-weight": 600,
        "text-anchor": "end",
        fill: negative ? "#b42318" : "#12161f",
      })
    );
    svg.appendChild(svgEl("rect", { x: 0, y: top + 24, width: W, height: 8, rx: 4, fill: "#eceef2" }));
    const width = Math.max(2, (Math.abs(row.profit_kop) / maxAbs) * W);
    svg.appendChild(
      svgEl("rect", {
        x: 0,
        y: top + 24,
        width,
        height: 8,
        rx: 4,
        fill: negative ? "#b42318" : "#2f5fe0",
      })
    );
  });

  container.replaceChildren(svg);
}

function renderExpensesChart() {
  const container = $("chart-expenses");
  const hint = $("chart-expenses-hint");
  const kinds = state.summary ? state.summary.expenses_by_kind_kop : null;
  const total = state.summary ? state.summary.expenses_kop : 0;
  hint.textContent = total > 0 ? formatKop(total) : "";
  if (!kinds || total <= 0) {
    emptyChart(container);
    return;
  }

  const W = 340;
  const barY = 6;
  const barH = 20;
  const rows = Object.keys(KIND_LABELS).map((key) => ({
    key,
    label: KIND_LABELS[key],
    amount: kinds[key] || 0,
  }));
  const H = barY + barH + 20 + rows.length * 24;
  const svg = svgEl("svg", {
    viewBox: `0 0 ${W} ${H}`,
    role: "img",
    "aria-label": "Структура расходов по видам",
  });

  const clipId = "clip-expenses-bar";
  const defs = svgEl("defs");
  const clip = svgEl("clipPath", { id: clipId });
  clip.appendChild(svgEl("rect", { x: 0, y: barY, width: W, height: barH, rx: 4 }));
  defs.appendChild(clip);
  svg.appendChild(defs);

  svg.appendChild(svgEl("rect", { x: 0, y: barY, width: W, height: barH, rx: 4, fill: "#eceef2" }));

  const segments = svgEl("g", { "clip-path": `url(#${clipId})` });
  let offset = 0;
  for (const row of rows) {
    if (row.amount <= 0) continue;
    const width = (row.amount / total) * W;
    segments.appendChild(
      svgEl("rect", {
        x: offset,
        y: barY,
        width: Math.max(width, 1.5),
        height: barH,
        fill: KIND_COLORS[row.key],
      })
    );
    offset += width;
  }
  svg.appendChild(segments);

  rows.forEach((row, index) => {
    const y = barY + barH + 24 + index * 24;
    svg.appendChild(svgEl("circle", { cx: 5, cy: y - 4, r: 4, fill: KIND_COLORS[row.key] }));
    svg.appendChild(svgText(16, y, row.label, { "font-size": 12, fill: "#47505f" }));
    svg.appendChild(
      svgText(W, y, formatKop(row.amount), {
        "font-size": 12,
        "text-anchor": "end",
        fill: "#12161f",
      })
    );
  });

  container.replaceChildren(svg);
}

function renderMarketplaceRevenueChart() {
  const container = $("chart-marketplace-revenue");
  const hint = $("chart-marketplace-hint");
  const rows = state.byMarketplace;
  const total = rows.reduce((acc, row) => acc + row.revenue_kop, 0);
  hint.textContent = total > 0 ? formatKop(total) : "";
  if (!rows.length || total <= 0) {
    emptyChart(container);
    return;
  }

  const W = 340;
  const H = 176;
  const top = 28;
  const baseline = 140;
  const plotH = baseline - top;
  const slot = W / rows.length;
  const barW = Math.min(64, slot * 0.42);
  const max = Math.max(...rows.map((row) => row.revenue_kop), 0);

  const svg = svgEl("svg", {
    viewBox: `0 0 ${W} ${H}`,
    role: "img",
    "aria-label": "Выручка по площадкам",
  });
  svg.appendChild(
    svgEl("line", { x1: 0, y1: baseline, x2: W, y2: baseline, stroke: "#e3e6eb", "stroke-width": 1 })
  );

  rows.forEach((row, index) => {
    const center = slot * index + slot / 2;
    const height = max > 0 ? (row.revenue_kop / max) * plotH : 0;
    const x = center - barW / 2;
    const y = baseline - height;
    svg.appendChild(
      svgEl("rect", {
        x,
        y,
        width: barW,
        height: Math.max(height, 0),
        rx: 4,
        fill: MP_COLORS[row.marketplace] || "#8b94a3",
      })
    );
    svg.appendChild(
      svgText(center, y - 8, formatKop(row.revenue_kop), {
        "font-size": 12,
        "font-weight": 600,
        "text-anchor": "middle",
        fill: "#12161f",
      })
    );
    svg.appendChild(
      svgText(center, baseline + 20, MP_LABELS[row.marketplace] || row.marketplace, {
        "font-size": 12,
        "text-anchor": "middle",
        fill: "#7b8494",
      })
    );
  });

  container.replaceChildren(svg);
}

/* ---------- Таблицы отчётов ---------- */

function renderProductsTable() {
  const columns = [
    { label: "Товар", render: (row) => `${row.sku} — ${row.name}` },
    { label: "Продано", numeric: true, render: (row) => row.qty_sold },
    { label: "Выручка", numeric: true, render: (row) => formatKop(row.revenue_kop) },
    { label: "Себестоимость", numeric: true, render: (row) => formatKop(row.cogs_kop) },
    { label: "Расходы", numeric: true, render: (row) => formatKop(row.expenses_kop) },
    {
      label: "Прибыль",
      numeric: true,
      render: (row) => signedText(row.profit_kop, formatKop(row.profit_kop)),
    },
    { label: "Маржа", numeric: true, render: (row) => formatMargin(row.margin) },
    { label: "Остаток", numeric: true, render: (row) => `${row.stock_qty} шт` },
    { label: "Стоимость остатка", numeric: true, render: (row) => formatKop(row.stock_value_kop) },
  ];
  renderTable($("products-table"), columns, state.byProduct, {
    onRowClick: toggleProductFilter,
    rowClass: (row) =>
      state.productFilter && state.productFilter.id === row.product_id ? "is-selected" : "",
    emptyText: "Нет товаров",
  });
}

function renderMarketplacesTable() {
  const columns = [
    { label: "Площадка", render: (row) => mpBadge(row.marketplace) },
    { label: "Продано", numeric: true, render: (row) => row.qty_sold },
    { label: "Выручка", numeric: true, render: (row) => formatKop(row.revenue_kop) },
    { label: "Себестоимость", numeric: true, render: (row) => formatKop(row.cogs_kop) },
    { label: "Комиссия", numeric: true, render: (row) => formatKop(row.commission_kop) },
    { label: "Логистика", numeric: true, render: (row) => formatKop(row.logistics_kop) },
    { label: "Реклама", numeric: true, render: (row) => formatKop(row.ads_kop) },
    {
      label: "Прибыль",
      numeric: true,
      render: (row) => signedText(row.profit_kop, formatKop(row.profit_kop)),
    },
    { label: "Маржа", numeric: true, render: (row) => formatMargin(row.margin) },
  ];
  renderTable($("marketplaces-table"), columns, state.byMarketplace, {
    emptyText: "Нет площадок",
  });
}

/* ---------- Остатки ---------- */

function renderStock() {
  const grid = $("stock-grid");
  const hint = $("stock-hint");
  grid.replaceChildren();
  const stock = state.stock;
  if (!stock) {
    hint.textContent = "";
    return;
  }
  const asOfText = stock.as_of ? `на ${formatDate(stock.as_of)}` : "на все данные";
  hint.textContent = `${asOfText} · итого ${formatKop(stock.total_value_kop)}`;
  if (!stock.products.length) {
    grid.appendChild(el("p", "chart-empty", "Нет товаров"));
    return;
  }

  for (const product of stock.products) {
    const selected =
      state.productFilter && state.productFilter.id === product.product_id ? " is-selected" : "";
    const card = el("div", "stock-item" + selected);

    const head = el("div", "stock-head");
    head.appendChild(el("span", "stock-name", `${product.sku} — ${product.name}`));
    const totals = el("div", "stock-totals");
    totals.appendChild(el("span", "stock-qty", `${product.qty} шт`));
    totals.appendChild(el("span", "stock-value", formatKop(product.value_kop)));
    head.appendChild(totals);
    card.appendChild(head);

    if (product.batches.length === 0) {
      card.appendChild(el("p", "stock-empty", "Нет остатка"));
    } else {
      const table = el("table", "batch-table");
      const thead = el("thead");
      const headRow = el("tr");
      for (const [label, numeric] of [
        ["Партия", false],
        ["Кол-во", true],
        ["Цена закупки", true],
        ["Сумма", true],
      ]) {
        const th = el("th", numeric ? "num" : "", label);
        th.scope = "col";
        headRow.appendChild(th);
      }
      thead.appendChild(headRow);
      table.appendChild(thead);

      const tbody = el("tbody");
      for (const batch of product.batches) {
        const tr = el("tr");
        tr.appendChild(el("td", "", formatDate(batch.purchase_date)));
        tr.appendChild(el("td", "num", `${batch.qty} шт`));
        tr.appendChild(el("td", "num", formatKop(batch.unit_cost_kop)));
        tr.appendChild(el("td", "num", formatKop(batch.value_kop)));
        tbody.appendChild(tr);
      }
      table.appendChild(tbody);
      const wrap = el("div", "table-wrap");
      wrap.appendChild(table);
      card.appendChild(wrap);
    }
    grid.appendChild(card);
  }
}

/* ---------- Списки операций ---------- */

function renderSalesTable() {
  const columns = [
    { label: "Дата", render: (row) => formatDate(row.sale_date) },
    { label: "Площадка", render: (row) => mpBadge(row.marketplace) },
    { label: "Товар", render: (row) => `${row.sku} — ${row.product_name}` },
    { label: "Кол-во", numeric: true, render: (row) => row.qty },
    { label: "Цена", numeric: true, render: (row) => formatKop(row.unit_price_kop) },
    { label: "Выручка", numeric: true, render: (row) => formatKop(row.revenue_kop) },
    {
      label: "Прибыль",
      numeric: true,
      render: (row) => signedText(row.profit_kop, formatKop(row.profit_kop)),
    },
    { label: "Маржа", numeric: true, render: (row) => formatMargin(row.margin) },
  ];
  renderTable($("sales-table"), columns, state.sales, {
    onRowClick: (row) => openSaleDetail(row.id),
    emptyText: "Нет продаж за выбранный период",
  });
  $("sales-count-hint").textContent = state.sales.length
    ? `${plural(state.sales.length, "продажа", "продажи", "продаж")} · клик по строке — детализация`
    : "";
}

function renderPurchasesTable() {
  const columns = [
    { label: "Дата", render: (row) => formatDate(row.purchase_date) },
    { label: "Товар", render: (row) => `${row.sku} — ${row.product_name}` },
    { label: "Кол-во", numeric: true, render: (row) => row.qty },
    { label: "Цена закупки", numeric: true, render: (row) => formatKop(row.unit_cost_kop) },
    { label: "Сумма", numeric: true, render: (row) => formatKop(row.total_kop) },
    { label: "Документ", render: (row) => row.doc_no || "—" },
  ];
  renderTable($("purchases-table"), columns, state.purchases, {
    emptyText: "Нет поступлений за выбранный период",
  });
  $("purchases-count-hint").textContent = state.purchases.length
    ? plural(state.purchases.length, "поступление", "поступления", "поступлений")
    : "";
}

/* ---------- Фильтр по товару ---------- */

function renderProductFilterBanner() {
  const banner = $("operations-head");
  if (!state.productFilter) {
    banner.hidden = true;
    $("operations-filter-text").textContent = "";
    return;
  }
  banner.hidden = false;
  $("operations-filter-text").textContent = `Операции по товару: ${state.productFilter.name}`;
}

function toggleProductFilter(row) {
  if (state.productFilter && state.productFilter.id === row.product_id) {
    state.productFilter = null;
  } else {
    state.productFilter = { id: row.product_id, name: row.name };
  }
  renderProductsTable();
  renderStock();
  renderProductFilterBanner();
  refreshLists();
}

/* ---------- Детализация продажи ---------- */

async function openSaleDetail(saleId) {
  try {
    const detail = await api(`/api/sales/${saleId}`);
    renderSaleDetail(detail);
    openDrawer();
  } catch (err) {
    showGlobalError(err.message);
  }
}

function renderSaleDetail(detail) {
  $("drawer-eyebrow").textContent = `${formatDate(detail.sale_date)} · ${
    MP_LABELS[detail.marketplace] || detail.marketplace
  }`;
  $("drawer-title").textContent = `Продажа #${detail.id} — ${detail.product_name}`;

  const body = $("drawer-body");
  body.replaceChildren();

  body.appendChild(
    el("p", "drawer-meta", `${detail.qty} шт × ${formatKop(detail.unit_price_kop)} · ${detail.sku}`)
  );

  // Состав FIFO
  const fifoSection = el("section", "drawer-section");
  fifoSection.appendChild(el("h3", "drawer-h3", "Состав FIFO"));
  if (!detail.fifo_layers.length) {
    fifoSection.appendChild(el("p", "muted", "Слои не найдены"));
  } else {
    const table = el("table", "detail-table");
    const thead = el("thead");
    const headRow = el("tr");
    for (const [label, numeric] of [
      ["Партия", false],
      ["Кол-во", true],
      ["Цена", true],
      ["Сумма", true],
    ]) {
      const th = el("th", numeric ? "num" : "", label);
      th.scope = "col";
      headRow.appendChild(th);
    }
    thead.appendChild(headRow);
    table.appendChild(thead);

    const tbody = el("tbody");
    for (const layer of detail.fifo_layers) {
      const tr = el("tr");
      const batchCell = el("td");
      batchCell.appendChild(el("span", "", formatDate(layer.purchase_date)));
      if (layer.doc_no) batchCell.appendChild(el("span", "cell-meta", ` · ${layer.doc_no}`));
      tr.appendChild(batchCell);
      tr.appendChild(el("td", "num", `${layer.qty} шт`));
      tr.appendChild(el("td", "num", formatKop(layer.unit_cost_kop)));
      tr.appendChild(el("td", "num", formatKop(layer.cost_kop)));
      tbody.appendChild(tr);
    }
    table.appendChild(tbody);
    fifoSection.appendChild(table);
  }
  body.appendChild(fifoSection);

  // Расходы
  const expensesSection = el("section", "drawer-section");
  expensesSection.appendChild(el("h3", "drawer-h3", "Расходы"));
  if (!detail.expenses.length) {
    expensesSection.appendChild(el("p", "muted", "Расходов нет"));
  } else {
    const table = el("table", "detail-table");
    const thead = el("thead");
    const headRow = el("tr");
    for (const [label, numeric] of [
      ["Вид", false],
      ["Сумма", true],
    ]) {
      const th = el("th", numeric ? "num" : "", label);
      th.scope = "col";
      headRow.appendChild(th);
    }
    thead.appendChild(headRow);
    table.appendChild(thead);

    const tbody = el("tbody");
    for (const expense of detail.expenses) {
      const tr = el("tr");
      tr.appendChild(el("td", "", KIND_LABELS[expense.kind] || expense.kind));
      tr.appendChild(el("td", "num", formatKop(expense.amount_kop)));
      tbody.appendChild(tr);
    }
    table.appendChild(tbody);
    expensesSection.appendChild(table);
  }
  body.appendChild(expensesSection);

  // Итоги
  const totals = el("section", "drawer-section drawer-totals");
  totals.appendChild(el("h3", "drawer-h3", "Итоги"));
  const rows = [
    ["Выручка", formatKop(detail.revenue_kop)],
    ["Себестоимость (FIFO)", formatKop(detail.cogs_kop)],
    ["Валовая прибыль", formatKop(detail.gross_profit_kop)],
    ["Расходы", formatKop(detail.expenses_kop)],
    ["Прибыль", formatKop(detail.net_profit_kop)],
    ["Маржа", formatMargin(detail.margin)],
  ];
  for (const [label, value] of rows) {
    const isKey = label === "Прибыль";
    const row = el("div", "total-row" + (isKey ? " total-row-key" : ""));
    row.appendChild(el("span", "total-label", label));
    row.appendChild(
      el(
        "span",
        "total-value" + (isKey && detail.net_profit_kop < 0 ? " neg" : ""),
        value
      )
    );
    totals.appendChild(row);
  }
  body.appendChild(totals);
}

function openDrawer() {
  state.lastFocus = document.activeElement;
  $("drawer-backdrop").hidden = false;
  $("detail-drawer").hidden = false;
  $("drawer-close").focus();
}

function closeDrawer() {
  $("detail-drawer").hidden = true;
  $("drawer-backdrop").hidden = true;
  if (state.lastFocus && typeof state.lastFocus.focus === "function") {
    state.lastFocus.focus();
  }
  state.lastFocus = null;
}

/* ---------- Период ---------- */

function applyPeriod(from, to, presetName) {
  state.from = from;
  state.to = to;
  $("date-from").value = from;
  $("date-to").value = to;
  for (const btn of document.querySelectorAll(".preset")) {
    btn.classList.toggle("is-active", btn.dataset.preset === presetName);
  }
  refreshAll();
}

function onDateChange() {
  state.from = $("date-from").value;
  state.to = $("date-to").value;
  for (const btn of document.querySelectorAll(".preset")) btn.classList.remove("is-active");
  refreshAll();
}

/* ---------- Формы ---------- */

function parseQty(raw) {
  const text = String(raw).trim();
  if (!/^\d+$/.test(text)) return null;
  return Number(text);
}

function parseRubToKop(raw) {
  const text = String(raw).trim().replace(",", ".");
  if (text === "") return null;
  const match = /^(\d+)(?:\.(\d{1,2}))?$/.exec(text);
  if (!match) return null;
  return Number(match[1]) * 100 + Number((match[2] || "").padEnd(2, "0"));
}

function fillProductSelects() {
  for (const select of [$("sale-product"), $("purchase-product")]) {
    select.replaceChildren();
    for (const product of state.products) {
      const option = el("option", "", `${product.sku} — ${product.name}`);
      option.value = String(product.id);
      select.appendChild(option);
    }
  }
}

async function handleSaleSubmit(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const errorNode = $("sale-form-error");
  hideFormError(errorNode);

  const productId = Number(form.elements.product_id.value);
  const saleDate = form.elements.sale_date.value;
  const qty = parseQty(form.elements.qty.value);
  const unitPrice = parseRubToKop(form.elements.unit_price.value);

  if (!productId) return showFormError(errorNode, "Выберите товар");
  if (!saleDate) return showFormError(errorNode, "Укажите дату продажи");
  if (qty === null || qty <= 0) {
    return showFormError(errorNode, "Количество должно быть целым числом больше 0");
  }
  if (unitPrice === null) {
    return showFormError(errorNode, "Укажите цену числом (до 2 знаков после запятой)");
  }

  const expenses = [];
  for (const kind of Object.keys(KIND_LABELS)) {
    const raw = form.elements[`exp_${kind}`].value;
    const amount = raw.trim() === "" ? 0 : parseRubToKop(raw);
    if (amount === null) {
      return showFormError(
        errorNode,
        `Расход «${KIND_LABELS[kind]}»: укажите число (до 2 знаков после запятой)`
      );
    }
    if (amount > 0) expenses.push({ kind, amount_kop: amount });
  }

  const submitBtn = form.querySelector("button[type=submit]");
  submitBtn.disabled = true;
  try {
    await api("/api/sales", {
      method: "POST",
      body: {
        product_id: productId,
        marketplace: form.elements.marketplace.value,
        sale_date: saleDate,
        qty,
        unit_price_kop: unitPrice,
        expenses,
      },
    });
    form.elements.qty.value = "1";
    form.elements.unit_price.value = "";
    for (const kind of Object.keys(KIND_LABELS)) {
      form.elements[`exp_${kind}`].value = "0";
    }
    await refreshAll();
  } catch (err) {
    showFormError(errorNode, err.message);
  } finally {
    submitBtn.disabled = false;
  }
}

async function handlePurchaseSubmit(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const errorNode = $("purchase-form-error");
  hideFormError(errorNode);

  const productId = Number(form.elements.product_id.value);
  const purchaseDate = form.elements.purchase_date.value;
  const qty = parseQty(form.elements.qty.value);
  const unitCost = parseRubToKop(form.elements.unit_cost.value);

  if (!productId) return showFormError(errorNode, "Выберите товар");
  if (!purchaseDate) return showFormError(errorNode, "Укажите дату поступления");
  if (qty === null || qty <= 0) {
    return showFormError(errorNode, "Количество должно быть целым числом больше 0");
  }
  if (unitCost === null) {
    return showFormError(errorNode, "Укажите цену закупки числом (до 2 знаков после запятой)");
  }

  const body = {
    product_id: productId,
    purchase_date: purchaseDate,
    qty,
    unit_cost_kop: unitCost,
  };
  const docNo = form.elements.doc_no.value.trim();
  if (docNo) body.doc_no = docNo;

  const submitBtn = form.querySelector("button[type=submit]");
  submitBtn.disabled = true;
  try {
    await api("/api/purchases", { method: "POST", body });
    form.elements.qty.value = "1";
    form.elements.unit_cost.value = "";
    form.elements.doc_no.value = "";
    await refreshAll();
  } catch (err) {
    showFormError(errorNode, err.message);
  } finally {
    submitBtn.disabled = false;
  }
}

async function handleReset() {
  if (!window.confirm("Пересоздать демо-данные? Добавленные операции будут удалены.")) return;
  try {
    await api("/api/reset", { method: "POST" });
    state.productFilter = null;
    renderProductFilterBanner();
    await refreshAll();
  } catch (err) {
    showGlobalError(err.message);
  }
}

/* ---------- Инициализация ---------- */

function bindEvents() {
  $("date-from").addEventListener("change", onDateChange);
  $("date-to").addEventListener("change", onDateChange);

  for (const btn of document.querySelectorAll(".preset")) {
    btn.addEventListener("click", () => {
      if (btn.dataset.preset === "all") applyPeriod("", "", "all");
      else if (btn.dataset.preset === "december") applyPeriod("2026-12-01", "2026-12-31", "december");
    });
  }

  $("reset-btn").addEventListener("click", handleReset);
  $("sale-form").addEventListener("submit", handleSaleSubmit);
  $("purchase-form").addEventListener("submit", handlePurchaseSubmit);
  $("clear-product-filter").addEventListener("click", () => {
    state.productFilter = null;
    renderProductsTable();
    renderStock();
    renderProductFilterBanner();
    refreshLists();
  });

  $("drawer-close").addEventListener("click", closeDrawer);
  $("drawer-backdrop").addEventListener("click", closeDrawer);
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !$("detail-drawer").hidden) closeDrawer();
  });
}

async function init() {
  const today = todayIso();
  document.querySelector("#sale-form [name=sale_date]").value = today;
  document.querySelector("#purchase-form [name=purchase_date]").value = today;
  const allPreset = document.querySelector('.preset[data-preset="all"]');
  if (allPreset) allPreset.classList.add("is-active");

  bindEvents();

  try {
    state.products = await api("/api/products");
  } catch (err) {
    showGlobalError(err.message);
    return;
  }
  fillProductSelects();
  await refreshAll();
}

init();

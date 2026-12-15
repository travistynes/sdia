"use strict";

/* ------------------------------------------------------------------ */
/* Constants                                                           */
/* ------------------------------------------------------------------ */
const PALETTE = [
  "#5b9dff",
  "#ff6b6b",
  "#2dd4bf",
  "#fbbf24",
  "#a78bfa",
  "#f472b6",
  "#38bdf8",
  "#a3e635",
  "#fb923c",
  "#818cf8",
];
const LEGACY_COLOR_MAP = {
  "#2563eb": "#5b9dff",
  "#dc2626": "#ff6b6b",
  "#059669": "#2dd4bf",
  "#d97706": "#fbbf24",
  "#7c3aed": "#a78bfa",
  "#db2777": "#f472b6",
  "#0891b2": "#38bdf8",
  "#65a30d": "#a3e635",
  "#ea580c": "#fb923c",
  "#4f46e5": "#818cf8",
};
const MAX_COMPARE = 10;
const DISPLAY_MODE = "growth_10k";
const SVG_NS = "http://www.w3.org/2000/svg";
const DEFAULT_STRATEGY = "buy_and_hold";
const FALLBACK_STRATEGIES = [
  {
    id: "buy_and_hold",
    name: "Buy and Hold",
    short_name: "Buy & Hold",
    description: "Stay fully invested for the whole window.",
  },
  {
    id: "daily_momentum",
    name: "Daily Momentum (Long/Cash)",
    short_name: "Daily Momentum",
    description: "Hold the basket after an up day and cash after a down day.",
  },
];
const REBALANCE_LABELS = {
  none: "No periodic rebalance",
  monthly: "Monthly rebalance",
  quarterly: "Quarterly rebalance",
  annual: "Annual rebalance",
};
const MONTH_NAMES = [
  "Jan", "Feb", "Mar", "Apr", "May", "Jun",
  "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
];
const HEATMAP_MONTH_SCALE_PCT = 5;
const HEATMAP_ANNUAL_SCALE_PCT = 20;

/* ------------------------------------------------------------------ */
/* DOM                                                                 */
/* ------------------------------------------------------------------ */
const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

const dom = {
  datasetBadge: $("#dataset-badge"),
  presets: $("#presets"),
  start: $("#start-date"),
  end: $("#end-date"),
  rangeNote: $("#range-note"),
  dbAction: $("#db-action-btn"),
  workspace: $("#workspace"),
  databaseEmpty: $("#database-empty"),
  databaseEmptyDetail: $("#database-empty-detail"),
  databaseEmptyError: $("#database-empty-error"),
  ingestCard: $("#ingest-card"),
  ingestTitle: $("#ingest-title"),
  ingestMessage: $("#ingest-message"),
  ingestPercent: $("#ingest-percent"),
  ingestProgress: $("#ingest-progress"),
  ingestBar: $("#ingest-bar"),
  ingestFoot: $("#ingest-foot"),
  newBasket: $("#new-basket-btn"),
  basketList: $("#basket-list"),
  globalAlert: $("#global-alert"),
  metricCards: $("#metric-cards"),
  metricsNote: $("#metrics-note"),
  chartPanel: $("#chart-panel"),
  chartSubtitle: $("#chart-subtitle"),
  chartWrap: $("#chart-wrap"),
  chart: $("#chart"),
  chartEmpty: $("#chart-empty"),
  chartTooltip: $("#chart-tooltip"),
  legend: $("#legend"),
  showAll: $("#show-all-btn"),
  download: $("#download-csv"),
  detailRange: $("#detail-range"),
  heatmapPanel: $("#heatmap-panel"),
  heatmapSubtitle: $("#heatmap-subtitle"),
  heatmapSelect: $("#heatmap-series"),
  heatmapWrap: $("#heatmap-wrap"),
  heatmapTable: $("#heatmap-table"),
  heatmapHead: $("#heatmap-head"),
  heatmapBody: $("#heatmap-body"),
  heatmapTooltip: $("#heatmap-tooltip"),
  heatmapEmpty: $("#heatmap-empty"),
  metricsBody: $("#metrics-tbody"),
  dialog: $("#editor-dialog"),
  form: $("#editor-form"),
  editorTitle: $("#editor-title"),
  editorClose: $("#editor-close"),
  editorName: $("#editor-name"),
  editorRebalance: $("#editor-rebalance"),
  editorStrategy: $("#editor-strategy"),
  editorStrategyHint: $("#editor-strategy-hint"),
  editorError: $("#editor-error"),
  editorDelete: $("#editor-delete"),
  editorCancel: $("#editor-cancel"),
  editorSave: $("#editor-save"),
  search: $("#ticker-search"),
  sector: $("#sector-filter"),
  selectAllHint: $("#select-all-hint"),
  addSectorAll: $("#add-sector-all"),
  searchCount: $("#search-count"),
  searchResults: $("#search-results"),
  selectedList: $("#selected-list"),
  selectedCount: $("#selected-count"),
  clearTickers: $("#clear-tickers"),
  weightSummary: $("#weight-summary"),
  swatches: $("#color-swatches"),
  toast: $("#toast"),
};

/* ------------------------------------------------------------------ */
/* State                                                               */
/* ------------------------------------------------------------------ */
const state = {
  meta: null,
  tickers: [],
  sectors: [],
  strategies: [],
  baskets: [],
  activeIds: new Set(),
  hiddenIds: new Set(),
  expandedSeriesIds: new Set(),
  range: { start: null, end: null },
  activePreset: null,
  result: null,
  requestSeq: 0,
  loading: false,
  uiError: null,
  editor: null,
  chartGeometry: null,
  chartDrag: null,
  heatmapSeriesId: null,
  heatmapCells: new Map(),
  hoverIndex: null,
  refreshTimer: null,
  toastTimer: null,
  dbAvailable: false,
  dbStatus: null,
  ingest: null,
  ingestPoll: null,
  ingestHandled: false,
  buildInProgress: false,
};

/* ------------------------------------------------------------------ */
/* Formatting                                                          */
/* ------------------------------------------------------------------ */
const nf = new Intl.NumberFormat("en-US");
const nf2 = new Intl.NumberFormat("en-US", {
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});
const fmtLongDate = new Intl.DateTimeFormat("en-US", {
  month: "short",
  day: "numeric",
  year: "numeric",
  timeZone: "UTC",
});
const fmtDayDate = new Intl.DateTimeFormat("en-US", {
  month: "short",
  day: "numeric",
  year: "numeric",
  timeZone: "UTC",
});
const fmtMonthYear = new Intl.DateTimeFormat("en-US", {
  month: "short",
  year: "numeric",
  timeZone: "UTC",
});
const fmtYear = new Intl.DateTimeFormat("en-US", {
  year: "numeric",
  timeZone: "UTC",
});

function parseIso(iso) {
  return new Date(`${iso}T00:00:00Z`);
}

function toIso(date) {
  return date.toISOString().slice(0, 10);
}

function localIsoDate(date = new Date()) {
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

function formatDate(iso, short = false) {
  if (!iso) return "—";
  return (short ? fmtMonthYear : fmtLongDate).format(parseIso(iso));
}

function formatWeightNumber(value) {
  if (!Number.isFinite(value)) return "0";
  return String(Math.round(value * 10000) / 10000);
}

function fmtPct(value, digits = 2) {
  if (value == null || !Number.isFinite(value)) return "—";
  const sign = value > 0 ? "+" : "";
  return `${sign}${value.toFixed(digits)}%`;
}

function fmtMoney(value) {
  if (value == null || !Number.isFinite(value)) return "—";
  return `$${nf.format(Math.round(value))}`;
}

function fmtDisplayValue(value, mode = DISPLAY_MODE) {
  if (value == null || !Number.isFinite(value)) return "—";
  if (mode === "growth_10k") return fmtMoney(value);
  if (mode === "base_100") return nf2.format(value);
  return fmtPct(value);
}

function compactNumber(value) {
  const abs = Math.abs(value);
  if (abs >= 1_000_000) {
    return `${(value / 1_000_000).toFixed(1).replace(/\.0$/, "")}M`;
  }
  if (abs >= 1_000) {
    return `${(value / 1_000).toFixed(1).replace(/\.0$/, "")}k`;
  }
  return `${Math.round(value)}`;
}

function fmtMoneyCompact(value) {
  if (value == null || !Number.isFinite(value)) return "—";
  return `$${compactNumber(value)}`;
}

function fmtAxisValue(value, mode, step) {
  if (mode === "growth_10k") return `$${compactNumber(value)}`;
  if (mode === "base_100") return value.toFixed(step < 1 ? 1 : 0);
  return `${value.toFixed(step < 1 ? 1 : 0)}%`;
}

function displayReturn(value, mode) {
  if (value == null) return null;
  if (mode === "pct") return value;
  const base = mode === "growth_10k" ? 10000 : 100;
  return (value / base - 1) * 100;
}

function escapeHtml(value) {
  return String(value ?? "").replace(
    /[&<>"']/g,
    (char) =>
      ({
        "&": "&amp;",
        "<": "&lt;",
        ">": "&gt;",
        '"': "&quot;",
        "'": "&#39;",
      })[char]
  );
}

function displayColor(color) {
  if (typeof color !== "string" || !/^#[0-9a-f]{6}$/i.test(color)) return null;
  const normalized = color.toLowerCase();
  return LEGACY_COLOR_MAP[normalized] || normalized;
}

function colorOf(basket) {
  const color = displayColor(basket?.color);
  if (color) return color;
  const index = state.baskets.findIndex((item) => item.id === basket?.id);
  return PALETTE[(index < 0 ? 0 : index) % PALETTE.length];
}

function seriesColor(series) {
  return displayColor(series?.color) || colorOf(series);
}

function strategyOptions() {
  const strategies =
    Array.isArray(state.strategies) && state.strategies.length
      ? state.strategies
      : FALLBACK_STRATEGIES;
  return strategies.filter((strategy) => strategy && strategy.id);
}

function strategyById(id) {
  return (
    strategyOptions().find((strategy) => strategy.id === id) ||
    strategyOptions().find((strategy) => strategy.id === DEFAULT_STRATEGY) ||
    FALLBACK_STRATEGIES[0]
  );
}

function strategyShortName(id) {
  const strategy = strategyById(id);
  return strategy.short_name || strategy.name || id || "Buy & Hold";
}

function strategyName(id) {
  const strategy = strategyById(id);
  return strategy.name || strategy.short_name || id || "Buy and Hold";
}

/* ------------------------------------------------------------------ */
/* API                                                                 */
/* ------------------------------------------------------------------ */
function normalizeDetail(detail) {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail
      .map((item) => {
        if (typeof item === "string") return item;
        if (item && typeof item.msg === "string") {
          const where = Array.isArray(item.loc) ? item.loc.slice(1).join(".") : "";
          return where ? `${where}: ${item.msg}` : item.msg;
        }
        return JSON.stringify(item);
      })
      .join("; ");
  }
  return detail ? JSON.stringify(detail) : "";
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  if (!response.ok) {
    let message = `Request failed (${response.status}).`;
    try {
      const body = await response.json();
      message = normalizeDetail(body.detail) || message;
    } catch {
      /* keep fallback */
    }
    throw new Error(message);
  }
  if (response.status === 204) return null;
  return response.json();
}

/* ------------------------------------------------------------------ */
/* Date helpers                                                        */
/* ------------------------------------------------------------------ */
function startOfYear(iso) {
  return `${iso.slice(0, 4)}-01-01`;
}

function shiftYears(iso, years) {
  const date = parseIso(iso);
  const month = date.getUTCMonth();
  const target = new Date(
    Date.UTC(date.getUTCFullYear() - years, month, date.getUTCDate())
  );
  if (target.getUTCMonth() !== month) target.setUTCDate(0);
  return toIso(target);
}

function clampIso(iso, min, max) {
  if (!iso) return min;
  if (iso < min) return min;
  if (iso > max) return max;
  return iso;
}

function presetRange(preset) {
  if (!state.meta) return { start: state.range.start, end: state.range.end };
  const min = state.meta.date_min;
  const max = state.meta.date_max;
  // Quick ranges always anchor to the latest available data date.
  if (preset === "max") return { start: min, end: max };
  const end = max;
  if (preset === "ytd") {
    return { start: clampIso(startOfYear(end), min, max), end };
  }
  const years = { "1y": 1, "3y": 3, "5y": 5, "10y": 10 }[preset];
  const start = clampIso(shiftYears(end, years), min, max);
  return { start, end };
}

/* ------------------------------------------------------------------ */
/* Init                                                                */
/* ------------------------------------------------------------------ */
(async function init() {
  bindEvents();
  renderBasketList();
  renderAll();
  await initialiseDatabase();
})();

async function initialiseDatabase() {
  try {
    const status = await api("/api/db/status");
    state.dbStatus = status;
    applyDatabaseStatus(status);

    if (status.available) {
      await loadMarketData({ preserve: false });
    } else {
      showDatabaseUnavailable(status);
    }

    const job = status.ingest;
    if (job && job.state === "running") {
      state.buildInProgress = true;
      showIngest(job);
      startIngestPolling();
    } else if (job && job.state === "error") {
      showIngest(job);
    }
  } catch (error) {
    dom.datasetBadge.textContent = "Database status unavailable";
    state.uiError = error.message;
    renderAll();
    showDatabaseUnavailable({ error: error.message, database: "stocks.sqlite" });
  }
}

function setControlsEnabled(enabled) {
  dom.start.disabled = !enabled;
  dom.end.disabled = !enabled;
  dom.newBasket.disabled = !enabled;
  $$("button[data-preset]", dom.presets).forEach((button) => {
    button.disabled = !enabled;
  });
}

function applyDatabaseStatus(status) {
  state.dbStatus = status;
  state.dbAvailable = Boolean(status.available);
  dom.workspace.hidden = !state.dbAvailable;
  dom.databaseEmpty.hidden = state.dbAvailable;
  setControlsEnabled(state.dbAvailable);
  if (state.dbAvailable) {
    dom.datasetBadge.textContent = `${status.database} · ${nf.format(
      status.ticker_count
    )} tickers · ${formatDate(status.date_min)} – ${formatDate(status.date_max)}`;
    dom.datasetBadge.title = `${nf.format(
      status.price_rows
    )} adjusted-close rows. Coverage: ${status.date_min} to ${status.date_max}.`;
    dom.databaseEmptyError.hidden = true;
  } else {
    dom.datasetBadge.textContent = `${status.database || "stocks.sqlite"} · not built`;
    dom.datasetBadge.title =
      status.error || "Build stocks.sqlite to use Basket Lab.";
    dom.rangeNote.textContent = "No database yet";
  }
  updateDbActionButton();
}

function updateDbActionButton() {
  if (state.buildInProgress) {
    dom.dbAction.disabled = true;
    dom.dbAction.textContent =
      state.ingest?.mode === "incremental" ? "Updating…" : "Building…";
    return;
  }
  dom.dbAction.disabled = false;
  dom.dbAction.textContent = state.dbAvailable
    ? "Update database"
    : "Build database";
}

function showDatabaseUnavailable(status) {
  state.meta = null;
  state.tickers = [];
  state.sectors = [];
  state.strategies = [];
  state.baskets = [];
  state.activeIds.clear();
  state.result = null;
  state.dbAvailable = false;
  dom.workspace.hidden = true;
  dom.databaseEmpty.hidden = false;
  dom.databaseEmptyDetail.textContent = status.available === false && status.error
    ? "The existing database could not be read. A full build will replace it."
    : "Progress appears above; detailed logs print in the terminal. No current-day partial prices are imported.";
  if (status.error) {
    dom.databaseEmptyError.textContent = status.error;
    dom.databaseEmptyError.hidden = false;
  } else {
    dom.databaseEmptyError.hidden = true;
  }
  dom.datasetBadge.textContent = `${status.database || "stocks.sqlite"} · not built`;
  dom.datasetBadge.title = status.error || "Build stocks.sqlite to use Basket Lab.";
  dom.rangeNote.textContent = "No database yet";
  setControlsEnabled(false);
  updateDbActionButton();
}

async function loadMarketData({ preserve = false } = {}) {
  const previous =
    preserve && state.meta
      ? {
          range: { ...state.range },
          activeIds: new Set(state.activeIds),
          hiddenIds: new Set(state.hiddenIds),
          oldDateMax: state.meta.date_max,
          activePreset:
            dom.presets.querySelector("button.is-active")?.dataset.preset || null,
        }
      : null;

  const [meta, basketData] = await Promise.all([
    api("/api/meta"),
    api("/api/baskets"),
  ]);
  state.meta = meta;
  state.tickers = meta.tickers || [];
  state.strategies = meta.strategies || FALLBACK_STRATEGIES;
  state.sectors = [...new Set(state.tickers.map((ticker) => ticker.sector))]
    .filter(Boolean)
    .sort((a, b) => a.localeCompare(b));
  state.baskets = basketData.baskets || [];

  if (previous) {
    state.hiddenIds = previous.hiddenIds;
  } else {
    state.hiddenIds = new Set();
  }

  const min = meta.date_min;
  const max = meta.date_max;
  const today = localIsoDate();
  // Native date pickers offer a "Today" shortcut. Keep today selectable even
  // when the stored market data ends earlier; the compare API clamps the
  // effective window and reports the adjustment.
  const inputMin = today < min ? today : min;
  const inputMax = today > max ? today : max;
  dom.start.min = inputMin;
  dom.start.max = inputMax;
  dom.end.min = inputMin;
  dom.end.max = inputMax;

  let start = clampIso(startOfYear(max), min, max);
  let end = max;
  if (start >= end) {
    start = clampIso(shiftYears(end, 5), min, max);
  }
  if (previous) {
    end = clampIso(previous.range.end, min, max);
    const wasAtOldMax = previous.range.end >= previous.oldDateMax;
    const years = { "1y": 1, "3y": 3, "5y": 5, "10y": 10 }[
      previous.activePreset
    ];
    if (previous.activePreset === "max") {
      start = min;
      end = max;
    } else if (previous.activePreset === "ytd") {
      if (wasAtOldMax) end = max;
      start = clampIso(startOfYear(end), min, max);
    } else if (years) {
      if (wasAtOldMax) end = max;
      start = clampIso(shiftYears(end, years), min, max);
    } else {
      start = clampIso(previous.range.start, min, max);
    }
    if (!start || !end || start >= end) {
      start = clampIso(startOfYear(max), min, max);
      end = max;
      if (start >= end) {
        start = clampIso(shiftYears(end, 5), min, max);
      }
    }
  }
  state.range = { start, end };
  state.activePreset = previous ? previous.activePreset : null;
  dom.start.value = start;
  dom.end.value = end;

  renderSectorOptions();
  const preservedActive = previous
    ? state.baskets
        .filter((basket) => previous.activeIds.has(basket.id))
        .map((basket) => basket.id)
        .slice(0, MAX_COMPARE)
    : [];
  state.activeIds = new Set(
    preservedActive.length
      ? preservedActive
      : state.baskets.slice(0, 3).map((basket) => basket.id)
  );
  state.result = null;

  dom.datasetBadge.textContent = `${meta.database} · ${nf.format(
    meta.ticker_count
  )} tickers · ${formatDate(meta.date_min)} – ${formatDate(meta.date_max)}`;
  dom.datasetBadge.title = `${nf.format(
    meta.price_rows
  )} adjusted-close rows. Coverage: ${meta.date_min} to ${meta.date_max}.`;
  dom.workspace.hidden = false;
  dom.databaseEmpty.hidden = true;
  dom.databaseEmptyError.hidden = true;
  setControlsEnabled(true);
  renderBasketList();
  updatePresetState();
  updateRangeNote();
  updateDbActionButton();

  if (state.activeIds.size > 0) {
    await refresh();
  } else {
    renderAll();
  }
}

async function startIngestion() {
  if (state.buildInProgress) return;
  state.buildInProgress = true;
  updateDbActionButton();
  try {
    const job = await api("/api/ingest", { method: "POST" });
    state.ingest = job;
    showIngest(job);
    startIngestPolling();
  } catch (error) {
    try {
      const job = await api("/api/ingest/status");
      if (job.state === "running") {
        state.ingest = job;
        showIngest(job);
        startIngestPolling();
        return;
      }
    } catch {
      /* ignore secondary status failure */
    }
    state.buildInProgress = false;
    updateDbActionButton();
    toast(error.message, true);
  }
}

function showIngest(job) {
  state.ingest = job;
  const running = job.state === "running";
  state.buildInProgress = running;
  dom.ingestCard.hidden = false;
  dom.ingestCard.classList.toggle("is-error", job.state === "error");
  dom.ingestCard.classList.toggle("is-success", job.state === "success");
  if (!state.dbAvailable) {
    if (running) dom.databaseEmpty.hidden = true;
    else if (job.state === "error") dom.databaseEmpty.hidden = false;
  }
  const upToDate =
    job.state === "success" && job.summary && job.summary.up_to_date === true;
  dom.ingestTitle.textContent =
    job.state === "success"
      ? upToDate
        ? "Database up to date"
        : "Database ready"
      : job.state === "error"
        ? "Database build failed"
        : job.mode === "incremental"
          ? "Updating market database…"
          : "Building market database…";
  dom.ingestMessage.textContent = job.message || "Working…";
  const percent = job.state === "success" ? 100 : Number(job.percent || 0);
  dom.ingestPercent.textContent = `${Math.round(percent)}%`;
  dom.ingestBar.style.width = `${Math.max(0, Math.min(100, percent))}%`;
  dom.ingestProgress.setAttribute(
    "aria-valuenow",
    String(Math.round(Math.max(0, Math.min(100, percent))))
  );
  if (running) {
    dom.ingestFoot.textContent =
      job.total > 0
        ? `Detailed download logs print in the terminal · ${nf.format(
            job.current
          )} / ${nf.format(job.total)} tickers processed.`
        : "Detailed download logs print in the terminal.";
  } else if (job.state === "success") {
    const summary = job.summary || {};
    const failed = (summary.tickers_failed || []).length;
    const netNew = Number(summary.net_new_rows);
    const netLabel =
      job.mode === "incremental" && Number.isFinite(netNew)
        ? netNew > 0
          ? ` · ${nf.format(netNew)} new rows`
          : " · no newer completed rows"
        : "";
    dom.ingestFoot.textContent = upToDate
      ? summary.date_max
        ? `Already up to date through ${formatDate(summary.date_max)}.`
        : "Already up to date."
      : summary.date_max
        ? `${nf.format(summary.ticker_count || 0)} tickers · latest ${formatDate(
            summary.date_max
          )} · ${nf.format(summary.price_rows || 0)} adjusted-close rows${netLabel}${
            failed ? ` · ${failed} ticker(s) failed — see terminal` : ""
          }.`
        : "The market database is ready.";
  } else {
    dom.ingestFoot.textContent = job.error || "Review the terminal log and retry.";
  }
  updateDbActionButton();
}

function stopIngestPolling() {
  if (state.ingestPoll) {
    clearInterval(state.ingestPoll);
    state.ingestPoll = null;
  }
}

function startIngestPolling() {
  stopIngestPolling();
  state.ingestHandled = false;
  state.ingestPoll = setInterval(pollIngest, 1000);
  pollIngest();
}

async function pollIngest() {
  try {
    const job = await api("/api/ingest/status");
    if (job.state === "idle") {
      stopIngestPolling();
      return;
    }
    showIngest(job);
    if (job.state === "success") {
      stopIngestPolling();
      await handleIngestSuccess(job);
    } else if (job.state === "error") {
      stopIngestPolling();
      toast(job.error || "Database build failed.", true);
    }
  } catch (error) {
    stopIngestPolling();
    state.buildInProgress = false;
    updateDbActionButton();
    toast(error.message, true);
  }
}

async function handleIngestSuccess(job) {
  if (state.ingestHandled) return;
  state.ingestHandled = true;
  const summary = job.summary || {};
  if (summary.up_to_date) {
    // Nothing changed; keep the existing comparison and chart untouched.
    toast(
      summary.date_max
        ? `Database is already up to date through ${formatDate(summary.date_max)}.`
        : "Database is already up to date."
    );
    return;
  }
  try {
    const status = await api("/api/db/status");
    state.dbStatus = status;
    applyDatabaseStatus(status);
    await loadMarketData({ preserve: Boolean(state.meta) });
    toast(
      summary.date_max
        ? `Database ready through ${formatDate(summary.date_max)}.`
        : "Market database ready."
    );
  } catch (error) {
    toast(`Database built but reload failed: ${error.message}`, true);
  }
}

/* ------------------------------------------------------------------ */
/* Events                                                              */
/* ------------------------------------------------------------------ */
function updateStickyOffsets() {
  const root = document.documentElement;
  const header = document.querySelector(".app-header");
  const toolbar = document.querySelector(".control-card");
  if (header) root.style.setProperty("--header-height", `${header.offsetHeight}px`);
  if (toolbar) root.style.setProperty("--toolbar-height", `${toolbar.offsetHeight}px`);
}

function bindEvents() {
  updateStickyOffsets();
  if (typeof ResizeObserver !== "undefined") {
    const stickyObserver = new ResizeObserver(updateStickyOffsets);
    const header = document.querySelector(".app-header");
    const toolbar = document.querySelector(".control-card");
    if (header) stickyObserver.observe(header);
    if (toolbar) stickyObserver.observe(toolbar);
  }
  window.addEventListener("resize", updateStickyOffsets);

  dom.presets.addEventListener("click", (event) => {
    const button = event.target.closest("button[data-preset]");
    if (!button) return;
    applyPreset(button.dataset.preset);
  });

  dom.start.addEventListener("change", onDateInput);
  dom.end.addEventListener("change", onDateInput);
  dom.dbAction.addEventListener("click", startIngestion);

  dom.newBasket.addEventListener("click", () => openEditor(null));
  dom.basketList.addEventListener("change", onBasketListChange);
  dom.basketList.addEventListener("click", onBasketListClick);

  dom.legend.addEventListener("click", onLegendClick);
  dom.showAll.addEventListener("click", () => {
    state.hiddenIds.clear();
    renderLegend();
    drawChart();
  });
  dom.download.addEventListener("click", downloadCsv);
  dom.metricsBody.addEventListener("change", onMetricsStrategyChange);
  dom.metricsBody.addEventListener("change", onMetricsConstituentToggle);
  dom.metricsBody.addEventListener("click", onMetricsTableClick);
  dom.heatmapSelect.addEventListener("change", onHeatmapSeriesChange);

  dom.chart.addEventListener("pointermove", onChartPointerMove);
  dom.chart.addEventListener("pointerleave", hideHover);
  dom.chart.addEventListener("pointerdown", onChartPointerDown);
  dom.chart.addEventListener("pointerup", onChartPointerUp);
  dom.chart.addEventListener("pointercancel", onChartPointerCancel);
  dom.heatmapWrap.addEventListener("mousemove", onHeatmapPointerMove);
  dom.heatmapWrap.addEventListener("mouseleave", hideHeatmapTooltip);

  if (typeof ResizeObserver !== "undefined") {
    let frame = null;
    const observer = new ResizeObserver(() => {
      if (frame) cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => {
        frame = null;
        if (state.result) drawChart();
      });
    });
    observer.observe(dom.chartWrap);
  }

  /* Editor */
  dom.editorClose.addEventListener("click", closeEditor);
  dom.editorCancel.addEventListener("click", closeEditor);
  dom.form.addEventListener("submit", saveEditor);
  dom.editorDelete.addEventListener("click", deleteEditorBasket);
  dom.editorName.addEventListener("input", () => {
    if (state.editor) state.editor.name = dom.editorName.value;
  });
  dom.editorRebalance.addEventListener("change", () => {
    if (state.editor) state.editor.rebalance = dom.editorRebalance.value;
  });
  dom.editorStrategy.addEventListener("change", () => {
    if (!state.editor) return;
    state.editor.strategy = dom.editorStrategy.value;
    updateStrategyHint();
  });

  $$('input[name="weighting"]').forEach((input) => {
    input.addEventListener("change", () => {
      if (!state.editor || !input.checked) return;
      state.editor.weighting = input.value;
      renderSelectedList();
      updateWeightComputed();
    });
  });

  dom.search.addEventListener("input", () => {
    if (!state.editor) return;
    state.editor.search = dom.search.value;
    renderSearchResults();
  });
  dom.search.addEventListener("keydown", (event) => {
    if (event.key !== "Enter") return;
    event.preventDefault();
    const first = dom.searchResults.querySelector("button[data-add-ticker]");
    if (first) addTicker(first.dataset.addTicker);
  });
  dom.sector.addEventListener("change", () => {
    if (!state.editor) return;
    state.editor.sector = dom.sector.value;
    renderSearchResults();
    updateSectorAddButton();
  });
  dom.addSectorAll.addEventListener("click", addAllInSector);
  dom.searchResults.addEventListener("click", (event) => {
    const button = event.target.closest("button[data-add-ticker]");
    if (!button || !state.editor) return;
    addTicker(button.dataset.addTicker);
  });

  dom.selectedList.addEventListener("click", (event) => {
    const button = event.target.closest("button[data-remove-ticker]");
    if (!button || !state.editor) return;
    state.editor.tickers = state.editor.tickers.filter(
      (ticker) => ticker.ticker !== button.dataset.removeTicker
    );
    renderSelectedList();
    renderSearchResults();
    updateWeightComputed();
  });
  dom.selectedList.addEventListener("change", (event) => {
    const toggle = event.target.closest("input[data-exclude]");
    if (!toggle || !state.editor) return;
    const row = toggle.closest("[data-ticker]");
    const item = state.editor.tickers.find((ticker) => ticker.ticker === row.dataset.ticker);
    if (!item) return;
    item.excluded = !toggle.checked;
    renderSelectedList();
    updateWeightComputed();
  });
  dom.selectedList.addEventListener("input", (event) => {
    const input = event.target.closest("input[data-weight]");
    if (!input || !state.editor) return;
    const row = input.closest("[data-ticker]");
    const item = state.editor.tickers.find((ticker) => ticker.ticker === row.dataset.ticker);
    if (!item) return;
    const value = Number(input.value);
    item.weight = Number.isFinite(value) ? Math.max(0, value) : 0;
    updateWeightComputed();
  });
  dom.selectedList.addEventListener("change", (event) => {
    const input = event.target.closest("input[data-weight]");
    if (!input) return;
    const value = Number(input.value);
    input.value = formatWeightNumber(Number.isFinite(value) ? Math.max(0, value) : 0);
  });

  dom.clearTickers.addEventListener("click", () => {
    if (!state.editor || state.editor.tickers.length === 0) return;
    if (!confirm("Remove every constituent from this basket?")) return;
    state.editor.tickers = [];
    renderSelectedList();
    renderSearchResults();
    updateWeightComputed();
  });

  dom.swatches.addEventListener("click", (event) => {
    const button = event.target.closest("button[data-color]");
    if (!button || !state.editor) return;
    state.editor.color = button.dataset.color;
    renderSwatches();
  });

  dom.dialog.addEventListener("click", (event) => {
    if (event.target === dom.dialog) closeEditor();
  });
}

/* ------------------------------------------------------------------ */
/* Comparison lifecycle                                                */
/* ------------------------------------------------------------------ */
function activeBaskets() {
  return state.baskets.filter((basket) => state.activeIds.has(basket.id));
}

function cancelScheduledRefresh() {
  if (state.refreshTimer) {
    clearTimeout(state.refreshTimer);
    state.refreshTimer = null;
  }
}

function scheduleRefresh(delay = 220) {
  cancelScheduledRefresh();
  state.refreshTimer = setTimeout(() => {
    state.refreshTimer = null;
    refresh();
  }, delay);
}

function setLoading(loading) {
  state.loading = loading;
  dom.chartPanel.classList.toggle("is-loading", loading);
  dom.chartWrap.setAttribute("aria-busy", String(loading));
  dom.heatmapWrap.classList.toggle("is-loading", loading);
}

async function refresh() {
  if (!state.meta) return;
  const baskets = activeBaskets();
  if (baskets.length === 0) {
    state.requestSeq += 1;
    setLoading(false);
    state.result = null;
    state.uiError = null;
    renderAll();
    return;
  }
  if (!state.range.start || !state.range.end || state.range.start >= state.range.end) {
    state.requestSeq += 1;
    setLoading(false);
    state.uiError = "Start date must be before end date.";
    state.result = null;
    renderAll();
    return;
  }

  const sequence = ++state.requestSeq;
  state.uiError = null;
  setLoading(true);
  updateChartSubtitle();
  updateHeatmapSubtitle();

  const payload = {
    start: state.range.start,
    end: state.range.end,
    mode: DISPLAY_MODE,
    baskets: baskets.map((basket) => ({
      id: basket.id,
      name: basket.name,
      color: colorOf(basket),
      weighting: basket.weighting,
      rebalance: basket.rebalance || "quarterly",
      strategy: basket.strategy || DEFAULT_STRATEGY,
      tickers: basket.tickers,
    })),
  };

  try {
    const result = await api("/api/compare", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    if (sequence !== state.requestSeq) return;
    state.result = result;
    const validIds = new Set((result.series || []).map((series) => series.id));
    state.hiddenIds = new Set(
      [...state.hiddenIds].filter((id) => validIds.has(id))
    );
    state.expandedSeriesIds = new Set(
      [...state.expandedSeriesIds].filter((id) => validIds.has(id))
    );
    setLoading(false);
    renderAll();
  } catch (error) {
    if (sequence !== state.requestSeq) return;
    state.result = null;
    state.uiError = error.message;
    setLoading(false);
    renderAll();
  } finally {
    if (sequence === state.requestSeq && state.loading) setLoading(false);
  }
}

/* ------------------------------------------------------------------ */
/* Range controls                                                      */
/* ------------------------------------------------------------------ */
function onDateInput() {
  if (!state.meta) return;
  const min = dom.start.min || state.meta.date_min;
  const max = dom.start.max || state.meta.date_max;
  const rawStart = dom.start.value || state.range.start;
  const rawEnd = dom.end.value || state.range.end;
  const start = clampIso(rawStart, min, max);
  const end = clampIso(rawEnd, min, max);

  if (dom.start.value !== start) dom.start.value = start;
  if (dom.end.value !== end) dom.end.value = end;
  state.range = { start, end };
  state.activePreset = null;
  updatePresetState();
  updateRangeNote();

  if (start >= end) {
    state.requestSeq += 1;
    setLoading(false);
    state.uiError = "Start date must be before end date.";
    state.result = null;
    renderAll();
    return;
  }
  state.uiError = null;
  scheduleRefresh();
}

function applyPreset(preset) {
  if (!state.meta) return;
  const range = presetRange(preset);
  dom.start.value = range.start;
  dom.end.value = range.end;
  state.range = { ...range };
  state.activePreset = preset;
  state.uiError = null;
  updatePresetState();
  updateRangeNote();
  cancelScheduledRefresh();
  refresh();
}

function updatePresetState() {
  const buttons = $$("button[data-preset]", dom.presets);
  if (!buttons.length) return;
  const matches = (button) => {
    const range = presetRange(button.dataset.preset);
    return range.start === state.range.start && range.end === state.range.end;
  };
  let active = null;
  if (state.activePreset) {
    const button = buttons.find(
      (candidate) => candidate.dataset.preset === state.activePreset
    );
    active = button && matches(button) ? state.activePreset : null;
  }
  if (!active) {
    const matching = buttons.filter(matches);
    active = matching.length ? matching[matching.length - 1].dataset.preset : null;
  }
  state.activePreset = active;
  buttons.forEach((button) => {
    button.classList.toggle("is-active", button.dataset.preset === active);
  });
}

function updateRangeNote(result = state.result) {
  if (!state.meta) {
    dom.rangeNote.textContent = "No database yet";
    return;
  }
  if (state.range.start >= state.range.end) {
    dom.rangeNote.textContent = "Start must be before end";
    return;
  }
  const start =
    result?.range?.window_start ||
    result?.range?.effective_start ||
    state.range.start;
  const end =
    result?.range?.window_end ||
    result?.range?.effective_end ||
    state.range.end;
  let text = `${formatDate(start)} → ${formatDate(end)}`;
  if (result?.range?.trading_days) {
    text += ` · ${nf.format(result.range.trading_days)} trading days`;
  }
  dom.rangeNote.textContent = text;
  const baseline = result?.range?.baseline_date;
  dom.rangeNote.title = baseline
    ? `Returns include the ${formatDate(
        baseline
      )} close as the baseline, so the first selected date is included.`
    : "";
}

/* ------------------------------------------------------------------ */
/* Basket list                                                         */
/* ------------------------------------------------------------------ */
function renderBasketList() {
  if (state.baskets.length === 0) {
    dom.basketList.innerHTML = `
      <div class="sidebar-empty">
        No baskets yet.<br />Create one to start comparing custom indexes.
      </div>`;
    return;
  }

  dom.basketList.innerHTML = state.baskets
    .map((basket) => {
      const active = state.activeIds.has(basket.id);
      const included = basket.tickers.filter((ticker) => !ticker.excluded).length;
      const weighting = basket.weighting === "custom" ? "Custom weights" : "Equal weight";
      const strategy = strategyShortName(basket.strategy);
      return `
        <div class="basket-item ${active ? "is-active" : ""}" data-basket-id="${escapeHtml(
          basket.id
        )}">
          <label class="basket-check" title="Compare ${escapeHtml(basket.name)}">
            <input
              type="checkbox"
              data-action="toggle"
              ${active ? "checked" : ""}
              aria-label="Compare ${escapeHtml(basket.name)}"
            />
          </label>
          <button type="button" class="basket-info" data-action="edit">
            <span class="basket-name">${escapeHtml(basket.name)}</span>
            <span class="basket-meta">
              <span class="basket-color" style="--c:${colorOf(basket)}"></span>
              <span class="basket-meta-text">
                ${included} stock${included === 1 ? "" : "s"} · ${weighting}
              </span>
            </span>
            <span class="basket-strategy">${escapeHtml(strategy)}</span>
          </button>
          <div class="basket-actions">
            <button type="button" data-action="duplicate" title="Duplicate basket">Copy</button>
            <button type="button" data-action="delete" title="Delete basket" aria-label="Delete ${escapeHtml(
              basket.name
            )}">×</button>
          </div>
        </div>`;
    })
    .join("");
}

function onBasketListChange(event) {
  const checkbox = event.target.closest('input[data-action="toggle"]');
  if (!checkbox) return;
  const item = checkbox.closest("[data-basket-id]");
  if (!item) return;
  toggleBasket(item.dataset.basketId, checkbox.checked);
}

function onBasketListClick(event) {
  const button = event.target.closest("button[data-action]");
  if (!button) return;
  const item = button.closest("[data-basket-id]");
  if (!item) return;
  const id = item.dataset.basketId;
  if (button.dataset.action === "edit") openEditor(id);
  else if (button.dataset.action === "duplicate") duplicateBasket(id);
  else if (button.dataset.action === "delete") deleteBasket(id);
}

function toggleBasket(basketId, selected) {
  if (selected) {
    if (state.activeIds.size >= MAX_COMPARE) {
      toast(`Compare at most ${MAX_COMPARE} baskets at once.`);
      renderBasketList();
      return;
    }
    state.activeIds.add(basketId);
    state.hiddenIds.delete(basketId);
  } else {
    state.activeIds.delete(basketId);
  }
  renderBasketList();
  refresh();
}

async function duplicateBasket(basketId) {
  try {
    const copy = await api(`/api/baskets/${encodeURIComponent(basketId)}/duplicate`, {
      method: "POST",
    });
    state.baskets.push(copy);
    if (state.activeIds.size < MAX_COMPARE) state.activeIds.add(copy.id);
    renderBasketList();
    toast(`Duplicated as “${copy.name}”.`);
    await refresh();
  } catch (error) {
    toast(error.message, true);
  }
}

async function deleteBasket(basketId) {
  const basket = state.baskets.find((item) => item.id === basketId);
  if (!basket) return;
  if (!confirm(`Delete “${basket.name}”? This cannot be undone.`)) return;
  try {
    await api(`/api/baskets/${encodeURIComponent(basketId)}`, { method: "DELETE" });
    state.baskets = state.baskets.filter((item) => item.id !== basketId);
    state.activeIds.delete(basketId);
    state.hiddenIds.delete(basketId);
    renderBasketList();
    toast(`Deleted “${basket.name}”.`);
    await refresh();
  } catch (error) {
    toast(error.message, true);
  }
}

/* ------------------------------------------------------------------ */
/* Results rendering                                                   */
/* ------------------------------------------------------------------ */
function renderAll() {
  renderAlerts();
  renderMetricCards();
  renderLegend();
  renderMetricsTable();
  updateDetailRange();
  updateRangeNote();
  updateChartSubtitle();
  updateHeatmapSubtitle();
  updateDownloadButton();
  drawChart();
  renderHeatmap();
}

function renderAlerts() {
  const alerts = [];
  if (state.uiError) {
    alerts.push({ type: "error", text: state.uiError });
  }
  if (state.result) {
    (state.result.warnings || []).forEach((warning) => {
      alerts.push({ type: "warn", text: warning });
    });
  }
  dom.globalAlert.innerHTML = alerts
    .map((alert) => `<div class="alert ${alert.type}">${escapeHtml(alert.text)}</div>`)
    .join("");
}

function renderMetricCards() {
  const result = state.result;
  if (!result) {
    dom.metricCards.innerHTML = `<div class="metrics-empty">${
      state.activeIds.size === 0
        ? "Select one or more baskets to compare their returns."
        : "Choose a valid date range to calculate returns."
    }</div>`;
    dom.metricsNote.textContent = "Per-basket total/price return, CAGR, and drawdown";
    return;
  }

  const cards = [];
  (result.series || []).forEach((series) => {
    const metrics = series.metrics || {};
    const summary = series.weight_summary || {};
    const totalClass = (metrics.total_return_pct ?? 0) >= 0 ? "pos" : "neg";
    const priceReturn = metrics.price_return_pct ?? null;
    const priceClass =
      priceReturn == null ? "muted" : priceReturn >= 0 ? "pos" : "neg";
    const range = result.range || {};
    const periodStart = range.window_start || metrics.start_date;
    const periodEnd = range.window_end || metrics.end_date;
    const returnIntervals =
      metrics.return_intervals ?? Math.max(0, (metrics.trading_days ?? 1) - 1);
    const warningBlock = renderWarningDetails(series.warnings);
    const used = summary.included_count ?? 0;
    const requested = summary.requested_count ?? used;
    const excluded = summary.excluded_by_user_count ?? 0;
    const added = summary.added_constituent_count ?? 0;
    const exited = summary.exited_constituent_count ?? 0;
    const rebalance =
      summary.rebalance_label ||
      REBALANCE_LABELS[series.rebalance] ||
      REBALANCE_LABELS.quarterly;
    const weightingLabel =
      series.weighting === "custom" ? "Custom weights" : "Equal weight";
    const strategyLabel = strategyShortName(series.strategy);
    const strategyTitle = strategyName(series.strategy);
    cards.push(`
      <article class="metric-card" style="--c:${colorOf({ ...series, color: series.color })}">
        <div class="metric-head">
          <span class="series-dot" style="--c:${seriesColor(series)}"></span>
          <h3 title="${escapeHtml(series.name)}">${escapeHtml(series.name)}</h3>
          <span class="metric-badge" title="${escapeHtml(strategyTitle)}">${escapeHtml(
            strategyLabel
          )}</span>
        </div>
        <div class="metric-total ${totalClass}">
          ${fmtPct(metrics.total_return_pct)}
          <span
            class="metric-price-return ${priceClass}"
            title="Price return excludes dividends"
          >(${priceReturn == null ? "n/a" : fmtPct(priceReturn)})</span>
        </div>
        <p class="metric-period">${formatDate(periodStart)} → ${formatDate(
          periodEnd
        )}</p>
        <dl class="metric-mini">
          <div>
            <dt>Growth of $10,000</dt>
            <dd
              class="metric-dollar"
              title="Final value of $10,000 invested at the prior trading-day close"
            >${fmtMoney(metrics.final_growth_of_10000)}</dd>
          </div>
          <div>
            <dt class="metric-cagr" title="Compound Annual Growth Rate">CAGR</dt>
            <dd
              class="metric-cagr-value"
              style="color:${cagrTextColor(metrics.cagr_pct)}"
              title="Annualized return from the prior trading-day close through the selected end date"
            >
              ${metrics.cagr_pct == null ? '<span class="muted">n/a</span>' : fmtPct(metrics.cagr_pct)}
            </dd>
          </div>
          <div>
            <dt>Max drawdown</dt>
            <dd class="neg">${fmtPct(metrics.max_drawdown_pct)}</dd>
          </div>
          <div>
            <dt>Trading days</dt>
            <dd>${nf.format(metrics.trading_days ?? 0)}</dd>
          </div>
          <div>
            <dt>Trades</dt>
            <dd title="Includes the initial allocation; ${nf.format(
              metrics.strategy_trade_count ?? 0
            )} trade(s) after it">${nf.format(metrics.trade_count ?? 0)}</dd>
          </div>
          <div>
            <dt>Time invested</dt>
            <dd title="${nf.format(metrics.days_invested ?? 0)} of ${nf.format(
              returnIntervals
            )} return intervals">${Number(metrics.pct_time_invested ?? 0).toFixed(1)}%</dd>
          </div>
        </dl>
        <p class="metric-foot">
          ${used} of ${requested} constituent${requested === 1 ? "" : "s"} used${
            added ? ` · ${added} added over time` : ""
          }${exited ? ` · ${exited} left over time` : ""}${
            excluded ? ` · ${excluded} excluded` : ""
          } · ${weightingLabel} · ${rebalance}
        </p>
        ${warningBlock}
      </article>`);
  });

  (result.errors || []).forEach((error) => {
    cards.push(`
      <article class="metric-card is-error">
        <div class="metric-head">
          <h3 title="${escapeHtml(error.name)}">${escapeHtml(error.name)}</h3>
          <span class="metric-badge">Not calculated</span>
        </div>
        <p class="metric-error-message">${escapeHtml(error.message)}</p>
      </article>`);
  });

  dom.metricCards.innerHTML = cards.length
    ? cards.join("")
    : `<div class="metrics-empty">No baskets could be calculated for this range.</div>`;
  dom.metricsNote.textContent = `${result.series.length} series · ${result.mode_label}`;
}

function renderWarningDetails(warnings) {
  if (!warnings || warnings.length === 0) return "";
  const label = `${warnings.length} calculation note${warnings.length === 1 ? "" : "s"}`;
  return `
    <details class="card-warnings">
      <summary>${label}</summary>
      <ul>${warnings.map((warning) => `<li>${escapeHtml(warning)}</li>`).join("")}</ul>
    </details>`;
}

function renderLegend() {
  const result = state.result;
  if (!result || !result.series || result.series.length === 0) {
    dom.legend.innerHTML = "";
    dom.showAll.hidden = true;
    return;
  }

  dom.legend.innerHTML = result.series
    .map((series) => {
      const hidden = state.hiddenIds.has(series.id);
      return `
        <button
          type="button"
          class="legend-item ${hidden ? "is-hidden" : ""}"
          data-series-id="${escapeHtml(series.id)}"
          aria-pressed="${hidden ? "false" : "true"}"
          title="${hidden ? "Show" : "Hide"} ${escapeHtml(
            series.name
          )} · ${escapeHtml(strategyName(series.strategy))}"
        >
          <span class="legend-dot" style="--c:${seriesColor(series)}"></span>
          <span class="legend-name">${escapeHtml(series.name)}</span>
          <span class="legend-return">${fmtPct(series.metrics?.total_return_pct)}</span>
        </button>`;
    })
    .join("");

  const hiddenCount = result.series.filter((series) => state.hiddenIds.has(series.id)).length;
  dom.showAll.hidden = hiddenCount === 0;
}

function onLegendClick(event) {
  const button = event.target.closest("button[data-series-id]");
  if (!button || !state.result) return;
  toggleSeriesVisibility(button.dataset.seriesId);
}

function toggleSeriesVisibility(id) {
  if (state.hiddenIds.has(id)) state.hiddenIds.delete(id);
  else state.hiddenIds.add(id);
  renderLegend();
  drawChart();
}

function renderTableStrategyControl(series) {
  const basket = state.baskets.find((item) => item.id === series.id);
  if (!basket) {
    return `<span class="strategy-cell" title="${escapeHtml(
      strategyName(series.strategy)
    )}">${escapeHtml(strategyShortName(series.strategy))}</span>`;
  }

  const selected = strategyById(series.strategy || basket.strategy).id;
  const options = strategyOptions()
    .map(
      (strategy) =>
        `<option value="${escapeHtml(strategy.id)}"${
          strategy.id === selected ? " selected" : ""
        }>${escapeHtml(strategy.short_name || strategy.name)}</option>`
    )
    .join("");
  return `
    <select
      class="strategy-select"
      data-strategy-basket="${escapeHtml(basket.id)}"
      aria-label="Strategy for ${escapeHtml(basket.name)}"
      title="Change the strategy for ${escapeHtml(basket.name)}"
    >${options}</select>`;
}

function renderMiniCumulativeChart(series, metrics, result) {
  const values = series.values || [];
  const dates = result?.dates || [];
  const valid = [];
  values.forEach((value, index) => {
    if (value != null && Number.isFinite(value)) valid.push(index);
  });
  const totalReturn = metrics.total_return_pct;
  const returnColor = returnTextColor(totalReturn);
  const returnLabel = totalReturn == null ? "—" : fmtPct(totalReturn);
  if (valid.length < 2 || dates.length < 2) {
    return `
      <div class="constituent-chart-panel">
        <div class="constituent-chart-title">
          <span>Cumulative return</span>
          <strong style="color:${returnColor}">${returnLabel}</strong>
        </div>
        <div class="constituent-chart-empty">Not enough data to draw this basket.</div>
      </div>`;
  }

  const color = seriesColor(series);
  const negativeColor = mixHexColors(color, "#ffffff", 0.45);
  const width = 380;
  const height = 176;
  const margin = { top: 10, right: 10, bottom: 22, left: 10 };
  const plotWidth = width - margin.left - margin.right;
  const plotHeight = height - margin.top - margin.bottom;
  const baselineValue =
    result.mode === "growth_10k" ? 10_000 : result.mode === "pct" ? 0 : 100;
  const numeric = valid.map((index) => values[index]);
  let min = Math.min(baselineValue, ...numeric);
  let max = Math.max(baselineValue, ...numeric);
  if (min === max) {
    min -= 1;
    max += 1;
  }
  const padding = (max - min) * 0.08;
  min -= padding;
  max += padding;
  const xAt = (index) =>
    margin.left +
    (dates.length <= 1 ? plotWidth / 2 : (index / (dates.length - 1)) * plotWidth);
  const yValue = (value) =>
    margin.top + ((max - value) / (max - min)) * plotHeight;
  const paths = splitCumulativePaths(values, xAt, yValue, baselineValue);
  const baselineY = yValue(baselineValue);
  const firstIndex = valid[0];
  const lastIndex = valid[valid.length - 1];
  const spanDays =
    (parseIso(dates[lastIndex]) - parseIso(dates[firstIndex])) / 86_400_000;
  const labelFor = (iso) =>
    spanDays <= 150
      ? fmtDayDate.format(parseIso(iso))
      : fmtMonthYear.format(parseIso(iso));

  let areaPath = `M${xAt(firstIndex).toFixed(1)},${baselineY.toFixed(1)}`;
  valid.forEach((index) => {
    areaPath += ` L${xAt(index).toFixed(1)},${yValue(values[index]).toFixed(1)}`;
  });
  areaPath += ` L${xAt(lastIndex).toFixed(1)},${baselineY.toFixed(1)} Z`;

  return `
    <div class="constituent-chart-panel">
      <div class="constituent-chart-title">
        <span>Cumulative return</span>
        <strong style="color:${returnColor}">${returnLabel}</strong>
      </div>
      <svg class="constituent-chart-svg" viewBox="0 0 ${width} ${height}" role="img" aria-label="Cumulative return for ${escapeHtml(
        series.name
      )}">
        <path d="${areaPath}" fill="${color}" fill-opacity="0.1" />
        ${
          paths.positive
            ? `<path d="${paths.positive}" fill="none" stroke="${color}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" />`
            : ""
        }
        ${
          paths.negative
            ? `<path d="${paths.negative}" fill="none" stroke="${negativeColor}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" />`
            : ""
        }
        <line x1="${margin.left}" x2="${margin.left + plotWidth}" y1="${baselineY.toFixed(
          1
        )}" y2="${baselineY.toFixed(1)}" class="mini-chart-baseline" />
        <text x="${margin.left}" y="${height - 6}" class="mini-chart-axis-text" text-anchor="start">${escapeHtml(
          labelFor(dates[firstIndex])
        )}</text>
        <text x="${margin.left + plotWidth}" y="${
          height - 6
        }" class="mini-chart-axis-text" text-anchor="end">${escapeHtml(
          labelFor(dates[lastIndex])
        )}</text>
      </svg>
    </div>`;
}

function renderConstituentDetail(series, metrics, constituents, result) {
  const basketId = String(series.id).split("::")[0];
  const constituentRows = constituents
    .map((item) => {
      const excluded = item.status === "excluded";
      const period =
        item.first_date && item.last_date
          ? `Return from ${formatDate(item.first_date)} to ${formatDate(item.last_date)}`
          : "Return over the available period";
      return `
        <tr class="constituent-row${excluded ? " is-excluded" : ""}">
          <td>
            <span class="constituent-main">
              <label class="toggle" title="${excluded ? "Include" : "Exclude"} ${escapeHtml(
                item.ticker
              )}">
                <input
                  type="checkbox"
                  data-metrics-exclude
                  data-basket-id="${escapeHtml(basketId)}"
                  data-ticker="${escapeHtml(item.ticker)}"
                  ${excluded ? "" : "checked"}
                  aria-label="${excluded ? "Include" : "Exclude"} ${escapeHtml(
                    item.ticker
                  )}"
                />
                <span class="toggle-track"></span>
              </label>
              <span class="constituent-ticker">${escapeHtml(item.ticker)}</span>
              <span class="constituent-name" title="${escapeHtml(period)}">${escapeHtml(
                item.name
              )}</span>
            </span>
          </td>
          <td class="num constituent-return" style="color:${returnTextColor(
            item.return_pct
          )}">${
            item.return_pct == null
              ? '<span class="muted">—</span>'
              : fmtPct(item.return_pct)
          }</td>
          <td class="num constituent-cagr" style="color:${cagrTextColor(
            item.cagr_pct
          )}">${
            item.cagr_pct == null
              ? '<span class="muted">n/a</span>'
              : fmtPct(item.cagr_pct)
          }</td>
        </tr>`;
    })
    .join("");
  const basketReturn = metrics.basket_total_return_pct;
  const basketReturnNote =
    basketReturn == null
      ? ""
      : ` Basket return before strategy: <strong>${fmtPct(basketReturn)}</strong>.`;
  return `
    <tr class="constituent-detail-row" data-detail-series="${escapeHtml(series.id)}">
      <td colspan="11" class="constituent-detail-cell">
        <div class="constituent-detail">
          <div class="constituent-list-panel">
            <div class="constituent-list-scroll" data-constituent-scroll="${escapeHtml(
              series.id
            )}">
              <table class="constituent-table" aria-label="Constituents for ${escapeHtml(
                series.name
              )}">
                <thead>
                  <tr>
                    <th scope="col">Constituent</th>
                    <th scope="col" class="num">Return</th>
                    <th scope="col" class="num">CAGR</th>
                  </tr>
                </thead>
                <tbody>${constituentRows}</tbody>
              </table>
            </div>
            <p class="constituent-note">
              Individual adjusted-close returns over each holding's available period.${basketReturnNote}
              The parent row includes the selected weights, rebalancing, entries/exits, and strategy.
              Toggle a holding to include or exclude it; the saved basket and comparison update immediately.
            </p>
          </div>
          ${renderMiniCumulativeChart(series, metrics, result)}
        </div>
      </td>
    </tr>`;
}

function captureConstituentScrollPositions() {
  const positions = new Map();
  $$("[data-constituent-scroll]", dom.metricsBody).forEach((pane) => {
    positions.set(pane.dataset.constituentScroll, pane.scrollTop);
  });
  return positions;
}

function restoreConstituentScrollPositions(positions) {
  if (!positions || positions.size === 0) return;
  $$("[data-constituent-scroll]", dom.metricsBody).forEach((pane) => {
    const top = positions.get(pane.dataset.constituentScroll);
    if (top != null) pane.scrollTop = top;
  });
}

function renderMetricsTable() {
  const result = state.result;
  if (!result) {
    dom.metricsBody.innerHTML = `<tr><td colspan="11" class="table-empty">${
      state.activeIds.size === 0
        ? "Select baskets to see their metrics."
        : "No metrics available for the current selection."
    }</td></tr>`;
    return;
  }

  const rows = [];
  (result.series || []).forEach((series) => {
    const metrics = series.metrics || {};
    const summary = series.weight_summary || {};
    const warnings = series.warnings || [];
    const constituents = (series.constituents || [])
      .slice()
      .sort((a, b) => {
        if (a.return_pct == null && b.return_pct == null) {
          return String(a.ticker).localeCompare(String(b.ticker));
        }
        if (a.return_pct == null) return 1;
        if (b.return_pct == null) return -1;
        if (b.return_pct !== a.return_pct) return b.return_pct - a.return_pct;
        return String(a.ticker).localeCompare(String(b.ticker));
      });
    const expandable = constituents.length > 1;
    const expanded = expandable && state.expandedSeriesIds.has(series.id);
    const notes = warnings.length
      ? `<span class="note-count" title="${escapeHtml(warnings.join(" | "))}">${
          warnings.length
        }</span>`
      : '<span class="muted">—</span>';
    rows.push(`
      <tr class="${expandable ? "is-expandable" : ""}${
        expanded ? " is-expanded" : ""
      }" data-series-id="${escapeHtml(series.id)}">
        <td>
          <span class="name-cell">
            ${
              expandable
                ? `<button
                    type="button"
                    class="row-expand"
                    data-expand-series="${escapeHtml(series.id)}"
                    aria-expanded="${expanded ? "true" : "false"}"
                    aria-label="${expanded ? "Hide" : "Show"} constituents for ${escapeHtml(
                      series.name
                    )}"
                    title="${expanded ? "Hide" : "Show"} constituents"
                  >${expanded ? "▾" : "▸"}</button>`
                : '<span class="row-expand-spacer" aria-hidden="true"></span>'
            }
            <span class="series-dot" style="--c:${seriesColor(series)}"></span>
            <span>${escapeHtml(series.name)}</span>
          </span>
        </td>
        <td>${renderTableStrategyControl(series)}</td>
        <td>${summary.included_count ?? 0} / ${summary.requested_count ?? 0}</td>
        <td class="num total-return-cell" style="color:${returnTextColor(
          metrics.total_return_pct
        )}">${fmtPct(metrics.total_return_pct)}</td>
        <td
          class="num growth-value"
          title="Final value of $10,000 invested at the basket's effective start date"
        >${fmtMoney(metrics.final_growth_of_10000)}</td>
        <td class="num cagr-cell" style="color:${cagrTextColor(metrics.cagr_pct)}">${
          metrics.cagr_pct == null
            ? '<span class="muted">n/a</span>'
            : fmtPct(metrics.cagr_pct)
        }</td>
        <td class="num neg">${fmtPct(metrics.max_drawdown_pct)}</td>
        <td class="num">${nf.format(metrics.trading_days ?? 0)}</td>
        <td class="num" title="Includes the initial allocation">${nf.format(
          metrics.trade_count ?? 0
        )}</td>
        <td class="num" title="${nf.format(metrics.days_invested ?? 0)} of ${nf.format(
          metrics.return_intervals ??
            Math.max(0, (metrics.trading_days ?? 0) - 1)
        )} return intervals">${nf.format(metrics.days_invested ?? 0)} (${Number(
          metrics.pct_time_invested ?? 0
        ).toFixed(1)}%)</td>
        <td>${notes}</td>
      </tr>`);
    if (expanded) {
      rows.push(renderConstituentDetail(series, metrics, constituents, result));
    }
  });

  (result.errors || []).forEach((error) => {
    rows.push(`
      <tr>
        <td>
          <span class="name-cell">
            <span class="row-expand-spacer" aria-hidden="true"></span>
            <span>${escapeHtml(error.name)}</span>
          </span>
        </td>
        <td colspan="10" class="table-error">${escapeHtml(error.message)}</td>
      </tr>`);
  });

  dom.metricsBody.innerHTML = rows.length
    ? rows.join("")
    : `<tr><td colspan="11" class="table-empty">No metrics available for this range.</td></tr>`;
}

function toggleMetricsRow(seriesId) {
  if (state.expandedSeriesIds.has(seriesId)) {
    state.expandedSeriesIds.delete(seriesId);
  } else {
    state.expandedSeriesIds.add(seriesId);
  }
  renderMetricsTable();
}

function onMetricsTableClick(event) {
  if (!(event.target instanceof Element)) return;
  const expandButton = event.target.closest("button[data-expand-series]");
  if (expandButton) {
    toggleMetricsRow(expandButton.dataset.expandSeries);
    return;
  }
  if (event.target.closest("select, button, input, label, a")) return;
  const row = event.target.closest("tr[data-series-id]");
  if (!row || !row.classList.contains("is-expandable")) return;
  toggleMetricsRow(row.dataset.seriesId);
}

async function onMetricsConstituentToggle(event) {
  const toggle = event.target.closest("input[data-metrics-exclude]");
  if (!toggle) return;
  const basketId = toggle.dataset.basketId;
  const ticker = toggle.dataset.ticker;
  const basket = state.baskets.find((item) => item.id === basketId);
  if (!basket) {
    toggle.checked = !toggle.checked;
    return;
  }
  const target = basket.tickers.find((item) => item.ticker === ticker);
  if (!target) {
    toggle.checked = !toggle.checked;
    return;
  }

  const nextExcluded = !toggle.checked;
  const currentSeries = state.result?.series?.find(
    (series) => String(series.id).split("::")[0] === basketId
  );
  const participating = (currentSeries?.constituents || []).filter(
    (item) => item.status === "included" || item.status === "exited"
  );
  const targetParticipating = participating.some(
    (item) => item.ticker === ticker
  );
  if (nextExcluded && targetParticipating && participating.length <= 1) {
    toggle.checked = true;
    toast("Keep at least one constituent included in this basket.", true);
    return;
  }

  const scrollPositions = captureConstituentScrollPositions();
  const pageScrollY = window.scrollY;
  toggle.disabled = true;
  try {
    const saved = await api(`/api/baskets/${encodeURIComponent(basketId)}`, {
      method: "PUT",
      body: JSON.stringify({
        name: basket.name,
        weighting: basket.weighting,
        rebalance: basket.rebalance,
        strategy: basket.strategy,
        color: basket.color,
        tickers: basket.tickers.map((item) => ({
          ticker: item.ticker,
          weight: item.weight,
          excluded:
            item.ticker === ticker ? nextExcluded : Boolean(item.excluded),
        })),
      }),
    });
    const index = state.baskets.findIndex((item) => item.id === saved.id);
    if (index >= 0) state.baskets[index] = saved;
    else state.baskets.push(saved);
    renderBasketList();
    toast(
      `${ticker} ${nextExcluded ? "excluded from" : "included in"} “${
        saved.name
      }”.`
    );
    await refresh();
  } catch (error) {
    toggle.checked = !nextExcluded;
    toggle.disabled = false;
    toast(error.message, true);
  } finally {
    if (Math.abs(window.scrollY - pageScrollY) > 1) {
      window.scrollTo(0, pageScrollY);
    }
    restoreConstituentScrollPositions(scrollPositions);
  }
}

async function onMetricsStrategyChange(event) {
  const select = event.target.closest("select[data-strategy-basket]");
  if (!select) return;
  const basketId = select.dataset.strategyBasket;
  const basket = state.baskets.find((item) => item.id === basketId);
  if (!basket) return;

  const previous = basket.strategy || DEFAULT_STRATEGY;
  const next = select.value;
  if (next === previous) return;

  select.disabled = true;
  try {
    const saved = await api(
      `/api/baskets/${encodeURIComponent(basketId)}/strategy`,
      {
        method: "PATCH",
        body: JSON.stringify({ strategy: next }),
      }
    );
    const index = state.baskets.findIndex((item) => item.id === saved.id);
    if (index >= 0) state.baskets[index] = saved;
    renderBasketList();
    toast(
      `Strategy for “${saved.name}” set to ${strategyShortName(saved.strategy)}.`
    );
    await refresh();
  } catch (error) {
    select.value = previous;
    toast(error.message, true);
  } finally {
    if (select.isConnected) select.disabled = false;
  }
}

function updateChartSubtitle() {
  if (state.uiError) {
    dom.chartSubtitle.textContent = "Fix the date range to compare.";
    return;
  }
  if (!state.result) {
    if (state.loading) {
      dom.chartSubtitle.textContent = "Calculating…";
    } else if (state.activeIds.size === 0) {
      dom.chartSubtitle.textContent = "Select one or more baskets to begin.";
    } else {
      dom.chartSubtitle.textContent = "Choose a date range and update the comparison.";
    }
    return;
  }
  const range = state.result.range || {};
  const count = state.result.series.length;
  dom.chartSubtitle.textContent = `${formatDate(
    range.window_start || range.effective_start
  )} – ${formatDate(
    range.window_end || range.effective_end
  )} · ${count} series · ${nf.format(range.trading_days || 0)} trading days · ${
    state.result.mode_label
  } · value (upper) / drawdown (lower)`;
}

function updateHeatmapSubtitle() {
  if (state.uiError) {
    dom.heatmapSubtitle.textContent = "Fix the date range to compare.";
    return;
  }
  if (!state.result) {
    if (state.loading) {
      dom.heatmapSubtitle.textContent = "Calculating…";
    } else if (state.activeIds.size === 0) {
      dom.heatmapSubtitle.textContent = "Select one or more baskets to begin.";
    } else {
      dom.heatmapSubtitle.textContent = "Choose a date range and update the comparison.";
    }
    return;
  }
  const series =
    (state.result.series || []).find((item) => item.id === state.heatmapSeriesId) ||
    (state.result.series || [])[0];
  if (!series) {
    dom.heatmapSubtitle.textContent = "No chartable baskets";
    return;
  }
  dom.heatmapSubtitle.textContent = `${series.name} · ${strategyShortName(
    series.strategy
  )} · monthly and annual returns from actual portfolio values`;
}

function updateDetailRange() {
  if (!state.meta) {
    dom.detailRange.textContent = "No database yet";
    return;
  }
  const result = state.result;
  const start = result?.range?.window_start || result?.range?.effective_start;
  const end = result?.range?.window_end || result?.range?.effective_end;
  if (start && end) {
    dom.detailRange.textContent = `${formatDate(
      start
    )} → ${formatDate(end)} · ${nf.format(
      result.range.trading_days || 0
    )} trading days`;
    return;
  }
  if (state.range.start && state.range.end) {
    dom.detailRange.textContent = `${formatDate(state.range.start)} → ${formatDate(
      state.range.end
    )}`;
    return;
  }
  dom.detailRange.textContent = "—";
}

function updateDownloadButton() {
  const hasSeries = Boolean(state.result && state.result.series && state.result.series.length);
  dom.download.disabled = !hasSeries;
}

/* ------------------------------------------------------------------ */
/* Chart                                                               */
/* ------------------------------------------------------------------ */
function svgEl(tag, attrs = {}, text = null) {
  const node = document.createElementNS(SVG_NS, tag);
  Object.entries(attrs).forEach(([key, value]) => {
    if (value !== null && value !== undefined) node.setAttribute(key, String(value));
  });
  if (text !== null) node.textContent = text;
  return node;
}

function niceNum(range, round) {
  const exponent = Math.floor(Math.log10(range));
  const fraction = range / 10 ** exponent;
  let niceFraction;
  if (round) {
    if (fraction < 1.5) niceFraction = 1;
    else if (fraction < 3) niceFraction = 2;
    else if (fraction < 7) niceFraction = 5;
    else niceFraction = 10;
  } else if (fraction <= 1) niceFraction = 1;
  else if (fraction <= 2) niceFraction = 2;
  else if (fraction <= 5) niceFraction = 5;
  else niceFraction = 10;
  return niceFraction * 10 ** exponent;
}

function niceScale(min, max, count = 5) {
  if (!Number.isFinite(min) || !Number.isFinite(max)) {
    return { min: 0, max: 1, step: 0.2, ticks: [0, 0.2, 0.4, 0.6, 0.8, 1] };
  }
  if (min === max) {
    const padding = Math.abs(min) * 0.1 || 1;
    min -= padding;
    max += padding;
  }
  const step = niceNum((max - min) / Math.max(1, count - 1), true);
  const niceMin = Math.floor(min / step) * step;
  const niceMax = Math.ceil(max / step) * step;
  const ticks = [];
  for (let value = niceMin; value <= niceMax + step * 1e-6; value += step) {
    ticks.push(Number(value.toFixed(10)));
  }
  return { min: niceMin, max: niceMax, step, ticks };
}

function mixHexColors(colorA, colorB, amount) {
  const parse = (hex) => {
    const value = parseInt(String(hex || "").replace("#", ""), 16);
    if (!Number.isFinite(value)) return [255, 255, 255];
    return [(value >> 16) & 0xff, (value >> 8) & 0xff, value & 0xff];
  };
  const a = parse(colorA);
  const b = parse(colorB);
  const mixed = a.map((channel, index) =>
    Math.round(channel + (b[index] - channel) * amount)
  );
  return `#${mixed
    .map((channel) => channel.toString(16).padStart(2, "0"))
    .join("")}`;
}

function returnTextColor(pct) {
  if (pct == null || !Number.isFinite(pct)) return "var(--muted)";
  if (Math.abs(pct) < 1e-9) return "#b9c7db";
  const magnitude = Math.min(1, Math.abs(pct) / 100);
  const target = pct > 0 ? "#2dd4bf" : "#fb7185";
  return mixHexColors("#b9c7db", target, 0.4 + 0.6 * magnitude);
}

function cagrTextColor(pct) {
  if (pct == null || !Number.isFinite(pct)) return "var(--muted)";
  if (Math.abs(pct) < 1e-9) return "#b9c7db";
  const magnitude = Math.min(1, Math.abs(pct) / 25);
  const target = pct > 0 ? "#38bdf8" : "#ff8a4c";
  return mixHexColors("#b9c7db", target, 0.8 + 0.2 * magnitude);
}

function splitCumulativePaths(values, xAt, yValue, baseline) {
  const paths = { positive: "", negative: "" };
  const last = { positive: null, negative: null };
  let previous = null;
  const append = (side, start, end) => {
    if (
      Math.abs(end.x - start.x) < 1e-6 &&
      Math.abs(end.y - start.y) < 1e-6
    ) {
      return;
    }
    const key = side ? "positive" : "negative";
    const lastPoint = last[key];
    const continues =
      lastPoint &&
      Math.abs(lastPoint.x - start.x) < 1e-3 &&
      Math.abs(lastPoint.y - start.y) < 1e-3;
    paths[key] += continues
      ? ` L${end.x.toFixed(2)},${end.y.toFixed(2)}`
      : ` M${start.x.toFixed(2)},${start.y.toFixed(2)} L${end.x.toFixed(
          2
        )},${end.y.toFixed(2)}`;
    last[key] = end;
  };

  (values || []).forEach((value, index) => {
    if (value == null || !Number.isFinite(value)) {
      previous = null;
      return;
    }
    const point = { x: xAt(index), y: yValue(value), value };
    if (!previous) {
      previous = point;
      return;
    }
    const previousSide = previous.value >= baseline;
    const side = value >= baseline;
    if (previousSide === side) {
      append(side, previous, point);
    } else {
      const denominator = value - previous.value;
      const t = denominator === 0 ? 0 : (baseline - previous.value) / denominator;
      const crossing = {
        x: previous.x + t * (point.x - previous.x),
        y: yValue(baseline),
        value: baseline,
      };
      append(previousSide, previous, crossing);
      append(side, crossing, point);
    }
    previous = point;
  });
  return paths;
}

function drawChart() {
  cancelChartDrag();
  hideHover();
  dom.chart.innerHTML = "";
  state.chartGeometry = null;

  const width = Math.max(320, Math.floor(dom.chartWrap.clientWidth));
  const height = Math.max(320, Math.floor(dom.chartWrap.clientHeight));
  dom.chart.setAttribute("viewBox", `0 0 ${width} ${height}`);

  const result = state.result;
  if (!result || !result.dates || result.dates.length === 0) {
    showChartEmpty();
    return;
  }

  const visibleSeries = (result.series || []).filter(
    (series) => !state.hiddenIds.has(series.id)
  );
  if (visibleSeries.length === 0) {
    dom.chartEmpty.hidden = false;
    dom.chartEmpty.innerHTML =
      result.series.length > 0
        ? `<strong>All series are hidden</strong><span>Click a legend item or “Show all” to bring them back.</span>`
        : `<strong>No chartable baskets</strong><span>Add constituents and choose a valid range, then try again.</span>`;
    return;
  }
  dom.chartEmpty.hidden = true;

  const margin =
    width < 620
      ? { top: 12, right: 46, bottom: 32, left: 52 }
      : { top: 16, right: 54, bottom: 36, left: 66 };
  const plotWidth = width - margin.left - margin.right;
  const plotHeight = height - margin.top - margin.bottom;
  if (plotWidth < 40 || plotHeight < 140) {
    showChartEmpty();
    return;
  }
  const plotTop = margin.top;
  const plotBottom = margin.top + plotHeight;
  const splitY = plotTop + plotHeight * 0.62;
  const upperHeight = splitY - plotTop;
  const lowerHeight = plotBottom - splitY;

  let min = Infinity;
  let max = -Infinity;
  visibleSeries.forEach((series) => {
    (series.values || []).forEach((value) => {
      if (value != null && Number.isFinite(value)) {
        if (value < min) min = value;
        if (value > max) max = value;
      }
    });
  });
  if (!Number.isFinite(min) || !Number.isFinite(max)) {
    showChartEmpty();
    return;
  }
  if (result.mode === "pct") {
    min = Math.min(min, 0);
    max = Math.max(max, 0);
  }
  const upperScale = niceScale(min, max, 5);
  const yValue = (value) =>
    plotTop +
    ((upperScale.max - value) / (upperScale.max - upperScale.min)) * upperHeight;
  const baselineValue =
    result.mode === "growth_10k" ? 10_000 : result.mode === "pct" ? 0 : 100;

  let minDrawdown = 0;
  visibleSeries.forEach((series) => {
    (series.drawdowns || []).forEach((value) => {
      if (value != null && Number.isFinite(value)) {
        minDrawdown = Math.min(minDrawdown, value * 100);
      }
    });
  });
  if (minDrawdown >= 0) minDrawdown = -1;
  const lowerScale = niceScale(minDrawdown, 0, 4);
  const yDrawdown = (value) =>
    splitY +
    ((lowerScale.max - value) / (lowerScale.max - lowerScale.min)) * lowerHeight;

  const dates = result.dates;
  const n = dates.length;
  const xAt = (index) =>
    margin.left + (n <= 1 ? plotWidth / 2 : (index / (n - 1)) * plotWidth);

  const grid = svgEl("g", { class: "chart-grid" });
  const axis = svgEl("g", { class: "chart-axis" });

  upperScale.ticks.forEach((tick) => {
    const y = yValue(tick);
    if (y < plotTop - 0.5 || y > splitY + 0.5) return;
    grid.appendChild(
      svgEl("line", {
        x1: margin.left,
        x2: margin.left + plotWidth,
        y1: y,
        y2: y,
        class: "chart-grid-line",
      })
    );
    axis.appendChild(
      svgEl(
        "text",
        {
          x: margin.left - 10,
          y,
          dy: "0.32em",
          "text-anchor": "end",
          class: "chart-axis-text",
        },
        fmtAxisValue(tick, result.mode, upperScale.step)
      )
    );
  });

  lowerScale.ticks.forEach((tick) => {
    const y = yDrawdown(tick);
    if (y < splitY - 0.5 || y > plotBottom + 0.5) return;
    grid.appendChild(
      svgEl("line", {
        x1: margin.left,
        x2: margin.left + plotWidth,
        y1: y,
        y2: y,
        class: "chart-grid-line",
      })
    );
    axis.appendChild(
      svgEl(
        "text",
        {
          x: margin.left + plotWidth + 10,
          y,
          dy: "0.32em",
          "text-anchor": "start",
          class: "chart-axis-text",
        },
        fmtAxisValue(tick, "pct", lowerScale.step)
      )
    );
  });

  const spanDays =
    (parseIso(dates[n - 1]) - parseIso(dates[0])) / (24 * 60 * 60 * 1000);
  const tickCount = Math.max(3, Math.min(8, Math.floor(plotWidth / 125)));
  const tickIndices = new Set();
  for (let k = 0; k < tickCount; k += 1) {
    tickIndices.add(Math.round((k * (n - 1)) / Math.max(1, tickCount - 1)));
  }
  const usedXLabels = new Set();
  [...tickIndices]
    .sort((a, b) => a - b)
    .forEach((index) => {
      const x = xAt(index);
      grid.appendChild(
        svgEl("line", {
          x1: x,
          x2: x,
          y1: plotTop,
          y2: plotBottom,
          class: "chart-grid-line",
        })
      );
      let anchor = "middle";
      let textX = x;
      if (index === 0 && n > 1) {
        anchor = "start";
        textX = margin.left;
      } else if (index === n - 1 && n > 1) {
        anchor = "end";
        textX = margin.left + plotWidth;
      }
      let label;
      if (spanDays <= 150) label = fmtDayDate.format(parseIso(dates[index]));
      else if (spanDays <= 1400) label = fmtMonthYear.format(parseIso(dates[index]));
      else label = fmtYear.format(parseIso(dates[index]));
      if (usedXLabels.has(label)) return;
      usedXLabels.add(label);
      axis.appendChild(
        svgEl(
          "text",
          {
            x: textX,
            y: height - 12,
            "text-anchor": anchor,
            class: "chart-axis-text",
          },
          label
        )
      );
    });

  dom.chart.appendChild(grid);

  const baselineY = yValue(baselineValue);
  if (baselineY >= plotTop - 0.5 && baselineY <= splitY + 0.5) {
    dom.chart.appendChild(
      svgEl("line", {
        x1: margin.left,
        x2: margin.left + plotWidth,
        y1: baselineY,
        y2: baselineY,
        class: "chart-baseline",
      })
    );
  }

  visibleSeries.forEach((series) => {
    const color = seriesColor(series);
    const negativeColor = mixHexColors(color, "#ffffff", 0.45);
    const paths = splitCumulativePaths(
      series.values,
      xAt,
      yValue,
      baselineValue
    );
    if (paths.positive) {
      const positive = svgEl("path", {
        d: paths.positive,
        class: "chart-series chart-series-positive",
        stroke: color,
        fill: "none",
        "pointer-events": "none",
      });
      positive.appendChild(svgEl("title", {}, series.name));
      dom.chart.appendChild(positive);
    }
    if (paths.negative) {
      const negative = svgEl("path", {
        d: paths.negative,
        class: "chart-series chart-series-negative",
        stroke: negativeColor,
        fill: "none",
        "pointer-events": "none",
      });
      negative.appendChild(svgEl("title", {}, `${series.name} (below $10,000)`));
      dom.chart.appendChild(negative);
    }
  });

  visibleSeries.forEach((series) => {
    const points = [];
    (series.drawdowns || []).forEach((value, index) => {
      if (value == null || !Number.isFinite(value)) return;
      points.push({ x: xAt(index), y: yDrawdown(value * 100) });
    });
    if (!points.length) return;
    let areaPath = `M${points[0].x.toFixed(2)},${splitY.toFixed(2)}`;
    points.forEach((point) => {
      areaPath += ` L${point.x.toFixed(2)},${point.y.toFixed(2)}`;
    });
    areaPath += ` L${points[points.length - 1].x.toFixed(2)},${splitY.toFixed(2)} Z`;
    dom.chart.appendChild(
      svgEl("path", {
        d: areaPath,
        fill: seriesColor(series),
        "fill-opacity": 0.16,
        class: "drawdown-area",
        "pointer-events": "none",
      })
    );
  });

  visibleSeries.forEach((series) => {
    const points = [];
    (series.drawdowns || []).forEach((value, index) => {
      if (value == null || !Number.isFinite(value)) return;
      points.push({ x: xAt(index), y: yDrawdown(value * 100) });
    });
    if (!points.length) return;
    const linePath = points
      .map(
        (point, index) =>
          `${index ? "L" : "M"}${point.x.toFixed(2)},${point.y.toFixed(2)}`
      )
      .join(" ");
    dom.chart.appendChild(
      svgEl("path", {
        d: linePath,
        stroke: seriesColor(series),
        "stroke-width": 1.8,
        class: "drawdown-line",
        "pointer-events": "none",
      })
    );
  });

  visibleSeries.forEach((series) => {
    const maxDrawdown = series.metrics?.max_drawdown_pct;
    const troughDate = series.metrics?.max_drawdown_trough_date;
    if (!Number.isFinite(maxDrawdown) || maxDrawdown >= -1e-9 || !troughDate) return;
    const index = dates.indexOf(troughDate);
    if (index < 0) return;
    const drawdown = series.drawdowns?.[index];
    if (drawdown == null || !Number.isFinite(drawdown)) return;
    const marker = svgEl("circle", {
      cx: xAt(index),
      cy: yDrawdown(drawdown * 100),
      r: 3.6,
      fill: seriesColor(series),
      stroke: "#ffffff",
      "stroke-width": 1.5,
      class: "drawdown-max-marker",
    });
    marker.appendChild(
      svgEl("title", {}, `Max drawdown ${fmtPct(maxDrawdown)} on ${formatDate(troughDate)}`)
    );
    dom.chart.appendChild(marker);
  });

  dom.chart.appendChild(
    svgEl("line", {
      x1: margin.left,
      x2: margin.left + plotWidth,
      y1: splitY,
      y2: splitY,
      class: "chart-zero-line",
    })
  );
  dom.chart.appendChild(axis);
  dom.chart.appendChild(
    svgEl("rect", {
      x: margin.left,
      y: plotTop,
      width: plotWidth,
      height: plotHeight,
      fill: "transparent",
      "pointer-events": "all",
      class: "chart-overlay",
    })
  );

  state.chartGeometry = {
    width,
    height,
    margin,
    plotWidth,
    plotHeight,
    plotTop,
    plotBottom,
    splitY,
    upperScale,
    lowerScale,
    dates,
    series: visibleSeries,
    mode: result.mode,
    xAt,
    yValue,
    yDrawdown,
  };
}

function showChartEmpty() {
  dom.chartEmpty.hidden = false;
  if (!state.meta) {
    dom.chartEmpty.innerHTML = state.uiError
      ? "<strong>Dataset unavailable</strong><span>Check that stocks.sqlite exists and reload the page.</span>"
      : "<strong>Loading dataset…</strong><span>Reading adjusted closes from stocks.sqlite.</span>";
    return;
  }
  if (!state.activeIds.size) {
    dom.chartEmpty.innerHTML =
      "<strong>No baskets selected</strong><span>Select one or more index baskets to compare their cumulative returns and drawdowns.</span>";
    return;
  }
  if (state.uiError) {
    dom.chartEmpty.innerHTML = `<strong>Invalid selection</strong><span>${escapeHtml(
      state.uiError
    )}</span>`;
    return;
  }
  if (state.loading) {
    dom.chartEmpty.innerHTML = "<strong>Calculating…</strong><span>Loading adjusted closes.</span>";
    return;
  }
  if (state.result && state.result.errors.length && !state.result.series.length) {
    dom.chartEmpty.innerHTML =
      "<strong>No chartable baskets</strong><span>Review the calculation notes under Summary metrics.</span>";
    return;
  }
  dom.chartEmpty.innerHTML =
    "<strong>No comparison yet</strong><span>Choose baskets and a date range, then update the comparison.</span>";
}

function chartIndexFromSvgX(geometry, svgX) {
  const ratio = (svgX - geometry.margin.left) / geometry.plotWidth;
  return Math.max(
    0,
    Math.min(
      geometry.dates.length - 1,
      Math.round(ratio * (geometry.dates.length - 1))
    )
  );
}

function updateChartZoomSelection(startX, currentX) {
  const geometry = state.chartGeometry;
  if (!geometry) return;
  const selection = $(".chart-zoom-selection", dom.chart);
  if (!selection) return;
  const left = Math.max(geometry.margin.left, Math.min(startX, currentX));
  const right = Math.min(
    geometry.margin.left + geometry.plotWidth,
    Math.max(startX, currentX)
  );
  selection.setAttribute("x", left.toFixed(2));
  selection.setAttribute("width", Math.max(0, right - left).toFixed(2));
}

function cancelChartDrag() {
  const drag = state.chartDrag;
  const selection = $(".chart-zoom-selection", dom.chart);
  if (selection) selection.remove();
  if (
    drag &&
    typeof dom.chart.hasPointerCapture === "function" &&
    dom.chart.hasPointerCapture(drag.pointerId)
  ) {
    try {
      dom.chart.releasePointerCapture(drag.pointerId);
    } catch {
      /* ignore */
    }
  }
  state.chartDrag = null;
}

function onChartPointerDown(event) {
  if (event.button !== 0 || state.loading || state.chartDrag) return;
  const geometry = state.chartGeometry;
  if (!geometry) return;
  const rect = dom.chart.getBoundingClientRect();
  if (rect.width === 0 || rect.height === 0) return;
  const svgX = (event.clientX - rect.left) * (geometry.width / rect.width);
  const svgY = (event.clientY - rect.top) * (geometry.height / rect.height);
  if (
    svgX < geometry.margin.left ||
    svgX > geometry.margin.left + geometry.plotWidth ||
    svgY < geometry.plotTop ||
    svgY > geometry.plotBottom
  ) {
    return;
  }
  state.chartDrag = {
    pointerId: event.pointerId,
    startX: svgX,
    currentX: svgX,
    dragging: false,
  };
  try {
    dom.chart.setPointerCapture(event.pointerId);
  } catch {
    /* pointer capture is a progressive enhancement */
  }
  event.preventDefault();
}

function onChartPointerUp(event) {
  const drag = state.chartDrag;
  if (!drag || drag.pointerId !== event.pointerId) return;
  const geometry = state.chartGeometry;
  const rect = dom.chart.getBoundingClientRect();
  const svgX =
    geometry && rect.width && rect.height
      ? (event.clientX - rect.left) * (geometry.width / rect.width)
      : drag.currentX;
  const startX = drag.startX;
  const wasDragging = drag.dragging;
  cancelChartDrag();
  if (!geometry || !wasDragging) return;

  const startIndex = chartIndexFromSvgX(geometry, startX);
  const endIndex = chartIndexFromSvgX(geometry, svgX);
  const leftIndex = Math.min(startIndex, endIndex);
  const rightIndex = Math.max(startIndex, endIndex);
  if (leftIndex >= rightIndex) return;

  const startDate = geometry.dates[leftIndex];
  const endDate = geometry.dates[rightIndex];
  dom.start.value = startDate;
  dom.end.value = endDate;
  state.range = { start: startDate, end: endDate };
  state.activePreset = null;
  state.uiError = null;
  updatePresetState();
  updateRangeNote();
  cancelScheduledRefresh();
  refresh();
}

function onChartPointerCancel() {
  cancelChartDrag();
  hideHover();
}

function onChartPointerMove(event) {
  const geometry = state.chartGeometry;
  if (!geometry) return;
  const rect = dom.chart.getBoundingClientRect();
  if (rect.width === 0 || rect.height === 0) return;
  const svgX = (event.clientX - rect.left) * (geometry.width / rect.width);
  if (state.chartDrag) {
    if (state.chartDrag.pointerId !== event.pointerId) return;
    const drag = state.chartDrag;
    drag.currentX = svgX;
    if (!drag.dragging && Math.abs(svgX - drag.startX) >= 5) {
      drag.dragging = true;
      hideHover();
      dom.chart.appendChild(
        svgEl("rect", {
          class: "chart-zoom-selection",
          x: Math.max(geometry.margin.left, Math.min(drag.startX, svgX)).toFixed(2),
          y: geometry.plotTop,
          width: "0",
          height: geometry.plotHeight,
          rx: 2,
          "pointer-events": "none",
        })
      );
    }
    if (drag.dragging) {
      updateChartZoomSelection(drag.startX, svgX);
    }
    return;
  }
  if (
    svgX < geometry.margin.left - 8 ||
    svgX > geometry.margin.left + geometry.plotWidth + 8
  ) {
    hideHover();
    return;
  }
  const index = chartIndexFromSvgX(geometry, svgX);
  showHover(index);
}

function showHover(index) {
  const geometry = state.chartGeometry;
  if (!geometry) return;
  const rows = geometry.series
    .map((series) => {
      const value = series.values[index];
      if (value == null || !Number.isFinite(value)) return "";
      const ret = displayReturn(value, geometry.mode);
      const exposure = series.positions?.[index] ?? series.exposures?.[index];
      const exposureLabel =
        exposure == null
          ? ""
          : exposure >= 0.999
            ? "Invested"
            : exposure <= 0.001
              ? "Cash"
              : `${(exposure * 100).toFixed(0)}% invested`;
      const returnLine =
        ret != null && geometry.mode !== "pct"
          ? `<div class="tt-return">${fmtPct(ret)}</div>`
          : "";
      const positionLine = exposureLabel
        ? `<div class="tt-position ${
            exposure >= 0.999 ? "is-invested" : exposure <= 0.001 ? "is-cash" : ""
          }">${exposureLabel}</div>`
        : "";
      const drawdown = series.drawdowns?.[index];
      const peak = series.drawdown_peaks?.[index];
      const drawdownLine =
        drawdown != null && Number.isFinite(drawdown)
          ? `<div class="tt-return">Drawdown ${fmtPct(
              drawdown * 100
            )}</div><div class="tt-return">Peak ${fmtMoneyCompact(peak)}</div>`
          : "";
      return `
        <div class="tt-row">
          <span class="series-dot" style="--c:${seriesColor(series)}"></span>
          <span class="tt-name">
            <span class="tt-name-text">${escapeHtml(series.name)}</span>
            <span class="tt-strategy">${escapeHtml(
              strategyShortName(series.strategy)
            )}</span>
          </span>
          <div class="tt-value">
            <div class="tt-amount">${fmtDisplayValue(value, geometry.mode)}</div>
            ${returnLine}
            ${positionLine}
            ${drawdownLine}
          </div>
        </div>`;
    })
    .join("");

  if (!rows) {
    hideHover();
    return;
  }

  const existing = $(".chart-hover-layer", dom.chart);
  if (existing) existing.remove();

  const group = svgEl("g", { class: "chart-hover-layer", "pointer-events": "none" });
  const x = geometry.xAt(index);
  group.appendChild(
    svgEl("line", {
      x1: x,
      x2: x,
      y1: geometry.plotTop,
      y2: geometry.plotBottom,
      class: "chart-hover-line",
    })
  );

  geometry.series.forEach((series) => {
    const value = series.values[index];
    if (value != null && Number.isFinite(value)) {
      group.appendChild(
        svgEl("circle", {
          cx: x,
          cy: geometry.yValue(value),
          r: 4.2,
          fill: seriesColor(series),
          class: "chart-hover-dot",
        })
      );
    }
    const drawdown = series.drawdowns?.[index];
    if (drawdown != null && Number.isFinite(drawdown)) {
      group.appendChild(
        svgEl("circle", {
          cx: x,
          cy: geometry.yDrawdown(drawdown * 100),
          r: 3.4,
          fill: seriesColor(series),
          class: "chart-hover-dot",
        })
      );
    }
  });

  dom.chart.appendChild(group);

  dom.chartTooltip.innerHTML = `
    <div class="tt-date">${formatDate(geometry.dates[index])}</div>
    <div class="tt-sub">Trading day ${nf.format(index + 1)} of ${nf.format(
    geometry.dates.length
  )}</div>
    ${rows}`;
  dom.chartTooltip.hidden = false;

  const wrapRect = dom.chartWrap.getBoundingClientRect();
  const pixelX = (x / geometry.width) * wrapRect.width;
  const tooltipWidth = dom.chartTooltip.offsetWidth;
  let left = pixelX + 18;
  if (left + tooltipWidth > wrapRect.width - 8) {
    left = pixelX - tooltipWidth - 18;
  }
  left = Math.max(8, Math.min(left, wrapRect.width - tooltipWidth - 8));
  const top = Math.max(8, Math.min(12, wrapRect.height - dom.chartTooltip.offsetHeight - 8));
  dom.chartTooltip.style.left = `${left}px`;
  dom.chartTooltip.style.top = `${top}px`;
  state.hoverIndex = index;
}

function hideHover() {
  const existing = $(".chart-hover-layer", dom.chart);
  if (existing) existing.remove();
  dom.chartTooltip.hidden = true;
  state.hoverIndex = null;
}

/* ------------------------------------------------------------------ */
/* Monthly returns heatmap                                             */
/* ------------------------------------------------------------------ */
function heatmapColor(pct, scaleMax) {
  if (!Number.isFinite(pct)) return "transparent";
  const magnitude = Math.min(1, Math.abs(pct) / scaleMax);
  if (magnitude < 1e-6) return "rgba(148, 163, 184, 0.08)";
  const alpha = (0.14 + magnitude * 0.5).toFixed(3);
  return pct > 0
    ? `rgba(45, 212, 191, ${alpha})`
    : `rgba(251, 113, 133, ${alpha})`;
}

function renderHeatmap() {
  hideHeatmapTooltip();
  const result = state.result;
  const seriesList = result?.series || [];
  if (!result || seriesList.length === 0) {
    dom.heatmapSelect.innerHTML = "";
    dom.heatmapSelect.disabled = true;
    dom.heatmapTable.hidden = true;
    dom.heatmapHead.innerHTML = "";
    dom.heatmapBody.innerHTML = "";
    dom.heatmapEmpty.hidden = false;
    dom.heatmapEmpty.innerHTML = result
      ? "<strong>No chartable baskets</strong><span>Review the calculation notes under Summary metrics.</span>"
      : state.loading
        ? "<strong>Calculating…</strong><span>Loading portfolio values.</span>"
        : "<strong>No monthly returns yet</strong><span>Choose baskets and a date range, then update the comparison.</span>";
    state.heatmapCells = new Map();
    updateHeatmapSubtitle();
    return;
  }

  if (!seriesList.some((series) => series.id === state.heatmapSeriesId)) {
    state.heatmapSeriesId = seriesList[0].id;
  }
  dom.heatmapSelect.innerHTML = seriesList
    .map(
      (series) =>
        `<option value="${escapeHtml(series.id)}">${escapeHtml(
          series.name
        )} · ${escapeHtml(strategyShortName(series.strategy))}</option>`
    )
    .join("");
  dom.heatmapSelect.value = state.heatmapSeriesId;
  dom.heatmapSelect.disabled = false;

  const series =
    seriesList.find((item) => item.id === state.heatmapSeriesId) || seriesList[0];
  const monthly = Array.isArray(series.monthly_returns)
    ? series.monthly_returns
    : [];
  const annual = Array.isArray(series.annual_returns) ? series.annual_returns : [];
  if (monthly.length === 0 && annual.length === 0) {
    dom.heatmapTable.hidden = true;
    dom.heatmapEmpty.hidden = false;
    dom.heatmapEmpty.innerHTML =
      "<strong>No monthly returns</strong><span>This basket has no monthly return history in the selected range.</span>";
    state.heatmapCells = new Map();
    updateHeatmapSubtitle();
    return;
  }

  const years = new Map();
  monthly.forEach((entry) => {
    if (!years.has(entry.year)) {
      years.set(entry.year, { months: new Map(), annual: null });
    }
    years.get(entry.year).months.set(entry.month, entry);
  });
  annual.forEach((entry) => {
    if (!years.has(entry.year)) {
      years.set(entry.year, { months: new Map(), annual: null });
    }
    years.get(entry.year).annual = entry;
  });
  const sortedYears = [...years.keys()].sort((a, b) => a - b);
  const cells = new Map();
  const rows = [];

  dom.heatmapHead.innerHTML = `
    <tr>
      <th class="heatmap-year-head" scope="col">Year</th>
      ${MONTH_NAMES.map((month) => `<th scope="col">${month}</th>`).join("")}
      <th scope="col">Annual</th>
    </tr>`;

  sortedYears.forEach((year) => {
    const data = years.get(year);
    let row = `<tr><td class="heatmap-year">${year}</td>`;
    for (let month = 1; month <= 12; month += 1) {
      const entry = data.months.get(month);
      if (!entry) {
        row += '<td class="heatmap-cell is-empty" aria-hidden="true"></td>';
        continue;
      }
      const key = `${year}-${month}`;
      cells.set(key, { entry, annual: false, series });
      const partial = Boolean(entry.partial);
      const label = `${MONTH_NAMES[month - 1]} ${year}: ${fmtPct(
        entry.return_pct,
        2
      )}, beginning ${fmtMoney(entry.start_value)}, ending ${fmtMoney(
        entry.end_value
      )}${partial ? ", partial period" : ""}`;
      row += `
        <td
          class="heatmap-cell${partial ? " is-partial" : ""}"
          style="background:${heatmapColor(entry.return_pct, HEATMAP_MONTH_SCALE_PCT)}"
          data-heatmap-key="${key}"
          aria-label="${escapeHtml(label)}"
        >${fmtPct(entry.return_pct, 1)}${
          partial ? '<span class="heatmap-partial" aria-hidden="true">*</span>' : ""
        }</td>`;
    }

    if (data.annual) {
      const entry = data.annual;
      const key = `${year}-annual`;
      cells.set(key, { entry, annual: true, series });
      const partial = Boolean(entry.partial);
      const label = `${year} annual: ${fmtPct(entry.return_pct, 2)}, beginning ${fmtMoney(
        entry.start_value
      )}, ending ${fmtMoney(entry.end_value)}${partial ? ", partial period" : ""}`;
      row += `
        <td
          class="heatmap-cell heatmap-annual${partial ? " is-partial" : ""}"
          style="background:${heatmapColor(entry.return_pct, HEATMAP_ANNUAL_SCALE_PCT)}"
          data-heatmap-key="${key}"
          aria-label="${escapeHtml(label)}"
        >${fmtPct(entry.return_pct, 1)}${
          partial ? '<span class="heatmap-partial" aria-hidden="true">*</span>' : ""
        }</td>`;
    } else {
      row += '<td class="heatmap-cell is-empty" aria-hidden="true"></td>';
    }
    row += "</tr>";
    rows.push(row);
  });

  dom.heatmapBody.innerHTML = rows.join("");
  dom.heatmapTable.hidden = false;
  dom.heatmapEmpty.hidden = true;
  state.heatmapCells = cells;
  updateHeatmapSubtitle();
}

function onHeatmapSeriesChange() {
  state.heatmapSeriesId = dom.heatmapSelect.value;
  renderHeatmap();
}

function onHeatmapPointerMove(event) {
  const cell = event.target.closest("td[data-heatmap-key]");
  if (!cell) {
    hideHeatmapTooltip();
    return;
  }
  const data = state.heatmapCells.get(cell.dataset.heatmapKey);
  if (!data) {
    hideHeatmapTooltip();
    return;
  }
  const { entry, annual, series } = data;
  const period = annual
    ? `${entry.year}`
    : `${MONTH_NAMES[entry.month - 1]} ${entry.year}`;
  const returnLabel = annual ? "Annual return" : "Monthly return";
  dom.heatmapTooltip.innerHTML = `
    <div class="tt-date">${period}</div>
    <div class="tt-sub">${escapeHtml(series.name)} · ${escapeHtml(
      strategyShortName(series.strategy)
    )}</div>
    <div class="heatmap-tt-grid">
      <span>${returnLabel}</span><strong>${fmtPct(entry.return_pct, 2)}</strong>
      <span>Beginning value</span><strong>${fmtMoney(entry.start_value)}</strong>
      <span>Ending value</span><strong>${fmtMoney(entry.end_value)}</strong>
      <span>Partial period</span><strong>${entry.partial ? "Yes" : "No"}</strong>
    </div>`;
  dom.heatmapTooltip.hidden = false;

  const wrapRect = dom.heatmapWrap.getBoundingClientRect();
  const cellRect = cell.getBoundingClientRect();
  const tooltipWidth = dom.heatmapTooltip.offsetWidth;
  let left = cellRect.right - wrapRect.left + 8;
  if (left + tooltipWidth > wrapRect.width - 8) {
    left = cellRect.left - wrapRect.left - tooltipWidth - 8;
  }
  left = Math.max(8, Math.min(left, Math.max(8, wrapRect.width - tooltipWidth - 8)));
  let top = cellRect.top - wrapRect.top;
  top = Math.max(
    8,
    Math.min(top, Math.max(8, wrapRect.height - dom.heatmapTooltip.offsetHeight - 8))
  );
  dom.heatmapTooltip.style.left = `${left}px`;
  dom.heatmapTooltip.style.top = `${top}px`;
}

function hideHeatmapTooltip() {
  dom.heatmapTooltip.hidden = true;
}

/* ------------------------------------------------------------------ */
/* CSV                                                                 */
/* ------------------------------------------------------------------ */
function csvEscape(value) {
  const text = String(value ?? "");
  if (/[",\n]/.test(text)) return `"${text.replace(/"/g, '""')}"`;
  return text;
}

function downloadCsv() {
  const result = state.result;
  if (!result || !result.series || result.series.length === 0) {
    toast("There is no comparison series to download yet.", true);
    return;
  }
  const header = [
    "Date",
    ...result.series.map(
      (series) =>
        `${series.name} - ${strategyShortName(series.strategy)} (${result.mode_label})`
    ),
  ];
  const lines = [header.map(csvEscape).join(",")];
  result.dates.forEach((date, index) => {
    const row = [date];
    result.series.forEach((series) => {
      const value = series.values[index];
      row.push(value == null ? "" : value);
    });
    lines.push(row.join(","));
  });

  const blob = new Blob([`${lines.join("\n")}\n`], {
    type: "text/csv;charset=utf-8",
  });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = `basket-lab-${
    result.range.window_start || result.range.effective_start
  }-to-${result.range.window_end || result.range.effective_end}.csv`;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  toast("Comparison CSV downloaded.");
}

/* ------------------------------------------------------------------ */
/* Editor                                                              */
/* ------------------------------------------------------------------ */
function normalizeEditorTicker(item) {
  const meta = state.tickers.find((ticker) => ticker.ticker === item.ticker);
  return {
    ticker: item.ticker,
    name: meta?.name || item.ticker,
    sector: meta?.sector || "",
    first_date: meta?.first_date || null,
    weight: Number.isFinite(Number(item.weight)) ? Number(item.weight) : 1,
    excluded: Boolean(item.excluded),
  };
}

function nextColor() {
  const used = new Set(state.baskets.map((basket) => colorOf(basket)));
  return PALETTE.find((color) => !used.has(color)) || PALETTE[state.baskets.length % PALETTE.length];
}

function renderStrategyOptions() {
  if (!state.editor) return;
  const selected = strategyById(state.editor.strategy).id;
  dom.editorStrategy.innerHTML = strategyOptions()
    .map(
      (strategy) =>
        `<option value="${escapeHtml(strategy.id)}">${escapeHtml(
          strategy.name
        )}</option>`
    )
    .join("");
  dom.editorStrategy.value = selected;
  state.editor.strategy = selected;
  updateStrategyHint();
}

function updateStrategyHint() {
  if (!state.editor) return;
  const strategy = strategyById(state.editor.strategy);
  dom.editorStrategyHint.textContent = strategy.description || "";
}

function openEditor(basketId) {
  if (!state.meta) {
    toast("The dataset is not available yet.", true);
    return;
  }
  const basket = basketId ? state.baskets.find((item) => item.id === basketId) : null;
  state.editor = {
    id: basket?.id || null,
    name: basket?.name || "",
    weighting: basket?.weighting || "equal",
    rebalance: basket?.rebalance || "quarterly",
    strategy: basket?.strategy || DEFAULT_STRATEGY,
    color: basket ? colorOf(basket) : nextColor(),
    tickers: basket ? basket.tickers.map(normalizeEditorTicker) : [],
    search: "",
    sector: "",
  };

  dom.editorTitle.textContent = basket ? "Edit index basket" : "New index basket";
  dom.editorDelete.hidden = !basket;
  dom.editorName.value = state.editor.name;
  dom.editorName.placeholder = "e.g. Quality compounders";
  dom.editorRebalance.value = state.editor.rebalance;
  renderStrategyOptions();
  dom.search.value = "";
  dom.sector.value = "";
  $$('input[name="weighting"]').forEach((input) => {
    input.checked = input.value === state.editor.weighting;
  });
  dom.editorError.hidden = true;
  dom.editorSave.disabled = false;
  dom.editorSave.textContent = "Save basket";
  renderSwatches();
  renderSearchResults();
  renderSelectedList();
  updateWeightComputed();

  if (!dom.dialog.open) dom.dialog.showModal();
  setTimeout(() => dom.editorName.focus(), 0);
}

function closeEditor() {
  if (dom.dialog.open) dom.dialog.close();
  state.editor = null;
}

function renderSwatches() {
  if (!state.editor) return;
  const colors = PALETTE.includes(state.editor.color)
    ? PALETTE
    : [state.editor.color, ...PALETTE];
  dom.swatches.innerHTML = colors
    .map(
      (color) => `
        <button
          type="button"
          class="swatch ${color === state.editor.color ? "is-selected" : ""}"
          style="--c:${color}"
          data-color="${color}"
          aria-label="Use color ${color}"
          aria-pressed="${color === state.editor.color}"
        ></button>`
    )
    .join("");
}

function renderSectorOptions() {
  dom.sector.innerHTML = [
    '<option value="">All sectors</option>',
    ...state.sectors.map(
      (sector) => `<option value="${escapeHtml(sector)}">${escapeHtml(sector)}</option>`
    ),
  ].join("");
}

function renderSearchResults() {
  if (!state.editor) return;
  const query = state.editor.search.trim().toLowerCase();
  const sector = state.editor.sector;
  const selected = new Set(state.editor.tickers.map((ticker) => ticker.ticker));
  updateSectorAddButton();

  const matches = state.tickers.filter((ticker) => {
    if (sector && ticker.sector !== sector) return false;
    if (!query) return true;
    return (
      ticker.ticker.toLowerCase().includes(query) ||
      ticker.name.toLowerCase().includes(query) ||
      ticker.sector.toLowerCase().includes(query)
    );
  });

  matches.sort((a, b) => {
    const aPrefix = query && a.ticker.toLowerCase().startsWith(query) ? 0 : 1;
    const bPrefix = query && b.ticker.toLowerCase().startsWith(query) ? 0 : 1;
    if (aPrefix !== bPrefix) return aPrefix - bPrefix;
    return a.ticker.localeCompare(b.ticker);
  });

  if (query || sector) {
    dom.searchCount.textContent = `${nf.format(matches.length)} match${
      matches.length === 1 ? "" : "es"
    }`;
  } else {
    dom.searchCount.textContent = `Browse all ${nf.format(
      matches.length
    )} available tickers`;
  }

  if (matches.length === 0) {
    dom.searchResults.innerHTML = `<div class="search-empty">No matching tickers. Try another search or sector filter.</div>`;
    return;
  }

  dom.searchResults.innerHTML = matches
    .map((ticker) => {
      const added = selected.has(ticker.ticker);
      const partial = ticker.partial
        ? ` · history from ${formatDate(ticker.first_date, true)}`
        : "";
      return `
        <button
          type="button"
          class="search-row ${added ? "is-added" : ""}"
          data-add-ticker="${escapeHtml(ticker.ticker)}"
          role="option"
          aria-selected="${added ? "true" : "false"}"
          aria-label="${added ? "Already added" : "Add"} ${escapeHtml(
        ticker.ticker
      )}, ${escapeHtml(ticker.name)}"
          ${added ? "disabled" : ""}
        >
          <span class="search-ticker">${escapeHtml(ticker.ticker)}</span>
          <span class="search-main">
            <span class="search-name">${escapeHtml(ticker.name)}</span>
            <span class="search-meta">${escapeHtml(ticker.sector || "Unclassified")}${partial}</span>
          </span>
          <span class="search-add" aria-hidden="true">${added ? "✓" : "+"}</span>
        </button>`;
    })
    .join("");
}

function sectorFilterMatches() {
  if (!state.editor) return [];
  const sector = state.editor.sector;
  return state.tickers.filter((ticker) => !sector || ticker.sector === sector);
}

function updateSectorAddButton() {
  if (!state.editor) return;
  const matches = sectorFilterMatches();
  const selected = new Set(state.editor.tickers.map((ticker) => ticker.ticker));
  const available = matches.filter((ticker) => !selected.has(ticker.ticker)).length;
  const scope = state.editor.sector
    ? `in ${state.editor.sector}`
    : "across all sectors";
  dom.addSectorAll.disabled = available === 0;
  dom.addSectorAll.textContent = available ? `Select all ${available}` : "All selected";
  dom.selectAllHint.textContent = `Add every remaining company ${scope}, regardless of the search text.`;
}

function addAllInSector() {
  if (!state.editor) return;
  const selected = new Set(state.editor.tickers.map((ticker) => ticker.ticker));
  const additions = sectorFilterMatches().filter(
    (ticker) => !selected.has(ticker.ticker)
  );
  if (additions.length === 0) {
    toast("Every company in the current sector filter is already selected.");
    return;
  }
  const scope = state.editor.sector
    ? `all ${additions.length} remaining companies in “${state.editor.sector}”`
    : `all ${additions.length} remaining companies in every sector`;
  if (!confirm(`Add ${scope} to this basket?`)) return;

  additions.forEach((meta) => {
    state.editor.tickers.push({
      ticker: meta.ticker,
      name: meta.name,
      sector: meta.sector,
      first_date: meta.first_date,
      weight: 1,
      excluded: false,
    });
  });
  renderSearchResults();
  renderSelectedList();
  updateWeightComputed();
  toast(
    `Added ${nf.format(additions.length)} compan${additions.length === 1 ? "y" : "ies"}.`
  );
}

function addTicker(tickerSymbol) {
  if (!state.editor) return;
  if (state.editor.tickers.some((ticker) => ticker.ticker === tickerSymbol)) return;
  const meta = state.tickers.find((ticker) => ticker.ticker === tickerSymbol);
  if (!meta) return;
  state.editor.tickers.push({
    ticker: meta.ticker,
    name: meta.name,
    sector: meta.sector,
    first_date: meta.first_date,
    weight: 1,
    excluded: false,
  });
  renderSearchResults();
  renderSelectedList();
  updateWeightComputed();
  dom.search.focus();
}

function normalizedEditorWeights() {
  if (!state.editor) return { active: [], total: 0, percentages: new Map() };
  const active = state.editor.tickers.filter((ticker) => !ticker.excluded);
  const percentages = new Map();
  let total = 0;

  if (state.editor.weighting === "equal") {
    const each = active.length ? 100 / active.length : 0;
    active.forEach((ticker) => percentages.set(ticker.ticker, each));
    return { active, total: active.length, percentages };
  }

  active.forEach((ticker) => {
    const weight = Math.max(0, Number(ticker.weight) || 0);
    total += weight;
  });
  active.forEach((ticker) => {
    const weight = Math.max(0, Number(ticker.weight) || 0);
    percentages.set(ticker.ticker, total > 0 ? (weight / total) * 100 : 0);
  });
  return { active, total, percentages };
}

function renderSelectedList() {
  if (!state.editor) return;
  updateSectorAddButton();
  const { active, percentages } = normalizedEditorWeights();
  dom.selectedCount.textContent = String(state.editor.tickers.length);
  dom.clearTickers.disabled = state.editor.tickers.length === 0;

  if (state.editor.tickers.length === 0) {
    dom.selectedList.innerHTML = `<div class="selected-empty">No constituents yet.<br />Search above and add stocks to this basket.</div>`;
    return;
  }

  const custom = state.editor.weighting === "custom";
  dom.selectedList.innerHTML = state.editor.tickers
    .map((ticker) => {
      const excluded = ticker.excluded;
      const pct = percentages.get(ticker.ticker);
      const weightLabel = excluded || pct == null ? "—" : `${pct.toFixed(2)}%`;
      return `
        <div class="selected-row ${excluded ? "is-excluded" : ""}" data-ticker="${escapeHtml(
          ticker.ticker
        )}">
          <label class="toggle" title="${excluded ? "Include" : "Exclude"} ${escapeHtml(
            ticker.ticker
          )}">
            <input
              type="checkbox"
              data-exclude
              ${excluded ? "" : "checked"}
              aria-label="${excluded ? "Include" : "Exclude"} ${escapeHtml(ticker.ticker)}"
            />
            <span class="toggle-track"></span>
          </label>
          <span class="selected-dot" style="--c:${colorOf({
            color: state.editor.color,
          })}"></span>
          <span class="selected-main">
            <span class="selected-ticker">${escapeHtml(ticker.ticker)}</span>
            <span class="selected-name">${escapeHtml(ticker.name)}</span>
          </span>
          <span class="weight-cell">
            ${
              custom
                ? `<input
                     type="number"
                     class="weight-input"
                     data-weight
                     min="0"
                     step="0.1"
                     value="${formatWeightNumber(ticker.weight)}"
                     aria-label="Relative weight for ${escapeHtml(ticker.ticker)}"
                     ${excluded ? "disabled" : ""}
                   />`
                : ""
            }
            <span class="weight-computed" data-weight-pct>${
              custom && !excluded ? weightLabel : !custom ? weightLabel : "—"
            }</span>
          </span>
          <button
            type="button"
            class="remove-ticker"
            data-remove-ticker="${escapeHtml(ticker.ticker)}"
            aria-label="Remove ${escapeHtml(ticker.ticker)}"
            title="Remove ${escapeHtml(ticker.ticker)}"
          >×</button>
        </div>`;
    })
    .join("");
}

function updateWeightComputed() {
  if (!state.editor) return;
  const { active, total, percentages } = normalizedEditorWeights();
  $$("[data-ticker]", dom.selectedList).forEach((row) => {
    const ticker = row.dataset.ticker;
    const item = state.editor.tickers.find((entry) => entry.ticker === ticker);
    const output = $("[data-weight-pct]", row);
    if (!output) return;
    if (!item || item.excluded) {
      output.textContent = "—";
      return;
    }
    const pct = percentages.get(ticker);
    output.textContent = pct == null ? "—" : `${pct.toFixed(2)}%`;
  });

  const excludedCount = state.editor.tickers.length - active.length;
  const custom = state.editor.weighting === "custom";
  let html = "";

  if (state.editor.tickers.length === 0) {
    html = `<span class="weight-warning">This basket is empty.</span> You can save it, but it cannot be charted until you add at least one stock.`;
  } else if (active.length === 0) {
    html = `<span class="weight-warning">All constituents are excluded.</span> Re-enable at least one to chart this basket.`;
  } else if (custom) {
    if (total <= 0) {
      html = `<span class="weight-warning">Custom weights sum to zero.</span> Give at least one included stock a positive weight.`;
    } else {
      const eachNote = active.map((ticker) => {
        const pct = percentages.get(ticker.ticker) || 0;
        return `${ticker.ticker} ${pct.toFixed(1)}%`;
      });
      html = `<strong>Custom weights</strong> · raw total ${formatWeightNumber(
        total
      )} normalized to 100% across ${active.length} included stock${
        active.length === 1 ? "" : "s"
      }.<br /><span class="muted">${eachNote.join(" · ")}</span>`;
    }
  } else {
    const each = (100 / active.length).toFixed(2);
    html = `<strong>Equal weighting</strong> · ${each}% per included stock across ${
      active.length
    } stock${active.length === 1 ? "" : "s"}.`;
  }

  if (excludedCount > 0 && state.editor.tickers.length > 0) {
    html += `<br /><span class="muted">${excludedCount} holding${
      excludedCount === 1 ? "" : "s"
    } excluded from the calculation.</span>`;
  }
  dom.weightSummary.innerHTML = html;
}

function showEditorError(message) {
  dom.editorError.textContent = message;
  dom.editorError.hidden = false;
}

function setEditorSaving(saving) {
  dom.editorSave.disabled = saving;
  dom.editorDelete.disabled = saving;
  dom.editorCancel.disabled = saving;
  dom.editorSave.textContent = saving ? "Saving…" : "Save basket";
}

async function saveEditor(event) {
  event.preventDefault();
  if (!state.editor) return;
  dom.editorError.hidden = true;

  const name = dom.editorName.value.trim();
  if (!name) {
    showEditorError("Basket name is required.");
    dom.editorName.focus();
    return;
  }
  if (name.length > 80) {
    showEditorError("Basket name must be 80 characters or fewer.");
    dom.editorName.focus();
    return;
  }

  const active = state.editor.tickers.filter((ticker) => !ticker.excluded);
  if (state.editor.weighting === "custom" && active.length > 0) {
    const total = active.reduce(
      (sum, ticker) => sum + Math.max(0, Number(ticker.weight) || 0),
      0
    );
    if (total <= 0) {
      showEditorError(
        "Custom weights sum to zero. Give at least one included stock a positive weight."
      );
      return;
    }
  }

  const payload = {
    name,
    weighting: state.editor.weighting,
    rebalance: state.editor.rebalance || "quarterly",
    strategy: state.editor.strategy || DEFAULT_STRATEGY,
    color: state.editor.color,
    tickers: state.editor.tickers.map((ticker) => ({
      ticker: ticker.ticker,
      weight: Math.max(0, Number(ticker.weight) || 0),
      excluded: Boolean(ticker.excluded),
    })),
  };

  try {
    setEditorSaving(true);
    const saved = state.editor.id
      ? await api(`/api/baskets/${encodeURIComponent(state.editor.id)}`, {
          method: "PUT",
          body: JSON.stringify(payload),
        })
      : await api("/api/baskets", {
          method: "POST",
          body: JSON.stringify(payload),
        });

    const existingIndex = state.baskets.findIndex((basket) => basket.id === saved.id);
    if (existingIndex >= 0) state.baskets[existingIndex] = saved;
    else state.baskets.push(saved);

    if (existingIndex < 0 && state.activeIds.size < MAX_COMPARE) {
      state.activeIds.add(saved.id);
    }

    closeEditor();
    renderBasketList();
    toast(existingIndex >= 0 ? `Saved “${saved.name}”.` : `Created “${saved.name}”.`);
    await refresh();
  } catch (error) {
    showEditorError(error.message);
  } finally {
    setEditorSaving(false);
  }
}

async function deleteEditorBasket() {
  if (!state.editor || !state.editor.id) return;
  if (!confirm(`Delete “${state.editor.name}”? This cannot be undone.`)) return;
  const basketId = state.editor.id;
  const name = state.editor.name;
  try {
    setEditorSaving(true);
    await api(`/api/baskets/${encodeURIComponent(basketId)}`, { method: "DELETE" });
    state.baskets = state.baskets.filter((basket) => basket.id !== basketId);
    state.activeIds.delete(basketId);
    state.hiddenIds.delete(basketId);
    closeEditor();
    renderBasketList();
    toast(`Deleted “${name}”.`);
    await refresh();
  } catch (error) {
    showEditorError(error.message);
  } finally {
    setEditorSaving(false);
  }
}

/* ------------------------------------------------------------------ */
/* Toast                                                               */
/* ------------------------------------------------------------------ */
function toast(message, isError = false) {
  dom.toast.textContent = message;
  dom.toast.classList.toggle("is-error", Boolean(isError));
  dom.toast.hidden = false;
  if (state.toastTimer) clearTimeout(state.toastTimer);
  state.toastTimer = setTimeout(() => {
    dom.toast.hidden = true;
  }, 3600);
}

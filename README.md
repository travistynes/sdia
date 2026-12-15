# Stock Data Research Analysis

This repository has two parts:

- **`ingestion/`** — builds and validates the local SQLite market database
  (`stocks.sqlite`) from S&P 500 constituents and Yahoo Finance daily prices.
- **`app/`** — **Basket Lab**, a local web dashboard for building custom stock
  baskets ("indexes") and comparing their adjusted-close cumulative returns
  over a chosen date range.

The dashboard can build or update `stocks.sqlite` itself, and otherwise reads it
read-only. The command-line ingestion workflow is still available for unattended
rebuilds.

## Basket Lab dashboard

![Basket Lab dashboard](docs/basket-lab.png)

Basket Lab lets you:

- Use a dark trading-platform interface with compact telemetry typography,
  monospace/tabular numerics, high-contrast data surfaces, and consistent card,
  border, and gridline treatment across all views.
- Search/filter all dataset tickers by symbol, company, or GICS sector.
- Create multiple named baskets with **equal** or **custom** weights (custom
  weights are normalized and displayed).
- Build **evolving indexes**: a constituent that lists late enters the index
  when its first price appears instead of shortening the whole history, and a
  constituent whose data ends early is removed and its value reallocated.
- Choose **no, monthly, quarterly, or annual** periodic rebalancing; constituent
  additions always trigger a rebalance.
- Choose an **investment strategy** for each basket: **Buy and Hold** or
  **Daily Momentum (Long/Cash)**. The strategy decides when the basket is held
  versus when capital sits in cash; basket construction and rebalancing are
  unchanged. Duplicate a basket and change the copy's strategy to compare the
  same constituents under different rules. See
  [docs/strategies.md](docs/strategies.md) for the interface, timing convention,
  and extension steps. You can also change a visible basket's strategy directly
  from the **Metrics detail** table.
- Exclude individual holdings with a toggle, or duplicate a basket to compare it
  with and without a name.
- Add every company in the current sector filter in one click; when the filter is
  "All sectors", this selects all constituents in the database.
- Pick a start/end date; the calendar can select today even if stored market data
  ends earlier, and the effective data window is reported in the chart range and
  calculation notes. **YTD is the default**, with YTD / 1Y / 3Y / 5Y / 10Y / Max
  presets. Every preset resets its end date to the latest available stored data
  date. Returns include the prior trading-day close as the baseline, so the
  selected start date's return is included; YTD therefore follows the standard
  year-to-date convention.
- Keep the range toolbar pinned beneath the app header while scrolling; the
  index-basket sidebar remains pinned below the toolbar on wide screens.
- Compare cumulative performance on a **growth-of-$10,000** chart; line segments
  below $10,000 use a lighter shade and a dashed line marks break-even. Summary
  cards show total return with **price return** (dividends excluded) in
  parentheses, color-code CAGR consistently with Metrics detail, and tooltips
  also show percent returns.
- Drag horizontally across the chart to select a date span and zoom the
  comparison to that range; the date inputs and selected-window notes update
  automatically.
- Review a drawdown area plot drawn in the lower region of the same chart as the
  cumulative comparison lines, sharing one x-axis. It uses each strategy's actual
  portfolio value history, has a dollar y-axis for the upper region and a
  percentage y-axis for the lower region, and shares the cumulative legend.
  Max-drawdown markers and hover tooltips remain.
- Review a **Monthly Returns** heatmap with January–December columns, annual
  returns, fixed red-to-green color scales, partial-period markers, and a
  per-basket selector. Months without data remain blank instead of showing zero.
  See [docs/analytics.md](docs/analytics.md) for the definitions and API fields.
- Hover for exact dates/values and the position held that day (invested or cash),
  toggle series from the legend, and download the aligned series as CSV.
- Review total return, final value of a $10,000 investment, CAGR, max drawdown
  (with peak/trough dates), trading days, and explicit calculation notes per
  basket. Strategy runs also report trades, days invested, time invested,
  average exposure, and ending cash/invested balances.
- **Metrics detail** shows the selected window once under the section title,
  color-codes total return and CAGR, and expands multi-holding baskets into
  toggleable constituent return/CAGR rows plus a per-basket cumulative chart
  that stays visible while the holdings list scrolls. Excluding a holding here
  is saved to the basket and refreshes every view without moving the row or
  losing the list's scroll position.
- Save baskets between sessions in `app/data/baskets.json`. When a database is
  first available, up to three sample baskets are generated from the sectors and
  tickers in that database (no hardcoded constituents or sector names).
- Work on a fresh checkout with no database: the UI explains what is needed and
  provides a **Build database** action with progress. Once the database exists,
  the same button becomes **Update database** and appends completed daily closes
  from the last stored date.

### Run it

From the project root (`sdia/`):

```bash
source .venv/bin/activate
python -m pip install -r app/requirements.txt
python -m app
```

Open <http://127.0.0.1:8000>. On a fresh checkout, click **Build database** in
the toolbar; the app downloads 10 years of completed daily closes and then loads
the dashboard. No manual file move is required — the dashboard builds into a
hidden temporary file and atomically promotes it to `stocks.sqlite`.

On a fresh checkout the dashboard shows:

![First-run database build](docs/first-run.png)

Equivalent with uvicorn directly, including auto-reload during development:

```bash
source .venv/bin/activate
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Optional environment variables:

| Variable | Default | Purpose |
| --- | --- | --- |
| `SDIA_DB_PATH` | `<project>/stocks.sqlite` | Price database to read |
| `SDIA_BASKETS_PATH` | `<project>/app/data/baskets.json` | Basket save file |
| `HOST` | `127.0.0.1` | Bind address for `python -m app` |
| `PORT` | `8000` | Port for `python -m app` |

Baskets, including the selected strategy, remain in `app/data/baskets.json`.
That file is deliberately separate from `stocks.sqlite`: ingestion atomically
replaces the market database, and user-created baskets must survive a rebuild or
update. Keeping user data out of the replaceable price file avoids a migration
step on every ingestion run.

Query connections open the price database with SQLite `mode=ro` +
`PRAGMA query_only`. Ingestion writes a temporary database and atomically swaps
it into place only after validation, so the dashboard is never pointed at a
half-written file.

The **Update database** action fetches only dates after the latest stored trade
date and backfills full history for newly added constituents. If the most recent
completed trading day is already stored, it reports **already up to date** and
does not make a download request. `--end` is exclusive and defaults to today, so
current-day/in-progress bars are never imported. Downloads happen in a
background thread; progress appears in the UI and detailed logs print in the
terminal.

### Tests

```bash
source .venv/bin/activate
python -m pip install -r app/requirements-dev.txt
python -m pytest
```

The suite covers return math, CAGR, max drawdown, weight normalization, date
filtering/clamping, forward filling, dynamic constituent entries and exits,
addition/exit/rebalance continuity, cash-flat handling when all constituents
leave, missing tickers, empty and single-stock baskets, invalid ranges, basket
persistence (including strategy selection), both strategies' signal sequences,
zero-return handling, next-day execution timing, look-ahead prevention,
basket-level application across multiple constituents, drawdown paths and
recovery, max-drawdown metric agreement, monthly/annual compounding, partial
months and years, omitted missing months, strategy cash behavior, the read-only
DB connection, all API endpoints, first-run DB creation, incremental updates,
ingestion failure/busy handling, and a smoke test against the real
`stocks.sqlite`. The real-database test derives tickers, sectors, and date
coverage from current metadata, and sample baskets are generated from the active
database rather than a fixed constituent list. Ingestion tests inject fake
market data and never call Yahoo Finance.

### Return methodology

- **Price series:** `daily_prices.adj_close` (split/dividend adjusted). Rows with
  null or non-positive adjusted closes are treated as missing. The UI labels all
  output as *dataset-derived basket returns, not official benchmark indices*.
- **Basket construction:** an evolving portfolio, not an average of full-period
  stock returns. The index starts on the first date in the requested window on
  which at least one constituent has a valid price. Equal weight means equal
  weight across the constituents currently active; custom weights are normalized
  across the active constituents. Calculation notes report each late
  constituent's entry date and entry weight.
- **Constituent entries:** each ticker enters at its first valid `adj_close` in
  the window. Before that date it has no weight (it is never treated as zero or
  filled backwards). When one or more constituents enter, the portfolio is
  rebalanced to target weights at that day's closing prices. The index level is
  unchanged by the addition: existing holdings are reallocated, not restarted.
  Example: a basket containing one long-history constituent and one later IPO
  starts with the long-history constituent at 100% and rebalances to 50/50 when
  the IPO's first price appears.
- **Constituent exits:** if a constituent's last valid price precedes the end of
  the selected window, it leaves the index at that last close. Its value is
  reallocated to the remaining active constituents at target weights, so the
  index remains continuous. Exits always trigger a rebalance. If every
  constituent has exited, the index is held flat as cash through the requested
  end date.
- **Periodic rebalancing:** additions and exits always trigger a rebalance.
  Periodic rebalances reset active holdings to target weights on the first
  trading day of each calendar month, quarter, or year, depending on the basket
  setting (default: quarterly). Choose "No periodic rebalance" to let weights
  drift between constituent changes. Rebalancing uses the current portfolio
  value, so it creates no artificial gain or loss.
- **Missing trading dates:** internal price gaps after entry are forward-filled.
  Material gaps and one-observation constituents produce warnings.
- **Metrics:** total return = end / start − 1; CAGR = (end / start)^(365.25 /
  calendar days) − 1 when the period is at least one calendar day; max drawdown
  is the largest peak-to-trough decline of the evolving index. Each basket reports
  its own effective start/end and trading-day count.
- **Drawdown analysis:** drawdown is computed from the actual strategy portfolio
  values, including cash, as `current value / running historical peak − 1`. The
  chart starts from the initial portfolio value, adds no separate cash timing,
  and its most negative point agrees with the summary max-drawdown metric.
  Tooltips show the portfolio value, running peak, and drawdown at the hovered
  date; markers identify each series' maximum drawdown.
- **Monthly and annual returns:** the first month uses the initial portfolio
  value as its beginning value; each later month starts at the previous month's
  ending portfolio value. Monthly returns therefore compound from actual daily
  portfolio values, and annual returns use the same beginning/ending values rather
  than adding monthly percentages. Months with no observations are omitted.
  Partial months and years—where the selected range or available data does not
  cover the full calendar period—are flagged with `*`.
- **Investment strategies:** each basket references a strategy. The strategy only
  chooses portfolio exposure; the basket's constituents, weights, entries, exits,
  and rebalances are unchanged. The engine applies exposure to the basket's
  strategy-independent daily return series, so the same basket can be compared
  under different strategies by duplicating it and changing the copy's strategy.
  - **Buy and Hold** starts at 100% exposure and never sells because of daily
    price moves. Constituent rebalances still happen inside the underlying
    basket.
  - **Daily Momentum (Long/Cash)** starts invested. After a completed day's close,
    it stays invested if the basket rose, moves fully to cash if it fell, and
    keeps the previous position if the return was exactly zero.
  - **Execution timing:** a signal based on day D's close is applied from that
    close forward, so the portfolio earns the D→D+1 return only if it was already
    invested. The first observation in the window is the initial allocation and
    has no prior close inside the window. This one-day delay avoids look-ahead
    bias. Chart tooltips show the position in force during the hovered date, so
    a day that ends with a sell still shows **Invested** for that day.
  - **Accounting:** when the strategy exits, the entire position is sold at the
    close and the cash value is preserved; when it re-enters, all available cash
    is invested at the basket's current weights (re-entry does not force an extra
    rebalance). No transaction costs, commissions, taxes, slippage, or cash
    interest are modeled, and fractional shares are permitted. Trades are
    strategy trades only (periodic/constituent rebalances are part of basket
    construction), and `trade_count` includes the initial allocation while
    `strategy_trade_count` counts later switches. Days invested counts completed
    return intervals with exposure; percentage of time invested divides by
    `trading_days - 1`.
- **Alignment:** all active baskets are aligned to the union of trading dates in
  the requested range for charting. A late constituent does not move its basket's
  start; a basket starts later only when none of its constituents have an earlier
  price.

### Caveats

- The database contains **currently listed** S&P 500 constituents with history
  back to 2016. Historical baskets therefore carry survivorship bias.
- Rebalances are simulated at closing prices with no transaction costs, taxes,
  slippage, or tracking error. Constituent weights drift between rebalance dates.
- Strategy signals are simulated at closing prices with the same frictionless
  assumptions. Daily Momentum can trade often and earns no interest while in
  cash, so its results are an idealized comparison rather than a tradable track
  record.
- A departing constituent is assumed liquidated at its last available adjusted
  close; any cash held when all constituents have exited earns no return.
- This is a research/exploration tool, not investment advice and not an official
  index calculation.

### API quick reference

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/meta` | Dataset bounds and ticker metadata |
| `GET` | `/api/baskets` | List saved baskets |
| `POST` | `/api/baskets` | Create a basket |
| `PUT` | `/api/baskets/{id}` | Update a basket |
| `PATCH` | `/api/baskets/{id}/strategy` | Change only a basket's strategy |
| `DELETE` | `/api/baskets/{id}` | Delete a basket |
| `POST` | `/api/baskets/{id}/duplicate` | Duplicate a basket |
| `POST` | `/api/compare` | Compute aligned basket series and metrics |
| `GET` | `/api/db/status` | Database availability, coverage, and ingestion state |
| `POST` | `/api/ingest` | Start a full build or incremental update |
| `GET` | `/api/ingest/status` | Poll ingestion progress |
| `GET` | `/api/health` | Dataset health check |

`GET /api/meta` returns the strategy catalog (`strategies`) and default ID.
`POST /api/compare` accepts `strategy` on each basket payload; omitting it uses
`buy_and_hold`. Each returned series includes `strategy`, `strategy_name`,
`exposures`, `positions`, `portfolio_values`, `cash_values`, `invested_values`,
`daily_returns`, `trades`, `drawdowns`, `drawdown_peaks`, `monthly_returns`,
and `annual_returns`, in addition to the chart values and metrics.
`exposures` is the end-of-day target for the next interval; `positions` is the
exposure that was in force during that date, which is what the chart tooltip
displays. Each metrics object also includes `price_return_pct` and
`return_intervals`; `range` includes `window_start`, `window_end`, and
`baseline_date`. Each constituent record also includes `return_pct` and
`cagr_pct`, the adjusted-close return and CAGR from its first to last available
price in the selected window.

Interactive OpenAPI docs are available at <http://127.0.0.1:8000/docs>.

### Project layout

```text
ingestion/
  __init__.py
  build_db.py          # CLI/full + incremental ingestion engine
  validate_db.py
app/
  __init__.py
  __main__.py          # python -m app
  main.py              # FastAPI routes, validation, static serving
  db.py                # read-only, cached stocks.sqlite access
  ingest.py            # background build/update job, atomic promotion
  returns.py           # basket return/metrics engine (pure functions)
  strategies.py        # pluggable exposure rules (Buy & Hold, Daily Momentum)
  baskets.py           # JSON basket persistence + sample seeds
  requirements.txt
  requirements-dev.txt
  static/
    index.html
    app.js             # UI + custom interactive SVG chart (no CDN)
    styles.css
    favicon.svg
tests/
  conftest.py          # controlled fixture market DB + app/client fixtures
  helpers.py           # network-free fake ingestion builder
  test_returns.py
  test_strategies.py
  test_analytics.py
  test_baskets.py
  test_api.py
  test_db.py
  test_ingest.py
pytest.ini
```

## Command-line ingestion

The UI is the normal way to build/update the database. The same ingestion engine
is available from the command line for unattended jobs. Run these commands from
the project root (`sdia/`):

### 1. Create and activate the virtual environment

```bash
python3 -m venv .venv
source .venv/bin/activate
```

### 2. Install dependencies

```bash
python -m pip install --upgrade pip
python -m pip install -r app/requirements.txt
```

### 3. Build or update the database

Full 10-year rebuild (writes `ingestion/stocks.sqlite` by default):

```bash
python ingestion/build_db.py --mode full
```

Incremental update from the latest stored trade date:

```bash
python ingestion/build_db.py --mode incremental
```

Explicit start/end and a custom output path:

```bash
python ingestion/build_db.py --mode incremental \
  --start 2024-01-02 --end 2024-12-31 --db-path stocks.sqlite
```

`--start` is inclusive; `--end` is exclusive and defaults to today, so the
current day is never imported. Incremental mode starts the day after the latest
stored date and is a no-op (with no download request) when there is no newer
completed trading day. To deliberately refresh adjusted-close values for an
already-stored date, pass an explicit `--start` for that date. Writes use
`INSERT OR REPLACE` on the `(ticker, trade_date)` primary key, so an explicit
refresh never creates duplicates. Logs distinguish fetched/upserted rows from
net-new rows, so a no-op update reports `net new rows: 0`. For incremental mode,
constituents with no stored history are backfilled for the `--years` window
(default 10); existing constituents fetch from the day after the latest stored
date. Use `--help` for all options.

The dashboard builds the root `stocks.sqlite` by default. The CLI keeps the
existing `ingestion/stocks.sqlite` default so unattended validation/promote
workflows are unchanged.

### 4. Validate the database

Run `validate_db.py` after building to check row counts, schema integrity,
duplicates, and date gaps:

```bash
python ingestion/validate_db.py
```

### 5. Point the dashboard at the CLI-built database (optional)

The UI builds/updates `<project>/stocks.sqlite` automatically. If you prefer to
keep using a CLI-built `ingestion/stocks.sqlite`, either copy it to the project
root or set `SDIA_DB_PATH`:

```bash
cp ingestion/stocks.sqlite stocks.sqlite
# or: SDIA_DB_PATH=ingestion/stocks.sqlite python -m app
```

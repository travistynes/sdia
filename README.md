# S&P 500 Data Pipeline & Basket Lab

This repository has two parts:

- **`ingestion/`** — builds and validates the local SQLite market database
  (`stocks.sqlite`) from S&P 500 constituents and Yahoo Finance daily prices.
- **`app/`** — **Basket Lab**, a local web dashboard for building custom stock
  baskets ("indexes") and comparing their adjusted-close cumulative returns
  over a chosen date range.

The ingestion scripts are unchanged; the dashboard only reads `stocks.sqlite`.

## Basket Lab dashboard

![Basket Lab dashboard](docs/basket-lab.png)

Basket Lab lets you:

- Search/filter all dataset tickers by symbol, company, or GICS sector.
- Create multiple named baskets with **equal** or **custom** weights (custom
  weights are normalized and displayed).
- Exclude individual holdings with a toggle, or duplicate a basket to compare it
  with and without a name (the seeded "Mega-Cap Tech" / "Mega-Cap Tech ex-AAPL"
  pair is an example).
- Pick a start/end date within the dataset bounds, with 1Y / 3Y / 5Y / 10Y / Max
  presets.
- Display percent return (starting at 0%), growth of $10,000, or a base-100
  index across an interactive multi-series chart.
- Hover for exact dates/values, toggle series from the legend, and download the
  aligned series as CSV.
- Review total return, final value of a $10,000 investment, CAGR, max drawdown
  (with peak/trough dates), trading days, and explicit calculation notes per
  basket.
- Save baskets between sessions in `app/data/baskets.json` (created on first run
  with three sample baskets).

### Run it

From the project root (`sdia/`):

```bash
source .venv/bin/activate
python -m pip install -r app/requirements.txt
python -m app
```

Open <http://127.0.0.1:8000>.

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

The price database is opened with SQLite `mode=ro` + `PRAGMA query_only`; price
data is never written by the app.

### Tests

```bash
source .venv/bin/activate
python -m pip install -r app/requirements-dev.txt
python -m pytest
```

The suite covers return math, CAGR, max drawdown, weight normalization, date
filtering/clamping, forward filling, late listings, missing tickers, empty and
single-stock baskets, invalid ranges, basket persistence, the read-only DB
connection, all API endpoints, and a smoke test against the real
`stocks.sqlite`.

### Return methodology

- **Price series:** `daily_prices.adj_close` (split/dividend adjusted). Rows with
  null or non-positive adjusted closes are treated as missing. The UI labels all
  output as *dataset-derived basket returns, not official benchmark indices*.
- **Basket construction:** buy-and-hold. Each usable constituent is normalized to
  1.0 on the basket's effective start date, then weighted. Equal weight uses
  `1 / usable_count`; custom weights are normalized so the usable weights sum to
  1.0. Excluded or unusable tickers are removed before normalization, and the
  UI shows the final normalized weight per holding.
- **Effective start date:** the latest first-available price date among usable
  constituents. Adding a recently listed stock (e.g. RDDT) therefore moves that
  basket's window forward rather than using look-ahead information.
- **Missing trading dates:** a constituent's last available price is carried
  forward. Material internal gaps and stale trailing prices produce warnings.
- **Metrics:** total return = end / start − 1; CAGR = (end / start)^(365.25 /
  calendar days) − 1 when the period is at least one calendar day; max drawdown
  is the largest peak-to-trough decline of the basket index. Each basket reports
  its own effective start/end and trading-day count.
- **Alignment:** all active baskets are aligned to the union of trading dates in
  the requested range for charting; a basket that starts later has `null` values
  (gaps in the line) before its own start.

### Caveats

- The database contains **currently listed** S&P 500 constituents with history
  back to 2016. Historical baskets therefore carry survivorship bias.
- Returns exclude transaction costs, taxes, fees, and rebalancing. The custom
  weights define a static buy-and-hold mix, not a periodically rebalanced index.
- This is a research/exploration tool, not investment advice and not an official
  index calculation.

### API quick reference

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/meta` | Dataset bounds and ticker metadata |
| `GET` | `/api/baskets` | List saved baskets |
| `POST` | `/api/baskets` | Create a basket |
| `PUT` | `/api/baskets/{id}` | Update a basket |
| `DELETE` | `/api/baskets/{id}` | Delete a basket |
| `POST` | `/api/baskets/{id}/duplicate` | Duplicate a basket |
| `POST` | `/api/compare` | Compute aligned basket series and metrics |
| `GET` | `/api/health` | Dataset health check |

Interactive OpenAPI docs are available at <http://127.0.0.1:8000/docs>.

### Project layout

```text
app/
  __init__.py
  __main__.py          # python -m app
  main.py              # FastAPI routes, validation, static serving
  db.py                # read-only, cached stocks.sqlite access
  returns.py           # basket return/metrics engine (pure functions)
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
  test_returns.py
  test_baskets.py
  test_api.py
  test_db.py
pytest.ini
```

## Data ingestion (existing workflow)

Run these commands from the project root (`sdia/`):

### 1. Create and activate the virtual environment

```bash
python3 -m venv .venv
source .venv/bin/activate
```

### 2. Install ingestion dependencies

```bash
python -m pip install --upgrade pip
python -m pip install -r ingestion/requirements.txt
```

### 3. Build the database

```bash
python ingestion/build_db.py
```

### 4. Validate the database

Run `validate_db.py` after building to check row counts, schema integrity,
duplicates, and date gaps:

```bash
python ingestion/validate_db.py
```

### 5. Promote `stocks.sqlite` to the project root (optional)

```bash
# Optional: back up the current root database first
cp stocks.sqlite stocks.sqlite.bak

# Move the validated database to the project root
mv ingestion/stocks.sqlite stocks.sqlite
```

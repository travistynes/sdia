"""Build or incrementally update the local SQLite market database.

Usage
-----
Full 10-year rebuild (writes ``ingestion/stocks.sqlite`` by default)::

    python ingestion/build_db.py --mode full

Incremental update for dates after the latest stored date::

    python ingestion/build_db.py --mode incremental

If the latest completed trading day is already stored, incremental mode makes
no download request and reports that the database is up to date.

Update from an explicit start date (to force refreshing older rows), or write to
another location::

    python ingestion/build_db.py --mode incremental --start 2024-01-02 \
        --db-path ../stocks.sqlite

``--end`` is exclusive and defaults to today. Because today's session may still
be in progress, the default run never includes the current calendar day; it
loads completed daily closes only. The dashboard passes a temporary database
path and atomically promotes it after validation.
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
import time
from collections import defaultdict
from datetime import date, timedelta
from io import StringIO
from pathlib import Path
from typing import Any, Callable, Sequence
from urllib.parse import quote

import pandas as pd
import requests
import yfinance as yf

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_DB_PATH = BASE_DIR / "stocks.sqlite"
WIKI_SP500_URL = "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"
YEARS_BACK = 10
BATCH_SIZE = 25
MAX_RETRIES = 3

ProgressCallback = Callable[[str, int, int, str], None]
LogFn = Callable[[str], None]


def _default_log(message: str) -> None:
    print(message, flush=True)


def _noop_progress(phase: str, current: int, total: int, message: str) -> None:
    return None


def _as_date(value: str | date | None) -> date | None:
    if value is None:
        return None
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value))


def _contains_weekday(start_date: date, end_date: date) -> bool:
    """Whether the half-open [start, end) range contains a weekday."""
    current = start_date
    while current < end_date:
        if current.weekday() < 5:
            return True
        current += timedelta(days=1)
    return False


def init_db(conn: sqlite3.Connection) -> None:
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA foreign_keys=ON;")

    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS constituents (
            ticker TEXT PRIMARY KEY,
            yahoo_ticker TEXT NOT NULL,
            company_name TEXT NOT NULL,
            gics_sector TEXT,
            gics_sub_industry TEXT,
            date_added TEXT,
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS daily_prices (
            ticker TEXT NOT NULL,
            company_name TEXT NOT NULL,
            trade_date TEXT NOT NULL,
            open REAL NOT NULL,
            high REAL NOT NULL,
            low REAL NOT NULL,
            close REAL NOT NULL,
            adj_close REAL,
            volume INTEGER NOT NULL,
            PRIMARY KEY (ticker, trade_date),
            FOREIGN KEY (ticker) REFERENCES constituents(ticker)
        );

        CREATE INDEX IF NOT EXISTS idx_daily_prices_date
            ON daily_prices(trade_date);
        """
    )
    conn.commit()


def fetch_sp500_constituents() -> pd.DataFrame:
    headers = {"User-Agent": "Mozilla/5.0 (compatible; SP500Pipeline/1.0)"}
    resp = requests.get(WIKI_SP500_URL, headers=headers, timeout=30)
    resp.raise_for_status()

    tables = pd.read_html(StringIO(resp.text))
    df = tables[0].copy()

    df = df.rename(
        columns={
            "Symbol": "ticker",
            "Security": "company_name",
            "GICS Sector": "gics_sector",
            "GICS Sub-Industry": "gics_sub_industry",
            "Date added": "date_added",
        }
    )
    df["ticker"] = df["ticker"].astype(str).str.strip()
    df["company_name"] = df["company_name"].astype(str).str.strip()
    df["yahoo_ticker"] = df["ticker"].str.replace(".", "-", regex=False)
    return df[
        [
            "ticker",
            "yahoo_ticker",
            "company_name",
            "gics_sector",
            "gics_sub_industry",
            "date_added",
        ]
    ]


def upsert_constituents(conn: sqlite3.Connection, df: pd.DataFrame) -> None:
    rows = df.where(pd.notnull(df), None).to_records(index=False).tolist()
    conn.executemany(
        """
        INSERT INTO constituents (
            ticker, yahoo_ticker, company_name, gics_sector, gics_sub_industry, date_added
        )
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(ticker) DO UPDATE SET
            yahoo_ticker=excluded.yahoo_ticker,
            company_name=excluded.company_name,
            gics_sector=excluded.gics_sector,
            gics_sub_industry=excluded.gics_sub_industry,
            date_added=excluded.date_added,
            updated_at=datetime('now');
        """,
        rows,
    )
    conn.commit()


def extract_ticker_frame(raw: pd.DataFrame, yahoo_ticker: str, single: bool) -> pd.DataFrame:
    if raw is None or raw.empty:
        return pd.DataFrame()

    if isinstance(raw.columns, pd.MultiIndex):
        if yahoo_ticker in raw.columns.get_level_values(0):
            sub = raw[yahoo_ticker].copy()
        elif yahoo_ticker in raw.columns.get_level_values(-1):
            sub = raw.xs(yahoo_ticker, axis=1, level=-1).copy()
        else:
            return pd.DataFrame()
    else:
        sub = raw.copy() if single else pd.DataFrame()

    if sub.empty:
        return pd.DataFrame()

    required = ["Open", "High", "Low", "Close"]
    if not all(col in sub.columns for col in required):
        return pd.DataFrame()

    if "Adj Close" not in sub.columns:
        sub["Adj Close"] = sub["Close"]

    sub = sub[required + ["Adj Close", "Volume"]].dropna(subset=required)
    if sub.empty:
        return pd.DataFrame()

    sub = sub.reset_index()
    date_col = "Date" if "Date" in sub.columns else sub.columns[0]
    sub["trade_date"] = pd.to_datetime(sub[date_col]).dt.strftime("%Y-%m-%d")
    sub["Volume"] = sub["Volume"].fillna(0).astype("int64")
    sub = sub.rename(columns={"Adj Close": "adj_close"})
    return sub[["trade_date", "Open", "High", "Low", "Close", "adj_close", "Volume"]]


def download_batch(
    yahoo_tickers: list[str],
    start_date: str,
    end_date: str,
    downloader: Callable[..., pd.DataFrame] | None = None,
) -> dict[str, pd.DataFrame]:
    fetch = downloader or yf.download
    raw = fetch(
        tickers=yahoo_tickers,
        start=start_date,
        end=end_date,
        interval="1d",
        auto_adjust=False,
        group_by="ticker",
        threads=True,
        progress=False,
    )
    single = len(yahoo_tickers) == 1
    return {yt: extract_ticker_frame(raw, yt, single) for yt in yahoo_tickers}


def store_prices(
    conn: sqlite3.Connection, ticker: str, company_name: str, df: pd.DataFrame
) -> int:
    if df.empty:
        return 0
    records = [
        (
            ticker,
            company_name,
            row.trade_date,
            round(float(row.Open), 6),
            round(float(row.High), 6),
            round(float(row.Low), 6),
            round(float(row.Close), 6),
            None if pd.isna(row.adj_close) else round(float(row.adj_close), 6),
            int(row.Volume),
        )
        for row in df.itertuples(index=False)
    ]
    conn.executemany(
        """
        INSERT OR REPLACE INTO daily_prices (
            ticker, company_name, trade_date, open, high, low, close, adj_close, volume
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
        """,
        records,
    )
    conn.commit()
    return len(records)


def _read_db_summary(db_path: str | Path) -> dict[str, Any]:
    path = Path(db_path)
    if not path.is_file():
        return {
            "date_min": None,
            "date_max": None,
            "price_rows": 0,
            "ticker_count": 0,
        }
    uri = f"file:{quote(str(path.resolve()))}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=15)
    try:
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        if "daily_prices" not in tables:
            return {
                "date_min": None,
                "date_max": None,
                "price_rows": 0,
                "ticker_count": 0,
            }
        row = conn.execute(
            """
            SELECT MIN(trade_date), MAX(trade_date), COUNT(*),
                   COUNT(DISTINCT ticker)
            FROM daily_prices
            WHERE adj_close IS NOT NULL
            """
        ).fetchone()
        return {
            "date_min": row[0],
            "date_max": row[1],
            "price_rows": int(row[2] or 0),
            "ticker_count": int(row[3] or 0),
        }
    finally:
        conn.close()


def get_last_trade_date(db_path: str | Path) -> date | None:
    date_max = _read_db_summary(db_path)["date_max"]
    return date.fromisoformat(date_max) if date_max else None


def checkpoint_database(db_path: str | Path) -> None:
    """Flush WAL pages into the main file before a file swap."""
    path = Path(db_path)
    if not path.is_file():
        return
    conn = sqlite3.connect(path)
    try:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
        conn.commit()
    finally:
        conn.close()
    for suffix in ("-wal", "-shm"):
        Path(f"{path}{suffix}").unlink(missing_ok=True)


def build_database(
    db_path: str | Path = DEFAULT_DB_PATH,
    mode: str = "full",
    start: str | date | None = None,
    end: str | date | None = None,
    years_back: int = YEARS_BACK,
    progress: ProgressCallback | None = None,
    logger: LogFn | None = None,
    downloader: Callable[..., pd.DataFrame] | None = None,
    constituents_fetcher: Callable[[], pd.DataFrame] | None = None,
    batch_size: int = BATCH_SIZE,
    max_retries: int = MAX_RETRIES,
    batch_pause: float = 0.5,
    retry_pause: float = 2.0,
) -> dict[str, Any]:
    """Build or update the market DB and return a summary.

    Parameters are injectable so the dashboard and tests can run without
    touching the network.
    """
    if mode not in ("full", "incremental"):
        raise ValueError("mode must be 'full' or 'incremental'.")
    if batch_size < 1:
        raise ValueError("batch_size must be positive.")
    if max_retries < 1:
        raise ValueError("max_retries must be positive.")

    path = Path(db_path).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    log = logger or _default_log
    notify = progress or _noop_progress

    end_date = _as_date(end) or date.today()
    full_start = end_date - timedelta(days=int(float(years_back) * 365.25))
    if mode == "incremental":
        if not path.is_file():
            raise RuntimeError(
                "Incremental update requires an existing stocks.sqlite."
            )
        last_trade_date = get_last_trade_date(path)
        if last_trade_date is None:
            raise RuntimeError(
                "The existing database has no usable adjusted-close data; "
                "run a full build instead."
            )
        # Automatic updates start after the latest stored date. Re-fetching the
        # last stored date was only needed to refresh adjusted-close revisions;
        # it caused a redundant download even when the database was current.
        # Pass an explicit --start to refresh an earlier date when needed.
        start_date = _as_date(start) or (last_trade_date + timedelta(days=1))
    else:
        start_date = _as_date(start) or full_start

    before_summary = _read_db_summary(path)
    no_trading_window = (
        mode == "incremental" and not _contains_weekday(start_date, end_date)
    )
    if start_date >= end_date or no_trading_window:
        latest = (
            last_trade_date
            if mode == "incremental"
            else _as_date(before_summary["date_max"])
        )
        if mode == "incremental" and latest is not None:
            message = f"Database is already up to date through {latest.isoformat()}."
        else:
            message = (
                "No completed trading days to fetch: the requested start date is "
                "not before the exclusive end date."
            )
        log(message)
        notify("finalizing", 1, 1, message)
        summary = _read_db_summary(path)
        return {
            **summary,
            "mode": mode,
            "start": start_date.isoformat(),
            "end_exclusive": end_date.isoformat(),
            "rows_written": 0,
            "price_rows_before": before_summary["price_rows"],
            "net_new_rows": 0,
            "up_to_date": mode == "incremental",
            "tickers_succeeded": 0,
            "tickers_failed": [],
            "constituent_count": summary["ticker_count"],
            "message": message,
        }

    log(
        f"Building {path} in {mode} mode from {start_date.isoformat()} "
        f"up to (excluding) {end_date.isoformat()}."
    )
    notify("constituents", 0, 1, "Fetching current S&P 500 constituents…")
    fetch_constituents = constituents_fetcher or fetch_sp500_constituents
    constituents = fetch_constituents()
    if constituents.empty:
        raise RuntimeError("No S&P 500 constituents were returned.")
    log(f"Loaded {len(constituents)} constituents.")
    notify("constituents", 1, 1, f"Loaded {len(constituents)} constituents.")

    conn = sqlite3.connect(path)
    try:
        init_db(conn)
        upsert_constituents(conn, constituents)

        existing_tickers = (
            {
                row[0]
                for row in conn.execute("SELECT DISTINCT ticker FROM daily_prices")
            }
            if mode == "incremental"
            else set()
        )

        yahoo_to_meta = {
            row.yahoo_ticker: (row.ticker, row.company_name)
            for row in constituents.itertuples(index=False)
        }
        tasks: dict[str, dict[str, Any]] = {}
        for yahoo_ticker, (canonical, company_name) in yahoo_to_meta.items():
            fetch_start = start_date
            if mode == "incremental" and canonical not in existing_tickers:
                # Current constituents with no stored history get backfilled so
                # they can participate meaningfully in historical baskets.
                fetch_start = full_start
            tasks[yahoo_ticker] = {
                "ticker": canonical,
                "name": company_name,
                "start": fetch_start,
            }

        total = len(tasks)
        notify("prices", 0, total, f"Downloading {total} tickers…")
        pending = dict(tasks)
        succeeded: set[str] = set()
        resolved: set[str] = set()
        rows_written = 0
        download_error_seen = False

        for attempt in range(1, max_retries + 1):
            if not pending:
                break
            log(
                f"--- Download pass {attempt}/{max_retries} "
                f"({len(pending)} tickers) ---"
            )
            retry: dict[str, dict[str, Any]] = {}
            groups: dict[date, list[str]] = defaultdict(list)
            for yahoo_ticker, task in pending.items():
                groups[task["start"]].append(yahoo_ticker)

            for group_start in sorted(groups):
                group = groups[group_start]
                for offset in range(0, len(group), batch_size):
                    batch = group[offset : offset + batch_size]
                    try:
                        results = download_batch(
                            batch,
                            group_start.isoformat(),
                            end_date.isoformat(),
                            downloader=downloader,
                        )
                    except Exception as exc:  # network/batch failure
                        download_error_seen = True
                        log(f"Batch error ({batch[0]}..{batch[-1]}): {exc}")
                        for yahoo_ticker in batch:
                            retry[yahoo_ticker] = pending[yahoo_ticker]
                        if retry_pause:
                            time.sleep(retry_pause)
                        continue

                    for yahoo_ticker in batch:
                        task = pending[yahoo_ticker]
                        prices = results.get(yahoo_ticker, pd.DataFrame())
                        if prices.empty:
                            retry[yahoo_ticker] = task
                            continue
                        count = store_prices(
                            conn, task["ticker"], task["name"], prices
                        )
                        rows_written += count
                        succeeded.add(yahoo_ticker)
                        resolved.add(yahoo_ticker)
                        notify(
                            "prices",
                            len(resolved),
                            total,
                            f"{task['ticker']}: {count} rows",
                        )
                        log(f"  [OK] {task['ticker']:<6} ({count} rows)")
                    if batch_pause:
                        time.sleep(batch_pause)

            pending = retry
            if pending and attempt < max_retries:
                log(f"{len(pending)} tickers need another attempt.")
                if retry_pause:
                    time.sleep(retry_pause)

        failed_yahoo = set(pending)
        failed_canonical = sorted(
            yahoo_to_meta[yt][0] for yt in failed_yahoo if yt in yahoo_to_meta
        )
        all_empty_incremental = (
            mode == "incremental"
            and total > 0
            and not succeeded
            and not download_error_seen
        )
        if all_empty_incremental:
            # Weekends/holidays can produce no bars without being an error.
            failed_canonical = []
            log(
                "No newer completed trading days were returned; "
                "the database is already up to date."
            )
        else:
            if failed_yahoo:
                log(
                    "Failed/empty tickers after retries "
                    f"({len(failed_yahoo)}): {', '.join(failed_canonical)}"
                )
            if total and not succeeded:
                raise RuntimeError(
                    "No ticker downloads succeeded; the database was not updated."
                )
        notify(
            "prices",
            total,
            total,
            f"Processed {len(resolved)} of {total} tickers.",
        )
    finally:
        conn.close()

    notify("finalizing", 0, 1, "Finalizing database…")
    checkpoint_database(path)
    summary = _read_db_summary(path)
    net_new_rows = summary["price_rows"] - before_summary["price_rows"]
    up_to_date = mode == "incremental" and net_new_rows == 0
    if up_to_date and summary["date_max"]:
        message = f"Database is already up to date through {summary['date_max']}."
    else:
        message = (
            f"Upserted {rows_written} fetched rows; "
            f"net new rows: {net_new_rows}."
        )
    result = {
        **summary,
        "mode": mode,
        "start": start_date.isoformat(),
        "end_exclusive": end_date.isoformat(),
        "rows_written": rows_written,
        "price_rows_before": before_summary["price_rows"],
        "net_new_rows": net_new_rows,
        "up_to_date": up_to_date,
        "tickers_succeeded": len(succeeded),
        "tickers_failed": failed_canonical,
        "constituent_count": len(constituents),
        "message": message,
    }
    notify(
        "finalizing",
        1,
        1,
        "Database is already up to date." if up_to_date else "Database build complete.",
    )
    log(
        f"Finished {path}: {summary['price_rows']} rows "
        f"({net_new_rows} net new), {summary['ticker_count']} tickers, "
        f"latest {summary['date_max']}."
    )
    return result


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build or incrementally update the local stocks.sqlite database."
    )
    parser.add_argument(
        "--mode",
        choices=("full", "incremental"),
        default="full",
        help="full rebuild (default) or update dates after the latest stored date",
    )
    parser.add_argument(
        "--db-path",
        default=str(DEFAULT_DB_PATH),
        help="SQLite output path (default: ingestion/stocks.sqlite)",
    )
    parser.add_argument(
        "--start",
        default=None,
        help=(
            "inclusive start date (YYYY-MM-DD); incremental defaults to the day "
            "after the latest stored date (use this to force re-fetching older dates)"
        ),
    )
    parser.add_argument(
        "--end",
        default=None,
        help="exclusive end date (YYYY-MM-DD); defaults to today",
    )
    parser.add_argument(
        "--years",
        type=int,
        default=YEARS_BACK,
        help="years of history for a full build or new constituents (default: 10)",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        summary = build_database(
            db_path=args.db_path,
            mode=args.mode,
            start=args.start,
            end=args.end,
            years_back=args.years,
        )
    except Exception as exc:
        print(f"Database build failed: {exc}", file=sys.stderr, flush=True)
        return 1
    print(f"Database ready: {summary}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

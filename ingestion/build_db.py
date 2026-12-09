import sqlite3
import time
from datetime import date, timedelta
from io import StringIO
from pathlib import Path

import pandas as pd
import requests
import yfinance as yf

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "stocks.sqlite"
WIKI_SP500_URL = "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"
YEARS_BACK = 10
BATCH_SIZE = 25
MAX_RETRIES = 3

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
        ["ticker", "yahoo_ticker", "company_name", "gics_sector", "gics_sub_industry", "date_added"]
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
    if raw.empty:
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
    yahoo_tickers: list[str], start_date: str, end_date: str
) -> dict[str, pd.DataFrame]:
    raw = yf.download(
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

def main() -> None:
    end_dt = date.today() # yfinance end date is exclusive -> stops before today
    start_dt = date.today() - timedelta(days=int(YEARS_BACK * 365.25))
    start_str, end_str = start_dt.isoformat(), end_dt.isoformat()

    print(f"Fetching current S&P 500 constituents...")
    constituents = fetch_sp500_constituents()
    print(f"Loaded {len(constituents)} constituents. Window: {start_str} to {date.today().isoformat()}")

    conn = sqlite3.connect(DB_PATH)
    init_db(conn)
    upsert_constituents(conn, constituents)

    yahoo_to_meta = {
        row.yahoo_ticker: (row.ticker, row.company_name)
        for row in constituents.itertuples(index=False)
    }
    pending = list(yahoo_to_meta.keys())
    succeeded: set[str] = set()

    for attempt in range(1, MAX_RETRIES + 1):
        if not pending:
            break
        print(f"\n--- Download pass {attempt}/{MAX_RETRIES} ({len(pending)} tickers) ---")
        next_pending: list[str] = []

        for i in range(0, len(pending), BATCH_SIZE):
            batch = pending[i : i + BATCH_SIZE]
            try:
                results = download_batch(batch, start_str, end_str)
            except Exception as exc:
                print(f"Batch error ({batch[0]}..{batch[-1]}): {exc}")
                next_pending.extend(batch)
                time.sleep(2.0)
                continue

            for yt in batch:
                df_px = results.get(yt, pd.DataFrame())
                canon_ticker, name = yahoo_to_meta[yt]
                if df_px.empty:
                    next_pending.append(yt)
                else:
                    rows_written = store_prices(conn, canon_ticker, name, df_px)
                    succeeded.add(canon_ticker)
                    print(f"  [OK] {canon_ticker:<6} ({rows_written} rows)")

            time.sleep(0.5)

        pending = next_pending

    conn.close()
    print(f"\nFinished. Populated {len(succeeded)}/{len(constituents)} tickers into {DB_PATH}.")
    if pending:
        failed_canon = [yahoo_to_meta[yt][0] for yt in pending]
        print(f"Failed/empty tickers ({len(failed_canon)}): {', '.join(failed_canon)}")

if __name__ == "__main__":
    main()

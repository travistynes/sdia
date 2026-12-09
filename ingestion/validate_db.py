import sqlite3
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import yfinance as yf

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "stocks.sqlite"
YEARS_BACK = 10

def get_expected_trading_days(start_str: str, end_str: str) -> list[str]:
    spy = yf.download("SPY", start=start_str, end=end_str, interval="1d", progress=False)
    return pd.to_datetime(spy.index).strftime("%Y-%m-%d").tolist()

def main() -> None:
    if not DB_PATH.exists():
        raise FileNotFoundError(f"{DB_PATH} not found. Run build_db.py first.")

    conn = sqlite3.connect(DB_PATH)

    total_constituents = conn.execute("SELECT COUNT(*) FROM constituents;").fetchone()[0]
    total_rows = conn.execute("SELECT COUNT(*) FROM daily_prices;").fetchone()[0]
    distinct_tickers = conn.execute("SELECT COUNT(DISTINCT ticker) FROM daily_prices;").fetchone()[0]

    # 1. Duplicate check
    dupes = conn.execute(
        """
        SELECT ticker, trade_date, COUNT(*) AS c
        FROM daily_prices
        GROUP BY ticker, trade_date
        HAVING c > 1;
        """
    ).fetchall()

    # 2. Value & OHLC sanity checks
    anomalies = conn.execute(
        """
        SELECT ticker, trade_date, open, high, low, close, adj_close, volume
        FROM daily_prices
        WHERE open <= 0 OR high <= 0 OR low <= 0 OR close <= 0 OR adj_close <= 0
           OR volume < 0
           OR high < low
           OR high < open OR high < close
           OR low > open OR low > close;
        """
    ).fetchall()

    # 3. Missing trading days per ticker (comparing against SPY trading calendar after each ticker's first listed date)
    start_str = (date.today() - timedelta(days=int(YEARS_BACK * 365.25))).isoformat()
    end_str = date.today().isoformat()
    calendar_days = set(get_expected_trading_days(start_str, end_str))
    min_cal_date = min(calendar_days)

    prices_df = pd.read_sql_query("SELECT ticker, trade_date FROM daily_prices;", conn)
    constituents_df = pd.read_sql_query("SELECT ticker, company_name FROM constituents;", conn)
    conn.close()

    grouped = prices_df.groupby("ticker")["trade_date"].apply(set).to_dict()

    missing_tickers = []
    short_history = []
    internal_gaps = []

    for row in constituents_df.itertuples(index=False):
        dates = grouped.get(row.ticker)
        if not dates:
            missing_tickers.append((row.ticker, row.company_name))
            continue

        first_dt = min(dates)
        expected_since_ipo = {d for d in calendar_days if d >= first_dt}
        gaps = sorted(expected_since_ipo - dates)

        if first_dt > min_cal_date:
            short_history.append((row.ticker, row.company_name, first_dt, len(dates)))
        if gaps:
            internal_gaps.append((row.ticker, len(gaps), gaps[:5]))

    print("=" * 60)
    print("S&P 500 SQLITE VALIDATION REPORT")
    print("=" * 60)
    print(f"Constituents in table : {total_constituents}")
    print(f"Tickers with prices   : {distinct_tickers}")
    print(f"Total daily records   : {total_rows:,}")
    print(f"Duplicate keys        : {len(dupes)}")
    print(f"OHLC/Volume anomalies : {len(anomalies)}")
    print(f"Tickers w/ 0 records  : {len(missing_tickers)}")
    print(f"Tickers < 10y history : {len(short_history)} (listed/spun-off within 10y window)")
    print(f"Tickers w/ date gaps  : {len(internal_gaps)}")

    if missing_tickers:
        print("\nMissing tickers:")
        for t, name in missing_tickers:
            print(f"  - {t}: {name}")

    if internal_gaps:
        print("\nSample internal trading-day gaps (post-first-trade):")
        for t, count, sample in internal_gaps[:15]:
            print(f"  - {t}: {count} missing days (e.g., {', '.join(sample)})")

    if short_history:
        print("\nSample tickers with < 10 full years (newer listings/spin-offs):")
        for t, name, first_dt, cnt in sorted(short_history, key=lambda x: x[2], reverse=True)[:10]:
            print(f"  - {t:<6} ({name}): starts {first_dt} ({cnt} trading days)")

    if anomalies:
        print("\nSample OHLC/Volume anomalies:")
        for a in anomalies[:10]:
            print(f"  - {a}")

if __name__ == "__main__":
    main()

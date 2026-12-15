"""Read-only access to the stocks.sqlite market database.

The price database is treated as immutable: connections are opened with
``mode=ro`` and ``PRAGMA query_only`` so the dashboard can never modify
ingested price data. User-created baskets live in a separate JSON file.
"""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from typing import Any
from urllib.parse import quote

import pandas as pd


class DatabaseError(RuntimeError):
    """Raised when the SQLite database is missing or has an unexpected shape."""


REQUIRED_COLUMNS: dict[str, set[str]] = {
    "constituents": {
        "ticker",
        "company_name",
        "gics_sector",
        "gics_sub_industry",
        "date_added",
    },
    "daily_prices": {
        "ticker",
        "company_name",
        "trade_date",
        "close",
        "adj_close",
        "volume",
    },
}


class StockDatabase:
    """Lazy, cached, read-only facade over the market database.

    Both ``meta`` and the price matrices are loaded once and cached for the
    lifetime of the process. The full matrix is small (~2.5k trading days x
    ~500 tickers), which keeps range queries instant.
    """

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).expanduser().resolve()
        if not self.path.is_file():
            raise DatabaseError(
                f"Database not found at {self.path}. Build it with "
                "`python ingestion/build_db.py` or set SDIA_DB_PATH."
            )
        self._meta: dict[str, Any] | None = None
        self._prices: pd.DataFrame | None = None
        self._close_prices: pd.DataFrame | None = None
        self._lock = threading.RLock()

    # ------------------------------------------------------------------
    # Connection / schema
    # ------------------------------------------------------------------
    def connect(self) -> sqlite3.Connection:
        """Open a read-only SQLite connection."""
        uri = f"file:{quote(str(self.path))}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=15)
        conn.execute("PRAGMA query_only=ON;")
        return conn

    def _verify_schema(self, conn: sqlite3.Connection) -> None:
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        problems: list[str] = []
        for table, required in REQUIRED_COLUMNS.items():
            if table not in tables:
                problems.append(f"missing table '{table}'")
                continue
            actual = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
            missing = required - actual
            if missing:
                problems.append(
                    f"table '{table}' missing columns: {', '.join(sorted(missing))}"
                )
        if problems:
            raise DatabaseError(
                "Unexpected stocks.sqlite schema (" + "; ".join(problems) + "). "
                "Expected the schema created by ingestion/build_db.py."
            )

    # ------------------------------------------------------------------
    # Metadata
    # ------------------------------------------------------------------
    def meta(self) -> dict[str, Any]:
        """Dataset bounds plus per-ticker coverage metadata (cached)."""
        with self._lock:
            if self._meta is None:
                self._meta = self._load_meta()
            return self._meta

    def _load_meta(self) -> dict[str, Any]:
        conn = self.connect()
        try:
            self._verify_schema(conn)
            bounds = conn.execute(
                """
                SELECT MIN(trade_date), MAX(trade_date), COUNT(*)
                FROM daily_prices
                WHERE adj_close IS NOT NULL
                """
            ).fetchone()
            if not bounds or bounds[0] is None:
                raise DatabaseError("stocks.sqlite contains no usable adj_close rows.")
            date_min, date_max, price_rows = bounds

            rows = conn.execute(
                """
                SELECT c.ticker,
                       c.company_name,
                       COALESCE(c.gics_sector, 'Unclassified') AS sector,
                       COALESCE(c.gics_sub_industry, '') AS sub_industry,
                       MIN(p.trade_date) AS first_date,
                       MAX(p.trade_date) AS last_date,
                       COUNT(p.trade_date) AS observations
                FROM constituents c
                JOIN daily_prices p
                  ON p.ticker = c.ticker
                 AND p.adj_close IS NOT NULL
                GROUP BY c.ticker
                ORDER BY c.ticker
                """
            ).fetchall()
        finally:
            conn.close()

        tickers = [
            {
                "ticker": ticker,
                "name": name,
                "sector": sector,
                "sub_industry": sub_industry,
                "first_date": first_date,
                "last_date": last_date,
                "observations": observations,
                "partial": first_date > date_min or last_date < date_max,
            }
            for ticker, name, sector, sub_industry, first_date, last_date, observations in rows
        ]
        return {
            "date_min": date_min,
            "date_max": date_max,
            "ticker_count": len(tickers),
            "price_rows": price_rows,
            "tickers": tickers,
        }

    def ticker_lookup(self) -> dict[str, dict[str, Any]]:
        """Map canonical ticker -> metadata row."""
        return {row["ticker"]: row for row in self.meta()["tickers"]}

    # ------------------------------------------------------------------
    # Prices
    # ------------------------------------------------------------------
    def prices(self) -> pd.DataFrame:
        """Adjusted-close matrix indexed by trade date (cached)."""
        with self._lock:
            if self._prices is None:
                self._prices = self._load_prices()
            return self._prices

    def _load_prices(self) -> pd.DataFrame:
        conn = self.connect()
        try:
            self._verify_schema(conn)
            frame = pd.read_sql_query(
                """
                SELECT ticker, trade_date, adj_close
                FROM daily_prices
                WHERE adj_close IS NOT NULL
                """,
                conn,
            )
        finally:
            conn.close()

        if frame.empty:
            raise DatabaseError("stocks.sqlite contains no usable adj_close rows.")

        frame["trade_date"] = pd.to_datetime(frame["trade_date"], format="%Y-%m-%d")
        frame = frame[frame["adj_close"] > 0]
        prices = (
            frame.pivot(index="trade_date", columns="ticker", values="adj_close")
            .sort_index()
            .astype("float64")
        )
        prices.index.name = "trade_date"
        prices.columns.name = "ticker"
        return prices

    def close_prices(self) -> pd.DataFrame:
        """Unadjusted close matrix indexed by trade date (cached)."""
        with self._lock:
            if self._close_prices is None:
                self._close_prices = self._load_close_prices()
            return self._close_prices

    def _load_close_prices(self) -> pd.DataFrame:
        conn = self.connect()
        try:
            self._verify_schema(conn)
            frame = pd.read_sql_query(
                """
                SELECT ticker, trade_date, close
                FROM daily_prices
                WHERE close IS NOT NULL
                """,
                conn,
            )
        finally:
            conn.close()

        if frame.empty:
            raise DatabaseError("stocks.sqlite contains no usable close rows.")

        frame["trade_date"] = pd.to_datetime(frame["trade_date"], format="%Y-%m-%d")
        frame = frame[frame["close"] > 0]
        prices = (
            frame.pivot(index="trade_date", columns="ticker", values="close")
            .sort_index()
            .astype("float64")
        )
        prices.index.name = "trade_date"
        prices.columns.name = "ticker"
        return prices

    def health(self) -> dict[str, Any]:
        meta = self.meta()
        prices = self.prices()
        return {
            "status": "ok",
            "database": str(self.path),
            "date_min": meta["date_min"],
            "date_max": meta["date_max"],
            "ticker_count": meta["ticker_count"],
            "price_rows": meta["price_rows"],
            "matrix_shape": list(prices.shape),
        }

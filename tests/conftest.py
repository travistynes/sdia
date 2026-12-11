"""Shared pytest fixtures: a small controlled market database and API clients."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import create_app

SCHEMA = """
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

CREATE INDEX IF NOT EXISTS idx_daily_prices_date ON daily_prices(trade_date);
"""

SESSION_DATES = [
    "2020-01-02",
    "2020-01-03",
    "2020-01-06",
    "2020-01-07",
    "2020-01-08",
    "2020-01-09",
]

# A deliberately small, deterministic market used by engine and API tests.
MARKET = {
    "AAA": {
        "name": "Alpha Corp",
        "sector": "Information Technology",
        "prices": {
            "2020-01-02": 100.0,
            "2020-01-03": 110.0,
            "2020-01-06": 121.0,
            "2020-01-07": 133.1,
            "2020-01-08": 146.41,
            "2020-01-09": 161.051,
        },
    },
    "BBB": {
        "name": "Beta Bancorp",
        "sector": "Financials",
        "prices": {
            "2020-01-02": 50.0,
            "2020-01-03": 51.0,
            "2020-01-06": 52.02,
            "2020-01-07": 53.0604,
            "2020-01-08": 54.121608,
            "2020-01-09": 55.20404,
        },
    },
    "CCC": {
        "name": "Cyclical Co",
        "sector": "Industrials",
        "prices": {
            "2020-01-02": 10.0,
            "2020-01-03": 9.0,
            "2020-01-06": 11.0,
            "2020-01-07": 12.0,
            "2020-01-08": 10.0,
            "2020-01-09": 13.0,
        },
    },
    "LATE": {
        "name": "Late Lister",
        "sector": "Health Care",
        "prices": {
            "2020-01-07": 20.0,
            "2020-01-08": 22.0,
            "2020-01-09": 24.2,
        },
    },
    "GAP": {
        "name": "Gappy Grid",
        "sector": "Utilities",
        "prices": {
            "2020-01-02": 10.0,
            "2020-01-06": 11.0,
            "2020-01-09": 12.0,
        },
    },
    "EXIT": {
        "name": "Exit Corp",
        "sector": "Energy",
        "prices": {
            "2020-01-02": 30.0,
            "2020-01-03": 33.0,
            "2020-01-06": 36.3,
            "2020-01-07": 39.93,
        },
    },
    "NODATA": {
        "name": "No Data Inc",
        "sector": "Materials",
        "prices": {"2020-02-03": 42.0},
    },
}


def build_market_db(path: str | Path, market: dict | None = None) -> Path:
    """Create a stocks.sqlite-shaped database with deterministic fixture prices."""
    market = market or MARKET
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    try:
        connection.executescript(SCHEMA)
        for ticker, spec in market.items():
            connection.execute(
                """
                INSERT INTO constituents (
                    ticker, yahoo_ticker, company_name, gics_sector,
                    gics_sub_industry, date_added
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    ticker,
                    ticker,
                    spec["name"],
                    spec.get("sector"),
                    spec.get("sub_industry", "Test Industry"),
                    "2015-01-01",
                ),
            )
            for trade_date, price in spec["prices"].items():
                close = 1.0 if price is None else float(price)
                adj_close = None if price is None else float(price)
                connection.execute(
                    """
                    INSERT INTO daily_prices (
                        ticker, company_name, trade_date, open, high, low,
                        close, adj_close, volume
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        ticker,
                        spec["name"],
                        trade_date,
                        close,
                        close,
                        close,
                        close,
                        adj_close,
                        1000,
                    ),
                )
        connection.commit()
    finally:
        connection.close()
    return path


@pytest.fixture(scope="session")
def fixture_db(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("market") / "stocks.sqlite"
    return build_market_db(path)


@pytest.fixture()
def app(fixture_db: Path, tmp_path: Path):
    return create_app(
        db_path=fixture_db,
        baskets_path=tmp_path / "baskets.json",
        seed_samples=False,
    )


@pytest.fixture()
def client(app):
    with TestClient(app) as test_client:
        yield test_client

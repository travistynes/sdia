"""Database-layer tests, including a smoke test against the real stocks.sqlite."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from app.db import DatabaseError, StockDatabase
from app.returns import BasketSpec, TickerSpec, compare_baskets

PROJECT_ROOT = Path(__file__).resolve().parents[1]
REAL_DB = PROJECT_ROOT / "stocks.sqlite"


def test_database_connection_is_read_only(fixture_db: Path):
    database = StockDatabase(fixture_db)
    connection = database.connect()
    try:
        with pytest.raises(sqlite3.OperationalError):
            connection.execute("DELETE FROM daily_prices")
    finally:
        connection.close()


def test_missing_database_raises_clear_error(tmp_path: Path):
    with pytest.raises(DatabaseError, match="Database not found"):
        StockDatabase(tmp_path / "missing.sqlite")


def test_unexpected_schema_raises_clear_error(tmp_path: Path):
    path = tmp_path / "bad.sqlite"
    connection = sqlite3.connect(path)
    connection.execute("CREATE TABLE constituents (ticker TEXT PRIMARY KEY)")
    connection.commit()
    connection.close()

    database = StockDatabase(path)
    with pytest.raises(DatabaseError, match="Unexpected stocks.sqlite schema"):
        database.meta()


def test_price_matrix_loads_adjusted_closes(fixture_db: Path):
    database = StockDatabase(fixture_db)
    prices = database.prices()

    assert prices.shape == (7, 7)
    assert "AAA" in prices.columns
    assert prices.loc["2020-01-02", "AAA"] == pytest.approx(100.0)
    assert prices.loc["2020-01-09", "LATE"] == pytest.approx(24.2)


@pytest.mark.skipif(not REAL_DB.exists(), reason="stocks.sqlite not present")
def test_real_database_supports_dashboard_comparison():
    database = StockDatabase(REAL_DB)
    meta = database.meta()

    assert meta["ticker_count"] >= 500
    assert meta["date_min"]
    assert meta["date_max"]
    tickers = {row["ticker"] for row in meta["tickers"]}
    assert {"AAPL", "MSFT", "NVDA"} <= tickers

    prices = database.prices()
    assert prices.shape[1] == meta["ticker_count"]
    assert prices.notna().sum().sum() > 1_000_000

    specs = [
        BasketSpec(
            id="mega",
            name="Mega cap",
            color="#2563eb",
            weighting="equal",
            tickers=(TickerSpec("AAPL"), TickerSpec("MSFT"), TickerSpec("NVDA")),
        ),
        BasketSpec(
            id="late",
            name="With recent IPO",
            color="#dc2626",
            weighting="custom",
            tickers=(TickerSpec("AAPL", 2.0), TickerSpec("RDDT", 1.0)),
        ),
    ]
    result = compare_baskets(
        prices, specs, "2024-01-02", "2025-12-31", mode="pct"
    )

    assert len(result["dates"]) > 400
    assert len(result["series"]) == 2
    assert result["errors"] == []
    for series in result["series"]:
        assert series["metrics"]["total_return_pct"] is not None
        assert series["metrics"]["max_drawdown_pct"] <= 0
        first_value = next(value for value in series["values"] if value is not None)
        assert first_value == pytest.approx(0.0)
        included = [
            item for item in series["constituents"] if item["status"] == "included"
        ]
        assert sum(item["weight"] for item in included) == pytest.approx(1.0)
    assert "not official benchmark indices" in result["disclaimer"]

    # The evolving-index example: MSFT is available for the full ten years,
    # while PLTR enters on its first trading date without resetting the index.
    msft_pltr = BasketSpec(
        id="msft-pltr",
        name="MSFT + PLTR",
        color="#2563eb",
        weighting="equal",
        tickers=(TickerSpec("MSFT"), TickerSpec("PLTR")),
        rebalance="quarterly",
    )
    full_start = meta["date_min"]
    full_end = meta["date_max"]
    pltr_first = next(
        row["first_date"] for row in meta["tickers"] if row["ticker"] == "PLTR"
    )
    ten_year = compare_baskets(
        prices, [msft_pltr], full_start, full_end, mode="pct"
    )
    evolving = ten_year["series"][0]
    assert evolving["metrics"]["start_date"] == full_start
    assert evolving["metrics"]["end_date"] == full_end
    assert evolving["weight_summary"]["initial_constituent_count"] == 1
    assert evolving["additions"] == [
        {"ticker": "PLTR", "date": pltr_first, "weight_pct": 50.0}
    ]
    assert all(value is not None for value in evolving["values"])

    msft_only = BasketSpec(
        id="msft-only",
        name="MSFT",
        color="#dc2626",
        weighting="equal",
        tickers=(TickerSpec("MSFT"),),
        rebalance="quarterly",
    )
    baseline = compare_baskets(
        prices, [msft_only], full_start, full_end, mode="pct"
    )["series"][0]
    entry_index = ten_year["dates"].index(pltr_first)
    assert evolving["values"][entry_index] == pytest.approx(
        baseline["values"][entry_index]
    )

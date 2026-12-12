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
    rows = meta["tickers"]
    if len(rows) < 2:
        pytest.skip("real database needs at least two tickers for comparison")

    prices = database.prices()
    assert prices.shape[1] == meta["ticker_count"]
    assert prices.notna().sum().sum() > 0

    full_start = meta["date_min"]
    full_end = meta["date_max"]
    chronological = sorted(rows, key=lambda row: (row["first_date"], row["ticker"]))
    earliest = [row for row in chronological if row["first_date"] == full_start]
    assert earliest

    base_rows = earliest[:3]
    base_spec = BasketSpec(
        id="base",
        name="Available history sample",
        color="#2563eb",
        weighting="equal",
        tickers=tuple(TickerSpec(row["ticker"]) for row in base_rows),
    )

    late_row = next(
        (row for row in reversed(chronological) if row["first_date"] > full_start),
        None,
    )
    specs = [base_spec]
    if late_row is not None:
        anchor = next(row for row in earliest if row["ticker"] != late_row["ticker"])
        specs.append(
            BasketSpec(
                id="late",
                name="Late listing sample",
                color="#dc2626",
                weighting="equal",
                tickers=(TickerSpec(anchor["ticker"]), TickerSpec(late_row["ticker"])),
                rebalance="quarterly",
            )
        )

    result = compare_baskets(prices, specs, full_start, full_end, mode="pct")
    assert len(result["series"]) == len(specs)
    assert result["errors"] == []
    assert len(result["dates"]) > 0
    for series in result["series"]:
        assert series["metrics"]["start_date"] == full_start
        assert series["metrics"]["start_date"] <= series["metrics"]["end_date"] <= full_end
        assert series["metrics"]["total_return_pct"] is not None
        assert series["metrics"]["max_drawdown_pct"] <= 0
        first_value = next(value for value in series["values"] if value is not None)
        assert first_value == pytest.approx(0.0)
        included = [
            item for item in series["constituents"] if item["status"] == "included"
        ]
        assert sum(item["weight"] for item in included) == pytest.approx(1.0)
    assert "not official benchmark indices" in result["disclaimer"]

    if late_row is not None:
        evolving = result["series"][1]
        late_first = late_row["first_date"]
        assert evolving["weight_summary"]["initial_constituent_count"] == 1
        assert evolving["additions"] == [
            {
                "ticker": late_row["ticker"],
                "date": late_first,
                "weight_pct": 50.0,
            }
        ]
        assert all(value is not None for value in evolving["values"])

        anchor = next(row for row in earliest if row["ticker"] != late_row["ticker"])
        baseline_spec = BasketSpec(
            id="baseline",
            name="Anchor only",
            color="#059669",
            weighting="equal",
            tickers=(TickerSpec(anchor["ticker"]),),
            rebalance="quarterly",
        )
        baseline = compare_baskets(
            prices, [baseline_spec], full_start, full_end, mode="pct"
        )["series"][0]
        entry_index = result["dates"].index(late_first)
        assert evolving["values"][entry_index] == pytest.approx(
            baseline["values"][entry_index]
        )

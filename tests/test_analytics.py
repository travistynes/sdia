"""Tests for drawdown, monthly-return, and annual-return analytics."""

from __future__ import annotations

import calendar
from datetime import date

import numpy as np
import pandas as pd
import pytest

from app.returns import BasketSpec, TickerSpec, compute_basket


def frame(columns: dict[str, list[float]], dates: list[str]) -> pd.DataFrame:
    return pd.DataFrame(columns, index=pd.to_datetime(dates))


def spec(
    strategy: str = "buy_and_hold",
    tickers: list[str] | None = None,
    basket_id: str = "test",
) -> BasketSpec:
    return BasketSpec(
        id=basket_id,
        name="Test basket",
        color="#2563eb",
        weighting="equal",
        tickers=tuple(TickerSpec(ticker) for ticker in (tickers or ["AAA"])),
        rebalance="none",
        strategy=strategy,
    )


def monthly_frame(monthly_returns: dict[tuple[int, int], float]) -> pd.DataFrame:
    dates: list[date] = []
    values: list[float] = []
    value = 100.0
    for (year, month), monthly_return in sorted(monthly_returns.items()):
        last_day = calendar.monthrange(year, month)[1]
        dates.append(date(year, month, 1))
        values.append(value)
        value *= 1.0 + monthly_return
        dates.append(date(year, month, last_day))
        values.append(value)
    return pd.DataFrame(
        {"AAA": values},
        index=pd.to_datetime([day.isoformat() for day in dates]),
    )


def test_drawdown_continuously_rising_portfolio():
    prices = frame({"AAA": [100.0, 110.0, 121.0, 133.1]}, [
        "2023-01-02", "2023-01-03", "2023-01-04", "2023-01-05"
    ])
    result = compute_basket(prices, spec(), "2023-01-02", "2023-01-05", mode="growth_10k")

    assert result.drawdowns.tolist() == pytest.approx([0.0, 0.0, 0.0, 0.0])
    assert result.drawdown_peaks.tolist() == pytest.approx(result.index_values.tolist())
    assert result.metrics["max_drawdown_pct"] == pytest.approx(0.0)


def test_drawdown_falls_and_recovers_to_a_new_high():
    prices = frame({"AAA": [100.0, 120.0, 60.0, 130.0]}, [
        "2023-01-02", "2023-01-03", "2023-01-04", "2023-01-05"
    ])
    result = compute_basket(prices, spec(), "2023-01-02", "2023-01-05", mode="growth_10k")

    assert result.drawdowns.tolist() == pytest.approx([0.0, 0.0, -0.5, 0.0])
    assert result.drawdown_peaks.tolist() == pytest.approx([1.0, 1.2, 1.2, 1.3])
    assert result.metrics["max_drawdown_pct"] == pytest.approx(-50.0)
    assert result.metrics["max_drawdown_trough_date"] == "2023-01-04"


def test_drawdown_multiple_consecutive_declines_and_recovery():
    prices = frame({"AAA": [100.0, 120.0, 90.0, 110.0, 80.0, 130.0]}, [
        "2023-01-02", "2023-01-03", "2023-01-04",
        "2023-01-05", "2023-01-06", "2023-01-09",
    ])
    result = compute_basket(prices, spec(), "2023-01-02", "2023-01-09", mode="growth_10k")

    assert result.drawdowns.tolist() == pytest.approx(
        [0.0, 0.0, -0.25, -1.0 / 12.0, -1.0 / 3.0, 0.0]
    )
    assert result.metrics["max_drawdown_pct"] == pytest.approx(-33.333333)
    assert result.metrics["max_drawdown_trough_date"] == "2023-01-06"


def test_drawdown_that_never_recovers_previous_peak():
    prices = frame({"AAA": [100.0, 120.0, 90.0, 100.0]}, [
        "2023-01-02", "2023-01-03", "2023-01-04", "2023-01-05"
    ])
    result = compute_basket(prices, spec(), "2023-01-02", "2023-01-05", mode="growth_10k")

    assert result.drawdowns.tolist() == pytest.approx(
        [0.0, 0.0, -0.25, -1.0 / 6.0]
    )
    assert result.drawdowns[-1] < 0.0
    assert result.metrics["max_drawdown_pct"] == pytest.approx(-25.0)


def test_drawdown_uses_strategy_portfolio_values_not_underlying_basket():
    prices = frame(
        {"AAA": [100.0, 110.0, 99.0, 90.0, 99.0, 108.9]},
        [
            "2020-01-02", "2020-01-03", "2020-01-06",
            "2020-01-07", "2020-01-08", "2020-01-09",
        ],
    )
    result = compute_basket(
        prices, spec(strategy="daily_momentum"), "2020-01-02", "2020-01-09"
    )

    assert result.index_values.tolist() == pytest.approx(
        [1.0, 1.10, 0.99, 0.99, 0.99, 1.089]
    )
    assert result.drawdown_peaks.tolist() == pytest.approx(
        [1.0, 1.10, 1.10, 1.10, 1.10, 1.10]
    )
    assert result.drawdowns.tolist() == pytest.approx(
        [0.0, 0.0, -0.10, -0.10, -0.10, -0.01]
    )
    assert result.metrics["max_drawdown_pct"] == pytest.approx(-10.0)

    basket_peaks = np.maximum.accumulate(result.basket_index_values)
    basket_drawdowns = result.basket_index_values / basket_peaks - 1.0
    assert basket_drawdowns.min() == pytest.approx(-0.181818, abs=1e-5)
    assert result.drawdowns.min() > basket_drawdowns.min()


def test_max_drawdown_metric_matches_minimum_drawdown_series():
    prices = frame(
        {"AAA": [100.0, 120.0, 90.0, 110.0, 80.0, 130.0]},
        [
            "2023-01-02", "2023-01-03", "2023-01-04",
            "2023-01-05", "2023-01-06", "2023-01-09",
        ],
    )
    result = compute_basket(prices, spec(), "2023-01-02", "2023-01-09")

    assert result.drawdowns.min() * 100.0 == pytest.approx(
        result.metrics["max_drawdown_pct"], abs=1e-5
    )


def test_monthly_returns_compound_through_the_portfolio_and_match_annual_returns():
    returns = {
        (2023, 1): 0.10,
        (2023, 2): -0.10,
        (2023, 3): 0.05,
        (2023, 4): 0.0,
        (2023, 5): 0.02,
        (2023, 6): -0.03,
        (2023, 7): 0.04,
        (2023, 8): -0.01,
        (2023, 9): 0.01,
        (2023, 10): 0.02,
        (2023, 11): 0.03,
        (2023, 12): -0.02,
        (2024, 1): 0.05,
        (2024, 2): -0.04,
    }
    prices = monthly_frame(returns)
    start = date(2023, 1, 1)
    end = date(2024, 2, 29)
    result = compute_basket(prices, spec(), start, end, mode="growth_10k")
    monthly = {entry["month"]: entry for entry in result.monthly_returns if entry["year"] == 2023}
    monthly_2024 = {entry["month"]: entry for entry in result.monthly_returns if entry["year"] == 2024}

    assert len(result.monthly_returns) == 14
    assert len(result.annual_returns) == 2
    for (year, month), expected in returns.items():
        entry = monthly[month] if year == 2023 else monthly_2024[month]
        assert entry["return_pct"] == pytest.approx(expected * 100.0, abs=1e-6)

    for earlier, later in zip(result.monthly_returns, result.monthly_returns[1:]):
        assert later["start_value"] == pytest.approx(earlier["end_value"], abs=0.01)

    compounded = 1.0
    for entry in result.monthly_returns:
        compounded *= 1.0 + entry["return_pct"] / 100.0
    assert compounded == pytest.approx(
        result.index_values[-1] / result.index_values[0], rel=1e-6
    )

    annual_2023 = result.annual_returns[0]
    annual_2024 = result.annual_returns[1]
    expected_2023 = np.prod([1.0 + value for key, value in returns.items() if key[0] == 2023]) - 1.0
    expected_2024 = np.prod([1.0 + value for key, value in returns.items() if key[0] == 2024]) - 1.0
    assert annual_2023["return_pct"] == pytest.approx(expected_2023 * 100.0, abs=1e-6)
    assert annual_2024["return_pct"] == pytest.approx(expected_2024 * 100.0, abs=1e-6)
    assert annual_2024["start_value"] == pytest.approx(annual_2023["end_value"], abs=0.01)
    assert annual_2023["partial"] is False
    assert annual_2024["partial"] is True
    assert monthly_2024[1]["partial"] is False
    assert monthly_2024[2]["partial"] is False


@pytest.mark.parametrize(
    ("prices", "expected_monthly_pct"),
    [
        ([100.0, 101.5, 103.0], 3.0),
        ([100.0, 98.5, 97.0], -3.0),
        ([100.0, 120.0, 90.0], -10.0),
        ([100.0, 100.0, 100.0], 0.0),
    ],
)
def test_monthly_return_uses_compounded_values_not_average_daily_returns(
    prices: list[float], expected_monthly_pct: float
):
    data = pd.DataFrame(
        {"AAA": prices},
        index=pd.to_datetime(["2023-01-02", "2023-01-15", "2023-01-31"]),
    )
    result = compute_basket(data, spec(), "2023-01-01", "2023-01-31")

    assert len(result.monthly_returns) == 1
    entry = result.monthly_returns[0]
    assert entry["month"] == 1
    assert entry["return_pct"] == pytest.approx(expected_monthly_pct, abs=1e-6)
    assert entry["start_value"] == pytest.approx(10_000.0)
    assert entry["end_value"] == pytest.approx(
        10_000.0 * (1.0 + expected_monthly_pct / 100.0), abs=0.01
    )
    assert entry["partial"] is False


def test_monthly_returns_reflect_a_strategy_holding_cash_part_of_the_month():
    prices = frame(
        {"AAA": [100.0, 110.0, 99.0, 108.9, 98.01]},
        ["2023-01-30", "2023-01-31", "2023-02-01", "2023-02-02", "2023-02-03"],
    )
    momentum = compute_basket(
        prices, spec(strategy="daily_momentum"), "2023-01-30", "2023-02-03"
    )
    buy_hold = compute_basket(
        prices, spec(strategy="buy_and_hold"), "2023-01-30", "2023-02-03"
    )

    momentum_feb = next(entry for entry in momentum.monthly_returns if entry["month"] == 2)
    buy_hold_feb = next(entry for entry in buy_hold.monthly_returns if entry["month"] == 2)
    assert momentum_feb["return_pct"] == pytest.approx(-19.0, abs=1e-6)
    assert buy_hold_feb["return_pct"] == pytest.approx(-10.9, abs=1e-6)
    assert momentum_feb["start_value"] == pytest.approx(11_000.0)
    assert momentum_feb["end_value"] == pytest.approx(8_910.0)


def test_partial_months_at_range_boundaries_and_full_interior_month():
    prices = frame(
        {"AAA": [100.0, 105.0, 110.0, 110.0, 99.0, 99.0, 104.0, 100.0]},
        [
            "2023-01-02", "2023-01-15", "2023-01-31", "2023-02-01",
            "2023-02-28", "2023-03-01", "2023-03-15", "2023-03-31",
        ],
    )
    result = compute_basket(prices, spec(), "2023-01-15", "2023-03-15")

    monthly = result.monthly_returns
    assert [entry["month"] for entry in monthly] == [1, 2, 3]
    assert monthly[0]["partial"] is True
    assert monthly[1]["partial"] is False
    assert monthly[2]["partial"] is True
    assert monthly[0]["return_pct"] == pytest.approx(4.761905, abs=1e-6)
    assert monthly[1]["return_pct"] == pytest.approx(-10.0, abs=1e-6)
    assert monthly[2]["return_pct"] == pytest.approx(5.050505, abs=1e-6)
    assert result.annual_returns[0]["partial"] is True


def test_missing_months_are_omitted_instead_of_reported_as_zero():
    prices = frame(
        {"AAA": [100.0, 110.0]},
        ["2023-01-31", "2023-03-31"],
    )
    result = compute_basket(prices, spec(), "2023-01-01", "2023-03-31")

    assert [entry["month"] for entry in result.monthly_returns] == [1, 3]
    assert all(entry["month"] != 2 for entry in result.monthly_returns)
    assert result.monthly_returns[0]["partial"] is True
    assert result.monthly_returns[1]["partial"] is True


def test_annual_returns_cover_partial_year_quarters_and_chain_years():
    prices = monthly_frame({
        (2023, 1): 0.10,
        (2023, 2): -0.05,
    })
    result = compute_basket(prices, spec(), "2023-01-01", "2023-02-28")

    annual = result.annual_returns
    assert len(annual) == 1
    assert annual[0]["year"] == 2023
    assert annual[0]["partial"] is True
    assert annual[0]["return_pct"] == pytest.approx(
        ((1.0 + 0.10) * (1.0 - 0.05) - 1.0) * 100.0, abs=1e-6
    )
    assert annual[0]["start_value"] == pytest.approx(10_000.0)
    assert annual[0]["end_value"] == pytest.approx(
        10_000.0 * (1.0 + 0.10) * (1.0 - 0.05), abs=0.01
    )


def test_changing_the_date_range_changes_monthly_and_annual_coverage():
    returns = {
        (2023, month): 0.01 for month in range(1, 13)
    }
    returns[(2024, 1)] = 0.02
    prices = monthly_frame(returns)

    full = compute_basket(
        prices, spec(), date(2023, 1, 1), date(2024, 1, 31)
    )
    short = compute_basket(
        prices, spec(), date(2023, 1, 1), date(2023, 12, 31)
    )

    assert len(full.monthly_returns) == 13
    assert len(short.monthly_returns) == 12
    assert len(full.annual_returns) == 2
    assert len(short.annual_returns) == 1
    assert full.monthly_returns[-1]["year"] == 2024
    assert full.monthly_returns[-1]["month"] == 1
    assert short.monthly_returns[-1]["year"] == 2023
    assert short.monthly_returns[-1]["month"] == 12
    assert full.annual_returns[0]["partial"] is False
    assert short.annual_returns[0]["partial"] is False
    assert full.annual_returns[1]["partial"] is True

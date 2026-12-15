"""Tests for the remaining buy-and-hold strategy interface."""

from __future__ import annotations

from datetime import date, timedelta

import pandas as pd
import pytest

from app.returns import BasketSpec, ComputationError, TickerSpec, compare_baskets, compute_basket
from app.strategies import (
    BasketMarketData,
    BuyAndHoldStrategy,
    StrategyError,
    StrategyState,
    coerce_exposure,
    get_strategy,
    strategy_catalog,
)

DATES = [date(2020, 1, 2) + timedelta(days=offset) for offset in range(12)]
D0, D1, D2, D3, D4, _ = (day.isoformat() for day in DATES[:6])


def prices_frame(returns: list[float], start: float = 100.0) -> pd.DataFrame:
    """Single-stock frame whose close-to-close returns are ``returns``."""
    values = [start]
    for day_return in returns:
        values.append(values[-1] * (1.0 + day_return))
    index = pd.to_datetime([day.isoformat() for day in DATES[: len(values)]])
    return pd.DataFrame({"AAA": values}, index=index)


def basket_spec(
    strategy: str,
    tickers: list[str] | None = None,
    *,
    name: str = "Test basket",
    basket_id: str = "test",
    rebalance: str = "none",
    weighting: str = "equal",
) -> BasketSpec:
    return BasketSpec(
        id=basket_id,
        name=name,
        color="#2563eb",
        weighting=weighting,
        tickers=tuple(TickerSpec(ticker) for ticker in (tickers or ["AAA"])),
        rebalance=rebalance,
        strategy=strategy,
    )


def market_data(returns: list[float]) -> BasketMarketData:
    values = [1.0]
    for day_return in returns:
        values.append(values[-1] * (1.0 + day_return))
    dates = DATES[: len(values)]
    return BasketMarketData(
        dates=tuple(dates),
        basket_values=tuple(values),
        basket_returns=tuple([0.0, *returns]),
    )


def exposure_sequence(returns: list[float], strategy=None) -> list[float]:
    """Run a strategy with the same close-to-next-day convention as the engine."""
    strategy = strategy or BuyAndHoldStrategy()
    market = market_data(returns)
    state = StrategyState(exposure=strategy.initial_exposure())
    exposures = [state.exposure]
    for current_date in market.dates[1:]:
        exposures.append(
            strategy.calculate_exposure(market.as_of(current_date), current_date, state)
        )
        state.exposure = exposures[-1]
    return exposures


# ----------------------------------------------------------------------
# Strategy interface
# ----------------------------------------------------------------------
def test_registry_exposes_only_buy_and_hold():
    catalog = strategy_catalog()
    ids = {entry["id"] for entry in catalog}
    assert ids == {"buy_and_hold"}
    assert get_strategy("buy_and_hold").name == "Buy and Hold"
    assert all(entry["description"] for entry in catalog)


def test_unknown_strategy_is_rejected_with_clear_message():
    with pytest.raises(StrategyError, match="Unknown investment strategy"):
        get_strategy("daily_momentum")
    with pytest.raises(StrategyError, match="Unknown investment strategy"):
        get_strategy("not_a_strategy")


def test_market_data_view_contains_only_history_through_the_decision_date():
    market = market_data([0.01, 0.02, 0.03, 0.04])
    view = market.as_of(DATES[2])

    assert len(view.dates) == 3
    assert view.dates == market.dates[:3]
    assert view.returns_through(DATES[2]) == market.basket_returns[:3]
    # Even the full object remains available internally, but the strategy is
    # handed the truncated view by the engine.
    assert len(market.dates) == 5
    with pytest.raises(StrategyError, match="unobserved date"):
        view.return_on(DATES[3])


def test_buy_and_hold_always_requests_full_exposure():
    strategy = BuyAndHoldStrategy()
    assert exposure_sequence([0.02, -0.01, -0.03, 0.01, 0.02], strategy) == [
        1.0,
        1.0,
        1.0,
        1.0,
        1.0,
        1.0,
    ]


def test_exposure_validation_rejects_out_of_range_values():
    strategy = BuyAndHoldStrategy()
    assert coerce_exposure(strategy, 0.5) == 0.5
    with pytest.raises(StrategyError, match="between 0 and 1"):
        coerce_exposure(strategy, 1.5)
    with pytest.raises(StrategyError, match="between 0 and 1"):
        coerce_exposure(strategy, -0.1)
    with pytest.raises(StrategyError, match="non-finite"):
        coerce_exposure(strategy, float("nan"))


# ----------------------------------------------------------------------
# Portfolio accounting and execution timing
# ----------------------------------------------------------------------
def test_buy_and_hold_exactly_follows_the_basket_and_only_trades_once():
    dates = [D0, D1, D2, D3]
    prices = pd.DataFrame(
        {
            "AAA": [100.0, 110.0, 121.0, 133.1],
            "LATE": [None, None, 50.0, 60.0],
        },
        index=pd.to_datetime(dates),
    )
    result = compute_basket(
        prices,
        basket_spec("buy_and_hold", ["AAA", "LATE"], rebalance="none"),
        D0,
        D3,
    )

    assert result.index_values.tolist() == pytest.approx(
        result.basket_index_values.tolist()
    )
    assert result.exposures.tolist() == pytest.approx([1.0, 1.0, 1.0, 1.0])
    assert result.additions == [{"ticker": "LATE", "date": D2, "weight_pct": 50.0}]
    assert [trade["reason"] for trade in result.trades] == ["initial allocation"]
    assert result.metrics["trade_count"] == 1
    assert result.metrics["strategy_trade_count"] == 0
    assert result.metrics["days_invested"] == 3
    assert result.metrics["pct_time_invested"] == pytest.approx(100.0)


def test_compare_aligns_arrays_for_a_late_starting_basket():
    dates = [D0, D1, D2, D3]
    prices = pd.DataFrame(
        {
            "AAA": [100.0, 110.0, 121.0, 133.1],
            "LATE": [None, None, 50.0, 60.0],
        },
        index=pd.to_datetime(dates),
    )
    result = compare_baskets(
        prices,
        [
            basket_spec("buy_and_hold", ["AAA"], name="Early", basket_id="early"),
            basket_spec("buy_and_hold", ["LATE"], name="Late", basket_id="late"),
        ],
        D0,
        D3,
        mode="growth_10k",
    )

    late = result["series"][1]
    assert late["values"][:2] == [None, None]
    assert late["exposures"][:2] == [None, None]
    assert late["positions"][:2] == [None, None]
    assert late["portfolio_values"][:2] == [None, None]
    assert late["daily_returns"][:2] == [None, None]
    assert late["exposures"][2:] == pytest.approx([1.0, 1.0])
    assert late["positions"][2:] == pytest.approx([1.0, 1.0])


def test_unknown_strategy_in_basket_spec_is_a_computation_error():
    prices = prices_frame([0.01, 0.02])
    with pytest.raises(ComputationError, match="Unknown investment strategy"):
        compute_basket(
            prices,
            basket_spec("does_not_exist"),
            D0,
            prices.index[-1].date(),
        )

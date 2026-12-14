"""Tests for the pluggable strategy interface and its portfolio accounting."""

from __future__ import annotations

from datetime import date, timedelta

import pandas as pd
import pytest

from app.returns import BasketSpec, ComputationError, TickerSpec, compare_baskets, compute_basket
from app.strategies import (
    BasketMarketData,
    BuyAndHoldStrategy,
    DailyMomentumStrategy,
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
    strategy = strategy or DailyMomentumStrategy()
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
# Strategy interface and signal sequences
# ----------------------------------------------------------------------
def test_registry_exposes_stable_ids_and_metadata():
    catalog = strategy_catalog()
    ids = {entry["id"] for entry in catalog}
    assert ids == {"buy_and_hold", "daily_momentum"}
    assert get_strategy("buy_and_hold").name == "Buy and Hold"
    assert get_strategy("daily_momentum").name == "Daily Momentum (Long/Cash)"
    assert all(entry["description"] for entry in catalog)


def test_unknown_strategy_is_rejected_with_clear_message():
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


def test_daily_momentum_consecutive_positive_days_stay_invested():
    assert exposure_sequence([0.01, 0.02, 0.03]) == [1.0, 1.0, 1.0, 1.0]


def test_daily_momentum_consecutive_negative_days_go_to_cash():
    assert exposure_sequence([-0.01, -0.02, -0.03]) == [1.0, 0.0, 0.0, 0.0]


def test_daily_momentum_positive_then_negative_sells_after_the_down_day():
    assert exposure_sequence([0.01, -0.01]) == [1.0, 1.0, 0.0]


def test_daily_momentum_negative_then_positive_reenters_after_the_up_day():
    assert exposure_sequence([-0.01, 0.01]) == [1.0, 0.0, 1.0]


def test_daily_momentum_exact_zero_keeps_the_previous_position():
    assert exposure_sequence([0.01, 0.0, 0.0]) == [1.0, 1.0, 1.0, 1.0]
    assert exposure_sequence([-0.01, 0.0, 0.0]) == [1.0, 0.0, 0.0, 0.0]


def test_daily_momentum_alternating_days():
    assert exposure_sequence([0.01, -0.01, 0.01, -0.01]) == [
        1.0,
        1.0,
        0.0,
        1.0,
        0.0,
    ]


def test_daily_momentum_starts_invested():
    strategy = DailyMomentumStrategy()
    assert strategy.initial_exposure() == 1.0
    assert exposure_sequence([-0.05]) == [1.0, 0.0]


def test_exposure_validation_rejects_out_of_range_values():
    strategy = DailyMomentumStrategy()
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
def test_daily_momentum_earns_the_signal_day_and_trades_at_that_close():
    # +10%, -10%, -9.09%, +10%, +10%. The -10% day is earned, then the
    # portfolio moves to cash so the next decline is avoided. The +10% on the
    # fourth day is also missed because the buy signal is only known at its
    # close; the portfolio earns the following +10% instead.
    prices = prices_frame([0.10, -0.10, -0.0909090909, 0.10, 0.10])
    result = compute_basket(
        prices,
        basket_spec("daily_momentum"),
        D0,
        prices.index[-1].date(),
    )

    assert result.exposures.tolist() == pytest.approx([1.0, 1.0, 0.0, 0.0, 1.0, 1.0])
    assert result.index_values.tolist() == pytest.approx(
        [1.0, 1.10, 0.99, 0.99, 0.99, 1.089]
    )
    assert result.daily_returns.tolist() == pytest.approx([0.0, 0.10, -0.10, 0.0, 0.0, 0.10])
    # The position in force *during* each date: the sell happens at the close
    # of the down day, so that day still shows as invested.
    assert result.positions.tolist() == pytest.approx([1.0, 1.0, 1.0, 0.0, 0.0, 1.0])
    # If the signal were applied on the same close, the -10% day would have
    # been avoided and the value would be 1.10, not 0.99.
    assert result.index_values[2] == pytest.approx(0.99)

    trade_dates = [trade["date"] for trade in result.trades]
    trade_actions = [trade["action"] for trade in result.trades]
    assert trade_dates == [D0, D2, D4]
    assert trade_actions == ["buy", "sell", "buy"]
    assert result.trades[1]["trigger_return_pct"] == pytest.approx(-10.0)
    assert result.trades[2]["trigger_return_pct"] == pytest.approx(10.0)


def test_daily_momentum_metrics_track_trades_days_and_cash():
    prices = prices_frame([0.10, -0.10, -0.0909090909, 0.10, 0.10])
    result = compute_basket(
        prices,
        basket_spec("daily_momentum", name="Momentum", basket_id="mom"),
        D0,
        prices.index[-1].date(),
    )
    metrics = result.metrics

    assert metrics["strategy_id"] == "daily_momentum"
    assert metrics["strategy_name"] == "Daily Momentum (Long/Cash)"
    assert metrics["starting_value"] == pytest.approx(10_000.0)
    assert metrics["ending_value"] == pytest.approx(10_890.0)
    assert metrics["total_return_pct"] == pytest.approx(8.9)
    assert metrics["trade_count"] == 3
    assert metrics["strategy_trade_count"] == 2
    assert metrics["days_invested"] == 3
    assert metrics["pct_time_invested"] == pytest.approx(60.0)
    assert metrics["cash_days"] == 2
    assert metrics["average_exposure_pct"] == pytest.approx(60.0)
    assert metrics["current_exposure_pct"] == pytest.approx(100.0)
    assert metrics["final_cash_value"] == pytest.approx(0.0)
    assert metrics["final_invested_value"] == pytest.approx(10_890.0)
    assert result.cash_values.tolist() == pytest.approx([0.0, 0.0, 0.99, 0.99, 0.0, 0.0])


def test_daily_momentum_zero_day_does_not_force_a_trade():
    prices = prices_frame([0.10, 0.0, 0.0, 0.10])
    result = compute_basket(
        prices,
        basket_spec("daily_momentum"),
        D0,
        prices.index[-1].date(),
    )

    assert result.exposures.tolist() == pytest.approx([1.0, 1.0, 1.0, 1.0, 1.0])
    assert [trade["date"] for trade in result.trades] == [D0]
    assert result.positions.tolist() == pytest.approx([1.0, 1.0, 1.0, 1.0, 1.0])
    assert result.metrics["trade_count"] == 1
    assert result.metrics["strategy_trade_count"] == 0
    assert result.metrics["pct_time_invested"] == pytest.approx(100.0)


def test_zero_day_while_in_cash_keeps_the_portfolio_in_cash():
    prices = prices_frame([0.10, -0.10, 0.0, 0.10])
    result = compute_basket(
        prices,
        basket_spec("daily_momentum"),
        D0,
        prices.index[-1].date(),
    )

    assert result.exposures.tolist() == pytest.approx([1.0, 1.0, 0.0, 0.0, 1.0])
    # The final +10% is the signal to re-enter, so this window ends flat in cash.
    assert result.index_values.tolist() == pytest.approx([1.0, 1.10, 0.99, 0.99, 0.99])
    assert result.metrics["ending_value"] == pytest.approx(9_900.0)


def test_no_future_information_is_used_for_todays_decision():
    common = [0.10, -0.10, 0.10]
    first = prices_frame(common + [0.20, 0.20])
    second = prices_frame(common + [-0.30, -0.30])
    end = DATES[5].isoformat()

    first_result = compute_basket(
        first, basket_spec("daily_momentum"), D0, end
    )
    second_result = compute_basket(
        second, basket_spec("daily_momentum"), D0, end
    )

    # Prices are identical through D3, so every decision and value through D3
    # must be identical even though the future then diverges.
    assert first_result.exposures[:4].tolist() == pytest.approx(
        second_result.exposures[:4].tolist()
    )
    assert first_result.index_values[:4].tolist() == pytest.approx(
        second_result.index_values[:4].tolist()
    )
    assert first_result.exposures[3] == second_result.exposures[3]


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


def test_strategy_operates_on_the_basket_not_individual_constituents():
    dates = [D0, D1, D2, D3]
    prices = pd.DataFrame(
        {
            # Day one: AAA +20%, BBB -10% -> equal-weight basket +5%.
            "AAA": [100.0, 120.0, 96.0, 115.2],
            "BBB": [100.0, 90.0, 99.0, 79.2],
        },
        index=pd.to_datetime(dates),
    )
    result = compute_basket(
        prices,
        basket_spec("daily_momentum", ["AAA", "BBB"], rebalance="none"),
        D0,
        D3,
    )

    basket_returns = result.basket_index_values[1:] / result.basket_index_values[:-1] - 1.0
    expected = [1.0]
    previous = 1.0
    for day_return in basket_returns:
        previous = 1.0 if day_return > 0 else 0.0 if day_return < 0 else previous
        expected.append(previous)

    assert result.basket_index_values[1] > 1.0  # basket rose despite BBB falling
    assert result.exposures.tolist() == pytest.approx(expected)
    assert result.exposures[1] == pytest.approx(1.0)
    assert {item["ticker"] for item in result.constituents} == {"AAA", "BBB"}


def test_compare_same_basket_under_two_strategies():
    prices = prices_frame([0.10, -0.10, 0.10, 0.10, 0.10])
    end = prices.index[-1].date()
    buy_hold = basket_spec("buy_and_hold", name="Same basket", basket_id="same")
    momentum = basket_spec("daily_momentum", name="Same basket", basket_id="same")

    result = compare_baskets(prices, [buy_hold, momentum], D0, end, mode="growth_10k")

    assert len(result["series"]) == 2
    assert result["series"][0]["metrics"]["strategy_id"] == "buy_and_hold"
    assert result["series"][1]["metrics"]["strategy_id"] == "daily_momentum"
    assert result["series"][0]["id"] != result["series"][1]["id"]
    assert abs(result["series"][0]["values"][-1] - result["series"][1]["values"][-1]) > 1.0
    # Buy-and-hold must equal the strategy-independent basket series.
    assert result["series"][0]["metrics"]["total_return_pct"] == pytest.approx(
        result["series"][0]["metrics"]["basket_total_return_pct"]
    )


def test_compare_aligns_strategy_arrays_for_a_late_starting_basket():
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
            basket_spec("daily_momentum", ["LATE"], name="Late", basket_id="late"),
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


def test_strategy_warning_documents_next_day_execution():
    prices = prices_frame([0.10, -0.10, 0.10])
    result = compute_basket(
        prices,
        basket_spec("daily_momentum"),
        D0,
        prices.index[-1].date(),
    )
    assert any("applied from the next trading day" in warning for warning in result.warnings)


def test_momentum_preserves_basket_events_and_weight_summary():
    dates = [D0, D1, D2, D3]
    prices = pd.DataFrame(
        {
            "AAA": [100.0, 110.0, 121.0, 133.1],
            "EXIT": [30.0, 33.0, 36.3, None],
        },
        index=pd.to_datetime(dates),
    )
    momentum = compute_basket(
        prices,
        basket_spec("daily_momentum", ["AAA", "EXIT"], rebalance="none"),
        D0,
        D3,
    )
    buy_hold = compute_basket(
        prices,
        basket_spec("buy_and_hold", ["AAA", "EXIT"], rebalance="none"),
        D0,
        D3,
    )

    assert momentum.exits == buy_hold.exits
    assert momentum.additions == buy_hold.additions
    assert momentum.weight_summary["strategy"] == "daily_momentum"
    assert momentum.weight_summary["strategy_name"] == "Daily Momentum (Long/Cash)"

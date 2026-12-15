"""Tests for the return calculation engine."""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

from app.returns import (
    BasketSpec,
    ComputationError,
    TickerSpec,
    compare_baskets,
    compute_basket,
)

D0, D1, D2, D3, D4 = (
    "2020-01-02",
    "2020-01-03",
    "2020-01-06",
    "2020-01-07",
    "2020-01-08",
)


def frame(columns: dict[str, list[float | None]], dates: list[str] | None = None) -> pd.DataFrame:
    index = pd.to_datetime(dates or [D0, D1, D2, D3, D4][: len(next(iter(columns.values())))])
    return pd.DataFrame(columns, index=index)


def basket(
    tickers: dict[str, float] | list[str],
    weighting: str = "equal",
    name: str = "Test basket",
    basket_id: str = "test",
    rebalance: str = "quarterly",
) -> BasketSpec:
    if isinstance(tickers, dict):
        specs = tuple(TickerSpec(ticker, weight) for ticker, weight in tickers.items())
    else:
        specs = tuple(TickerSpec(ticker) for ticker in tickers)
    return BasketSpec(
        id=basket_id,
        name=name,
        color="#2563eb",
        weighting=weighting,
        tickers=specs,
        rebalance=rebalance,
    )


# ----------------------------------------------------------------------
# Basic return math
# ----------------------------------------------------------------------
def test_equal_weight_total_return_and_series():
    prices = frame({"AAA": [100.0, 150.0, 200.0], "BBB": [100.0, 100.0, 100.0]})
    result = compute_basket(prices, basket(["AAA", "BBB"]), D0, D2)

    assert result.metrics["start_date"] == D0
    assert result.metrics["end_date"] == D2
    assert result.metrics["trading_days"] == 3
    assert result.metrics["total_return_pct"] == pytest.approx(50.0)
    assert result.metrics["final_growth_of_10000"] == pytest.approx(15_000.0)
    assert result.display_values.tolist() == pytest.approx([0.0, 25.0, 50.0])
    assert result.weight_summary["included_count"] == 2
    assert result.weight_summary["equal_weight_pct"] == pytest.approx(50.0)
    assert all(item["weight"] == pytest.approx(0.5) for item in result.constituents)


def test_custom_weights_are_normalized():
    prices = frame({"AAA": [100.0, 200.0], "BBB": [100.0, 100.0]})
    result = compute_basket(
        prices, basket({"AAA": 3.0, "BBB": 1.0}, weighting="custom"), D0, D1
    )

    assert result.metrics["total_return_pct"] == pytest.approx(75.0)
    assert result.metrics["final_growth_of_10000"] == pytest.approx(17_500.0)
    weights = {item["ticker"]: item["weight"] for item in result.constituents}
    assert weights["AAA"] == pytest.approx(0.75)
    assert weights["BBB"] == pytest.approx(0.25)
    assert result.weight_summary["raw_total"] == pytest.approx(4.0)
    assert result.weight_summary["normalized_total"] == pytest.approx(1.0)
    assert any("Custom weights normalized" in warning for warning in result.warnings)


def test_custom_weights_already_summing_to_one_do_not_warn():
    prices = frame({"AAA": [100.0, 200.0], "BBB": [100.0, 100.0]})
    result = compute_basket(
        prices, basket({"AAA": 0.6, "BBB": 0.4}, weighting="custom"), D0, D1
    )

    assert result.metrics["total_return_pct"] == pytest.approx(60.0)
    assert not any("normalized" in warning.lower() for warning in result.warnings)
    assert result.constituents[0]["weight_pct"] == pytest.approx(60.0)
    assert result.constituents[1]["weight_pct"] == pytest.approx(40.0)


def test_cagr_uses_calendar_days():
    prices = frame(
        {"AAA": [100.0, 200.0]}, dates=["2020-01-02", "2021-01-01"]
    )
    result = compute_basket(prices, basket(["AAA"]), "2020-01-02", "2021-01-01")

    expected = (2.0 ** (365.25 / 365.0) - 1.0) * 100.0
    assert result.metrics["calendar_days"] == 365
    assert result.metrics["cagr_pct"] == pytest.approx(expected, abs=1e-6)


def test_max_drawdown_and_peak_trough_dates():
    prices = frame({"AAA": [100.0, 120.0, 60.0, 90.0]})
    result = compute_basket(prices, basket(["AAA"]), D0, D3)

    assert result.metrics["total_return_pct"] == pytest.approx(-10.0)
    assert result.metrics["max_drawdown_pct"] == pytest.approx(-50.0)
    assert result.metrics["max_drawdown_peak_date"] == D1
    assert result.metrics["max_drawdown_trough_date"] == D2


def test_growth_and_base_100_modes():
    prices = frame({"AAA": [100.0, 200.0]})
    spec = basket(["AAA"])

    growth = compute_basket(prices, spec, D0, D1, mode="growth_10k")
    base = compute_basket(prices, spec, D0, D1, mode="base_100")

    assert growth.display_values.tolist() == pytest.approx([10_000.0, 20_000.0])
    assert base.display_values.tolist() == pytest.approx([100.0, 200.0])


# ----------------------------------------------------------------------
# Date filtering / alignment
# ----------------------------------------------------------------------
def test_date_filtering_uses_prior_close_as_baseline():
    prices = frame({"AAA": [100.0, 110.0, 120.0, 130.0, 140.0]})
    result = compute_basket(prices, basket(["AAA"]), D1, D3)

    assert result.metrics["start_date"] == D1
    assert result.metrics["end_date"] == D3
    assert result.metrics["baseline_date"] == D0
    assert result.metrics["has_lookback"] is True
    assert result.metrics["trading_days"] == 3
    assert result.metrics["return_intervals"] == 3
    assert result.metrics["total_return_pct"] == pytest.approx(30.0)
    assert result.display_values.tolist() == pytest.approx([10.0, 20.0, 30.0], abs=1e-5)


def test_price_return_excludes_dividends_and_includes_prior_close():
    adjusted = frame({"AAA": [100.0, 110.0, 121.0]})
    close = frame({"AAA": [100.0, 105.0, 110.0]})
    result = compute_basket(
        adjusted,
        basket(["AAA"]),
        D1,
        D2,
        price_prices=close,
    )

    assert result.metrics["baseline_date"] == D0
    assert result.metrics["total_return_pct"] == pytest.approx(21.0)
    assert result.metrics["price_return_pct"] == pytest.approx(10.0)


def test_non_trading_end_date_uses_last_available_day():
    prices = frame({"AAA": [100.0, 110.0, 120.0, 130.0, 140.0]})
    result = compute_basket(prices, basket(["AAA"]), D0, "2020-01-04")

    assert result.metrics["end_date"] == D1
    assert result.metrics["trading_days"] == 2


def test_missing_constituent_dates_are_forward_filled():
    prices = frame(
        {"AAA": [100.0, 110.0, 121.0], "BBB": [100.0, None, 120.0]},
        dates=[D0, D1, D2],
    )
    result = compute_basket(prices, basket(["AAA", "BBB"]), D0, D2)

    assert result.metrics["trading_days"] == 3
    assert result.display_values.tolist() == pytest.approx([0.0, 5.0, 20.5])


def test_non_positive_and_nan_prices_are_ignored():
    prices = frame(
        {
            "AAA": [100.0, np.nan, 0.0, 120.0],
            "BBB": [100.0, 105.0, 110.0, 115.0],
        }
    )
    result = compute_basket(prices, basket(["AAA", "BBB"]), D0, D3)

    assert np.isfinite(result.display_values).all()
    assert result.display_values.tolist() == pytest.approx([0.0, 2.5, 5.0, 17.5])
    aaa = next(item for item in result.constituents if item["ticker"] == "AAA")
    assert aaa["observations"] == 2


def test_late_lister_enters_without_moving_index_start():
    prices = frame(
        {
            "AAA": [100.0, 110.0, 121.0, 133.1],
            "LATE": [None, None, 50.0, 60.0],
        }
    )
    result = compute_basket(prices, basket(["AAA", "LATE"]), D0, D3)

    assert result.metrics["start_date"] == D0
    assert result.metrics["end_date"] == D3
    assert result.dates[0] == date(2020, 1, 2)
    assert result.display_values.tolist() == pytest.approx([0.0, 10.0, 21.0, 39.15])
    assert result.additions == [
        {"ticker": "LATE", "date": D2, "weight_pct": 50.0}
    ]
    late = next(item for item in result.constituents if item["ticker"] == "LATE")
    assert late["entry_date"] == D2
    assert late["entry_weight_pct"] == pytest.approx(50.0)
    assert late["initial_member"] is False
    assert any("added on 2020-01-06" in warning for warning in result.warnings)
    assert any("1 of 2 constituents" in warning for warning in result.warnings)


def test_ticker_without_window_data_is_excluded_and_weights_renormalized():
    prices = frame(
        {"AAA": [100.0, 110.0, 121.0], "RIP": [5.0, None, None]},
        dates=[D0, D1, D2],
    )
    # RIP's only price is before the requested window.
    result = compute_basket(prices, basket(["AAA", "RIP"]), D1, D2)

    assert result.metrics["baseline_date"] == D0
    assert result.metrics["total_return_pct"] == pytest.approx(21.0)
    assert result.weight_summary["included_count"] == 1
    rip = next(item for item in result.constituents if item["ticker"] == "RIP")
    assert rip["status"] == "no_data"
    assert any("RIP" in warning for warning in result.warnings)
    assert any("re-normalized" in warning for warning in result.warnings)


def test_excluded_constituent_keeps_reference_return():
    prices = frame(
        {"AAA": [100.0, 110.0, 121.0], "BBB": [100.0, 125.0, 150.0]},
        dates=[D0, D1, D2],
    )
    result = compute_basket(
        prices,
        BasketSpec(
            id="test",
            name="Test basket",
            color="#2563eb",
            weighting="equal",
            tickers=(TickerSpec("AAA"), TickerSpec("BBB", excluded=True)),
            rebalance="quarterly",
        ),
        D0,
        D2,
    )

    bbb = next(item for item in result.constituents if item["ticker"] == "BBB")
    assert bbb["status"] == "excluded"
    assert bbb["return_pct"] == pytest.approx(50.0)
    assert bbb["cagr_pct"] == pytest.approx(
        ((150.0 / 100.0) ** (365.25 / 4.0) - 1.0) * 100.0,
        rel=1e-6,
    )
    assert result.weight_summary["excluded_by_user_count"] == 1


def test_missing_column_does_not_crash():
    prices = frame({"AAA": [100.0, 110.0]})
    result = compute_basket(prices, basket(["AAA", "ABSENT"]), D0, D1)

    assert result.metrics["total_return_pct"] == pytest.approx(10.0)
    absent = next(item for item in result.constituents if item["ticker"] == "ABSENT")
    assert absent["status"] == "no_data"


def test_delisted_ticker_exits_and_reallocates():
    prices = frame(
        {
            "AAA": [100.0, 110.0, 121.0, 133.1, 146.41, 161.051],
            "OLD": [50.0, 55.0, None, None, None, None],
        },
        dates=[D0, D1, D2, D3, D4, "2020-01-09"],
    )
    result = compute_basket(prices, basket(["AAA", "OLD"]), D0, "2020-01-09")

    old = next(item for item in result.constituents if item["ticker"] == "OLD")
    aaa = next(item for item in result.constituents if item["ticker"] == "AAA")
    assert old["status"] == "exited"
    assert old["exit_date"] == D1
    assert old["exit_weight_pct"] == pytest.approx(50.0)
    assert old["active_at_end"] is False
    assert old["weight"] == pytest.approx(0.0)
    assert aaa["active_at_end"] is True
    assert aaa["weight_pct"] == pytest.approx(100.0)
    assert result.exits == [{"ticker": "OLD", "date": D1, "weight_pct": 50.0}]
    assert result.display_values.tolist() == pytest.approx(
        [0.0, 10.0, 21.0, 33.1, 46.41, 61.051]
    )
    assert result.weight_summary["exited_constituent_count"] == 1
    assert result.weight_summary["active_at_end_count"] == 1
    assert any("left after 2020-01-03" in warning for warning in result.warnings)


def test_exit_rebalances_remaining_constituents_to_equal_weight():
    dates = [D0, D1, D2, D3]
    prices = frame(
        {
            "AAA": [100.0, 110.0, 121.0, 133.1],
            "GONE": [100.0, 100.0, 100.0, None],
            "CCC": [100.0, 110.0, 121.0, 133.1],
        },
        dates=dates,
    )
    result = compute_basket(
        prices, basket(["AAA", "GONE", "CCC"], rebalance="none"), D0, D3
    )

    assert result.display_values.tolist() == pytest.approx([0.0, 6.666667, 14.0, 25.4])
    assert result.exits == [
        {"ticker": "GONE", "date": D2, "weight_pct": 29.2398}
    ]
    weights = {item["ticker"]: item["weight_pct"] for item in result.constituents}
    assert weights["AAA"] == pytest.approx(50.0)
    assert weights["CCC"] == pytest.approx(50.0)
    assert weights["GONE"] == pytest.approx(0.0)
    assert result.weight_summary["active_at_end_count"] == 2


def test_custom_weights_renormalize_when_a_constituent_exits():
    prices = frame(
        {
            "AAA": [100.0, 110.0, 120.0, 132.0],
            "GONE": [50.0, 55.0, 60.0, None],
        }
    )
    result = compute_basket(
        prices,
        basket({"AAA": 2.0, "GONE": 1.0}, weighting="custom", rebalance="none"),
        D0,
        D3,
    )

    gone = next(item for item in result.constituents if item["ticker"] == "GONE")
    aaa = next(item for item in result.constituents if item["ticker"] == "AAA")
    assert result.exits[0]["weight_pct"] == pytest.approx(33.3333)
    assert gone["exit_weight_pct"] == pytest.approx(33.3333)
    assert gone["weight_pct"] == pytest.approx(0.0)
    assert aaa["weight_pct"] == pytest.approx(100.0)
    assert result.display_values.tolist() == pytest.approx([0.0, 10.0, 20.0, 32.0])


def test_new_constituent_can_enter_after_previous_holdings_exit():
    dates = [D0, D1, D2, D3, D4]
    prices = frame(
        {
            "OLD": [100.0, 110.0, None, None, None],
            "NEW": [None, None, 50.0, 55.0, 60.5],
        },
        dates=dates,
    )
    result = compute_basket(
        prices, basket(["OLD", "NEW"], rebalance="none"), D0, D4
    )

    assert result.display_values.tolist() == pytest.approx([0.0, 10.0, 10.0, 21.0, 33.1])
    assert result.exits == [{"ticker": "OLD", "date": D1, "weight_pct": 100.0}]
    assert result.additions == [{"ticker": "NEW", "date": D2, "weight_pct": 100.0}]
    assert result.weight_summary["active_at_end_count"] == 1
    assert result.weight_summary["exited_constituent_count"] == 1


def test_all_constituents_exit_and_index_holds_cash_to_requested_end():
    dates = [D0, D1, D2, D3, D4]
    prices = frame({"AAA": [100.0, 110.0, None, None, None]}, dates=dates)
    result = compute_basket(
        prices, basket(["AAA"], rebalance="none"), D0, D4
    )

    assert result.metrics["start_date"] == D0
    assert result.metrics["end_date"] == D4
    assert result.index_values.tolist() == pytest.approx([1.0, 1.1, 1.1, 1.1, 1.1])
    assert result.exits == [{"ticker": "AAA", "date": D1, "weight_pct": 100.0}]
    assert result.weight_summary["active_at_end_count"] == 0
    assert result.weight_summary["exited_constituent_count"] == 1
    assert result.weight_summary["equal_weight_pct"] is None
    assert any("held flat" in warning for warning in result.warnings)


def test_large_internal_gap_warns():
    prices = frame(
        {"AAA": [100.0, 120.0]}, dates=["2020-01-02", "2020-02-03"]
    )
    result = compute_basket(prices, basket(["AAA"]), "2020-01-02", "2020-02-03")

    assert any("32-day gap" in warning for warning in result.warnings)


def test_late_constituents_share_the_common_index_start():
    prices = frame(
        {
            "AAA": [100.0, 110.0, 121.0, 133.1],
            "LATE": [None, None, 50.0, 60.0],
        }
    )
    early = basket(["AAA"], name="Early", basket_id="early")
    late = basket(["AAA", "LATE"], name="Late", basket_id="late")
    result = compare_baskets(prices, [early, late], D0, D3)

    assert result["dates"][0] == D0
    assert result["series"][0]["values"] == pytest.approx([0.0, 10.0, 21.0, 33.1])
    assert result["series"][1]["values"] == pytest.approx([0.0, 10.0, 21.0, 39.15])
    assert all(value is not None for value in result["series"][1]["values"])
    assert result["series"][1]["metrics"]["start_date"] == D0
    assert result["series"][1]["additions"][0]["ticker"] == "LATE"


def test_late_entry_is_continuous_and_changes_subsequent_portfolio_performance():
    dates = [D0, D1, D2, D3, D4]
    prices = frame(
        {
            "AAA": [100.0, 110.0, 120.0, 132.0, 145.2],
            "BBB": [None, None, 50.0, 60.0, 66.0],
        },
        dates=dates,
    )
    result = compute_basket(
        prices, basket(["AAA", "BBB"], rebalance="none"), D0, D4
    )
    a_only = compute_basket(
        prices[["AAA"]].dropna(), basket(["AAA"], rebalance="none"), D0, D4
    )

    # Before BBB enters, the index is exactly AAA's performance.
    assert result.index_values[:3].tolist() == pytest.approx(
        a_only.index_values[:3].tolist()
    )
    # The entry date itself is continuous: no jump from adding the constituent.
    assert result.index_values[2] == pytest.approx(1.20)
    assert result.display_values.tolist() == pytest.approx([0.0, 10.0, 20.0, 38.0, 51.8])
    assert result.additions == [{"ticker": "BBB", "date": D2, "weight_pct": 50.0}]
    assert result.metrics["start_date"] == D0
    assert result.metrics["end_date"] == D4


def test_quarterly_rebalance_resets_equal_weights_without_a_jump():
    dates = ["2020-03-30", "2020-03-31", "2020-04-01", "2020-04-02"]
    prices = frame(
        {"AAA": [100.0, 200.0, 200.0, 100.0], "BBB": [100.0, 100.0, 100.0, 100.0]},
        dates=dates,
    )
    result = compute_basket(prices, basket(["AAA", "BBB"]), dates[0], dates[-1])

    assert result.weight_summary["rebalance"] == "quarterly"
    assert result.weight_summary["rebalance_count"] == 1
    # Drift to 2/3 AAA by 31 Mar. The 1 Apr rebalance keeps the level at 1.5
    # but resets the holdings to 50/50, so AAA's next 50% fall hurts less.
    assert result.index_values.tolist() == pytest.approx([1.0, 1.5, 1.5, 1.125])
    assert result.display_values.tolist() == pytest.approx([0.0, 50.0, 50.0, 12.5])


def test_no_periodic_rebalance_allows_weights_to_drift():
    dates = ["2020-03-30", "2020-03-31", "2020-04-01", "2020-04-02"]
    prices = frame(
        {"AAA": [100.0, 200.0, 200.0, 100.0], "BBB": [100.0, 100.0, 100.0, 100.0]},
        dates=dates,
    )
    result = compute_basket(
        prices, basket(["AAA", "BBB"], rebalance="none"), dates[0], dates[-1]
    )

    assert result.weight_summary["rebalance"] == "none"
    assert result.weight_summary["rebalance_count"] == 0
    assert result.index_values.tolist() == pytest.approx([1.0, 1.5, 1.5, 1.0])


def test_monthly_rebalance_uses_first_trading_day_of_the_month():
    dates = ["2020-01-30", "2020-01-31", "2020-02-03", "2020-02-04"]
    prices = frame(
        {"AAA": [100.0, 200.0, 200.0, 100.0], "BBB": [100.0, 100.0, 100.0, 100.0]},
        dates=dates,
    )
    result = compute_basket(
        prices, basket(["AAA", "BBB"], rebalance="monthly"), dates[0], dates[-1]
    )

    assert result.weight_summary["rebalance_count"] == 1
    assert result.index_values.tolist() == pytest.approx([1.0, 1.5, 1.5, 1.125])


def test_late_constituent_uses_custom_target_weights_on_entry():
    prices = frame(
        {
            "AAA": [100.0, 110.0, 120.0, 132.0],
            "BBB": [None, None, 50.0, 60.0],
        }
    )
    result = compute_basket(
        prices,
        basket({"AAA": 2.0, "BBB": 1.0}, weighting="custom", rebalance="none"),
        D0,
        D3,
    )

    assert result.additions == [
        {"ticker": "BBB", "date": D2, "weight_pct": 33.3333}
    ]
    bbb = next(item for item in result.constituents if item["ticker"] == "BBB")
    aaa = next(item for item in result.constituents if item["ticker"] == "AAA")
    assert bbb["entry_weight_pct"] == pytest.approx(33.3333)
    assert aaa["entry_weight_pct"] == pytest.approx(100.0)
    assert aaa["weight_pct"] == pytest.approx(66.6667)
    assert bbb["weight_pct"] == pytest.approx(33.3333)
    assert result.display_values.tolist() == pytest.approx([0.0, 10.0, 20.0, 36.0])
    assert any("Custom weights normalized" in warning for warning in result.warnings)


def test_invalid_rebalance_frequency_is_rejected():
    prices = frame({"AAA": [100.0, 110.0]})
    with pytest.raises(ComputationError, match="rebalance"):
        compute_basket(
            prices, basket(["AAA"], rebalance="weekly"), D0, D1
        )



# ----------------------------------------------------------------------
# Basket edge cases and invalid input
# ----------------------------------------------------------------------
def test_empty_basket_is_rejected():
    prices = frame({"AAA": [100.0, 110.0]})
    with pytest.raises(ComputationError, match="empty"):
        compute_basket(prices, basket([]), D0, D1)


def test_all_tickers_excluded_is_rejected():
    prices = frame({"AAA": [100.0, 110.0]})
    spec = BasketSpec(
        id="x",
        name="Excluded",
        color="#2563eb",
        weighting="equal",
        tickers=(TickerSpec("AAA", excluded=True),),
    )
    with pytest.raises(ComputationError, match="excluded"):
        compute_basket(prices, spec, D0, D1)


def test_duplicate_tickers_are_rejected():
    prices = frame({"AAA": [100.0, 110.0]})
    spec = BasketSpec(
        id="x",
        name="Duplicates",
        color="#2563eb",
        weighting="equal",
        tickers=(TickerSpec("AAA"), TickerSpec("AAA")),
    )
    with pytest.raises(ComputationError, match="duplicate"):
        compute_basket(prices, spec, D0, D1)


def test_negative_custom_weight_is_rejected():
    prices = frame({"AAA": [100.0, 110.0], "BBB": [100.0, 105.0]})
    with pytest.raises(ComputationError, match="negative"):
        compute_basket(
            prices, basket({"AAA": -1.0, "BBB": 2.0}, weighting="custom"), D0, D1
        )


def test_zero_total_custom_weight_is_rejected():
    prices = frame({"AAA": [100.0, 110.0], "BBB": [100.0, 105.0]})
    with pytest.raises(ComputationError, match="sum to zero"):
        compute_basket(
            prices, basket({"AAA": 0.0, "BBB": 0.0}, weighting="custom"), D0, D1
        )


def test_zero_weight_ticker_has_no_effect():
    prices = frame({"AAA": [100.0, 200.0], "BBB": [100.0, 110.0]})
    result = compute_basket(
        prices, basket({"AAA": 0.0, "BBB": 1.0}, weighting="custom"), D0, D1
    )

    assert result.metrics["total_return_pct"] == pytest.approx(10.0)
    aaa = next(item for item in result.constituents if item["ticker"] == "AAA")
    assert aaa["status"] == "zero_weight"
    assert any("weight is zero" in warning for warning in result.warnings)


def test_single_stock_basket_works_with_warning():
    prices = frame({"AAA": [100.0, 150.0]})
    result = compute_basket(prices, basket(["AAA"]), D0, D1)

    assert result.metrics["total_return_pct"] == pytest.approx(50.0)
    assert any("Single-stock basket" in warning for warning in result.warnings)


def test_start_after_or_equal_to_end_is_rejected():
    prices = frame({"AAA": [100.0, 110.0]})
    with pytest.raises(ComputationError, match="before"):
        compute_basket(prices, basket(["AAA"]), D1, D1)
    with pytest.raises(ComputationError, match="before"):
        compute_basket(prices, basket(["AAA"]), D1, D0)


def test_single_trading_day_in_range_is_rejected():
    prices = frame({"AAA": [100.0]}, dates=[D0])
    # The requested range is valid (start < end) but contains one price date.
    with pytest.raises(ComputationError, match="two trading days"):
        compute_basket(prices, basket(["AAA"]), D0, D1)


def test_invalid_mode_is_rejected():
    prices = frame({"AAA": [100.0, 110.0]})
    with pytest.raises(ComputationError, match="display mode"):
        compute_basket(prices, basket(["AAA"]), D0, D1, mode="bogus")


# ----------------------------------------------------------------------
# compare_baskets-level behavior
# ----------------------------------------------------------------------
def test_compare_rejects_empty_basket_list():
    prices = frame({"AAA": [100.0, 110.0]})
    with pytest.raises(ComputationError, match="at least one basket"):
        compare_baskets(prices, [], D0, D1)


def test_compare_rejects_equal_or_reversed_dates():
    prices = frame({"AAA": [100.0, 110.0]})
    spec = basket(["AAA"])
    with pytest.raises(ComputationError, match="before"):
        compare_baskets(prices, [spec], D1, D1)
    with pytest.raises(ComputationError, match="before"):
        compare_baskets(prices, [spec], D1, D0)


def test_compare_clamps_dates_to_dataset_bounds():
    prices = frame({"AAA": [100.0, 110.0, 120.0]}, dates=[D0, D1, D2])
    result = compare_baskets(prices, [basket(["AAA"])], "2000-01-01", "2030-01-01")

    assert result["range"]["effective_start"] == D0
    assert result["range"]["effective_end"] == D2
    assert any("first available date" in warning for warning in result["warnings"])
    assert any("last available date" in warning for warning in result["warnings"])


def test_compare_rejects_range_outside_dataset():
    prices = frame({"AAA": [100.0, 110.0]})
    with pytest.raises(ComputationError, match="outside the dataset"):
        compare_baskets(prices, [basket(["AAA"])], "2000-01-01", "2001-01-01")


def test_compare_isolates_per_basket_errors():
    prices = frame({"AAA": [100.0, 110.0]})
    good = basket(["AAA"], name="Good", basket_id="good")
    empty = basket([], name="Empty", basket_id="empty")
    result = compare_baskets(prices, [good, empty], D0, D1)

    assert len(result["series"]) == 1
    assert result["series"][0]["id"] == "good"
    assert len(result["errors"]) == 1
    assert result["errors"][0]["id"] == "empty"

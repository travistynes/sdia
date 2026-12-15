"""Basket return calculation engine.

Conventions
-----------
* Prices are split/dividend-adjusted closes (``adj_close``).
* A basket is an evolving portfolio. Constituents enter the basket when their
  first valid price becomes available inside the requested window; a
  constituent that lists later does not shorten the index history.
* The index starts on the first date on which at least one constituent has a
  valid price, and always runs to the requested end date.
* Additions and periodic rebalances reset the active holdings to target
  weights. Rebalancing uses the current portfolio value, so the index level is
  continuous across every event.
* Missing constituent prices after entry are carried forward from their last
  observation. A constituent whose data ends before the window end exits at its
  last close; its value is reallocated to the remaining constituents, or held
  as flat cash if all constituents have exited.
* Constituents without usable prices are excluded explicitly and weights are
  re-normalized across the remaining constituents.
* Equal weight means equal weight across currently active constituents. Custom
  weights are normalized across currently active constituents, so a late
  constituent's weight is temporarily redistributed until it enters.
* A strategy (``app.strategies``) chooses how much of the portfolio is exposed to
  the basket after each close. The basket series itself is calculated first as if
  fully invested; the strategy only multiplies that series' daily returns by the
  exposure that was in force going into each interval. Signals therefore use only
  completed information and are applied from the next interval. A day's
  ``positions`` entry is the exposure held during that day; ``exposures`` is the
  end-of-day target applied from that close onward.
* Portfolio accounting is frictionless: no transaction costs, commissions,
  taxes, slippage, or cash interest, and fractional shares are permitted. All of
  this is centralized in :func:`_apply_strategy` so it can be extended later.
* Output values are either percentage return (starts at 0%), growth of
  $10,000, or a base-100 index. All are dataset-derived, not official indices.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from typing import Any, Iterable, Mapping, Sequence

import numpy as np
import pandas as pd

from app.strategies import (
    DEFAULT_STRATEGY,
    BasketMarketData,
    InvestmentStrategy,
    StrategyError,
    StrategyState,
    coerce_exposure,
    get_strategy,
)

WEIGHTING_MODES = ("equal", "custom")
REBALANCE_MODES = ("none", "monthly", "quarterly", "annual")
DEFAULT_REBALANCE = "quarterly"
REBALANCE_LABELS = {
    "none": "No periodic rebalance",
    "monthly": "Monthly rebalance",
    "quarterly": "Quarterly rebalance",
    "annual": "Annual rebalance",
}
MODE_LABELS = {
    "pct": "% return",
    "growth_10k": "Growth of $10,000",
    "base_100": "Base 100",
}
DISCLAIMER = (
    "Dataset-derived basket returns computed from split/dividend-adjusted "
    "closes (adj_close) in stocks.sqlite. Strategy exposure is applied with no "
    "transaction costs, taxes, slippage, or cash interest. These are not official "
    "benchmark indices."
)


class ComputationError(ValueError):
    """A user-facing problem preventing a basket from being calculated."""


@dataclass(frozen=True)
class TickerSpec:
    ticker: str
    weight: float | None = 1.0
    excluded: bool = False


@dataclass(frozen=True)
class BasketSpec:
    id: str
    name: str
    color: str
    weighting: str
    tickers: Sequence[TickerSpec]
    rebalance: str = DEFAULT_REBALANCE
    strategy: str = DEFAULT_STRATEGY


@dataclass
class BasketResult:
    id: str
    name: str
    color: str
    weighting: str
    rebalance: str
    strategy: str
    strategy_name: str
    dates: list[date]
    index_values: np.ndarray
    basket_index_values: np.ndarray
    display_values: np.ndarray
    exposures: np.ndarray
    positions: np.ndarray
    drawdowns: np.ndarray
    drawdown_peaks: np.ndarray
    cash_values: np.ndarray
    invested_values: np.ndarray
    daily_returns: np.ndarray
    trades: list[dict[str, Any]]
    monthly_returns: list[dict[str, Any]]
    annual_returns: list[dict[str, Any]]
    metrics: dict[str, Any]
    warnings: list[str]
    constituents: list[dict[str, Any]]
    weight_summary: dict[str, Any]
    additions: list[dict[str, Any]]
    exits: list[dict[str, Any]]


# ----------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------
def _coerce_date(value: date | datetime | str) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value))


def _prepare_prices(prices: pd.DataFrame) -> pd.DataFrame:
    index = pd.DatetimeIndex(pd.to_datetime(prices.index))
    if index.tz is not None:
        index = index.tz_localize(None)
    frame = prices.copy(deep=False)
    frame.index = index.normalize()
    frame = frame[~frame.index.duplicated(keep="last")].sort_index()
    return frame


def _dedupe(items: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _round(value: float, digits: int = 6) -> float:
    return round(float(value), digits)


def _display_values(index_values: np.ndarray, mode: str) -> np.ndarray:
    if mode == "pct":
        return (index_values - 1.0) * 100.0
    if mode == "growth_10k":
        return index_values * 10_000.0
    if mode == "base_100":
        return index_values * 100.0
    raise ComputationError(f"Unknown display mode: {mode!r}.")


def _validate_mode(mode: str) -> None:
    if mode not in MODE_LABELS:
        raise ComputationError(
            f"Unknown display mode {mode!r}. Choose one of: {', '.join(MODE_LABELS)}."
        )


def _resolve_strategy(strategy_id: str | None) -> InvestmentStrategy:
    try:
        return get_strategy(strategy_id)
    except StrategyError as exc:
        raise ComputationError(str(exc)) from exc


def _validate_exposure(strategy: InvestmentStrategy, value: Any) -> float:
    try:
        return coerce_exposure(strategy, value)
    except StrategyError as exc:
        raise ComputationError(str(exc)) from exc


@dataclass
class _StrategyRun:
    """Portfolio accounting produced by applying a strategy to a basket."""

    strategy_id: str
    strategy_name: str
    index_values: np.ndarray
    exposures: np.ndarray
    positions: np.ndarray
    drawdowns: np.ndarray
    drawdown_peaks: np.ndarray
    cash_values: np.ndarray
    invested_values: np.ndarray
    daily_returns: np.ndarray
    trades: list[dict[str, Any]]
    days_invested: int
    pct_time_invested: float
    average_exposure: float
    current_exposure: float
    final_cash_value: float
    final_invested_value: float


def _apply_strategy(
    basket_values: np.ndarray,
    dates: Sequence[date],
    strategy_id: str,
) -> _StrategyRun:
    """Apply a strategy's exposure decisions to a fully-invested basket series.

    ``basket_values`` is the strategy-independent index: what $1 would have
    become if the basket were held continuously according to its own weighting
    and rebalance rules. The strategy therefore only controls the fraction of
    the portfolio exposed to that series.

    Signals are evaluated at a close and earn the next interval's basket return.
    The first date is the initial allocation: the first return can only be
    earned from the first date to the second.
    """
    strategy = _resolve_strategy(strategy_id)
    if len(basket_values) != len(dates):
        raise ComputationError("Basket values and dates must have the same length.")
    n = len(basket_values)

    basket_returns = np.zeros(n, dtype="float64")
    basket_returns[1:] = basket_values[1:] / basket_values[:-1] - 1.0
    market_data = BasketMarketData(
        dates=tuple(dates),
        basket_values=tuple(float(value) for value in basket_values),
        basket_returns=tuple(float(value) for value in basket_returns),
    )

    exposures = np.empty(n, dtype="float64")
    index_values = np.empty(n, dtype="float64")
    index_values[0] = 1.0
    initial_exposure = _validate_exposure(strategy, strategy.initial_exposure())
    exposures[0] = initial_exposure

    trades: list[dict[str, Any]] = []
    if initial_exposure > 0.0:
        trades.append(
            {
                "date": dates[0].isoformat(),
                "action": "buy",
                "from_exposure": 0.0,
                "to_exposure": _round(initial_exposure),
                "portfolio_value": 10_000.0,
                "trade_value": _round(initial_exposure * 10_000.0, 2),
                "trigger_return_pct": None,
                "reason": "initial allocation",
            }
        )

    state = StrategyState(
        exposure=initial_exposure,
        portfolio_value=1.0,
        last_date=dates[0],
    )
    # Execution model: frictionless (no costs, taxes, slippage, or cash
    # interest) and fractional. Extend this block if those assumptions become
    # configurable.
    for position in range(1, n):
        previous_exposure = float(exposures[position - 1])
        interval_return = float(basket_returns[position])
        index_values[position] = index_values[position - 1] * (
            1.0 + previous_exposure * interval_return
        )
        if not np.isfinite(index_values[position]) or index_values[position] <= 0:
            raise ComputationError("Strategy exposure produced an invalid portfolio value.")

        state.exposure = previous_exposure
        state.portfolio_value = float(index_values[position])
        state.last_date = dates[position]
        new_exposure = _validate_exposure(
            strategy,
            strategy.calculate_exposure(
                market_data.as_of(dates[position]), dates[position], state
            ),
        )
        exposures[position] = new_exposure

        if abs(new_exposure - previous_exposure) > 1e-12:
            portfolio_value = float(index_values[position]) * 10_000.0
            trades.append(
                {
                    "date": dates[position].isoformat(),
                    "action": "buy" if new_exposure > previous_exposure else "sell",
                    "from_exposure": _round(previous_exposure),
                    "to_exposure": _round(new_exposure),
                    "portfolio_value": _round(portfolio_value, 2),
                    "trade_value": _round(
                        abs(new_exposure - previous_exposure) * portfolio_value, 2
                    ),
                    "trigger_return_pct": _round(interval_return * 100.0),
                    "reason": "strategy signal",
                }
            )
        state.exposure = new_exposure

    # A strategy that stays at 100% (notably buy-and-hold) should reproduce the
    # basket series exactly rather than accumulating floating-point drift.
    if bool(np.all(exposures == 1.0)):
        index_values = basket_values.astype("float64", copy=True)

    drawdown_peaks = np.maximum.accumulate(index_values)
    drawdowns = index_values / drawdown_peaks - 1.0
    daily_returns = np.zeros(n, dtype="float64")
    daily_returns[1:] = index_values[1:] / index_values[:-1] - 1.0
    cash_values = index_values * (1.0 - exposures)
    invested_values = index_values * exposures
    # The position in force *during* a date's interval is the previous close's
    # target exposure. The first date uses the initial allocation, even though
    # it has no prior return inside the window.
    positions = np.empty(n, dtype="float64")
    positions[0] = exposures[0]
    if n > 1:
        positions[1:] = exposures[:-1]

    invested_intervals = exposures[:-1]
    days_invested = int(np.count_nonzero(invested_intervals > 1e-12))
    interval_count = max(0, n - 1)
    pct_time_invested = (
        days_invested / interval_count * 100.0 if interval_count else 0.0
    )
    average_exposure = (
        float(np.mean(invested_intervals)) if interval_count else 0.0
    )

    return _StrategyRun(
        strategy_id=strategy.id,
        strategy_name=strategy.name,
        index_values=index_values,
        exposures=exposures,
        positions=positions,
        drawdowns=drawdowns,
        drawdown_peaks=drawdown_peaks,
        cash_values=cash_values,
        invested_values=invested_values,
        daily_returns=daily_returns,
        trades=trades,
        days_invested=days_invested,
        pct_time_invested=_round(pct_time_invested, 4),
        average_exposure=_round(average_exposure, 6),
        current_exposure=_round(float(exposures[-1])),
        final_cash_value=_round(float(cash_values[-1]) * 10_000.0, 2),
        final_invested_value=_round(float(invested_values[-1]) * 10_000.0, 2),
    )


def _month_end(day: date) -> date:
    if day.month == 12:
        next_month = date(day.year + 1, 1, 1)
    else:
        next_month = date(day.year, day.month + 1, 1)
    return next_month - timedelta(days=1)


def _period_returns(
    portfolio_values: np.ndarray,
    dates: Sequence[date],
    market_dates: pd.DatetimeIndex,
    range_start: date,
    range_end: date,
    baseline_value: float | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Aggregate monthly and annual returns from actual portfolio values.

    The first period starts at the supplied baseline value (or the first
    portfolio value when no lookback baseline exists). Every later period
    starts at the previous period's ending value, so monthly returns compound
    to the portfolio's total return and annual returns use the same dollar
    values. Periods without an observation are omitted rather than reported as
    zero. Partial months/years are flagged from the selected range and from
    available market trading dates.
    """
    if len(dates) == 0 or len(portfolio_values) != len(dates):
        return [], []

    values = [float(value) for value in portfolio_values]
    market_days = [timestamp.date() for timestamp in market_dates]

    month_market: dict[tuple[int, int], tuple[date, date]] = {}
    year_market: dict[int, tuple[date, date]] = {}
    for day in market_days:
        month_key = (day.year, day.month)
        first, last = month_market.get(month_key, (day, day))
        month_market[month_key] = (min(first, day), max(last, day))
        first, last = year_market.get(day.year, (day, day))
        year_market[day.year] = (min(first, day), max(last, day))

    month_groups: dict[tuple[int, int], list[int]] = {}
    year_groups: dict[int, list[int]] = {}
    for index, day in enumerate(dates):
        month_groups.setdefault((day.year, day.month), []).append(index)
        year_groups.setdefault(day.year, []).append(index)

    def build(
        groups: dict[Any, list[int]], *, annual: bool
    ) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        previous_end: float | None = None
        for key in sorted(groups):
            indexes = groups[key]
            end_value = values[indexes[-1]]
            start_value = (
                baseline_value
                if previous_end is None and baseline_value is not None
                else (values[0] if previous_end is None else previous_end)
            )
            if start_value <= 0:
                previous_end = end_value
                continue
            return_pct = (end_value / start_value - 1.0) * 100.0
            first_date = dates[indexes[0]]
            last_date = dates[indexes[-1]]
            if annual:
                year = int(key)
                period_start = date(year, 1, 1)
                period_end = date(year, 12, 31)
                market_first, market_last = year_market.get(
                    year, (first_date, last_date)
                )
                range_partial = (
                    (year == range_start.year and range_start > period_start)
                    or (year == range_end.year and range_end < period_end)
                )
            else:
                year, month = key
                period_start = date(year, month, 1)
                period_end = _month_end(period_start)
                market_first, market_last = month_market.get(
                    (year, month), (first_date, last_date)
                )
                range_partial = (
                    (
                        (year, month)
                        == (range_start.year, range_start.month)
                        and range_start > period_start
                    )
                    or (
                        (year, month) == (range_end.year, range_end.month)
                        and range_end < period_end
                    )
                )
            partial = bool(
                range_partial
                or first_date > market_first
                or last_date < market_last
                or len(indexes) < 2
            )
            record: dict[str, Any] = {
                "year": year,
                "return_pct": _round(return_pct, 6),
                "start_value": _round(start_value * 10_000.0, 2),
                "end_value": _round(end_value * 10_000.0, 2),
                "partial": partial,
                "start_date": first_date.isoformat(),
                "end_date": last_date.isoformat(),
            }
            if not annual:
                record["month"] = month
            records.append(record)
            previous_end = end_value
        return records

    return build(month_groups, annual=False), build(year_groups, annual=True)


# ----------------------------------------------------------------------
# Single basket
# ----------------------------------------------------------------------
def _validate_rebalance(rebalance: str) -> None:
    if rebalance not in REBALANCE_LABELS:
        raise ComputationError(
            f"Unknown rebalance frequency {rebalance!r}. Choose one of: "
            f"{', '.join(REBALANCE_MODES)}."
        )


def _add_months(year: int, month: int, months: int) -> tuple[int, int]:
    total = year * 12 + (month - 1) + months
    return total // 12, total % 12 + 1


def _rebalance_boundaries(
    start_date: date, end_date: date, frequency: str
) -> list[date]:
    """First calendar day of each rebalance period after the index start."""
    if frequency == "none":
        return []
    _validate_rebalance(frequency)
    year, month = _add_months(start_date.year, start_date.month, 1)
    if frequency == "quarterly":
        while month not in (1, 4, 7, 10):
            year, month = _add_months(year, month, 1)
    elif frequency == "annual":
        while month != 1:
            year, month = _add_months(year, month, 1)
    step = {"monthly": 1, "quarterly": 3, "annual": 12}[frequency]
    boundaries: list[date] = []
    while True:
        boundary = date(year, month, 1)
        if boundary > end_date:
            break
        boundaries.append(boundary)
        year, month = _add_months(year, month, step)
    return boundaries


def _map_rebalance_dates(
    union: pd.DatetimeIndex, boundaries: Sequence[date]
) -> set[pd.Timestamp]:
    """Map calendar boundaries to the first available observation on/after them."""
    dates: set[pd.Timestamp] = set()
    if len(union) == 0:
        return dates
    for boundary in boundaries:
        position = int(union.searchsorted(pd.Timestamp(boundary), side="left"))
        # Skip the index start (initial allocation is already at target) and the
        # final observation (a rebalance there cannot affect the reported return).
        if 0 < position < len(union) - 1:
            dates.add(union[position])
    return dates


def _target_weights(
    tickers: Sequence[str],
    raw_weights: Mapping[str, float],
    weighting: str,
) -> dict[str, float]:
    """Target weights across the currently active constituents."""
    if not tickers:
        raise ComputationError("No active constituents are available for this basket.")
    if weighting == "equal":
        weight = 1.0 / len(tickers)
        return {ticker: weight for ticker in tickers}
    total = sum(raw_weights[ticker] for ticker in tickers)
    if total <= 0:
        raise ComputationError(
            "Custom weights sum to zero across the currently active constituents."
        )
    return {ticker: raw_weights[ticker] / total for ticker in tickers}


def _compute_basket_single(
    prices: pd.DataFrame,
    spec: BasketSpec,
    start: date | datetime | str,
    end: date | datetime | str,
    names: Mapping[str, str] | None = None,
    mode: str = "pct",
) -> BasketResult:
    """Compute one evolving basket's daily index series and summary metrics.

    Constituents enter when their first valid price appears rather than forcing
    the whole basket to start on the latest first-available date. Additions and
    periodic rebalances are portfolio events: the current portfolio value is
    reallocated to target weights without changing the index level.

    Raises :class:`ComputationError` with a user-facing message when the basket
    cannot be computed (empty basket, no data, invalid range, ...).
    """
    _validate_mode(mode)
    if spec.weighting not in WEIGHTING_MODES:
        raise ComputationError(f"Unknown weighting mode: {spec.weighting!r}.")
    _validate_rebalance(spec.rebalance)
    _resolve_strategy(spec.strategy)
    start_date = _coerce_date(start)
    end_date = _coerce_date(end)
    if start_date > end_date:
        raise ComputationError("Start date must be before end date.")
    if start_date == end_date:
        raise ComputationError("Start date must be before end date.")

    names = names or {}
    frame = _prepare_prices(prices)
    prior_dates = frame.index[frame.index < pd.Timestamp(start_date)]
    lookback_date = prior_dates[-1].date() if len(prior_dates) else None
    window_start = lookback_date or start_date
    window = frame.loc[
        (frame.index >= pd.Timestamp(window_start)) & (frame.index <= pd.Timestamp(end_date))
    ]
    if window.empty:
        raise ComputationError("No price data is available in the selected date range.")

    requested = list(spec.tickers)
    if not requested:
        raise ComputationError("Basket is empty. Add at least one ticker.")
    tickers_seen = [t.ticker for t in requested]
    if len(set(tickers_seen)) != len(tickers_seen):
        raise ComputationError("Basket contains duplicate tickers.")

    active = [t for t in requested if not t.excluded]
    if not active:
        raise ComputationError(
            "All tickers are excluded. Re-enable at least one ticker to calculate this basket."
        )

    # Requested/raw weights. Equal mode ignores stored weights.
    raw_weights: dict[str, float] = {}
    for ticker_spec in active:
        if spec.weighting == "equal":
            raw_weights[ticker_spec.ticker] = 1.0
            continue
        weight = 1.0 if ticker_spec.weight is None else float(ticker_spec.weight)
        if not math.isfinite(weight):
            raise ComputationError(f"Invalid weight for {ticker_spec.ticker}: must be finite.")
        if weight < 0:
            raise ComputationError(
                f"Invalid weight for {ticker_spec.ticker}: weights cannot be negative."
            )
        raw_weights[ticker_spec.ticker] = weight
    if sum(raw_weights.values()) <= 0:
        raise ComputationError(
            "Custom weights sum to zero. Give at least one ticker a positive weight."
        )

    warnings: list[str] = []
    constituents: list[dict[str, Any]] = []
    info_by_ticker: dict[str, dict[str, Any]] = {}
    series_by_ticker: dict[str, pd.Series] = {}

    for ticker_spec in requested:
        ticker = ticker_spec.ticker
        info: dict[str, Any] = {
            "ticker": ticker,
            "name": names.get(ticker, ticker),
            "requested_weight": (
                0.0
                if ticker_spec.excluded
                else (1.0 if spec.weighting == "equal" else float(ticker_spec.weight or 0.0))
            ),
            "weight": 0.0,
            "weight_pct": 0.0,
            "entry_date": None,
            "entry_weight_pct": None,
            "exit_date": None,
            "exit_weight_pct": None,
            "initial_member": False,
            "active_at_end": False,
            "status": "included",
            "reason": None,
            "first_date": None,
            "last_date": None,
            "observations": 0,
            "return_pct": None,
            "cagr_pct": None,
        }
        constituents.append(info)
        info_by_ticker[ticker] = info

        if ticker not in window.columns:
            if ticker_spec.excluded:
                info["status"] = "excluded"
                info["reason"] = "Excluded by you."
                continue
            info["status"] = "no_data"
            info["reason"] = "Ticker is not present in the price dataset."
            warnings.append(f"{ticker}: not present in the price dataset; excluded from the basket.")
            continue

        series = window[ticker].dropna()
        series = series[series > 0]
        if series.empty:
            if ticker_spec.excluded:
                info["status"] = "excluded"
                info["reason"] = "Excluded by you."
                continue
            info["status"] = "no_data"
            info["reason"] = "No usable adjusted-close prices in the selected window."
            warnings.append(
                f"{ticker}: no usable adjusted-close prices in the selected window; "
                "excluded from the basket."
            )
            continue
        if series[series.index >= pd.Timestamp(start_date)].empty:
            if ticker_spec.excluded:
                info["status"] = "excluded"
                info["reason"] = "Excluded by you."
                continue
            info["status"] = "no_data"
            info["reason"] = "No usable adjusted-close prices in the selected window."
            warnings.append(
                f"{ticker}: no usable adjusted-close prices in the selected window; "
                "excluded from the basket."
            )
            continue

        info["first_date"] = series.index.min().date().isoformat()
        info["last_date"] = series.index.max().date().isoformat()
        info["observations"] = int(len(series))
        if len(series) >= 2:
            first_value = float(series.iloc[0])
            last_value = float(series.iloc[-1])
            info["return_pct"] = _round(
                (last_value / first_value - 1.0) * 100.0,
                6,
            )
            calendar_days = (series.index.max() - series.index.min()).days
            if calendar_days > 0:
                cagr = (last_value / first_value) ** (365.25 / calendar_days) - 1.0
                info["cagr_pct"] = _round(cagr * 100.0, 6)
        if ticker_spec.excluded:
            info["status"] = "excluded"
            info["reason"] = "Excluded by you."
            continue
        if len(series) == 1:
            warnings.append(
                f"{ticker}: only one valid price observation in the selected window."
            )

        if raw_weights.get(ticker, 0.0) <= 0:
            info["status"] = "zero_weight"
            info["reason"] = "Weight is zero, so it has no effect on the basket."
            warnings.append(f"{ticker}: weight is zero, so it is not included in the basket.")
            continue

        diffs = series.index.to_series().diff()
        if len(diffs) > 1:
            max_gap = diffs.max()
            if pd.notna(max_gap) and max_gap.days > 10:
                gap_end = diffs.idxmax()
                gap_start = gap_end - max_gap
                warnings.append(
                    f"{ticker}: {max_gap.days}-day gap in prices between "
                    f"{gap_start.date().isoformat()} and {gap_end.date().isoformat()}; "
                    "prices were carried forward."
                )

        series_by_ticker[ticker] = series
        info["status"] = "candidate"

    if not series_by_ticker:
        raise ComputationError(
            "None of the basket's tickers have usable adjusted-close prices in the "
            "selected window."
        )

    participant_tickers = list(series_by_ticker)
    index_start = min(series.index.min() for series in series_by_ticker.values())
    # Use the full market calendar from the index start onward. This preserves
    # the requested end even if every constituent eventually stops trading.
    union = window.index[window.index >= index_start]
    if len(union) < 2:
        raise ComputationError(
            "At least two trading days are required to calculate returns. "
            "Choose a wider date range."
        )

    raw_total = sum(raw_weights[ticker] for ticker in participant_tickers)
    if raw_total <= 0:
        raise ComputationError(
            "Custom weights sum to zero after unusable tickers were removed."
        )

    # As-of price matrix plus first-entry and last-available dates. Values are
    # NaN before a constituent enters; after entry, gaps are forward-filled.
    # A last observation before the end of the calendar marks an exit.
    price_arrays: dict[str, np.ndarray] = {}
    entries_by_date: dict[pd.Timestamp, list[str]] = {}
    exits_by_date: dict[pd.Timestamp, list[str]] = {}
    for ticker in participant_tickers:
        series = series_by_ticker[ticker]
        aligned = series.reindex(union).ffill()
        entry_date = series.index.min()
        entry_position = int(union.get_loc(entry_date))
        after_entry = aligned.iloc[entry_position:].to_numpy(dtype="float64")
        if not np.isfinite(after_entry).all() or (after_entry <= 0).any():
            raise ComputationError(
                f"{ticker}: price series contains invalid values in the selected window."
            )
        price_arrays[ticker] = aligned.to_numpy(dtype="float64")
        entries_by_date.setdefault(entry_date, []).append(ticker)
        info = info_by_ticker[ticker]
        info["entry_date"] = entry_date.date().isoformat()
        info["initial_member"] = entry_date == index_start
        last_date = series.index.max()
        if last_date < union[-1]:
            exits_by_date.setdefault(last_date, []).append(ticker)
            info["exit_date"] = last_date.date().isoformat()

    initial_all = list(entries_by_date.get(index_start, []))
    immediate_exits = set(exits_by_date.get(index_start, []))
    initial_tickers = [
        ticker for ticker in initial_all if ticker not in immediate_exits
    ]

    initial_weights = (
        _target_weights(initial_tickers, raw_weights, spec.weighting)
        if initial_tickers
        else {}
    )
    active_tickers = list(initial_tickers)
    units: dict[str, float] = {}
    for ticker in initial_tickers:
        price = float(price_arrays[ticker][0])
        units[ticker] = initial_weights[ticker] / price
        info_by_ticker[ticker]["entry_weight_pct"] = _round(
            initial_weights[ticker] * 100.0, 4
        )

    boundaries = _rebalance_boundaries(
        index_start.date(), union[-1].date(), spec.rebalance
    )
    rebalance_dates = _map_rebalance_dates(union, boundaries)

    index_values = np.empty(len(union), dtype="float64")
    index_values[0] = 1.0
    additions: list[dict[str, Any]] = []
    exits: list[dict[str, Any]] = []

    for position in range(1, len(union)):
        timestamp = union[position]

        # Mark the portfolio to market. With no holdings, the index is held as
        # cash at its last level (no artificial return).
        if active_tickers:
            value = 0.0
            for ticker in active_tickers:
                price = float(price_arrays[ticker][position])
                if not np.isfinite(price) or price <= 0:
                    raise ComputationError(
                        f"{ticker}: no valid price on {timestamp.date().isoformat()}."
                    )
                value += units[ticker] * price
        else:
            value = float(index_values[position - 1])
        if not np.isfinite(value) or value <= 0:
            raise ComputationError("Price data produced invalid basket values.")

        entrants = entries_by_date.get(timestamp, [])
        exiting = exits_by_date.get(timestamp, [])
        if entrants or exiting or timestamp in rebalance_dates:
            preceding = set(active_tickers)

            # Value the departing holdings at their last available close before
            # removing them. Their proceeds stay inside the portfolio.
            for ticker in exiting:
                if ticker not in preceding:
                    continue
                holding_value = units[ticker] * float(price_arrays[ticker][position])
                exit_weight_pct = _round(holding_value / value * 100.0, 4)
                info_by_ticker[ticker]["exit_weight_pct"] = exit_weight_pct
                exits.append(
                    {
                        "ticker": ticker,
                        "date": timestamp.date().isoformat(),
                        "weight_pct": exit_weight_pct,
                    }
                )

            new_active = [ticker for ticker in active_tickers if ticker not in exiting]
            for ticker in entrants:
                if ticker not in exiting and ticker not in new_active:
                    new_active.append(ticker)
            active_tickers = new_active

            if active_tickers:
                target = _target_weights(active_tickers, raw_weights, spec.weighting)
                new_units: dict[str, float] = {}
                for ticker in active_tickers:
                    price = float(price_arrays[ticker][position])
                    if not np.isfinite(price) or price <= 0:
                        raise ComputationError(
                            f"{ticker}: no valid price on {timestamp.date().isoformat()}."
                        )
                    new_units[ticker] = target[ticker] * value / price
                units = new_units
                for ticker in entrants:
                    if ticker not in active_tickers:
                        continue
                    entry_weight_pct = _round(target[ticker] * 100.0, 4)
                    info_by_ticker[ticker]["entry_weight_pct"] = entry_weight_pct
                    additions.append(
                        {
                            "ticker": ticker,
                            "date": timestamp.date().isoformat(),
                            "weight_pct": entry_weight_pct,
                        }
                    )
            else:
                units = {}

        index_values[position] = value

    if not np.isfinite(index_values).all() or index_values[0] <= 0:
        raise ComputationError("Price data produced invalid basket values.")
    index_values = index_values / index_values[0]

    extended_dates = [timestamp.date() for timestamp in union]
    basket_values_extended = index_values
    strategy_run = _apply_strategy(
        basket_values_extended, extended_dates, spec.strategy
    )
    extended_index_values = strategy_run.index_values
    visible_start_pos = next(
        (
            position
            for position, day in enumerate(extended_dates)
            if day >= start_date
        ),
        None,
    )
    if visible_start_pos is None:
        raise ComputationError("No price data is available in the selected date range.")
    dates = extended_dates[visible_start_pos:]
    baseline_date = extended_dates[0]
    has_lookback = visible_start_pos > 0
    index_values = extended_index_values[visible_start_pos:]
    basket_values = basket_values_extended[visible_start_pos:]
    exposures = strategy_run.exposures[visible_start_pos:]
    positions = strategy_run.positions[visible_start_pos:]
    drawdowns = strategy_run.drawdowns[visible_start_pos:]
    drawdown_peaks = strategy_run.drawdown_peaks[visible_start_pos:]
    cash_values = strategy_run.cash_values[visible_start_pos:]
    invested_values = strategy_run.invested_values[visible_start_pos:]
    daily_returns = strategy_run.daily_returns[visible_start_pos:]
    monthly_returns, annual_returns = _period_returns(
        index_values,
        dates,
        frame.index,
        start_date,
        end_date,
        baseline_value=1.0,
    )
    active_at_end = [ticker for ticker in participant_tickers if ticker in active_tickers]
    active_at_end_set = set(active_at_end)

    if additions:
        warnings.append(
            f"Index starts on {index_start.date().isoformat()} with "
            f"{len(initial_tickers)} of {len(participant_tickers)} constituents; "
            "later constituents enter when their first valid price becomes available."
        )
        for addition in additions:
            warnings.append(
                f"{addition['ticker']}: added on {addition['date']} at "
                f"{addition['weight_pct']:.2f}% target weight."
            )

    if exits:
        warnings.append(
            f"{len(exits)} constituent(s) left the index before the end of the period; "
            "their value was reallocated to the remaining holdings."
        )
        for exit_event in exits:
            warnings.append(
                f"{exit_event['ticker']}: left after {exit_event['date']} at "
                f"{exit_event['weight_pct']:.2f}% of the index value."
            )

    if not active_at_end:
        warnings.append(
            "All constituents have left the index; the remaining value is held flat "
            f"through {union[-1].date().isoformat()}."
        )

    if len(participant_tickers) == 1:
        warnings.append(
            "Single-stock basket: returns reflect one stock, not a diversified basket."
        )

    if strategy_run.strategy_id != DEFAULT_STRATEGY:
        if has_lookback:
            timing_note = (
                f"returns are measured from the {baseline_date.isoformat()} close "
                "so the first selected date's return is included."
            )
        else:
            timing_note = (
                "the first date is the initial allocation and does not have a prior "
                "close in the window."
            )
        warnings.append(
            f"Strategy: {strategy_run.strategy_name}. Exposure is decided from each "
            f"completed basket return and applied from the next trading day; {timing_note}"
        )

    # Final target weights are computed only across holdings still active at the
    # end. Exited constituents have zero weight after their proceeds are
    # reallocated.
    final_weights = (
        _target_weights(active_at_end, raw_weights, spec.weighting)
        if active_at_end
        else {}
    )
    for ticker in participant_tickers:
        info = info_by_ticker[ticker]
        info["active_at_end"] = ticker in active_at_end_set
        if ticker in active_at_end_set:
            info["status"] = "included"
            info["reason"] = None
            info["weight"] = _round(final_weights[ticker], 8)
            info["weight_pct"] = _round(final_weights[ticker] * 100.0, 4)
        else:
            info["status"] = "exited"
            info["reason"] = (
                f"No prices after {info['exit_date']}; removed from the index."
                if info["exit_date"]
                else "No longer active at the end of the period."
            )
            info["weight"] = 0.0
            info["weight_pct"] = 0.0

    if spec.weighting == "custom" and abs(raw_total - 1.0) > 1e-9:
        warnings.append(
            f"Custom weights normalized: raw total {raw_total:g} was rescaled to 100%."
        )
    expected_data_tickers = [
        ticker_spec
        for ticker_spec in active
        if raw_weights.get(ticker_spec.ticker, 0.0) > 0
    ]
    dropped_count = len(expected_data_tickers) - len(participant_tickers)
    if dropped_count > 0:
        warnings.append(
            f"Target weights are re-normalized across {len(participant_tickers)} "
            f"usable constituent(s); {dropped_count} active ticker(s) had no usable prices."
        )

    total_return = index_values[-1] / 1.0 - 1.0
    basket_total_return = basket_values[-1] / 1.0 - 1.0
    calendar_days = (dates[-1] - baseline_date).days
    cagr: float | None = None
    if calendar_days > 0:
        cagr = float(index_values[-1] ** (365.25 / calendar_days) - 1.0)

    trough_visible_index = int(np.argmin(drawdowns))
    trough_extended_index = visible_start_pos + trough_visible_index
    peak_extended_index = int(
        np.argmax(extended_index_values[: trough_extended_index + 1])
    )
    max_drawdown = float(drawdowns[trough_visible_index])

    if has_lookback:
        invested_intervals = positions
        return_intervals = len(dates)
    else:
        invested_intervals = positions[1:] if len(positions) > 1 else np.array([])
        return_intervals = max(0, len(dates) - 1)
    days_invested = (
        int(np.count_nonzero(invested_intervals > 1e-12))
        if len(invested_intervals)
        else 0
    )
    pct_time_invested = (
        days_invested / return_intervals * 100.0 if return_intervals else 0.0
    )
    average_exposure = (
        float(np.mean(invested_intervals)) if len(invested_intervals) else 0.0
    )
    cash_days = max(0, return_intervals - days_invested)

    metrics = {
        "start_date": dates[0].isoformat(),
        "end_date": dates[-1].isoformat(),
        "baseline_date": baseline_date.isoformat(),
        "has_lookback": has_lookback,
        "total_return_pct": _round(total_return * 100.0),
        "cagr_pct": None if cagr is None else _round(cagr * 100.0),
        "max_drawdown_pct": _round(max_drawdown * 100.0),
        "max_drawdown_peak_date": extended_dates[peak_extended_index].isoformat(),
        "max_drawdown_trough_date": dates[trough_visible_index].isoformat(),
        "trading_days": len(dates),
        "return_intervals": return_intervals,
        "calendar_days": calendar_days,
        "final_growth_of_10000": _round(index_values[-1] * 10_000.0, 2),
        "strategy_id": strategy_run.strategy_id,
        "strategy_name": strategy_run.strategy_name,
        "starting_value": 10_000.0,
        "ending_value": _round(index_values[-1] * 10_000.0, 2),
        "basket_total_return_pct": _round(basket_total_return * 100.0),
        "trade_count": len(strategy_run.trades),
        "strategy_trade_count": max(
            0,
            len(strategy_run.trades)
            - (
                1
                if strategy_run.trades
                and strategy_run.trades[0]["reason"] == "initial allocation"
                else 0
            ),
        ),
        "days_invested": days_invested,
        "pct_time_invested": _round(pct_time_invested, 4),
        "cash_days": cash_days,
        "average_exposure_pct": _round(average_exposure * 100.0, 4),
        "current_exposure_pct": _round(strategy_run.current_exposure * 100.0, 4),
        "final_cash_value": strategy_run.final_cash_value,
        "final_invested_value": strategy_run.final_invested_value,
    }

    excluded_by_user = sum(1 for t in requested if t.excluded)
    missing_data = sum(1 for info in constituents if info["status"] == "no_data")
    zero_weight = sum(1 for info in constituents if info["status"] == "zero_weight")
    weight_summary = {
        "mode": spec.weighting,
        "rebalance": spec.rebalance,
        "rebalance_label": REBALANCE_LABELS[spec.rebalance],
        "strategy": strategy_run.strategy_id,
        "strategy_name": strategy_run.strategy_name,
        "raw_total": _round(raw_total),
        "normalized_total": 1.0,
        "included_count": len(participant_tickers),
        "active_requested_count": len(active),
        "requested_count": len(requested),
        "excluded_by_user_count": excluded_by_user,
        "missing_data_count": missing_data,
        "zero_weight_count": zero_weight,
        "equal_weight_pct": (
            _round(100.0 / len(active_at_end), 4)
            if spec.weighting == "equal" and active_at_end
            else None
        ),
        "initial_constituent_count": len(initial_tickers),
        "added_constituent_count": len(additions),
        "exited_constituent_count": len(participant_tickers) - len(active_at_end),
        "active_at_end_count": len(active_at_end),
        "rebalance_count": len(rebalance_dates),
    }

    return BasketResult(
        id=spec.id,
        name=spec.name,
        color=spec.color,
        weighting=spec.weighting,
        rebalance=spec.rebalance,
        strategy=strategy_run.strategy_id,
        strategy_name=strategy_run.strategy_name,
        dates=dates,
        index_values=index_values,
        basket_index_values=basket_values,
        display_values=_display_values(index_values, mode),
        exposures=exposures,
        positions=positions,
        drawdowns=drawdowns,
        drawdown_peaks=drawdown_peaks,
        cash_values=cash_values,
        invested_values=invested_values,
        daily_returns=daily_returns,
        trades=strategy_run.trades,
        monthly_returns=monthly_returns,
        annual_returns=annual_returns,
        metrics=metrics,
        warnings=_dedupe(warnings),
        constituents=constituents,
        weight_summary=weight_summary,
        additions=additions,
        exits=exits,
    )


def _price_strategy_return(
    total_result: BasketResult, price_result: BasketResult
) -> float | None:
    """Apply the total-return strategy exposures to the price-only basket."""
    if total_result.dates != price_result.dates:
        return None
    if bool(total_result.metrics.get("has_lookback")) != bool(
        price_result.metrics.get("has_lookback")
    ):
        return None
    if not total_result.dates:
        return None
    positions = total_result.positions
    price_basket = price_result.basket_index_values
    if len(positions) != len(price_basket) or len(price_basket) != len(total_result.dates):
        return None

    index = 1.0
    start = 1
    if total_result.metrics.get("has_lookback"):
        if price_basket[0] <= 0:
            return None
        index *= 1.0 + float(positions[0]) * (float(price_basket[0]) - 1.0)
    for position in range(start, len(price_basket)):
        if price_basket[position - 1] <= 0 or price_basket[position] <= 0:
            return None
        interval_return = (
            float(price_basket[position]) / float(price_basket[position - 1]) - 1.0
        )
        index *= 1.0 + float(positions[position]) * interval_return
        if not np.isfinite(index) or index <= 0:
            return None
    return index - 1.0


def compute_basket(
    prices: pd.DataFrame,
    spec: BasketSpec,
    start: date | datetime | str,
    end: date | datetime | str,
    names: Mapping[str, str] | None = None,
    mode: str = "pct",
    price_prices: pd.DataFrame | None = None,
) -> BasketResult:
    """Compute a basket plus an optional price-only return metric."""
    result = _compute_basket_single(prices, spec, start, end, names, mode)
    price_return: float | None = None
    if price_prices is not None:
        try:
            price_result = _compute_basket_single(
                price_prices, spec, start, end, names, mode
            )
        except ComputationError:
            price_result = None
        if price_result is not None:
            price_return = _price_strategy_return(result, price_result)
    result.metrics["price_return_pct"] = (
        None if price_return is None else _round(price_return * 100.0)
    )
    return result


# ----------------------------------------------------------------------
# Multiple baskets
# ----------------------------------------------------------------------
def compare_baskets(
    prices: pd.DataFrame,
    specs: Sequence[BasketSpec],
    start: date | datetime | str,
    end: date | datetime | str,
    mode: str = "pct",
    names: Mapping[str, str] | None = None,
    price_prices: pd.DataFrame | None = None,
) -> dict[str, Any]:
    """Compute all baskets over one requested window and align their series."""
    _validate_mode(mode)
    if not specs:
        raise ComputationError("Select at least one basket to compare.")

    frame = _prepare_prices(prices)
    if frame.empty:
        raise ComputationError("The price dataset is empty.")
    dataset_start = frame.index.min().date()
    dataset_end = frame.index.max().date()

    requested_start = _coerce_date(start)
    requested_end = _coerce_date(end)
    if requested_start > requested_end:
        raise ComputationError("Start date must be before end date.")
    if requested_start == requested_end:
        raise ComputationError(
            "Start date must be before end date. Choose a wider date range."
        )
    if requested_end < dataset_start or requested_start > dataset_end:
        raise ComputationError(
            f"Selected range is outside the dataset coverage "
            f"({dataset_start.isoformat()} to {dataset_end.isoformat()})."
        )

    warnings: list[str] = []
    effective_start = requested_start
    effective_end = requested_end
    if requested_start < dataset_start:
        effective_start = dataset_start
        warnings.append(
            f"Start date adjusted to the dataset's first available date "
            f"({dataset_start.isoformat()})."
        )
    if requested_end > dataset_end:
        effective_end = dataset_end
        warnings.append(
            f"End date adjusted to the dataset's last available date "
            f"({dataset_end.isoformat()})."
        )
    if effective_start >= effective_end:
        raise ComputationError(
            "The selected range does not contain at least two trading days."
        )

    results: list[BasketResult] = []
    errors: list[dict[str, str]] = []
    used_ids: set[str] = set()
    prior_window_dates = frame.index[frame.index < pd.Timestamp(effective_start)]
    baseline_date = (
        prior_window_dates[-1].date() if len(prior_window_dates) else None
    )
    for spec in specs:
        # The same basket can be compared under several strategies. Keep each
        # series independently addressable in the UI even when the caller sends
        # the same basket id more than once.
        if spec.id in used_ids:
            candidate = f"{spec.id}::{spec.strategy}"
            counter = 2
            while candidate in used_ids:
                candidate = f"{spec.id}::{spec.strategy}-{counter}"
                counter += 1
            try:
                strategy_suffix = get_strategy(spec.strategy).short_name
            except StrategyError:
                strategy_suffix = str(spec.strategy)
            spec = replace(
                spec,
                id=candidate,
                name=f"{spec.name} · {strategy_suffix}"[:80],
            )
        used_ids.add(spec.id)
        try:
            results.append(
                compute_basket(
                    frame,
                    spec,
                    effective_start,
                    effective_end,
                    names,
                    mode,
                    price_prices=price_prices,
                )
            )
        except ComputationError as exc:
            errors.append({"id": spec.id, "name": spec.name, "message": str(exc)})

    all_dates_set: set[date] = set()
    for result in results:
        all_dates_set.update(result.dates)
    all_dates = sorted(all_dates_set)
    date_positions = {day: index for index, day in enumerate(all_dates)}

    series: list[dict[str, Any]] = []
    for result in results:
        aligned: list[float | None] = [None] * len(all_dates)
        for day, value in zip(result.dates, result.display_values):
            aligned[date_positions[day]] = _round(value)

        def aligned_values(values: Iterable[float], digits: int = 6) -> list[float | None]:
            output: list[float | None] = [None] * len(all_dates)
            for day, value in zip(result.dates, values):
                output[date_positions[day]] = _round(value, digits)
            return output

        series.append(
            {
                "id": result.id,
                "name": result.name,
                "color": result.color,
                "weighting": result.weighting,
                "rebalance": result.rebalance,
                "strategy": result.strategy,
                "strategy_name": result.strategy_name,
                "values": aligned,
                "exposures": aligned_values(result.exposures),
                "positions": aligned_values(result.positions),
                "drawdowns": aligned_values(result.drawdowns),
                "drawdown_peaks": aligned_values(
                    (float(value) * 10_000.0 for value in result.drawdown_peaks), 2
                ),
                "portfolio_values": aligned_values(
                    (float(value) * 10_000.0 for value in result.index_values), 2
                ),
                "cash_values": aligned_values(
                    (float(value) * 10_000.0 for value in result.cash_values), 2
                ),
                "invested_values": aligned_values(
                    (float(value) * 10_000.0 for value in result.invested_values), 2
                ),
                "daily_returns": aligned_values(result.daily_returns),
                "trades": result.trades,
                "monthly_returns": result.monthly_returns,
                "annual_returns": result.annual_returns,
                "metrics": result.metrics,
                "warnings": result.warnings,
                "constituents": result.constituents,
                "weight_summary": result.weight_summary,
                "additions": result.additions,
                "exits": result.exits,
            }
        )

    return {
        "mode": mode,
        "mode_label": MODE_LABELS[mode],
        "dates": [day.isoformat() for day in all_dates],
        "range": {
            "requested_start": requested_start.isoformat(),
            "requested_end": requested_end.isoformat(),
            "window_start": effective_start.isoformat(),
            "window_end": effective_end.isoformat(),
            "baseline_date": baseline_date.isoformat() if baseline_date else None,
            "effective_start": all_dates[0].isoformat() if all_dates else None,
            "effective_end": all_dates[-1].isoformat() if all_dates else None,
            "dataset_start": dataset_start.isoformat(),
            "dataset_end": dataset_end.isoformat(),
            "trading_days": len(all_dates),
        },
        "warnings": warnings,
        "series": series,
        "errors": errors,
        "disclaimer": DISCLAIMER,
    }

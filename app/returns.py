"""Basket return calculation engine.

Conventions
-----------
* Prices are split/dividend-adjusted closes (``adj_close``).
* A basket is a buy-and-hold portfolio of its usable constituents. Each
  constituent is normalized to 1.0 on the basket's effective start date and
  weighted according to the basket's weighting mode.
* Missing constituent prices are carried forward from their last observation.
  Constituents without usable prices are excluded explicitly and the
  remaining weights are re-normalized.
* A basket's effective start is the latest first-available price date among its
  constituents. This avoids look-ahead/short-history bias when a recently
  listed stock is added to a basket.
* Output values are either percentage return (starts at 0%), growth of
  $10,000, or a base-100 index. All are dataset-derived, not official indices.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Iterable, Mapping, Sequence

import numpy as np
import pandas as pd

WEIGHTING_MODES = ("equal", "custom")
MODE_LABELS = {
    "pct": "% return",
    "growth_10k": "Growth of $10,000",
    "base_100": "Base 100",
}
DISCLAIMER = (
    "Dataset-derived basket returns computed from split/dividend-adjusted "
    "closes (adj_close) in stocks.sqlite. These are not official benchmark indices."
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


@dataclass
class BasketResult:
    id: str
    name: str
    color: str
    weighting: str
    dates: list[date]
    index_values: np.ndarray
    display_values: np.ndarray
    metrics: dict[str, Any]
    warnings: list[str]
    constituents: list[dict[str, Any]]
    weight_summary: dict[str, Any]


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


# ----------------------------------------------------------------------
# Single basket
# ----------------------------------------------------------------------
def compute_basket(
    prices: pd.DataFrame,
    spec: BasketSpec,
    start: date | datetime | str,
    end: date | datetime | str,
    names: Mapping[str, str] | None = None,
    mode: str = "pct",
) -> BasketResult:
    """Compute one basket's daily index series and summary metrics.

    Raises :class:`ComputationError` with a user-facing message when the basket
    cannot be computed (empty basket, no data, invalid range, ...).
    """
    _validate_mode(mode)
    if spec.weighting not in WEIGHTING_MODES:
        raise ComputationError(f"Unknown weighting mode: {spec.weighting!r}.")
    start_date = _coerce_date(start)
    end_date = _coerce_date(end)
    if start_date > end_date:
        raise ComputationError("Start date must be before end date.")
    if start_date == end_date:
        raise ComputationError("Start date must be before end date.")

    names = names or {}
    frame = _prepare_prices(prices)
    window = frame.loc[
        (frame.index >= pd.Timestamp(start_date)) & (frame.index <= pd.Timestamp(end_date))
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
            "status": "included",
            "reason": None,
            "first_date": None,
            "last_date": None,
            "observations": 0,
        }
        constituents.append(info)
        info_by_ticker[ticker] = info

        if ticker_spec.excluded:
            info["status"] = "excluded"
            info["reason"] = "Excluded by you."
            continue
        if ticker not in window.columns:
            info["status"] = "no_data"
            info["reason"] = "Ticker is not present in the price dataset."
            warnings.append(f"{ticker}: not present in the price dataset; excluded from the basket.")
            continue

        series = window[ticker].dropna()
        series = series[series > 0]
        if series.empty:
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

    basket_start = max(series.index.min() for series in series_by_ticker.values())

    # Drop candidates that have no prices at/after the effective basket start.
    effective_tickers: list[str] = []
    for ticker in list(series_by_ticker):
        series = series_by_ticker[ticker]
        if series.index.max() < basket_start:
            info = info_by_ticker[ticker]
            info["status"] = "no_data"
            info["reason"] = (
                f"No prices on or after the effective start {basket_start.date().isoformat()}."
            )
            warnings.append(
                f"{ticker}: no prices on or after the effective start "
                f"{basket_start.date().isoformat()}; excluded from the basket."
            )
            continue
        effective_tickers.append(ticker)

    if not effective_tickers:
        raise ComputationError(
            "None of the basket's tickers have prices at or after the effective basket "
            "start date."
        )

    first_window_day = window.index.min()
    late_tickers = [
        ticker
        for ticker in effective_tickers
        if series_by_ticker[ticker].index.min() > first_window_day
    ]
    if basket_start > first_window_day and late_tickers:
        verb = "has" if len(late_tickers) == 1 else "have"
        warnings.append(
            f"Effective start moved to {basket_start.date().isoformat()} because "
            f"{', '.join(late_tickers)} {verb} no earlier prices in this window."
        )

    # Daily date universe: union of usable observations on/after basket start.
    union_set: set[pd.Timestamp] = set()
    for ticker in effective_tickers:
        series = series_by_ticker[ticker]
        union_set.update(series.index[series.index >= basket_start])
    union = pd.DatetimeIndex(sorted(union_set))
    if len(union) < 2:
        raise ComputationError(
            "At least two trading days are required to calculate returns. "
            "Choose a wider date range."
        )

    raw_total = sum(raw_weights[ticker] for ticker in effective_tickers)
    if raw_total <= 0:
        raise ComputationError(
            "Custom weights sum to zero after unusable tickers were removed."
        )
    weights = {ticker: raw_weights[ticker] / raw_total for ticker in effective_tickers}

    if spec.weighting == "custom" and abs(raw_total - 1.0) > 1e-9:
        warnings.append(
            f"Custom weights normalized: raw total {raw_total:g} was rescaled to 100%."
        )
    dropped_count = len(active) - len(effective_tickers)
    if spec.weighting == "equal" and dropped_count > 0:
        warnings.append(
            f"Equal weights re-normalized across {len(effective_tickers)} usable "
            f"constituent(s); {dropped_count} active ticker(s) could not be used."
        )

    # Build forward-filled price relatives. The full window calendar (rather than
    # just the union) lets a constituent's last pre-start price seed the fill.
    calendar = window.index
    relative_columns: dict[str, pd.Series] = {}
    for ticker in list(effective_tickers):
        series = series_by_ticker[ticker]
        asof = series.reindex(calendar).ffill()
        norm = asof.loc[basket_start]
        if pd.isna(norm) or not np.isfinite(norm) or norm <= 0:
            info = info_by_ticker[ticker]
            info["status"] = "no_data"
            info["reason"] = "Could not determine a valid price at the effective start."
            warnings.append(
                f"{ticker}: no valid price at the effective start; excluded from the basket."
            )
            effective_tickers.remove(ticker)
            continue
        relative = asof / float(norm)
        relative = relative.reindex(union)
        if relative.isna().any() or not np.isfinite(relative.to_numpy()).all():
            info = info_by_ticker[ticker]
            info["status"] = "no_data"
            info["reason"] = "Price series contains gaps that could not be filled."
            warnings.append(
                f"{ticker}: price series contains unfillable gaps; excluded from the basket."
            )
            effective_tickers.remove(ticker)
            continue
        relative_columns[ticker] = relative

    if not relative_columns:
        raise ComputationError(
            "None of the basket's tickers have a usable price series in this window."
        )

    raw_total = sum(raw_weights[ticker] for ticker in effective_tickers)
    weights = {ticker: raw_weights[ticker] / raw_total for ticker in effective_tickers}

    relatives = pd.DataFrame(relative_columns, index=union)
    weighted = relatives.mul(pd.Series(weights, dtype="float64"), axis=1)
    index_series = weighted.sum(axis=1).astype("float64")
    index_values = index_series.to_numpy(dtype="float64")
    if not np.isfinite(index_values).all() or index_values[0] <= 0:
        raise ComputationError("Price data produced invalid basket values.")
    # Guarantee an exact 1.0 base (floating point drift from weighted sums).
    index_values = index_values / index_values[0]

    dates = [timestamp.date() for timestamp in union]

    # Warn if a constituent's last price had to be carried forward materially.
    for ticker in effective_tickers:
        last_date = series_by_ticker[ticker].index.max()
        gap_days = (union[-1] - last_date).days
        if gap_days > 5:
            warnings.append(
                f"{ticker}: no prices after {last_date.date().isoformat()}; "
                "its last price was carried forward."
            )

    if len(effective_tickers) == 1:
        warnings.append(
            "Single-stock basket: returns reflect one stock, not a diversified basket."
        )

    # Finalize constituent statuses / normalized weights.
    for ticker in effective_tickers:
        info = info_by_ticker[ticker]
        info["status"] = "included"
        info["reason"] = None
        info["weight"] = _round(weights[ticker], 8)
        info["weight_pct"] = _round(weights[ticker] * 100.0, 4)

    total_return = index_values[-1] / index_values[0] - 1.0
    calendar_days = (dates[-1] - dates[0]).days
    cagr: float | None = None
    if calendar_days > 0:
        cagr = float(index_values[-1] ** (365.25 / calendar_days) - 1.0)

    running_max = np.maximum.accumulate(index_values)
    drawdowns = index_values / running_max - 1.0
    trough_index = int(np.argmin(drawdowns))
    peak_index = int(np.argmax(index_values[: trough_index + 1]))
    max_drawdown = float(drawdowns[trough_index])

    metrics = {
        "start_date": dates[0].isoformat(),
        "end_date": dates[-1].isoformat(),
        "total_return_pct": _round(total_return * 100.0),
        "cagr_pct": None if cagr is None else _round(cagr * 100.0),
        "max_drawdown_pct": _round(max_drawdown * 100.0),
        "max_drawdown_peak_date": dates[peak_index].isoformat(),
        "max_drawdown_trough_date": dates[trough_index].isoformat(),
        "trading_days": len(dates),
        "calendar_days": calendar_days,
        "final_growth_of_10000": _round(index_values[-1] * 10_000.0, 2),
    }

    excluded_by_user = sum(1 for t in requested if t.excluded)
    missing_data = sum(
        1 for info in constituents if info["status"] == "no_data"
    )
    zero_weight = sum(
        1 for info in constituents if info["status"] == "zero_weight"
    )
    weight_summary = {
        "mode": spec.weighting,
        "raw_total": _round(raw_total),
        "normalized_total": 1.0,
        "included_count": len(effective_tickers),
        "active_requested_count": len(active),
        "requested_count": len(requested),
        "excluded_by_user_count": excluded_by_user,
        "missing_data_count": missing_data,
        "zero_weight_count": zero_weight,
        "equal_weight_pct": (
            _round(100.0 / len(effective_tickers), 4)
            if spec.weighting == "equal"
            else None
        ),
    }

    return BasketResult(
        id=spec.id,
        name=spec.name,
        color=spec.color,
        weighting=spec.weighting,
        dates=dates,
        index_values=index_values,
        display_values=_display_values(index_values, mode),
        metrics=metrics,
        warnings=_dedupe(warnings),
        constituents=constituents,
        weight_summary=weight_summary,
    )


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
    for spec in specs:
        try:
            results.append(
                compute_basket(frame, spec, effective_start, effective_end, names, mode)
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
        series.append(
            {
                "id": result.id,
                "name": result.name,
                "color": result.color,
                "weighting": result.weighting,
                "values": aligned,
                "metrics": result.metrics,
                "warnings": result.warnings,
                "constituents": result.constituents,
                "weight_summary": result.weight_summary,
            }
        )

    return {
        "mode": mode,
        "mode_label": MODE_LABELS[mode],
        "dates": [day.isoformat() for day in all_dates],
        "range": {
            "requested_start": requested_start.isoformat(),
            "requested_end": requested_end.isoformat(),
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


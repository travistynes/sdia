"""Pluggable investment strategies.

A strategy answers one question: *how much of the portfolio should be exposed to
the basket after this trading day's close?* It does not calculate prices, basket
weights, portfolio values, or returns; those belong to
:mod:`app.returns`. Keeping the decision boundary this narrow lets new rules be
added without touching the index/performance engine.

Timing convention
-----------------
A signal is evaluated from the basket return completed at day D's close. The
resulting position is applied from D's close onward, so the portfolio earns the
return from D to D+1 only when it was already invested going into that interval.
This is the standard one-day execution delay that avoids look-ahead bias.

Exposure is a fraction from 0.0 to 1.0. The interface deliberately allows
fractional exposure; the two initial strategies only use 0% or 100%.
"""

from __future__ import annotations

import math
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date
from typing import Any, ClassVar, Mapping

DEFAULT_STRATEGY = "buy_and_hold"


class StrategyError(ValueError):
    """Unknown strategy or an invalid exposure request."""


@dataclass(frozen=True)
class BasketMarketData:
    """Basket-level history a strategy may inspect at a decision point.

    ``basket_returns[i]`` is the completed return from ``dates[i - 1]`` to
    ``dates[i]``. The first entry is ``0.0`` because the selected window starts
    at the first available close and has no previous close inside the window.
    Strategies must only inspect history through ``current_date``; the engine
    never exposes later observations in a decision.

    Values are read-only views of the underlying basket, i.e. the basket as it
    would look if it were always 100% invested. The strategy decides exposure
    around that series; it never changes the basket's constituents or weights.
    Basket values are normalized so the first observation is 1.0.
    """

    dates: tuple[date, ...]
    basket_values: tuple[float, ...]
    basket_returns: tuple[float, ...]
    _positions: Mapping[date, int] = field(
        init=False, repr=False, compare=False, default_factory=dict
    )

    def __post_init__(self) -> None:
        if not (
            len(self.dates) == len(self.basket_values) == len(self.basket_returns)
        ):
            raise ValueError("Basket market data arrays must have the same length.")
        object.__setattr__(
            self,
            "_positions",
            {day: index for index, day in enumerate(self.dates)},
        )

    def position(self, current_date: date) -> int:
        try:
            return self._positions[current_date]
        except KeyError as exc:
            raise StrategyError(
                f"Strategy asked for market data on unobserved date "
                f"{current_date.isoformat()}."
            ) from exc

    def return_on(self, current_date: date) -> float:
        """Completed basket return for ``current_date`` (0.0 on the first day)."""
        return self.basket_returns[self.position(current_date)]

    def value_on(self, current_date: date) -> float:
        """Basket index value at ``current_date`` (1.0 on the first day)."""
        return self.basket_values[self.position(current_date)]

    def returns_through(self, current_date: date) -> tuple[float, ...]:
        """Returns up to and including ``current_date`` only."""
        return self.basket_returns[: self.position(current_date) + 1]

    def values_through(self, current_date: date) -> tuple[float, ...]:
        """Basket values up to and including ``current_date`` only."""
        return self.basket_values[: self.position(current_date) + 1]

    def as_of(self, current_date: date) -> "BasketMarketData":
        """Return a view containing only observations through ``current_date``.

        The engine passes this view to a strategy, so a strategy cannot read
        future prices even by accident.
        """
        position = self.position(current_date)
        return BasketMarketData(
            dates=self.dates[: position + 1],
            basket_values=self.basket_values[: position + 1],
            basket_returns=self.basket_returns[: position + 1],
        )


@dataclass
class StrategyState:
    """Mutable state passed to a strategy on each decision.

    ``exposure`` is the position that was in force *before* the current
    decision. Strategies that do not need state can ignore this object. A
    stateful strategy may keep additional information in ``metadata``.
    ``portfolio_value`` is normalized so the starting portfolio is 1.0.
    """

    exposure: float = 1.0
    portfolio_value: float = 1.0
    last_date: date | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


class InvestmentStrategy(ABC):
    """Base class for all investment strategies.

    Instances are process-wide singletons. Keep any per-run memory in the
    :class:`StrategyState` passed to :meth:`calculate_exposure`.
    """

    id: ClassVar[str]
    name: ClassVar[str]
    short_name: ClassVar[str]
    description: ClassVar[str]

    def initial_exposure(self) -> float:
        """Exposure held at the first close, before any signal exists."""
        return 1.0

    @abstractmethod
    def calculate_exposure(
        self,
        market_data: BasketMarketData,
        current_date: date,
        state: StrategyState,
    ) -> float:
        """Return the target exposure after ``current_date``'s close.

        The returned value must be a finite fraction between 0.0 and 1.0.
        ``market_data`` contains history only through ``current_date``.
        """


class BuyAndHoldStrategy(InvestmentStrategy):
    """Stay fully invested for the whole window."""

    id = "buy_and_hold"
    name = "Buy and Hold"
    short_name = "Buy & Hold"
    description = (
        "Invest 100% at the start of the window and stay invested. Constituent "
        "entries, exits, and periodic rebalances still adjust the underlying "
        "basket, but the strategy never sells because of daily price moves."
    )

    def calculate_exposure(
        self,
        market_data: BasketMarketData,
        current_date: date,
        state: StrategyState,
    ) -> float:
        return 1.0


class DailyMomentumStrategy(InvestmentStrategy):
    """Long the basket after an up day, cash after a down day."""

    id = "daily_momentum"
    name = "Daily Momentum (Long/Cash)"
    short_name = "Daily Momentum"
    description = (
        "Start invested. After each close, stay invested when the basket rose, "
        "move fully to cash when it fell, and hold the previous position when "
        "the return was exactly zero. The new position starts at the next close, "
        "so no same-day signal is traded on that day's close."
    )

    def calculate_exposure(
        self,
        market_data: BasketMarketData,
        current_date: date,
        state: StrategyState,
    ) -> float:
        day_return = market_data.return_on(current_date)
        if day_return > 0.0:
            return 1.0
        if day_return < 0.0:
            return 0.0
        # Exactly flat: maintain the position that was already in force.
        return state.exposure


_STRATEGIES: tuple[InvestmentStrategy, ...] = (
    BuyAndHoldStrategy(),
    DailyMomentumStrategy(),
)
_REGISTRY: dict[str, InvestmentStrategy] = {
    strategy.id: strategy for strategy in _STRATEGIES
}
STRATEGY_IDS = frozenset(_REGISTRY)


def get_strategy(strategy_id: str | None) -> InvestmentStrategy:
    """Resolve a stable strategy ID, falling back only for ``None``."""
    resolved = DEFAULT_STRATEGY if strategy_id is None else str(strategy_id)
    try:
        return _REGISTRY[resolved]
    except KeyError as exc:
        choices = ", ".join(sorted(_REGISTRY))
        raise StrategyError(
            f"Unknown investment strategy {resolved!r}. Choose one of: {choices}."
        ) from exc


def strategy_catalog() -> list[dict[str, Any]]:
    """Serializable strategy metadata for the API and UI."""
    return [
        {
            "id": strategy.id,
            "name": strategy.name,
            "short_name": strategy.short_name,
            "description": strategy.description,
            "initial_exposure": strategy.initial_exposure(),
        }
        for strategy in _STRATEGIES
    ]


def coerce_exposure(strategy: InvestmentStrategy, value: Any) -> float:
    """Validate a strategy's requested exposure, converting to ``float``."""
    try:
        exposure = float(value)
    except (TypeError, ValueError) as exc:
        raise StrategyError(
            f"{strategy.name} returned a non-numeric exposure: {value!r}."
        ) from exc
    if not math.isfinite(exposure):
        raise StrategyError(f"{strategy.name} returned a non-finite exposure.")
    if exposure < 0.0 or exposure > 1.0:
        raise StrategyError(
            f"{strategy.name} returned exposure {exposure:g}; expected a value "
            "between 0 and 1."
        )
    return exposure


__all__ = [
    "DEFAULT_STRATEGY",
    "STRATEGY_IDS",
    "BasketMarketData",
    "BuyAndHoldStrategy",
    "DailyMomentumStrategy",
    "InvestmentStrategy",
    "StrategyError",
    "StrategyState",
    "coerce_exposure",
    "get_strategy",
    "strategy_catalog",
]

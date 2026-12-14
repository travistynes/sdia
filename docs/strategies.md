# Investment strategies

Basket Lab separates three concepts:

1. **Index/basket construction** (`app/returns.py`, ticker/weight/rebalance
   inputs): which stocks are in the basket, how they are weighted, when they
   enter or exit, and when the basket is rebalanced.
2. **Investment strategy** (`app/strategies.py`): how much of the portfolio is
   exposed to the basket after each close. A strategy never changes constituents,
   weights, prices, or basket returns.
3. **Performance engine** (`app/returns.py`): applies exposure to the
   strategy-independent basket return series, tracks cash and invested balances,
   and calculates portfolio values, returns, trades, and metrics.

Each saved basket stores a `strategy` ID. The default is `buy_and_hold`, so older
basket files continue to work without migration. To compare one basket under both
strategies, duplicate it and change the copy's strategy.

In the dashboard, the strategy can be changed in the basket editor or directly
from the **Metrics detail** table; the latter updates the saved basket through
`PATCH /api/baskets/{id}/strategy` and recalculates the chart.

## Interface

`app/strategies.py` defines `InvestmentStrategy`:

```python
class InvestmentStrategy(ABC):
    id: ClassVar[str]
    name: ClassVar[str]
    short_name: ClassVar[str]
    description: ClassVar[str]

    def initial_exposure(self) -> float:
        return 1.0

    @abstractmethod
    def calculate_exposure(
        self,
        market_data: BasketMarketData,
        current_date: date,
        state: StrategyState,
    ) -> float:
        ...
```

- `BasketMarketData` exposes only history through `current_date`: basket values,
  completed basket returns, and helpers such as `return_on(date)` and
  `returns_through(date)`.
- `state.exposure` is the position that was in force before the current decision;
  stateful strategies may also use `state.metadata`.
- Strategy instances are shared and stateless. Keep per-run memory in the
  `StrategyState` passed to `calculate_exposure`, not on the strategy object.
- The return value is the desired exposure after the close: a finite fraction
  from `0.0` to `1.0`. The engine validates it.
- Strategies return exposure only. They do not calculate prices, index values,
  portfolio values, or returns.

## Timing convention

A signal is evaluated from the basket return completed at day D's close. The
resulting position is applied from that close onward. Therefore the portfolio
earns the D→D+1 return only when it was already invested going into that interval.

```text
close D-1        close D          close D+1
    |                |                |
    | position       | signal from    |
    | from D-1       | D's return     |
    |                |                |
    +---- earn D ----+---- earn D+1 --+
```

For a Daily Momentum sequence:

| Day | Basket return | Position after that close |
| --- | ---: | --- |
| Monday | +2% | Invested |
| Tuesday | -1% | Cash |
| Wednesday | -3% | Cash |
| Thursday | +1% | Invested |
| Friday | +2% | Invested |

The first date in the selected window is the initial allocation. It has no prior
close inside the window, so the first return that can be earned is from the first
date to the second. This is why the strategy starts invested but does not claim a
return for the first observation.

## Initial strategies

### Buy and Hold (`buy_and_hold`)

- Initial exposure: 100%.
- Always requests 100%.
- Never sells because of daily price movements.
- Constituent entries, exits, and periodic rebalances still happen in the
  underlying basket, but they are not strategy trades.

### Daily Momentum (`daily_momentum`)

- Initial exposure: 100%.
- At each close, compare the basket's completed return with the previous close.
- Positive: target 100% exposure.
- Negative: target 0% exposure (all cash).
- Exactly zero: keep the previous position.
- Signals are applied starting with the next interval.

## Portfolio accounting

With no costs, the portfolio value evolves as:

```text
V[t] = V[t-1] * (1 + exposure[t-1] * basket_return[t])
```

When exposure is 1, the entire portfolio is invested. When it is 0, the entire
portfolio is cash and earns no return. Fractional exposure is supported by the
interface and accounting; the two initial strategies only use 0 or 1.
For fractional exposure the target fraction is applied to the whole portfolio
each interval, i.e. the invested/cash mix is treated as rebalanced to that target
at each close (there are no costs, so the implicit rebalancing is free).
Exposure, cash, and invested balances are end-of-day values after any trade at
that close; the day's return was earned under the previous day's exposure.
The API therefore exposes both `exposures` (the target held from that close into
the next interval) and `positions` (the exposure that was in force *during* the
date). The chart tooltip uses `positions`, so a down day that triggers a sell
still shows **Invested** for that day; the following day shows **Cash**.
Re-entry buys the basket as it exists at that close; it does not force an extra
constituent rebalance. Periodic and constituent-driven rebalances remain on the
basket's configured schedule.

The engine records:

- portfolio values, daily returns, cash values, and invested values;
- current and average exposure;
- trades (including the initial allocation) with action, date, portfolio value,
  trade value, and the triggering basket return;
- days invested and percentage of completed return intervals invested.

Assumptions are deliberately frictionless for now: no transaction costs,
commissions, taxes, slippage, or cash interest, and fractional shares are
permitted. All strategy/portfolio accounting is concentrated in
`_apply_strategy` in `app/returns.py`, so these assumptions can be extended in
one place.

## Adding a strategy

1. Add a subclass of `InvestmentStrategy` in `app/strategies.py` with a stable
   `id`, a human-readable `name`/`short_name`, a `description`, and
   `calculate_exposure`.
2. Add an instance to `_STRATEGIES`.
3. Add tests for its signal sequences and portfolio behavior.
4. The API, UI selector, and strategy catalog pick it up automatically from the
   registry; the performance engine does not need to change.

Potential future examples: moving-average crossover, multi-day momentum,
volatility-based exposure, buy/sell thresholds, and partial-exposure rules.

# Drawdown and monthly-return analytics

Both visualizations are built from the same strategy portfolio-value history used
by the cumulative comparison chart and summary metrics. There is no separate
backtest path.

## Window baseline and price return

- Returns use the close of the trading day immediately before the selected start
  as their baseline. If the selected range starts on January 1, the prior
  trading-day close is December 31, so the first selected trading date's return
  is included.
- The selected calendar window is kept separate from the effective trading
  dates. For example, a calendar window of January 1–December 14 can start on
  January 2 if January 1 is a market holiday.
- Total return uses split/dividend-adjusted closes (`adj_close`). Price return
  uses unadjusted closes and the same basket weights, rebalancing, and strategy
  exposure path, so its difference from total return is dividends.
- `price_return_pct`, `return_intervals`, and the range's `window_start`,
  `window_end`, and `baseline_date` are exposed in the API.

## Drawdown

For each trading date:

```text
running peak = max(portfolio value from the first date through this date)
drawdown = current portfolio value / running peak - 1
```

- The baseline portfolio value—including the prior trading-day close when one
  is available—establishes the initial peak.
- Cash is part of portfolio value, so a strategy that is out of the market does
  not take further investment losses while in cash.
- Drawdown is always `0` or negative.
- The minimum drawdown over the window is the existing `max_drawdown_pct`
  summary metric.
- The drawdown plot shares the same SVG chart as the cumulative comparison lines,
  in a lower region beneath them. Both regions use the same date positions and a
  single shared x-axis at the bottom. The upper region uses a dollar y-axis on
  the left; the lower drawdown region uses a percentage y-axis on the right.
  There is no separate chart frame or repeated x-axis. The shared legend controls
  both regions. Drawdown is shown as colored areas with a zero line, and markers
  identify each series' maximum drawdown trough.
- The tooltip shows the date, portfolio value, running peak, and drawdown for
  every visible series.

API series fields:

- `drawdowns`: daily drawdown fractions (`0.0` to `-1.0`).
- `drawdown_peaks`: running historical peak in dollars.
- `portfolio_values`: the actual portfolio value in dollars.

Missing values before a basket's start date are `null` after alignment across
compared baskets.

## Monthly and annual returns

Monthly returns are aggregated from actual portfolio values, not by averaging
daily returns:

```text
monthlyReturn = ending month value / beginning month value - 1
annualReturn  = ending year value / beginning year value - 1
```

The first month starts at the baseline portfolio value (including the prior
trading-day close when one is available). Every later month starts at the
previous month's ending value. Annual returns use the same chain of beginning
and ending values. This makes monthly returns compound to the overall portfolio
return over the covered period.

- Months with no observations are omitted rather than shown as zero.
- The first/last months and years are marked partial when the selected range does
  not cover the whole calendar period, or when available trading data does not
  cover the first/last available market dates of that period.
- Partial cells show an asterisk in the heatmap and `"partial": true` in the API.
- Monthly cells use a fixed ±5% red-to-green scale; annual cells use a fixed
  ±20% scale. The scales are shared by all baskets so colors mean the same thing
  when switching baskets.

API series fields:

- `monthly_returns`: list of records with `year`, `month`, `return_pct`,
  `start_value`, `end_value`, `partial`, `start_date`, and `end_date`.
- `annual_returns`: list of records with `year`, `return_pct`, `start_value`,
  `end_value`, `partial`, `start_date`, and `end_date`.

The heatmap displays one basket at a time through the **Basket** selector. The
selector lists every compared basket with its strategy, and updates whenever the
comparison is recalculated.

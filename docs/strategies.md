# Buy-and-hold portfolio model

Basket Lab uses a single **buy-and-hold** model. Baskets are always fully
invested; there is no strategy selector in the dashboard and no Daily Momentum
strategy.

## Portfolio construction

1. **Basket construction** (`app/returns.py`): which stocks are in the basket,
   how they are weighted, when they enter or exit, and when the basket is
   rebalanced.
2. **Performance calculation** (`app/returns.py`): the evolving basket index is
   measured from the prior trading-day close, including additions, exits,
   periodic rebalances, and dividend adjustments.

All positions are 100% invested. The engine retains internal exposure and trade
bookkeeping for compatibility with older saved baskets and API fields, but no
alternative exposure path is exposed in the UI.

## Timing and baseline

Returns are measured from the close of the trading day before the selected
start. For example, a YTD window starting January 1 uses the December 31 close,
so the first 2026 trading session's return is included. The selected window and
the effective trading dates are reported separately.

## Legacy data

Older basket files may contain a `strategy` field. Any strategy other than
`buy_and_hold` is normalized to `buy_and_hold` when the basket store is read.
The API continues to return legacy strategy, exposure, trade, and cash fields for
compatibility, but the current UI does not display or expose them.

# Stock Data & Index Analysis

Visualize historical stock market returns across the current S&P 500 companies.
Build and compare custom index baskets.

![SDIA Dashboard](docs/sdia.png)

### Run it

From the project root:

```bash
source .venv/bin/activate
python -m pip install -r app/requirements.txt
python -m app
```

Open <http://127.0.0.1:8000>. On a first run, click **Build database** in
the toolbar; the app downloads 10 years of completed daily closes and then loads
the dashboard.

### Test

From the project root:

```bash
source .venv/bin/activate
python -m pip install -r app/requirements.txt
python -m pytest
```

Optional environment variables:

| Variable | Default | Purpose |
| --- | --- | --- |
| `SDIA_DB_PATH` | `<project>/stocks.sqlite` | Price database to read |
| `SDIA_BASKETS_PATH` | `<project>/app/data/baskets.json` | Basket save file |
| `HOST` | `127.0.0.1` | Bind address for `python -m app` |
| `PORT` | `8000` | Port for `python -m app` |

### API reference

OpenAPI docs are available at <http://127.0.0.1:8000/docs>.

### Notes

- The database contains **currently listed** S&P 500 constituents with history
  back to 10 years. Historical baskets therefore carry survivorship bias.
- Rebalances are simulated at closing prices with no transaction costs, taxes,
  slippage, or tracking error. Constituent weights drift between rebalance dates.
- A departing constituent is assumed liquidated at its last available adjusted
  close; any cash held when all constituents have exited earns no return.
- This is a research/exploration tool, not investment advice and not an official
  index calculation.

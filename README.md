# MF-Dashboard — Mutual Fund X-Ray

A holdings-based dashboard for Indian mutual funds. It takes a fund's portfolio disclosure and scores every stock for **trend stage (Weinstein Stage 2)**, **valuation against its own normalized P/E**, **forward earnings growth from management guidance**, and **quality**. It then rolls these up into a fund-level view of the **expected return over the next ~3 years**.

Open `site/index.html` in a browser. It is self-contained and works offline.

## Tabs
- **Overview** — track record (1/3/5Y CAGR, Sharpe, alpha, capture ratios, drawdown, rolling 3Y, growth of ₹100 vs Nifty 500), KPI tiles, auto-generated insights, stage mix, sector allocation, manager adds, trims, new entries and exits.
- **Holdings** — every stock, sortable and filterable by sector, stage and activity.
- **Stock deep dive** — guidance digest, P/E vs 3/5/10-year history, price vs weekly averages, fundamentals, score breakdown.
- **Forward view** — valuation-gap vs growth bubble chart, expected-return decomposition, top contributors and drags.
- **Compare funds** — 12 Flexi Cap peers ranked on NAV risk/return, plus every loaded fund scored with the same model, side by side.
- **Method** — every formula and assumption.

## Layout
```
data/raw/funds.json                 fund registry (name, category, dates, exits)
data/raw/portfolio_<slug>.csv       holdings: weight, value, shares, change in shares
data/raw/ratios_<slug>.csv          per-stock metrics (StockScans getRatios)
data/raw/guidance_<slug>.json       concall/catalyst digest + our forward EPS growth estimate
data/raw/thewrap_stage_street_<slug>.csv  TheWrap stage, weeks in stage, confidence, momentum, broker targets
data/raw/thewrap_calls_<slug>.csv  TheWrap earnings-call signals (tone, guidance change, promises kept, targets cut)
scripts/nav.py                      NAV history + peer risk/return metrics (api.mfapi.in / AMFI)
scripts/build.py                    model: stage, normalized P/E, growth, expected return, score
web/template.html                   dashboard UI (vanilla JS/SVG, light + dark)
data/funds/<slug>.json              generated model per fund
site/index.html                     generated dashboard with data embedded
```

## Adding a fund
1. Pull its portfolio (StockScans `getFundPortfolio`, limit 100) into `portfolio_<slug>.csv`.
2. Pull the ratio set (see the CSV header) for every holding into `ratios_<slug>.csv`.
3. Optionally add guidance for the largest holdings to `guidance_<slug>.json`.
   Pull TheWrap `custom_scan` for the holdings into the two `thewrap_*_<slug>.csv` files
   (stage, stage_weeks, stage_confidence, momentum_band, brk_* and calls_* columns; 8 columns per call).
4. Register it in `funds.json`, add its scheme code to `PEERS`/`FUND_SLUGS` in `scripts/nav.py`, then run `python3 scripts/nav.py && python3 scripts/build.py`.

## Caveats
Growth estimates for the top holdings are our reading of management guidance, not sell-side consensus. The rest are extrapolated from history with a haircut. Expected return models today's holdings only. It ignores manager trading, costs and cash, and is not investment advice.

### Flexi Cap universe
`data/raw/flexicap_universe.json` maps every direct-growth Flexi Cap fund (AMFI scheme code) to its name and multibagg.ai page. `scripts/nav.py` fetches NAVs for all of them; `scripts/multibagg.py` parses the saved pages in `data/raw/multibagg/`. To add a new fund: add it to the universe file, save its multibagg page as markdown, then run `nav.py`, `multibagg.py` and `build.py`.

# secfacts

**Free, dependency-free structured financial facts from SEC EDGAR's XBRL `companyfacts` API.**

No API key. No paid data feed. No `requests`, `pandas`, or anything else — just the Python
standard library. Give it a ticker, get back clean, de-duplicated quarterly / annual figures
(revenue, gross profit, net income, R&D, capex …) ready to compare against your own forecasts.

```bash
pip install secfacts        # or: pip install git+https://github.com/William20266666/secfacts
```

```bash
secfacts NVDA revenue --latest --email you@example.com
# NVDA revenue Q @ 2026-04-26: $81.615B
#   source: 10-Q | concept=Revenues | taxonomy=us-gaap | filed 2026-05-20

secfacts NVDA gross_margin --latest
# NVDA gross_margin Q @ 2026-04-26: 74.9%  [GP $61.157B / Rev $81.615B]

# Did the quarter clear a threshold? (great for resolving a forecast)
secfacts AMD revenue --near 2026-06-30 --op ">=" --threshold 11e9
```

```python
from secfacts import CompanyFacts

cf = CompanyFacts("NVDA", user_agent="me you@example.com")
cf.latest("revenue", period_type="Q").val      # most recent quarter's revenue
cf.series("revenue", period_type="FY")          # full annual history
cf.gross_margin(period_type="Q")                # derived ratio, same period
```

## Why this exists

SEC EDGAR publishes every public filer's tagged financials for free at
`https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json`. It is wonderful and *also* a swamp:
the same number shows up a dozen times, companies silently change which tag they use, and
foreign filers speak a different dialect. `secfacts` is a tiny layer that walks out of the swamp
with one clean number per period. The hard-won rules are documented below so you can learn them
even if you never use the code.

## The four gotchas it handles (the actual knowledge)

1. **Taxonomy split.** US filers report under `us-gaap`; foreign 20-F filers (e.g. **TSMC**)
   report under `ifrs-full` with *different concept names* (`Revenue` /
   `RevenueFromContractsWithCustomers`). A `us-gaap`-only parser returns **nothing** for them
   and you won't get an error — just silence. `secfacts` tries `us-gaap`, then `ifrs-full`.

2. **Concept drift / migration.** A company can change the XBRL tag it uses over time. **NVIDIA**
   tagged revenue as `RevenueFromContractWithCustomerExcludingAssessedTax` from 2018–2022, then
   switched back to `Revenues`. "Pick the first non-empty concept" gives you data frozen in 2022.
   `secfacts` **unions** all candidate concepts and de-duplicates by latest filing, so a migration
   is stitched back together automatically.

3. **Restatements & duplicates.** Every later filing re-reports prior periods, so one quarter
   appears many times. `secfacts` keeps **one value per `(period_type, period_end)`**, choosing the
   most recently `filed` one (i.e. the latest restated figure wins).

4. **`fy` / `fp` are filing context, not the period.** A point's `fy=2026, fp=Q1` describes the
   *filing it appeared in*, not the period it measures — the same calendar quarter can carry
   different `fy/fp` across filings. `secfacts` identifies periods by **`period_end`**, never by
   `fy`/`fp`.

## Known limit

Foreign 20-F filers tag **annual figures only**; their quarterly numbers live in 6-K exhibits that
are *not* in `companyfacts`. So `period_type="Q"` is empty for them (e.g. TSMC) — pull quarterly
from monthly revenue releases instead. `secfacts` returns an empty result cleanly rather than
guessing.

## Metrics

`revenue`, `gross_profit`, `cost_of_revenue`, `net_income`, `rnd_expense`, `capex`, and the derived
`gross_margin`. Period types: `Q` (3-month), `H` (6-month), `9M`, `FY`. Adding a metric is one entry
in `METRIC_CONCEPTS` — PRs welcome.

## A note on SEC fair access

SEC asks every client to send a `User-Agent` that identifies you with a contact email, and to keep
request rates polite. Pass `--email you@example.com` (or set `SEC_EDGAR_UA`); requests are throttled
and retried with backoff out of the box.

## Acknowledgements

Built by reading other people's code, in the spirit of giving back:

- **[SEC EDGAR](https://www.sec.gov/edgar/sec-api-documentation)** for publishing all of this for free.
- **[dgunning/edgartools](https://github.com/dgunning/edgartools)** — the reference for how to treat
  XBRL companyfacts as structured data; `secfacts` reimplements only the few dedup/fallback rules it
  needs, dependency-free, rather than the full library.
- **[1nchaos/adata](https://github.com/1nchaos/adata)** — the retrying request loop and per-source
  header pattern in `http.py` are lifted (minus the proxy pool) from its `sunrequests`/`headers`.

## License

MIT — see [LICENSE](LICENSE). Learn from it, fork it, ship it.

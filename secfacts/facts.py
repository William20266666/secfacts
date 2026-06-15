"""Pull structured financial facts from SEC EDGAR's free XBRL companyfacts API.

No API key, no paid feed, no heavy deps — just the standard library. Given a ticker
it returns clean, de-duplicated quarterly / annual figures (revenue, gross profit,
net income, R&D, capex, ...) ready to compare against your own forecasts.

The three things that make raw companyfacts painful, and how this handles them:

1. Taxonomy split. US filers report under ``us-gaap``; foreign 20-F filers (e.g. TSMC)
   report under ``ifrs-full`` with different concept names. We try us-gaap then ifrs-full.

2. Concept drift / migration. A company can change the XBRL tag it uses over time
   (NVIDIA used ``RevenueFromContractWithCustomerExcludingAssessedTax`` 2018-2022, then
   switched back to ``Revenues``). Picking the first non-empty concept silently yields
   stale data, so we UNION all candidate concepts and de-duplicate by latest filing.

3. Restatements / duplicates. The same period appears multiple times (original + every
   later filing that re-reports it). We keep one value per (period_type, period_end),
   choosing the one with the most recent ``filed`` date.

Known limit: foreign 20-F filers tag annual figures only — their quarterly data lives in
6-K exhibits that are NOT in companyfacts. ``period_type="Q"`` will be empty for them.

Also note: the per-point ``fy`` / ``fp`` fields describe the *filing context*, not the
period itself, so this library identifies periods by ``period_end``, never by fy/fp.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from typing import Optional

from .http import first_nonempty, http_get

#: Canonical metric name -> {taxonomy: [candidate XBRL concepts, newest tag first]}.
METRIC_CONCEPTS: dict[str, dict[str, list[str]]] = {
    "revenue": {
        "us-gaap": ["RevenueFromContractWithCustomerExcludingAssessedTax",
                    "Revenues", "SalesRevenueNet",
                    "RevenueFromContractWithCustomerIncludingAssessedTax"],
        "ifrs-full": ["RevenueFromContractsWithCustomers", "Revenue"],
    },
    "gross_profit": {"us-gaap": ["GrossProfit"], "ifrs-full": ["GrossProfit"]},
    "cost_of_revenue": {
        "us-gaap": ["CostOfRevenue", "CostOfGoodsAndServicesSold"],
        "ifrs-full": ["CostOfSales"],
    },
    "net_income": {"us-gaap": ["NetIncomeLoss"], "ifrs-full": ["ProfitLoss"]},
    "rnd_expense": {
        "us-gaap": ["ResearchAndDevelopmentExpense"],
        "ifrs-full": ["ResearchAndDevelopmentExpense"],
    },
    "capex": {
        "us-gaap": ["PaymentsToAcquirePropertyPlantAndEquipment"],
        "ifrs-full": ["PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities"],
    },
}

TAXONOMY_ORDER = ["us-gaap", "ifrs-full"]
BASE_METRICS = set(METRIC_CONCEPTS)

_TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
_FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"


@dataclass(frozen=True)
class Fact:
    """One de-duplicated financial figure for a single reporting period."""
    ticker: str
    metric: str
    period_type: str       # "Q" (3M) / "H" (6M) / "9M" / "FY"
    period_end: str        # ISO date, the period's identity
    val: float
    unit: str              # "USD"
    period_start: Optional[str]
    form: Optional[str]    # 10-Q / 10-K / 20-F / 6-K ...
    fy: Optional[int]      # filing-context fiscal year (NOT the period — see module docs)
    fp: Optional[str]      # filing-context fiscal period
    frame: Optional[str]   # SEC calendar-aligned tag, e.g. CY2024Q2 (may be None)
    taxonomy: str          # us-gaap / ifrs-full
    concept: str           # the XBRL concept this value came from
    filed: Optional[str]   # filing date of the source filing (dedup key)


def classify_period(start: Optional[str], end: Optional[str]) -> Optional[str]:
    """Bucket a duration into Q / H / 9M / FY by day count; None for instant/odd spans."""
    if not start or not end:
        return None
    try:
        days = (date.fromisoformat(end) - date.fromisoformat(start)).days
    except ValueError:
        return None
    if 80 <= days <= 100:
        return "Q"
    if 170 <= days <= 195:
        return "H"
    if 260 <= days <= 285:
        return "9M"
    if 350 <= days <= 380:
        return "FY"
    return None


def cik_map(*, user_agent: Optional[str] = None) -> dict[str, str]:
    """Return ``{TICKER: 10-digit CIK}`` from SEC's public ticker file."""
    raw = http_get(_TICKERS_URL, source="sec",
                   extra_headers={"User-Agent": user_agent} if user_agent else None)
    if not raw:
        raise RuntimeError("could not fetch company_tickers.json")
    obj = json.loads(raw)
    return {rec["ticker"].upper(): f"{int(rec['cik_str']):010d}" for rec in obj.values()}


class CompanyFacts:
    """Lazy wrapper over one company's companyfacts JSON.

    >>> cf = CompanyFacts("NVDA", user_agent="me my@email.com")
    >>> cf.latest("revenue", period_type="Q").val      # most recent quarter's revenue
    >>> cf.gross_margin(period_type="Q")                # derived ratio for that quarter
    """

    def __init__(self, ticker: str, *, user_agent: Optional[str] = None,
                 cik: Optional[str] = None, _facts_json: Optional[dict] = None):
        self.ticker = ticker.upper()
        self._ua = user_agent
        self._cik = cik
        self._json = _facts_json
        self._cache: dict[str, list[Fact]] = {}

    # -- raw fetch -------------------------------------------------------------
    def _facts(self) -> dict:
        if self._json is None:
            cik = self._cik or cik_map(user_agent=self._ua).get(self.ticker)
            if not cik:
                raise KeyError(f"no CIK for ticker {self.ticker}")
            raw = http_get(_FACTS_URL.format(cik=cik), source="sec",
                           extra_headers={"User-Agent": self._ua} if self._ua else None)
            self._json = json.loads(raw) if raw else {}
        return self._json.get("facts", {})

    @property
    def taxonomies(self) -> list[str]:
        return [t for t in self._facts() if t in TAXONOMY_ORDER]

    # -- metric extraction -----------------------------------------------------
    def metric(self, metric: str) -> list[Fact]:
        """All de-duplicated points for ``metric`` (any period type), newest period first."""
        if metric not in METRIC_CONCEPTS:
            raise ValueError(f"unknown metric {metric!r}; choose from {sorted(BASE_METRICS)}")
        if metric in self._cache:
            return self._cache[metric]
        facts = self._facts()
        concept_map = METRIC_CONCEPTS[metric]

        def make_try(tax: str):
            def _try():
                tax_facts = facts.get(tax)
                if not tax_facts:
                    return None
                items = []
                for concept in concept_map.get(tax, []):
                    usd = tax_facts.get(concept, {}).get("units", {}).get("USD")
                    if usd:
                        items.extend((concept, p) for p in usd)
                return {"taxonomy": tax, "items": items} if items else None
            return _try

        hit, _ = first_nonempty([(t, make_try(t)) for t in TAXONOMY_ORDER])
        out: list[Fact] = []
        if hit:
            best: dict[tuple[str, str], Fact] = {}
            for concept, p in hit["items"]:
                ptype = classify_period(p.get("start"), p.get("end"))
                if ptype is None:
                    continue
                key = (ptype, p["end"])
                cur = best.get(key)
                if cur is None or (p.get("filed", "") > (cur.filed or "")):
                    best[key] = Fact(
                        ticker=self.ticker, metric=metric, period_type=ptype,
                        period_end=p["end"], val=float(p["val"]), unit="USD",
                        period_start=p.get("start"), form=p.get("form"),
                        fy=p.get("fy"), fp=p.get("fp"), frame=p.get("frame"),
                        taxonomy=hit["taxonomy"], concept=concept, filed=p.get("filed"),
                    )
            out = sorted(best.values(), key=lambda f: f.period_end, reverse=True)
        self._cache[metric] = out
        return out

    def series(self, metric: str, *, period_type: str = "Q") -> list[Fact]:
        """Points for ``metric`` filtered to one period type (Q/H/9M/FY)."""
        return [f for f in self.metric(metric) if f.period_type == period_type]

    def latest(self, metric: str, *, period_type: str = "Q") -> Optional[Fact]:
        s = self.series(metric, period_type=period_type)
        return s[0] if s else None

    def at(self, metric: str, period_end: str, *, period_type: str = "Q") -> Optional[Fact]:
        for f in self.series(metric, period_type=period_type):
            if f.period_end == period_end:
                return f
        return None

    def near(self, metric: str, target: str, *, period_type: str = "Q",
             tol_days: int = 20) -> Optional[Fact]:
        """Point whose period_end is closest to ``target`` ISO date within ``tol_days``."""
        tgt = date.fromisoformat(target)
        best, best_d = None, tol_days + 1
        for f in self.series(metric, period_type=period_type):
            d = abs((date.fromisoformat(f.period_end) - tgt).days)
            if d <= tol_days and d < best_d:
                best, best_d = f, d
        return best

    def gross_margin(self, *, period_type: str = "Q",
                     period_end: Optional[str] = None) -> Optional[tuple[float, Fact, Fact]]:
        """Derived gross margin = gross_profit / revenue for the same period.

        Returns ``(ratio, gross_profit_fact, revenue_fact)`` or None.
        """
        gp_list = self.series("gross_profit", period_type=period_type)
        gp = next((f for f in gp_list if f.period_end == period_end), None) if period_end \
            else (gp_list[0] if gp_list else None)
        if not gp:
            return None
        rev = self.at("revenue", gp.period_end, period_type=period_type)
        if not rev or not rev.val:
            return None
        return gp.val / rev.val, gp, rev


def fetch_facts(ticker: str, *, metrics: Optional[list[str]] = None,
                user_agent: Optional[str] = None) -> list[Fact]:
    """Convenience: return a flat list of Facts across ``metrics`` (default: all)."""
    cf = CompanyFacts(ticker, user_agent=user_agent)
    out: list[Fact] = []
    for m in (metrics or sorted(BASE_METRICS)):
        out.extend(cf.metric(m))
    return out

"""secfacts -- free, dependency-free structured financials from SEC EDGAR XBRL.

>>> from secfacts import CompanyFacts
>>> cf = CompanyFacts("NVDA", user_agent="me my@email.com")
>>> cf.latest("revenue", period_type="Q").val
"""
from .facts import (
    BASE_METRICS,
    METRIC_CONCEPTS,
    CompanyFacts,
    Fact,
    classify_period,
    cik_map,
    fetch_facts,
)
from .http import first_nonempty, http_get

__version__ = "0.1.0"
__all__ = [
    "CompanyFacts", "Fact", "fetch_facts", "cik_map", "classify_period",
    "METRIC_CONCEPTS", "BASE_METRICS", "http_get", "first_nonempty", "__version__",
]

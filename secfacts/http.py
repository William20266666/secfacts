"""Tiny, dependency-free HTTP helpers: retrying GET + generic fallback.

Why these exist: scraping financial data sources means dealing with transient
disconnects, per-source headers, and "try source A, else B" chains. These two
primitives cover all of that in ~80 lines of stdlib, no `requests` needed.

Design borrowed (gratefully) from:
  - 1nchaos/adata  -> the retry loop + per-source header idea (minus the proxy pool)
  - the SEC EDGAR fair-access rules -> 404-is-terminal, polite throttling
"""
from __future__ import annotations

import gzip
import time
import urllib.error
import urllib.request
from typing import Callable, Optional

#: Per-source default headers. SEC requires a User-Agent with a contact; override
#: ``HEADERS["sec"]["User-Agent"]`` (or pass ``extra_headers``) with your own email.
HEADERS: dict[str, dict[str, str]] = {
    "default": {"User-Agent": "secfacts (https://github.com/secfacts)"},
    "sec": {
        # SEC fair-access policy: send a UA that identifies you + a contact email.
        "User-Agent": "secfacts admin@example.com",
        "Accept-Encoding": "gzip, deflate",
    },
}


def http_get(
    url: str,
    *,
    source: str = "default",
    extra_headers: Optional[dict[str, str]] = None,
    times: int = 3,
    throttle_ms: int = 300,
    backoff_ms: int = 1500,
    timeout: int = 30,
) -> Optional[bytes]:
    """GET ``url`` with retries, polite throttling and transparent gzip.

    Returns the response body as ``bytes`` on 200, or ``None`` on 404 (treated as a
    terminal "no such resource", never retried). 4xx other than 429 raise immediately;
    5xx / 429 / network errors are retried up to ``times`` with ``backoff_ms`` between
    attempts. A ``throttle_ms`` sleep precedes every attempt to stay under rate limits.
    """
    headers = dict(HEADERS.get(source, HEADERS["default"]))
    if extra_headers:
        headers.update(extra_headers)

    last_exc: Optional[Exception] = None
    for i in range(times):
        if throttle_ms:
            time.sleep(throttle_ms / 1000)
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = r.read()
                if r.headers.get("Content-Encoding") == "gzip":
                    data = gzip.decompress(data)
                return data
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            last_exc = e
            if e.code < 500 and e.code != 429:
                raise  # client error other than rate-limit: retrying won't help
        except Exception as e:  # noqa: BLE001  URLError / RemoteDisconnected / timeout
            last_exc = e
        if i < times - 1:
            time.sleep(backoff_ms / 1000)

    if last_exc:
        raise last_exc
    return None


def first_nonempty(
    candidates: list[tuple[str, Callable[[], object]]],
    *,
    validate: Optional[Callable[[object], bool]] = None,
) -> tuple[object, object]:
    """Try each candidate in order; return ``(result, label)`` for the first non-empty.

    ``candidates`` is a list of ``(label, zero-arg callable)`` ordered by priority.
    ``validate`` decides what "non-empty" means (default: not ``None`` and ``len > 0``,
    falling back to truthiness for sizeless objects). On total failure returns
    ``(None, errors)`` where ``errors`` is a list of per-candidate failure strings.

    One primitive, three uses: data-source fallback (sina -> tencent), XBRL concept
    priority, and taxonomy fallback (us-gaap -> ifrs-full).
    """
    if validate is None:
        def validate(x: object) -> bool:  # noqa: ANN001
            if x is None:
                return False
            try:
                return len(x) > 0  # type: ignore[arg-type]
            except TypeError:
                return bool(x)

    errors: list[str] = []
    for label, fn in candidates:
        try:
            res = fn()
            if validate(res):
                return res, label
            errors.append(f"{label}: empty")
        except Exception as e:  # noqa: BLE001
            errors.append(f"{label}: {type(e).__name__} {str(e)[:60]}")
    return None, errors

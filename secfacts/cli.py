"""Command-line interface: look up a figure, optionally check it against a threshold.

    secfacts NVDA revenue --latest
    secfacts AMD revenue --near 2026-06-30 --op ">=" --threshold 11e9
    secfacts NVDA gross_margin --latest
    secfacts TSM revenue --period-type FY --json

Set your SEC contact via --email (or the SEC_EDGAR_UA env var); SEC's fair-access
policy asks every client to identify itself with a contact email.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import asdict

from .facts import BASE_METRICS, CompanyFacts

_OPS = {
    ">=": lambda a, b: a >= b, "<=": lambda a, b: a <= b,
    ">": lambda a, b: a > b, "<": lambda a, b: a < b,
    "==": lambda a, b: abs(a - b) < 1e-6,
}


def _fmt(v: float, ratio: bool) -> str:
    return f"{v*100:.1f}%" if ratio else f"${v/1e9:.3f}B"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="secfacts", description="SEC XBRL financial facts.")
    p.add_argument("ticker")
    p.add_argument("metric", help="/".join(sorted(BASE_METRICS)) + "/gross_margin")
    p.add_argument("--period-type", default="Q", choices=["Q", "H", "9M", "FY"])
    g = p.add_mutually_exclusive_group()
    g.add_argument("--period-end", help="exact period_end YYYY-MM-DD")
    g.add_argument("--near", help="closest period_end within +/-20 days")
    g.add_argument("--latest", action="store_true", help="most recent period (default)")
    p.add_argument("--op", choices=list(_OPS), help="threshold comparison")
    p.add_argument("--threshold", type=float, help="threshold in same unit (e.g. 11e9)")
    p.add_argument("--email", default=os.environ.get("SEC_EDGAR_UA", ""),
                   help="your contact email for the SEC User-Agent")
    p.add_argument("--json", action="store_true", help="emit JSON")
    args = p.parse_args(argv)

    ua = f"secfacts {args.email}".strip() if args.email else None
    cf = CompanyFacts(args.ticker, user_agent=ua)
    ratio = args.metric == "gross_margin"

    if ratio:
        res = cf.gross_margin(period_type=args.period_type, period_end=args.period_end)
        if not res:
            print(f"[no data] {args.ticker} gross_margin {args.period_type}", file=sys.stderr)
            return 3
        val, gp, rev = res
        fact, extra = gp, f"GP {_fmt(gp.val, False)} / Rev {_fmt(rev.val, False)}"
    else:
        if args.period_end:
            fact = cf.at(args.metric, args.period_end, period_type=args.period_type)
        elif args.near:
            fact = cf.near(args.metric, args.near, period_type=args.period_type)
        else:
            fact = cf.latest(args.metric, period_type=args.period_type)
        if not fact:
            print(f"[no data] {args.ticker} {args.metric} {args.period_type} "
                  f"{args.period_end or args.near or '(latest)'} -- not filed yet, "
                  f"foreign filer w/o quarterly, or concept not matched.", file=sys.stderr)
            return 3
        val, extra = fact.val, None

    if args.json:
        out = asdict(fact)
        out["value"] = val
        if extra:
            out["components"] = extra
        if args.op and args.threshold is not None:
            out["passes"] = _OPS[args.op](val, args.threshold)
            out["op"], out["threshold"] = args.op, args.threshold
        print(json.dumps(out, ensure_ascii=False))
        return 0

    line = (f"{args.ticker} {args.metric} {args.period_type} @ {fact.period_end}: "
            f"{_fmt(val, ratio)}")
    if extra:
        line += f"  [{extra}]"
    print(line)
    print(f"  source: {fact.form} | concept={fact.concept} | "
          f"taxonomy={fact.taxonomy} | filed {fact.filed}")
    if args.op and args.threshold is not None:
        ok = _OPS[args.op](val, args.threshold)
        print(f"  test: {_fmt(val, ratio)} {args.op} {_fmt(args.threshold, ratio)}  ->  "
              f"{'PASS' if ok else 'FAIL'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

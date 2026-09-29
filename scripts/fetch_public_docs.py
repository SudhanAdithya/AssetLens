"""Download free public real estate filings from SEC EDGAR into corpus/public/.

EDGAR requires a descriptive User-Agent with contact details, for example:
    SEC_USER_AGENT="Jane Doe jane@example.com" python scripts/fetch_public_docs.py

Add more filings with --url. Non traded REITs are a good source because their
10K Schedule III lists every property with its location, much like a private
fund's schedule of investments.
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

import requests

DEFAULT_FILINGS = {
    # KBS Real Estate Investment Trust III, a non traded REIT
    "kbs_reit_iii_10k_fy2025.htm": "https://www.sec.gov/Archives/edgar/data/1482430/000148243026000014/kbsriii-20251231.htm",
    "kbs_reit_iii_10k_fy2020.htm": "https://www.sec.gov/Archives/edgar/data/1482430/000148243021000013/kbsriii-20201231.htm",
}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="corpus/public")
    ap.add_argument("--url", action="append", default=[], help="extra filing URL (htm or pdf)")
    args = ap.parse_args()

    agent = os.getenv("SEC_USER_AGENT")
    if not agent:
        print("Set SEC_USER_AGENT to 'Your Name your@email.com' as EDGAR requires.", file=sys.stderr)
        return 1

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    targets = dict(DEFAULT_FILINGS)
    for u in args.url:
        targets[u.rstrip("/").split("/")[-1]] = u

    for name, url in targets.items():
        dest = out / name
        if dest.exists():
            print("exists", dest)
            continue
        r = requests.get(url, headers={"User-Agent": agent}, timeout=60)
        if r.status_code != 200:
            print(f"failed {r.status_code} {url}", file=sys.stderr)
            continue
        dest.write_bytes(r.content)
        print("saved", dest, f"{len(r.content) / 1e6:.1f} MB")
        time.sleep(0.5)  # stay well under EDGAR's rate limit
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

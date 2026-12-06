"""Runs the site's data fetchers on a few real stocks and prints what they return.

Run by the status job when a commit message contains [probe]. Not used by the site.
"""

import json
import os
import sys
import time

sys.path.insert(0, os.getcwd())
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "analynix.settings")
os.environ.setdefault("DJANGO_DEBUG", "1")
import django  # noqa: E402

django.setup()

from myapp.pipeline import news, reports  # noqa: E402

ciks = reports.sec_ticker_map()
print("SEC tickers:", len(ciks), "BRK-B" in ciks, ciks.get("AAPL"))
for ticker in ("AAPL", "JPM", "HKD", "TSM"):
    print(f"\n========== {ticker}")
    started = time.time()
    financials, holders = reports.fetch_yahoo_parts(ticker)
    print("yahoo secs", round(time.time() - started, 1))
    print(json.dumps(reports.compact_statements(financials))[:2500])
    print("periods", {k: v.get("periods") for k, v in financials.items()})
    print("holders", json.dumps(holders)[:800])
    started = time.time()
    try:
        filing = reports.fetch_filing(ticker, ciks, {})
    except Exception as error:  # noqa: BLE001
        print("filing ERROR", error)
        filing = {}
    print("sec secs", round(time.time() - started, 1))
    excerpt = filing.pop("excerpt", "")
    print("filing", filing)
    print("excerpt", len(excerpt), excerpt[:1800])
    print("... tail:", excerpt[-700:])
page = news.fetch_finviz_page("AAPL")
print("\ninsiders", json.dumps(page["insiders"][:3]))
print("ratings", json.dumps(page["ratings"][:3]))
print("facts", len(page["facts"]))

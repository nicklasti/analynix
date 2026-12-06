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
for ticker in ("AAPL", "JPM", "HKD", "TSM", "MSFT", "SOFI", "BAC", "NVDA", "XOM", "PLTR"):
    try:
        filing = reports.fetch_filing(ticker, ciks, {})
    except Exception as error:  # noqa: BLE001
        print(ticker, "ERROR", error)
        continue
    excerpt = filing.pop("excerpt", "")
    print(f"\n===== {ticker} {filing.get('form')} {filing.get('date')} excerpt {len(excerpt)}")
    print(excerpt[:900])
    cut = excerpt.find("[...]")
    print("LIQ:", excerpt[cut : cut + 300] if cut >= 0 else "none")

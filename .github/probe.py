"""Checks the SEC's XBRL "frames" API (every company's value for one item and period)
and Yahoo's bulk price download, for the track record back-test.

Run by the status job when a commit message contains [probe]. Not used by the site.
"""

import time

import requests

UA = {"User-Agent": "Nixreenr research contact@nixreenr.com"}
for url in (
    "https://data.sec.gov/api/xbrl/frames/us-gaap/Revenues/USD/CY2015Q2.json",
    "https://data.sec.gov/api/xbrl/frames/us-gaap/RevenueFromContractWithCustomerExcludingAssessedTax/USD/CY2019.json",
    "https://data.sec.gov/api/xbrl/frames/us-gaap/NetIncomeLoss/USD/CY2019Q4.json",
    "https://data.sec.gov/api/xbrl/frames/us-gaap/StockholdersEquity/USD/CY2019Q4I.json",
    "https://data.sec.gov/api/xbrl/frames/dei/EntityCommonStockSharesOutstanding/shares/CY2019Q4I.json",
    "https://www.sec.gov/files/company_tickers.json",
):
    start = time.time()
    r = requests.get(url, headers=UA, timeout=60)
    print("=====", url, r.status_code, len(r.content), f"{time.time() - start:.1f}s", flush=True)
    if r.ok and "frames" in url:
        data = r.json()
        rows = data.get("data", [])
        print("  rows", len(rows), "keys", list(data)[:8], "sample", rows[:2])
    elif r.ok:
        print("  ", r.text[:300])
    time.sleep(0.2)

import yfinance as yf

start = time.time()
frame = yf.download(["AAPL", "MSFT", "SPY", "IWM", "NVDA"], start="2012-01-01", interval="1mo", auto_adjust=False, actions=True, progress=False, group_by="ticker")
print("yf monthly", frame.shape, f"{time.time() - start:.1f}s")
print(frame["AAPL"].loc["2020-07-01":"2020-10-01"])

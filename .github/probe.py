"""Prints samples from the data sources the site reads, to check their formats.

Run by the status job when a commit message contains [probe]. Not used by the site.
"""

import json
import re
import sys
import time
import urllib.request

import pandas as pd

pd.set_option("display.width", 250)
pd.set_option("display.max_columns", 20)
pd.set_option("display.max_colwidth", 60)


def section(title):
    print(f"\n========== {title}", flush=True)


def show(label, fn):
    try:
        value = fn()
    except Exception as error:  # noqa: BLE001
        print(f"{label}: ERROR {type(error).__name__}: {error}")
        return None
    if isinstance(value, pd.DataFrame):
        print(f"{label}: DataFrame {value.shape}")
        print(value.head(8).to_string()[:3000])
        print("index:", list(value.index)[:80])
    elif isinstance(value, (dict, list)):
        print(f"{label}: {json.dumps(value, default=str)[:3000]}")
    else:
        print(f"{label}: {str(value)[:3000]}")
    return value


import yfinance as yf  # noqa: E402

for ticker in ("AAPL", "HKD"):
    section(f"yfinance {ticker}")
    t = yf.Ticker(ticker)
    show("income_stmt", lambda: t.income_stmt)
    show("balance_sheet", lambda: t.balance_sheet)
    show("cashflow", lambda: t.cashflow)
    show("quarterly_income_stmt cols", lambda: list(t.quarterly_income_stmt.columns))
    show("ttm_income_stmt", lambda: t.ttm_income_stmt)
    show("institutional_holders", lambda: t.institutional_holders)
    show("mutualfund_holders", lambda: t.mutualfund_holders)
    show("major_holders", lambda: t.major_holders)
    show("insider_transactions", lambda: t.insider_transactions)
    show("analyst_price_targets", lambda: t.analyst_price_targets)
    show("upgrades_downgrades", lambda: t.upgrades_downgrades)
    info = show("info keys", lambda: {k: v for k, v in t.info.items() if k in (
        "website", "irWebsite", "fullTimeEmployees", "logo_url", "sharesOutstanding", "floatShares",
        "heldPercentInsiders", "heldPercentInstitutions", "sharesShort", "shortRatio", "shortPercentOfFloat",
        "dividendYield", "country", "city")})

section("finviz AAPL")
from finvizfinance.quote import finvizfinance  # noqa: E402

page = finvizfinance("AAPL")
show("inside_trader", page.ticker_inside_trader)
show("outer_ratings", page.ticker_outer_ratings)
fund = show("fundament", page.ticker_fundament)

section("SEC")
for agent in ("Mozilla/5.0 (compatible; stock-research-bot)", "stock-research-bot admin@example.com"):
    try:
        req = urllib.request.Request("https://www.sec.gov/files/company_tickers.json", headers={"User-Agent": agent})
        with urllib.request.urlopen(req, timeout=30) as r:
            data = json.loads(r.read())
        print(agent, "-> OK", len(data), list(data.values())[:2])
    except Exception as error:  # noqa: BLE001
        print(agent, "-> ERROR", error)
AGENT = "stock-research-bot admin@example.com"


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": AGENT, "Accept-Encoding": "identity"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read()


for cik, name in (("0000320193", "AAPL"), ("0001809691", "HKD")):
    try:
        sub = json.loads(get(f"https://data.sec.gov/submissions/CIK{cik}.json"))
        recent = sub["filings"]["recent"]
        print(name, "keys", list(recent.keys()))
        rows = list(zip(recent["form"], recent["filingDate"], recent["accessionNumber"], recent["primaryDocument"]))
        print(name, [r for r in rows if r[0] in ("10-K", "10-Q", "20-F", "40-F", "6-K")][:6])
        print(name, "tickers", sub.get("tickers"), "website", sub.get("website"), "sic", sub.get("sicDescription"))
        first = next((r for r in rows if r[0] in ("10-K", "10-Q", "20-F")), None)
        if first:
            acc = first[2].replace("-", "")
            url = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc}/{first[3]}"
            start = time.time()
            raw = get(url)
            print(name, url, "bytes", len(raw), "secs", round(time.time() - start, 1))
            text = re.sub(r"<[^>]+>", " ", raw.decode("utf-8", "ignore"))
            text = re.sub(r"&#160;|&nbsp;", " ", text)
            text = re.sub(r"\s+", " ", text)
            for m in re.finditer(r"(?i)management.{0,3}s discussion and analysis", text):
                print("  MDA at", m.start(), repr(text[m.start():m.start() + 200]))
            for m in re.finditer(r"(?i)liquidity and capital resources", text):
                print("  LIQ at", m.start())
            for m in re.finditer(r"(?i)operating and financial review", text):
                print("  OFR at", m.start(), repr(text[m.start():m.start() + 150]))
            print("  text length", len(text))
    except Exception as error:  # noqa: BLE001
        print(name, "SEC ERROR", error)
    time.sleep(0.5)

section("logos")
for url in (
    "https://financialmodelingprep.com/image-stock/AAPL.png",
    "https://financialmodelingprep.com/image-stock/HKD.png",
    "https://assets.parqet.com/logos/symbol/AAPL?format=png",
    "https://www.google.com/s2/favicons?domain=apple.com&sz=64",
    "https://icons.duckduckgo.com/ip3/apple.com.ico",
    "https://logo.clearbit.com/apple.com",
    "https://img.logo.dev/ticker/AAPL",
):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=20) as r:
            body = r.read()
            print(url, r.status, r.headers.get("Content-Type"), len(body))
    except Exception as error:  # noqa: BLE001
        print(url, "ERROR", error)
sys.stdout.flush()

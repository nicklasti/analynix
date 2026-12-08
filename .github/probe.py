"""Fetches a few outside data sources and prints what they return.

Run by the status job when a commit message contains [probe]. Not used by the site.
"""

import json
import re
import sys

import requests
from finvizfinance.util import web_scrap

UA = {"User-Agent": "Mozilla/5.0 (compatible; stock-research-bot)"}
BROWSER = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/140.0 Safari/537.36",
    "Accept-Language": "en-US,en;q=0.9",
}


def section(title):
    print(f"\n===== {title}", flush=True)


def finviz_calendar(params=None):
    soup = web_scrap("https://finviz.com/calendar/economic", params=params)
    for tag in soup.find_all("script"):
        raw = tag.string or tag.get_text() or ""
        if '"entries"' in raw and ("data-ssr-props" in str(tag.attrs) or tag.get("id") == "route-init-data"):
            start = raw.find("{")
            data = json.loads(raw[start:])
            print("top keys:", list(data)[:10])
            economic = data.get("economic") or data.get("data") or {}
            print("economic keys:", list(economic)[:20] if isinstance(economic, dict) else type(economic))
            entries = economic.get("entries") or []
            print("entries:", len(entries))
            for entry in entries[:3]:
                print(json.dumps(entry)[:600])
            dates = sorted({str(e.get("date"))[:10] for e in entries})
            print("dates:", dates)
            print("high importance:", [(e.get("date"), e.get("event")) for e in entries if str(e.get("importance")) in ("3", "high", "High")][:30])
            return
    print("no entries script; scripts:", [str(t.attrs)[:80] for t in soup.find_all("script")][:15])


for params in (None, {"dateFrom": "2026-12-14", "dateTo": "2026-12-20"}, {"date": "2026-12-14"}):
    section(f"finviz economic calendar {params}")
    try:
        finviz_calendar(params)
    except Exception as error:  # noqa: BLE001
        print("ERROR", repr(error)[:300])

section("finviz market news")
try:
    from finvizfinance.news import News

    news = News().get_news()
    for key, frame in news.items():
        print(key, frame.shape, list(frame.columns))
        print(frame.head(12).to_string()[:2500])
except Exception as error:  # noqa: BLE001
    print("ERROR", repr(error)[:300])

for name, url, headers in (
    ("Fed FOMC calendar", "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm", UA),
    ("BLS schedule 2026", "https://www.bls.gov/schedule/2026_sched.htm", BROWSER),
    ("BLS schedule 2027", "https://www.bls.gov/schedule/2027_sched.htm", BROWSER),
    ("BLS CPI schedule", "https://www.bls.gov/schedule/news_release/cpi.htm", BROWSER),
    ("BEA schedule", "https://www.bea.gov/news/schedule", BROWSER),
):
    section(name)
    try:
        response = requests.get(url, headers=headers, timeout=30)
        text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", response.text))
        print(response.status_code, len(response.text))
        for word in ("2026 FOMC Meetings", "2027 FOMC Meetings", "Consumer Price Index", "Employment Situation", "Gross Domestic Product"):
            at = text.find(word)
            if at >= 0:
                print(f"-- {word}: {text[at:at + 900]}")
    except Exception as error:  # noqa: BLE001
        print("ERROR", repr(error)[:300])
sys.stdout.flush()

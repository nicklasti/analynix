"""Checks free sources for (1) earnings dates Yahoo doesn't have and (2) earnings call
transcripts, to see what can be fetched from a server.

Run by the status job when a commit message contains [probe]. Not used by the site.
"""

import re

import requests

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36",
    "Accept": "application/json, text/html;q=0.9, */*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}


def show(label, url, **kwargs):
    print(f"===== {label}: {url}", flush=True)
    try:
        response = requests.get(url, headers={**HEADERS, **kwargs.pop("headers", {})}, timeout=25, **kwargs)
        print("status", response.status_code, "length", len(response.text), "type", response.headers.get("content-type"))
        return response
    except Exception as error:  # noqa: BLE001
        print("failed:", repr(error))
        return None


# Nasdaq's earnings calendar (one day at a time).
r = show("nasdaq calendar", "https://api.nasdaq.com/api/calendar/earnings?date=2027-01-28",
         headers={"Origin": "https://www.nasdaq.com", "Referer": "https://www.nasdaq.com/"})
if r is not None:
    print(r.text[:1200])

# Nasdaq per-stock earnings date.
r = show("nasdaq stock", "https://api.nasdaq.com/api/analyst/AAPL/earnings-date",
         headers={"Origin": "https://www.nasdaq.com", "Referer": "https://www.nasdaq.com/"})
if r is not None:
    print(r.text[:800])

# Earnings Whispers.
r = show("earnings whispers", "https://www.earningswhispers.com/epsdetails/aapl")
if r is not None:
    print(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", r.text))[:600])

# Motley Fool transcripts: listing page, then one transcript.
r = show("fool list", "https://www.fool.com/earnings-call-transcripts/")
links = []
if r is not None:
    links = sorted(set(re.findall(r'href="(/earnings/call-transcripts/[^"]+)"', r.text)))
    print(len(links), "transcript links, e.g.", links[:5])
if links:
    r = show("fool transcript", "https://www.fool.com" + links[0])
    if r is not None:
        text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", r.text))
        at = text.find("Questions")
        print(len(text), "chars; Q&A section at", at)
        print(text[at:at + 800] if at > 0 else text[:800])

# Motley Fool quote page for one ticker (to find its transcripts).
r = show("fool quote", "https://www.fool.com/quote/nasdaq/nvda/")
if r is not None:
    print(sorted(set(re.findall(r'href="(/earnings/call-transcripts/[^"]+)"', r.text)))[:5])

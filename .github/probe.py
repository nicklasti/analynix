"""Checks Motley Fool's sitemaps for earnings call transcript links.

Run by the status job when a commit message contains [probe]. Not used by the site.
"""

import re

import requests

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36",
    "Accept-Language": "en-US,en;q=0.9",
}

r = requests.get("https://www.fool.com/robots.txt", headers=HEADERS, timeout=25)
maps = re.findall(r"(?im)^sitemap:\s*(\S+)", r.text)
print("robots", r.status_code, maps, flush=True)
seen = set()
queue = list(maps) + ["https://www.fool.com/sitemap.xml", "https://www.fool.com/sitemap/"]
fetched = 0
while queue and fetched < 25:
    url = queue.pop(0)
    if url in seen:
        continue
    seen.add(url)
    fetched += 1
    try:
        r = requests.get(url, headers=HEADERS, timeout=25)
    except Exception as error:  # noqa: BLE001
        print("=====", url, "failed", error)
        continue
    locs = re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", r.text)
    transcripts = [l for l in locs if "call-transcript" in l]
    print("=====", url, r.status_code, len(r.text), "locs", len(locs), "transcripts", len(transcripts), transcripts[:2], flush=True)
    subs = [l for l in locs if l.endswith(".xml") or "sitemap" in l]
    print("   sub-sitemaps e.g.", subs[:8])
    # follow ones that look like transcripts or recent months
    for sub in subs:
        if any(k in sub for k in ("transcript", "2026/12", "2026-12", "2026/11", "earnings")):
            queue.insert(0, sub)
    if not transcripts:
        queue += [s for s in subs[:3]]

r = requests.get("https://www.fool.com/earnings/call-transcripts/2026/12/10/ciena-cien-q4-2026-earnings-call-transcript/", headers=HEADERS, timeout=25)
html = r.text
body = html[html.find('class="article-body'):]
end = body.find("Premium Investing Services")
text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", body[:end if end > 0 else None]))
at = text.find("Q&amp;A", 30000)
print("transcript chars", len(text), "Q&A at", at)
print(text[at:at + 1500])
print("..... end:", text[-600:])

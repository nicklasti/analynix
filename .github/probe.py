"""Checks Motley Fool earnings call transcripts: listing pages and the Q&A part.

Run by the status job when a commit message contains [probe]. Not used by the site.
"""

import re

import requests

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36",
    "Accept-Language": "en-US,en;q=0.9",
}
LINK = r'href="(?:https://www\.fool\.com)?(/earnings/call-transcripts/[^"]+)"'

for url in (
    "https://www.fool.com/earnings-call-transcripts/?page=2",
    "https://www.fool.com/earnings-call-transcripts/filtered_articles_by_page/?page=2",
    "https://www.fool.com/earnings-call-transcripts/?page=40",
):
    r = requests.get(url, headers=HEADERS, timeout=25)
    links = sorted(set(re.findall(LINK, r.text)))
    print("=====", url, r.status_code, len(r.text), len(links), links[:3], links[-2:], flush=True)

r = requests.get("https://www.fool.com/earnings/call-transcripts/2026/12/10/ciena-cien-q4-2026-earnings-call-transcript/", headers=HEADERS, timeout=25)
html = r.text
start = html.find('class="article-body')
if start < 0:
    start = html.find("<article")
print("article starts at", start)
body = html[start:]
text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", body))
for word in ("Question", "QUESTION", "Q&amp;A", "Operator", "Analyst"):
    print(word, [m.start() for m in re.finditer(word, text)][:6])
at = text.find("Question")
print(text[:400])
print("-----")
print(text[at - 200:at + 1500] if at > 0 else "no Question")
print("total chars", len(text))

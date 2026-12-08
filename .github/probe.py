"""Checks the live link previews: each page's og tags and its preview picture.

Run by the status job when a commit message contains [probe]. Not used by the site.
"""

import re
import time

import requests

SITE = "https://nixreenr.com"
HEADERS = {"User-Agent": "Mozilla/5.0 (probe)"}

for path in ("/", "/about", "/rankings", "/fundflows", "/shortsqueeze", "/calendar", "/overview?text=NVDA"):
    page = requests.get(SITE + path, headers=HEADERS, timeout=60).text
    tags = dict(re.findall(r'<meta (?:property|name)="((?:og|twitter):[a-z:_]+)" content="([^"]*)"', page))
    image = tags.get("og:image", "")
    start = time.monotonic()
    picture = requests.get(image, headers=HEADERS, timeout=60) if image else None
    print(
        f"{path}: title={tags.get('og:title')!r} description={tags.get('og:description')!r}\n"
        f"    image={image} -> {picture.status_code if picture else None} "
        f"{picture.headers.get('Content-Type') if picture else ''} {len(picture.content) // 1024 if picture else 0} KB "
        f"in {time.monotonic() - start:.2f}s",
        flush=True,
    )

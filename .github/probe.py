"""Times a few live pages and prints the results.

Run by the status job when a commit message contains [probe]. Not used by the site.
"""

import time

import requests

SITE = "https://nixreenr.com"
HEADERS = {"User-Agent": "Mozilla/5.0 (probe)", "Accept-Encoding": "gzip"}


def timed(url, **kwargs):
    start = time.monotonic()
    response = requests.get(url, headers=HEADERS, timeout=60, **kwargs)
    return response, time.monotonic() - start


for attempt in range(6):
    redirect, redirect_time = timed(f"{SITE}/random", allow_redirects=False)
    target = redirect.headers.get("Location", "")
    page, page_time = timed(SITE + target if target.startswith("/") else target)
    again, again_time = timed(SITE + target if target.startswith("/") else target)
    print(
        f"random -> {target}: redirect {redirect_time:.2f}s, page {page_time:.2f}s "
        f"({len(page.content) // 1024} KB, {page.status_code}), cached {again_time:.2f}s",
        flush=True,
    )

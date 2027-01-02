# Clear cached pages (their old link-preview tags) and check the new ones.
import re
from django.test import Client
from myapp.page_cache import clear_pages
clear_pages()
c = Client(HTTP_HOST="nixreenr.com")
for url in ["/games", "/word", "/categories", "/trivia", "/candle", "/bullrun", "/bearmarket", "/spotlight", "/movers", "/leaders", "/trackrecord"]:
    html = c.get(url, secure=True).content.decode()
    img = re.search(r'og:image" content="([^"]+)', html)
    title = re.search(r'og:title" content="([^"]+)', html)
    card = c.get(re.sub(r"^https?://[^/]+", "", img.group(1)), secure=True) if img else None
    print("CHK", url, "|", title and title.group(1), "|", img and img.group(1), "|", card and card.status_code, card and card.get("Content-Type"))

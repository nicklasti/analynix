# Tidy today's trivia: drop the "x is correct." openers and a made-up ticker.
import re
from myapp.models import SiteFact
from myapp.page_cache import clear_pages
from myapp.pipeline.market import today
key = f"game_trivia:{today().isoformat()}"
q = SiteFact.get(key) or {}
for x in q.get("questions", []):
    why = re.sub(r"^.{0,120}? is correct\.\s*", "", x["why"]).replace(" (SKHY)", "")
    x["why"] = why
SiteFact.put(key, q)
clear_pages()
for x in q.get("questions", []):
    print("CHK ->", x["why"])

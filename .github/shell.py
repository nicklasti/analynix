# Remake today's trivia with the new prompt, then show it.
from myapp.models import SiteFact
from myapp.page_cache import clear_pages
from myapp.pipeline.daily_games import make_games
from myapp.pipeline.market import today
print("CHK made", make_games(force=True, only="trivia"))
clear_pages()
q = SiteFact.get(f"game_trivia:{today().isoformat()}") or {}
print("CHK avoided", len(q.get("retired") or []), "answers at", [x["answer"] for x in q.get("questions", [])])
for x in q.get("questions", []):
    print("CHK Q", x["q"], "|", " / ".join(x["options"]), "| right:", x["options"][x["answer"]])
    print("CHK   ->", x["why"])

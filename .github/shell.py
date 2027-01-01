from myapp.models import SiteFact
from myapp.pipeline.market import today
q = SiteFact.get(f"game_trivia:{today().isoformat()}") or {}
for x in q.get("questions", []):
    print("CHK", x["q"], "|", " / ".join(x["options"]), "|", x["why"])

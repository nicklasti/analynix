import time
from myapp.models import SiteFact
from myapp.pipeline.market import today
key = f"game_trivia:{today().isoformat()}"
for _ in range(40):
    q = SiteFact.get(key) or {}
    if q.get("retired"):
        break
    time.sleep(15)
print("CHK retired", len(q.get("retired") or []), "answers at", [x["answer"] for x in q.get("questions", [])])
for x in q.get("questions", []):
    print("CHK Q", x["q"], "|", " / ".join(x["options"]))
    print("CHK   ->", x["why"])

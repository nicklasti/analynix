import time
from myapp.models import SiteFact
from myapp.pipeline.market import today
key = f"game_trivia:{today().isoformat()}"
first = (SiteFact.get(key) or {}).get("questions", [{}])[0].get("q")
for _ in range(40):
    q = SiteFact.get(key) or {}
    if q.get("questions") and q["questions"][0].get("q") != first:
        break
    time.sleep(15)
print("CHK", key, "changed:", q["questions"][0].get("q") != first)
for x in q.get("questions", []):
    print("CHK", x["q"], "|", " / ".join(x["options"]), "|", x["why"])

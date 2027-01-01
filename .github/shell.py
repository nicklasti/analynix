from pathlib import Path
from django.conf import settings
from myapp.models import SiteFact
from myapp.pipeline.market import today
folder = Path(settings.DATABASES["default"]["NAME"]).parent
print("CHK markers", sorted(p.name for p in folder.glob("catch_up_*2027*")))
b = SiteFact.get("market_brief", {}) or {}
print("CHK brief", b.get("date"), "loved", len(b.get("loved") or []), "hated", len(b.get("hated") or []))
for side in ("loved", "hated"):
    for p in (b.get(side) or [])[:6]:
        print("CHK", side, p["ticker"], "-", p["why"])
d = today().isoformat()
c = SiteFact.get("game_connections:" + d)
print("CHK connections", d, bool(c))
for g in (c or {}).get("groups", []):
    print("CHK group", g["title"], "|", ", ".join(g["words"]))
t = SiteFact.get("game_trivia:" + d)
print("CHK trivia", bool(t), len((t or {}).get("questions", [])))
for q in (t or {}).get("questions", []):
    print("CHK q", q["q"], "|", " / ".join(q["options"]), "| answer:", q["options"][q["answer"]], "|", q["why"])
# 1757

import time
from myapp.models import SiteFact
for _ in range(40):
    b = SiteFact.get("market_brief") or {}
    if any(p.get("detail") for p in b.get("hated") or []):
        break
    time.sleep(15)
for s in ("loved", "hated"):
    ps = b.get(s) or []
    print("CHK", s, len(ps), "with detail:", sum(1 for p in ps if p.get("detail")))
    if ps:
        print("CHK", ps[0]["ticker"], "|", ps[0].get("why"), "|", ps[0].get("detail"))

import time
from myapp.models import SiteFact
for _ in range(40):
    bars = SiteFact.get("spotlight_bars") or {}
    b = SiteFact.get("market_brief") or {}
    if bars and any("strength" in p for p in b.get("loved") or []):
        break
    time.sleep(15)
print("CHK bars", len(bars), "sample", next(iter(bars.items()), (None, []))[0], len(next(iter(bars.values()), [])))
for s in ("loved", "hated"):
    ps = b.get(s) or []
    print("CHK", s, len(ps), [(p["ticker"], p.get("strength"), p.get("buzz")) for p in ps[:6]])

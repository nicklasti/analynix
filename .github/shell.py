import time
from myapp.models import SiteFact, StockInfo
for _ in range(40):
    bars = SiteFact.get("mover_bars") or {}
    if bars:
        break
    time.sleep(15)
print("CHK mover bars", {p: len(b) for p, b in bars.items()}, {p: len(next(iter(b.values()), [])) for p, b in bars.items()})
print("CHK anthropic", list(StockInfo.objects.filter(company_name__icontains="anthropic").values_list("name", "company_name")))

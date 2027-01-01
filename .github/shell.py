from pathlib import Path
from django.conf import settings
from myapp.models import StockInfo
folder = Path(settings.DATABASES["default"]["NAME"]).parent
print("CHK markers", sorted(p.name for p in folder.glob("catch_up_*2027*")))
rated = StockInfo.objects.filter(overall_rank__isnull=False)
print("CHK ebitda rated", rated.count(), "with growth", rated.filter(ebitda_growth_float__isnull=False).count())
for t in ("AAPL", "MSFT", "NVDA", "COST", "JPM"):
    s = StockInfo.objects.filter(name=t).first()
    print("CHK", t, s.ebitda_growth, s.ebitda_growth_grade, s.performance_grade, s.overall_grade)
# 1816

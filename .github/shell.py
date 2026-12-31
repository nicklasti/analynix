from myapp.models import StockInfo
rows = StockInfo.objects.filter(overall_rank__isnull=False).order_by("overall_rank").only(
    "name", "company_name", "mkt_cap", "quality", "performance_grade", "valuation_grade", "overall_rank", "industry")
print("TOP", StockInfo.objects.filter(overall_rank__isnull=False).count(), "rated")
for s in rows[:40]:
    q = s.quality or {}
    v = q.get("values") or {}
    cap = (s.mkt_cap or 0) / 1e9
    print(f"TOP {s.overall_rank:4} {s.name:6} {s.company_name[:28]:28} cap ${cap:7.2f}B perf {s.performance_grade:3} val {s.valuation_grade:3} "
          f"gp {v.get('gross_profitability')} roe {v.get('roe')} sh {v.get('share_change')} ag {v.get('asset_growth')} | {s.industry[:25]}")
for t in ("AAPL", "MSFT", "NVDA", "GOOGL", "META", "AMZN", "JPM", "COST", "V", "LLY"):
    s = StockInfo.objects.filter(name=t).first()
    if s:
        v = (s.quality or {}).get("values") or {}
        print(f"BIG {t:5} rank {s.overall_rank} grade {s.overall_grade} gp {v.get('gross_profitability')} roe {v.get('roe')} sh {v.get('share_change')} ag {v.get('asset_growth')}")
caps = [s.mkt_cap or 0 for s in rows[:100]]
print("TOP100 under $500M:", sum(c < 5e8 for c in caps), "under $2B:", sum(c < 2e9 for c in caps))

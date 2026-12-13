"""Prints how far the data jobs got: AI write-up versions and saved earnings.
Run by the deploy workflow's status job."""

from collections import Counter

from django.core.management.base import BaseCommand

from myapp.models import CompanyReport, StockInfo


class Command(BaseCommand):
    help = "Print counts of AI write-ups by prompt version and of saved earnings."

    def handle(self, *args, **options):
        versions, latest = Counter(), ""
        for analysis in StockInfo.objects.values_list("gpt_analysis", flat=True).iterator(chunk_size=500):
            if isinstance(analysis, dict) and analysis.get("as_of"):
                versions[analysis.get("version", 1)] += 1
                latest = max(latest, analysis.get("written_at", analysis["as_of"]) or "")
            else:
                versions["none"] += 1
        self.stdout.write(f"AI write-ups by version: {dict(versions)} latest {latest}")
        saved = sum(1 for e in CompanyReport.objects.values_list("earnings", flat=True).iterator(chunk_size=500)
                    if isinstance(e, dict) and e.get("history"))
        self.stdout.write(f"Earnings saved for {saved} stocks")

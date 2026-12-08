from django.core.management.base import BaseCommand

from myapp.pipeline.reports import REFRESH_DAYS, update_reports
from myapp.page_cache import clear_pages


class Command(BaseCommand):
    help = (
        "Fetch financial statements and top holders (Yahoo) and the latest SEC report for each stock, "
        "then have the AI write takeaways where they changed (if OPENAI_API_KEY is set)."
    )

    def add_arguments(self, parser):
        parser.add_argument("tickers", nargs="*", help="Only these tickers (default: every stock that needs it).")
        parser.add_argument("--limit", type=int, help="Stop after this many stocks (largest first).")
        parser.add_argument(
            "--max-age-days", type=float, default=REFRESH_DAYS, help="Skip reports fetched more recently than this."
        )
        parser.add_argument("--no-ai", action="store_true", help="Don't write AI takeaways.")

    def handle(self, *args, **options):
        tickers = [ticker.upper() for ticker in options["tickers"]] or None
        summary = update_reports(
            tickers=tickers, limit=options["limit"], max_age_days=options["max_age_days"], with_ai=not options["no_ai"]
        )
        self.stdout.write(
            self.style.SUCCESS(
                "Reports: {updated} updated, {failed} failed ({sec_failed} without SEC data); "
                "{ai_written} AI takeaways written, {ai_failed} failed.".format(**summary)
            )
        )
        clear_pages()  # so visitors see the new data right away

"""Past earnings (estimate vs reported EPS) from Yahoo for the stock pages' chart."""

from django.core.management.base import BaseCommand

from myapp.page_cache import clear_pages
from myapp.pipeline.earnings import update_earnings


class Command(BaseCommand):
    help = "Fetch each stock's past earnings: EPS estimate vs reported (Yahoo)."

    def add_arguments(self, parser):
        parser.add_argument("tickers", nargs="*")
        parser.add_argument("--recent", action="store_true", help="Only stocks that reported in the past few days.")

    def handle(self, *args, **options):
        result = update_earnings(options["tickers"] or None, recent=options["recent"])
        self.stdout.write(f"Earnings: {result}")
        clear_pages()

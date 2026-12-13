"""Q&A highlights from each stock's last earnings call (Motley Fool transcripts + AI)."""

from django.core.management.base import BaseCommand, CommandError

from myapp.page_cache import clear_pages
from myapp.pipeline.earnings_calls import update_earnings_calls


class Command(BaseCommand):
    help = "Summarise the Q&A of each stock's latest earnings call that isn't saved yet."

    def add_arguments(self, parser):
        parser.add_argument("tickers", nargs="*")

    def handle(self, *args, **options):
        result = update_earnings_calls([t.upper() for t in options["tickers"]] or None)
        self.stdout.write(f"Earnings calls: {result}")
        clear_pages()
        if result.get("skipped"):
            raise CommandError(f"Earnings calls skipped: {result['skipped']}")

"""The Track record page's numbers: this week's grade snapshot, the live record and
the back-test (see myapp/pipeline/backtest.py)."""

from django.core.management.base import BaseCommand

from myapp.page_cache import clear_pages
from myapp.pipeline.track_record import update_track_record


class Command(BaseCommand):
    help = "Save this week's grades, update the live record and rerun the back-test."

    def add_arguments(self, parser):
        parser.add_argument("--live-only", action="store_true", help="Skip the back-test.")

    def handle(self, *args, **options):
        saved = update_track_record(backtest=not options["live_only"])
        test = saved.get("backtest") or {}
        self.stdout.write(
            f"Track record: back-test {test.get('start')} to {test.get('end')}, "
            f"{test.get('stocks_per_month')} stocks a month; live periods {saved['live'].get('periods')}"
        )
        clear_pages()

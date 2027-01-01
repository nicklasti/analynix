import fcntl
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand


# Bump when a release needs every stock refreshed right away (a new metric, a new
# AI prompt): the next server start then runs a full update even if one finished
# recently. 2 = PEG ratio, news with company profiles, new AI write-ups (Dec 2026).
DATA_VERSION = 2


# A server start resumes an update that started this recently, skipping the steps
# it already finished; an older one starts over.
RESUME_WITHIN = timedelta(days=2)


def finished_marker():
    """A file next to the database recording when a full update last finished
    ("<ISO time> v<DATA_VERSION>"; older files hold just the time)."""
    return Path(settings.DATABASES["default"]["NAME"]).with_name("last_full_update.txt")


def started_marker():
    """A file next to the database recording when the latest full update started
    ("<ISO time> v<DATA_VERSION>"), then one line per finished step ("done <number>")."""
    return finished_marker().with_name("last_full_update_started.txt")


def read_marker(path):
    """(time, data version) from a marker file, or (None, 0) if there's none."""
    if not path.exists():
        return None, 0
    first_line = (path.read_text().strip().splitlines() or [""])[0]
    when, _, version = first_line.partition(" v")
    return datetime.fromisoformat(when), int(version or 1)


def needs_full_update(max_age_days):
    """Whether a server start should run a full update: none finished in the last
    max_age_days, the last one was cut short, or it predates DATA_VERSION."""
    finished, version = read_marker(finished_marker())
    started, _ = read_marker(started_marker())
    if finished is None or version < DATA_VERSION:
        return True
    if started is not None and started > finished:
        return True  # a restart or redeploy interrupted it
    return datetime.now(UTC) - finished >= timedelta(days=max_age_days)


class Command(BaseCommand):
    help = (
        "Refresh everything in order: fundamentals, prices, grades, news, AI analysis "
        "(if OPENAI_API_KEY is set), company reports, EBITDA growth, regrading after each slow step."
    )

    def add_arguments(self, parser):
        parser.add_argument("--skip-prices", action="store_true")
        parser.add_argument("--skip-ebitda", action="store_true", help="No longer used (kept for old commands).")
        parser.add_argument("--skip-news", action="store_true")
        parser.add_argument("--skip-ai", action="store_true")
        parser.add_argument("--skip-reports", action="store_true")
        parser.add_argument("--min-market-cap", help='Passed to update_fundamentals, e.g. "+Small (over $300mln)".')
        parser.add_argument(
            "--if-older-than",
            type=float,
            metavar="DAYS",
            help="Only run if no full update has finished in this many days, the last one was cut short, or "
            "it predates DATA_VERSION (used when the server starts, so a restart in the middle of an "
            "update picks it up again).",
        )

    def handle(self, *args, **options):
        # One full update at a time: a second one (e.g. the catch-up's, started next to the
        # server start's) waits here, then sees the first one just finished and skips.
        lock = finished_marker().with_name("full_update.lock").open("w")
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            self.run(options)
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)
            lock.close()

    def run(self, options):
        if options["if_older_than"] is not None and not needs_full_update(options["if_older_than"]):
            finished, _ = read_marker(finished_marker())
            self.stdout.write(f"Skipping: the last full update finished {finished:%Y-%m-%d %H:%M} UTC.")
            return

        done = self.steps_already_done(resume=options["if_older_than"] is not None)
        if not done:
            started_marker().write_text(f"{datetime.now(UTC).isoformat()} v{DATA_VERSION}\n")
        started = time.monotonic()
        steps = [("update_fundamentals", {"min_market_cap": options["min_market_cap"]})]
        if not options["skip_prices"]:
            steps.append(("update_prices", {}))
        # Grade early so the site has current grades while the slow steps run.
        steps.append(("grade_stocks", {}))
        # News first: it also fetches the company profiles and analyst ratings the AI reads.
        if not options["skip_news"]:
            steps.append(("update_news", {}))
            # The economic calendar and the week-in-the-markets brief the AI write-ups read.
            steps.append(("update_market", {}))
        if not options["skip_ai"] and settings.OPENAI_API_KEY:
            # Redo write-ups from last Saturday too (a 7-day limit would skip them until the
            # week after). Regrades itself, so the AI grades count.
            steps.append(("ai_analysis", {"max_age_days": 6}))
        # Statements, holders and SEC reports (and their AI takeaways, where they changed).
        if not options["skip_reports"]:
            steps.append(("update_reports", {}))
            steps.append(("update_earnings", {}))
        # Regrade with the new statements (EBITDA growth comes from them; the old one-page-
        # per-stock finviz EBITDA step took three hours and is no longer run).
        steps.append(("grade_stocks", {}))
        # Save this week's grades and rerun the back-test for the Track record page.
        steps.append(("track_record", {}))
        for number, (name, kwargs) in enumerate(steps):
            if number in done:
                self.stdout.write(f"--- {name}: already done before the restart")
                continue
            self.stdout.write(f"--- {name}")
            call_command(name, **{k: v for k, v in kwargs.items() if v is not None})
            with started_marker().open("a") as marker:
                marker.write(f"done {number}\n")

        finished_marker().write_text(f"{datetime.now(UTC).isoformat()} v{DATA_VERSION}")
        minutes = (time.monotonic() - started) / 60
        self.stdout.write(self.style.SUCCESS(f"Everything refreshed in {minutes:.0f} minutes."))

    @staticmethod
    def steps_already_done(resume):
        """Step numbers an interrupted update (from the last RESUME_WITHIN) finished
        before a restart, so a server start carries on from there. Empty otherwise."""
        if not resume:
            return set()
        started, version = read_marker(started_marker())
        finished, _ = read_marker(finished_marker())
        if started is None or version != DATA_VERSION or datetime.now(UTC) - started > RESUME_WITHIN:
            return set()
        if finished is not None and finished >= started:
            return set()
        lines = started_marker().read_text().splitlines()[1:]
        return {int(line.split()[1]) for line in lines if line.startswith("done ")}

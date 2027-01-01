"""Run the data-update jobs on a schedule.

The Docker container runs this next to the web server, in place of the old
django-crontab + cron setup (cron also drops the environment variables that now
hold the secrets).
"""

import logging
import time
from datetime import UTC, datetime, timedelta

from django.core.management import call_command
from django.core.management.base import BaseCommand

from myapp.models import SiteFact

log = logging.getLogger(__name__)

# (weekdays with Monday = 0, hour, minute in UTC, commands run one after another)
SCHEDULE = [
    # Weeknights after the US market closes (5:30 pm New York time in winter):
    # closing prices for the charts, fresh headlines, the economic calendar and the
    # market brief, then AI write-ups for any stock that doesn't have one from the
    # past week (usually none, so it's cheap). New earnings call transcripts get their
    # Q&A highlights before the write-ups, which use them.
    ((0, 1, 2, 3, 4), 22, 30, ("update_prices", "update_news", "update_market", "update_earnings --recent", "update_earnings_calls", "ai_analysis")),
    # Saturday 1 am New York time: fundamentals, prices, grades, EBITDA, headlines, AI.
    ((5,), 6, 0, ("update_all",)),
    # Every day just after midnight New York time (1:05 am in summer): the day's market
    # connections puzzle and news trivia.
    ((0, 1, 2, 3, 4, 5, 6), 5, 5, ("make_games",)),
]


# Scheduled runs skipped because the full update ran early (UTC dates of the runs).
# The New Year's Day release ran this week's Saturday update on Jan 1, 2027, so that
# night's weeknight refresh (market closed) and the Jan 2 Saturday run are skipped.
# Every other night and Saturday runs as usual.
SKIP_DATES = {"2027-01-01", "2027-01-02"}


def skipped(when, commands):
    return when.date().isoformat() in SKIP_DATES and "make_games" not in commands


def next_run(now, weekdays, hour, minute):
    """The first time after `now` that falls on one of `weekdays` at hour:minute."""
    for days_ahead in range(8):
        candidate = (now + timedelta(days=days_ahead)).replace(hour=hour, minute=minute, second=0, microsecond=0)
        if candidate.weekday() in weekdays and candidate > now:
            return candidate
    raise ValueError("weekdays must not be empty")


class Command(BaseCommand):
    help = "Prices, headlines and missing AI write-ups on weeknights, everything on Saturdays, forever."

    def handle(self, *args, **options):
        while True:
            now = datetime.now(UTC)
            when, commands = min((next_run(now, *job[:3]), job[3]) for job in SCHEDULE)
            self.stdout.write(f"Next job: {', '.join(commands)} at {when:%Y-%m-%d %H:%M} UTC")
            time.sleep(max(0.0, (when - datetime.now(UTC)).total_seconds()))
            if skipped(when, commands):
                self.stdout.write(f"Skipping {', '.join(commands)}: it already ran early this week")
                time.sleep(60)
                continue
            for command in commands:
                try:
                    call_command(*command.split())  # e.g. "update_earnings --recent"
                except Exception:
                    log.exception("Scheduled job %s failed", command)
            if "update_prices" in commands:
                # Shown on the About page as the last weeknight refresh.
                SiteFact.put("weeknight_refresh", datetime.now(UTC).isoformat())

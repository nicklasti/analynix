"""One-off work a release needs, run once in the background when the server starts.

Each release that needs data the weekly update hasn't fetched yet adds a CATCH_UP
entry. Its steps run in order, the first time a server starts with it; a marker
file next to the database records that they're done, so later restarts skip them.
(A restart part-way through runs them again; each step skips what it already did.)
"""

import logging
import shutil
import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand

log = logging.getLogger(__name__)

# name -> (steps run one after another, steps run alongside them)
CATCH_UP = {
    # Dec 2026: group grades and ranks, the list table, extra statistics, insider
    # trades, financial statements, holders and SEC reports for every stock.
    "reports-2026-12": (
        ["backup", "grade_stocks", "update_reports", "grade_stocks"],
        ["update_news"],
    ),
    # Dec 8, 2026: fund-flow columns for the lists, the first economic calendar and
    # market brief, then every AI write-up redone with today's date and that context.
    "market-2026-12": (
        ["backup", "grade_stocks", "update_market", "ai_analysis"],
        [],
    ),
    # Dec 13, 2026: fund flows in dollars (regrade), the trending list (market brief),
    # volume for the accumulation grade (prices), past earnings for the stock pages, then
    # every AI write-up redone with a company description and catalysts.
    "flows-2026-12": (["grade_stocks", "update_market", "update_prices", "update_earnings", "ai_analysis"], []),
    # Dec 13, 2026: Q&A highlights from each stock's last earnings call, and Nasdaq's next
    # earnings date where finviz and Yahoo have none (before the write-ups, which use both).
    "calls-2026-12": (["update_earnings_calls", "update_earnings --missing-next"], []),
    # Dec 13, 2026: AI write-ups with more depth, Yahoo's next earnings date and m/d dates
    # (prompt version 6). Not marked done until the OpenAI key works.
    "ai-v6-2026-12": (["ai_analysis"], []),
    # Dec 28, 2026: the Track record page (first grade snapshot and the back-test).
    "track-2026-12": (["track_record"], []),
    # The first run's top-vs-bottom-fifth numbers sorted tied scores by return: redo it.
    "track-2026-12b": (["track_record"], []),
    # Dec 29, 2026: test other grading formulas (results in the log and SiteFact).
    "experiments-2026-12": (["grade_experiments"], []),
    # Dec 29, 2026: the overall grade now comes from the quality measures; regrade, then
    # redo the back-test with the new formula (from the saved data: minutes, not an hour).
    "quality-2026-12": (["grade_stocks", "track_record"], []),
    # Dec 31, 2026: classic metrics, quality and momentum blended, extremes capped,
    # companies under $300M unrated.
    "blend-2026-12": (["grade_stocks", "track_record"], []),
    # Dec 31, 2026: the quality grade in the lists (regrade fills StockSummary).
    "list-quality-2026-12": (["grade_stocks"], []),
    # Jan 1, 2027: this week's full Saturday update, run early (market closed for New
    # Year's Day; Jan 2's run is skipped). It fills the Biggest Movers list (after prices)
    # and Spotlight (market brief).
    "movers-2027-01": (["update_movers", "update_all --if-older-than 1"], []),
    # Jan 1, 2027: the longer Spotlight lists (up to 40 a side, from the 400 biggest stocks).
    "spotlight-2027-01": (["update_market"], []),
    # Spotlight again, for the love scores and hourly candles.
    "spotlight-love-2027-01": (["update_market"], []),
    # And once more for the longer write-up in each row's dropdown.
    "spotlight-detail-2027-01": (["update_market"], []),
    # A fresh trivia quiz to try the 40-second timer (word and categories are kept).
    "trivia-redo-2027-01": (["make_games --force --only trivia"], []),
    # Candles for the movers charts (1D / 1W / 1M).
    "mover-candles-2027-01": (["update_movers"], []),
    # 10 new trivia questions with fuller answers and shuffled choices.
    "trivia-redo-2027-01b": (["make_games --force --only trivia"], []),
    # Jan 1, 2027: the first daily connections puzzle and trivia quiz.
    "games-2027-01": (["make_games"], []),
    # Better puzzle and Spotlight prompts: redo today's games and the Spotlight lists.
    "games-2027-01b": (["make_games --force", "update_market"], []),
    # EBITDA growth now comes from the yearly statements (no more three-hour finviz step).
    "ebitda-2027-01": (["grade_stocks"], []),
    # Tickers after the company names in today's trivia (the puzzles themselves are kept).
    "trivia-tickers-2027-01": (["make_games --fix-tickers"], []),
}


def data_folder():
    return Path(settings.DATABASES["default"]["NAME"]).parent


def backup_database():
    """A copy of the database in backups/ next to it (only the latest one is kept),
    taken without stopping the site. Skipped when the disk is short on space."""
    database = Path(settings.DATABASES["default"]["NAME"])
    folder = data_folder() / "backups"
    folder.mkdir(exist_ok=True)
    recent = [p for p in folder.glob("db-*.sqlite3") if datetime.now(UTC).timestamp() - p.stat().st_mtime < 86400]
    if recent:
        log.info("A backup from the last day already exists (%s); not taking another", recent[0].name)
        return recent[0]
    if shutil.disk_usage(folder).free < database.stat().st_size * 2.5:
        log.warning("Not enough free disk space for a database backup; skipping it")
        return None
    target = folder / f"db-{datetime.now(UTC):%Y%m%d-%H%M}.sqlite3"
    source = sqlite3.connect(database)
    copy = sqlite3.connect(target)
    with copy:
        source.backup(copy, pages=2000, sleep=0.05)
    copy.close()
    source.close()
    for old in folder.glob("db-*.sqlite3"):
        if old != target:
            old.unlink()
    return target


class Command(BaseCommand):
    help = "Run the one-off data work new releases need (see CATCH_UP), once."

    def handle(self, *args, **options):
        for name, (steps, alongside) in CATCH_UP.items():
            marker = data_folder() / f"catch_up_{name}.done"
            if marker.exists():
                continue
            self.stdout.write(f"Catch-up {name}: starting")
            side = [threading.Thread(target=self.run_step, args=(step,), daemon=True) for step in alongside]
            for thread in side:
                thread.start()
            failed = [step for step in steps if not self.run_step(step)]
            for thread in side:
                thread.join()
            if failed:
                # Not marked done, so the next server start tries again.
                self.stdout.write(self.style.ERROR(f"Catch-up {name}: {', '.join(failed)} failed; will retry next start"))
                continue
            marker.write_text(datetime.now(UTC).isoformat())
            self.stdout.write(self.style.SUCCESS(f"Catch-up {name}: done"))

    def run_step(self, step):
        self.stdout.write(f"--- catch-up: {step}")
        try:
            if step == "backup":
                self.stdout.write(f"Database backed up to {backup_database()}")
            elif step == "ai_analysis":
                call_command(step, "--strict")  # a bad API key leaves the catch-up to retry
            else:
                call_command(*step.split())  # e.g. "update_earnings --missing-next"
        except Exception:
            log.exception("Catch-up step %s failed", step)
            return False
        return True

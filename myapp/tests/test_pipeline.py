import json
import math
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase, TestCase, override_settings

from myapp.management.commands.run_scheduler import SCHEDULE, next_run
from myapp.management.commands.update_all import DATA_VERSION
from myapp.models import StockInfo
from myapp.pipeline.ai_analysis import PROMPT_VERSION, parse_grade, run_ai_analysis
from myapp.pipeline.formatting import human_format, parse_number, percent
from myapp.pipeline.fundamentals import all_industries, fetch_screener_pages, stock_fields, with_block_retries
from myapp.pipeline.ebitda import is_quarter, ttm_growth
from myapp.pipeline.news import mentions_company, merge_news, parse_yahoo_item, recent_news, safe_link, update_news

# Two rows as the finviz screener returned them (Nov 2026).
HERSHEY = {
    "Ticker": "HSY",
    "Company": "Hershey Company",
    "Sector": "Consumer Defensive",
    "Industry": "Confectioners",
    "Market Cap": 3.546e10,
    "P/E": 22.76,
    "Fwd P/E": 18.67,
    "PEG": 2.59,
    "P/S": 2.89,
    "P/B": 7.27,
    "EPS": 7.75,
    "Sales YoY TTM": "6.69%",
    "EPS Next Y": "8.78%",
    "Outstanding": 1.4636e8,
    "Float": 1.4498e8,
    "Short Float": "6.60%",
    "Short Ratio": 6.36,
    "Profit M": 0.1463,
    "Beta": 0.06,
    "Avg Volume": 1510000.0,
    "Price": 176.43,
    "Book/sh": "24.26",
    "Income": "1.79B",
    "Sales": "12.26B",
}
SOW_GOOD = dict(
    HERSHEY,
    Ticker="SOWG",
    **{"P/E": math.nan, "Fwd P/E": math.nan, "PEG": math.nan, "P/B": math.nan, "EPS": -28.3, "Book/sh": "-0.27", "Income": "-21.86M"},
)


class FormattingTests(SimpleTestCase):
    def test_parse_number(self):
        self.assertEqual(parse_number("1.79B"), 1.79e9)
        self.assertEqual(parse_number("-6.02M"), -6.02e6)
        self.assertAlmostEqual(parse_number("6.60%"), 0.066)
        self.assertEqual(parse_number(22.76), 22.76)
        for missing in ("-", "", None, math.nan, "n/a"):
            self.assertIsNone(parse_number(missing))

    def test_human_format(self):
        self.assertEqual(human_format(1234567), "1.23M")
        self.assertEqual(human_format(-6.02e6), "-6.02M")
        self.assertEqual(human_format(3.546e10), "35.5B")
        self.assertEqual(human_format(0), "0")
        self.assertEqual(human_format(None), "N/A")
        self.assertEqual(percent(0.0296), "2.96%")


class FundamentalsTests(SimpleTestCase):
    def test_screener_row_to_fields(self):
        fields = stock_fields(HERSHEY)
        self.assertEqual(fields["company_name"], "Hershey Company")
        self.assertEqual((fields["pe_float"], fields["pe"]), (22.76, "22.76"))
        self.assertEqual(fields["rev_growth"], "6.69%")  # TTM, not the latest quarter
        self.assertAlmostEqual(fields["eps_growth_fwd_float"], 0.0878)
        self.assertEqual(fields["profit"], 1.79e9)
        self.assertEqual(fields["revenue_short"], "12.3B")
        self.assertEqual(fields["book_value"], "3.55B")  # 24.26 per share x 146M shares
        self.assertAlmostEqual(fields["short_float_float"], 0.066)
        self.assertEqual(fields["dtc"], 6.36)
        self.assertEqual((fields["peg_float"], fields["peg"]), (2.59, "2.59"))

    def test_missing_values_are_none_not_zero(self):
        fields = stock_fields(SOW_GOOD)
        self.assertIsNone(fields["pe_float"])
        self.assertIsNone(fields["peg_float"])
        self.assertEqual(fields["pe"], "N/A")
        self.assertIsNone(fields["pb_float"])
        self.assertEqual(fields["bvps"], -0.27)  # negative book value, so no P/B grade
        self.assertEqual(fields["eps_float"], -28.3)


class FetchPagesTests(SimpleTestCase):
    def test_fetches_every_industry_page_by_page(self):
        import pandas as pd

        page_sizes = {("Banks", 1): 20, ("Banks", 2): 3, ("Gold", 1): 7}
        requested = []

        class FakeScreener:
            size = 20

            def set_filter(self, filters_dict):
                self.industry = filters_dict["Industry"]

            def screener_view(self, columns, verbose, select_page):
                requested.append((self.industry, select_page))
                count = page_sizes.get((self.industry, select_page), 0)
                return pd.DataFrame([dict(HERSHEY, Industry="")] * count) if count else None

        with (
            mock.patch("finvizfinance.screener.custom.Custom", FakeScreener),
            mock.patch("myapp.pipeline.fundamentals.all_industries", return_value=["Banks", "Gold"]),
            mock.patch("myapp.pipeline.fundamentals.time.sleep"),
        ):
            pages = list(fetch_screener_pages())
        self.assertEqual([len(rows) for rows in pages], [20, 3, 7])
        self.assertEqual(requested, [("Banks", 1), ("Banks", 2), ("Gold", 1)])  # stops after a short page
        # A blank Industry cell is filled in with the industry that was asked for.
        self.assertEqual({row["Industry"] for rows in pages for row in rows}, {"Banks", "Gold"})

    def test_industry_list_skips_funds_and_shells(self):
        industries = all_industries()
        self.assertGreater(len(industries), 100)
        for skipped in ("Any", "Stocks only (ex-Funds)", "Exchange Traded Fund", "Shell Companies", "Closed-End Fund - Debt"):
            self.assertNotIn(skipped, industries)


class EbitdaTests(SimpleTestCase):
    def test_ttm_growth(self):
        # NVDA, Nov 2026 (millions): latest four quarters vs the four before.
        quarters = [64861, 54533, 45110, 36761, 29109, 22249, 24577, 22347, 19075]
        self.assertAlmostEqual(ttm_growth(quarters), 201265 / 98282 - 1)
        self.assertIsNone(ttm_growth(quarters[:7]))  # not enough history
        self.assertIsNone(ttm_growth([5, 5, 5, 5, -10, -10, -10, -10]))  # growth off a loss means nothing
        self.assertIsNone(ttm_growth([5, None, 5, 5, 5, 5, 5, 5]))

    def test_quarter_lengths(self):
        self.assertTrue(is_quarter("3 Months"))
        self.assertTrue(is_quarter("13 Weeks"))  # retailers
        self.assertFalse(is_quarter("6 Months"))  # half-year reporting
        self.assertTrue(is_quarter("-"))


class NewsLinkTests(SimpleTestCase):
    def test_safe_link(self):
        self.assertEqual(safe_link("https://finance.yahoo.com/news/x.html"), "https://finance.yahoo.com/news/x.html")
        self.assertEqual(safe_link("/news/123/story"), "https://finviz.com/news/123/story")
        self.assertEqual(safe_link("javascript:alert(1)"), "")
        self.assertEqual(safe_link(""), "")


class NewsMergeTests(SimpleTestCase):
    def test_keeps_a_rolling_week_one_copy_per_story_newest_first(self):
        today = date(2026, 12, 5)
        saved = [
            {"Article": "Old story", "Source": "AP", "Date": "2026-11-20T09:00"},  # over a week old
            {"Article": "Chip demand surges!", "Source": "Reuters", "Link": "https://r/1", "Date": "2026-12-01T10:00"},
            {"Article": "Undated", "Source": "X"},
        ]
        fresh = [
            {"Article": "chip demand surges", "Source": "Yahoo", "Link": "https://y/1", "Date": "2026-12-01T10:05", "Image": "https://img/1"},
            {"Article": "New story", "Source": "CNBC", "Link": "https://c/1", "Date": "2026-12-04T16:00"},
        ]
        merged = merge_news(saved, fresh, today=today)
        self.assertEqual([item["Article"] for item in merged], ["New story", "chip demand surges"])
        self.assertEqual(merged[1]["Image"], "https://img/1")

    def test_keeps_the_saved_copys_missing_picture(self):
        today = date(2026, 12, 5)
        saved = [{"Article": "A", "Source": "AP", "Link": "https://a", "Date": "2026-12-04"}]
        fresh = [{"Article": "A", "Source": "AP", "Link": "https://a", "Date": "2026-12-04", "Image": "https://img"}]
        self.assertEqual(merge_news(saved, fresh, today=today)[0]["Image"], "https://img")

    def test_yahoo_item(self):
        raw = {
            "id": "x",
            "content": {
                "title": "Apple  unveils a thing",
                "pubDate": "2026-12-04T15:30:00Z",
                "provider": {"displayName": "Reuters"},
                "canonicalUrl": {"url": "https://finance.yahoo.com/news/a.html"},
                "clickThroughUrl": None,
                "thumbnail": {
                    "originalUrl": "https://s.yimg.com/orig.jpg",
                    "resolutions": [
                        {"url": "https://s.yimg.com/orig.jpg", "tag": "original"},
                        {"url": "https://s.yimg.com/small.jpg", "tag": "170x128"},
                    ],
                },
            },
        }
        item = parse_yahoo_item(raw)
        self.assertEqual(item["Article"], "Apple unveils a thing")
        self.assertEqual(item["Source"], "Reuters")
        self.assertEqual(item["Link"], "https://finance.yahoo.com/news/a.html")
        self.assertEqual(item["Image"], "https://s.yimg.com/small.jpg")
        self.assertEqual(item["Date"], "2026-12-04T10:30")  # New York time
        self.assertIsNone(parse_yahoo_item({"content": {"title": "No link"}}))


class NewsRelevanceTests(SimpleTestCase):
    def test_mentions_company(self):
        self.assertTrue(mentions_company("Apple's Biggest Cash Cow Faces New Threat", "AAPL", "Apple Inc"))
        self.assertTrue(mentions_company("Is AAPL a buy?", "AAPL", "Apple Inc"))
        self.assertFalse(mentions_company("Bitcoin falls below $50,000", "AAPL", "Apple Inc"))
        self.assertFalse(mentions_company("Pineapple prices jump", "AAPL", "Apple Inc"))  # whole words only
        self.assertTrue(mentions_company("Hershey raises prices", "HSY", "The Hershey Company"))
        # A generic first word needs the second one too.
        self.assertTrue(mentions_company("General Motors recalls trucks", "GM", "General Motors Company"))
        self.assertFalse(mentions_company("General Electric beats", "GM", "General Motors Company"))
        # Short tickers only count in capitals, as a whole word.
        self.assertFalse(mentions_company("a deal is done", "A", "Agilent Technologies Inc"))

    def test_old_unfiltered_yahoo_stories_are_hidden(self):
        from datetime import date

        today = date.today().isoformat()
        saved = [
            {"Article": "Bitcoin slides", "Source": "TheStreet", "Date": today, "Image": "https://i/1"},  # old Yahoo, off topic
            {"Article": "Apple unveils glasses", "Source": "Reuters", "Date": today, "Image": "https://i/2"},
            {"Article": "3 stocks to buy now", "Source": "Motley Fool", "Date": today},  # finviz: kept
            {"Article": "Market wrap", "Source": "Yahoo", "Date": today, "Image": "https://i/3", "Via": "Yahoo"},  # filtered when fetched
        ]
        titles = [item["Article"] for item in recent_news(saved, ticker="AAPL", company="Apple Inc")]
        self.assertEqual(sorted(titles), ["3 stocks to buy now", "Apple unveils glasses", "Market wrap"])


class UpdateNewsTests(TestCase):
    def test_saves_headlines_profile_and_ratings_and_survives_a_yahoo_failure(self):
        today = date.today().isoformat()
        StockInfo.objects.create(
            name="HSY", stock_news=[{"Article": "Earlier story", "Source": "AP", "Date": today + "T08:00"}]
        )
        page = {
            "headlines": [{"Article": "Cocoa prices fall", "Source": "Reuters", "Link": "https://r", "Date": today + "T09:00"}],
            "ratings": [{"date": today, "firm": "Barclays", "action": "Upgrade", "rating": "Buy", "price_target": "$200"}],
            "facts": {"ROE": "40%"},
            "profile": "Hershey makes chocolate.",
        }
        with (
            mock.patch("myapp.pipeline.news.fetch_finviz_page", return_value=page),
            mock.patch("myapp.pipeline.news.fetch_yahoo_news", side_effect=RuntimeError("Yahoo is down")),
            mock.patch("myapp.pipeline.news.time.sleep"),
        ):
            summary = update_news(delay=0)
        self.assertEqual(summary["updated"], 1)
        stock = StockInfo.objects.get(name="HSY")
        self.assertEqual([item["Article"] for item in stock.stock_news], ["Cocoa prices fall", "Earlier story"])
        self.assertEqual(stock.profile, "Hershey makes chocolate.")
        self.assertEqual(stock.analyst_ratings[0]["firm"], "Barclays")
        self.assertEqual(stock.key_facts, {"ROE": "40%"})


class BlockRetryTests(SimpleTestCase):
    def test_waits_and_retries_while_blocked(self):
        class Blocked(Exception):
            pass

        calls = []

        def fetch():
            calls.append(1)
            if len(calls) < 3:
                raise Blocked
            return "page"

        with mock.patch("myapp.pipeline.fundamentals.time.sleep") as sleep:
            self.assertEqual(with_block_retries(fetch, Blocked, "test"), "page")
        self.assertEqual([c.args[0] for c in sleep.call_args_list], [30, 60])

    def test_gives_up_eventually(self):
        class Blocked(Exception):
            pass

        def fetch():
            raise Blocked

        with mock.patch("myapp.pipeline.fundamentals.time.sleep"), self.assertRaises(Blocked):
            with_block_retries(fetch, Blocked, "test")


class AnalyzeStockTests(TestCase):
    def test_reply_is_saved_under_the_keys_the_page_uses(self):
        import json
        from types import SimpleNamespace

        from myapp.models import StockInfo
        from myapp.pipeline.ai_analysis import analyze_stock

        reply = {
            "description": "Makes  chips.",
            "news": "n",
            "strengths": ["Strong brand", "  "],
            "weaknesses": "One weakness",
            "opportunities": ["o1", "o2"],
            "threats": ["t1"],
            "catalysts": ["Earnings Jan 28"],
            "grade": "b plus",
        }
        response = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(reply)))],
            usage=SimpleNamespace(prompt_tokens=900, completion_tokens=300),
        )
        client = mock.Mock()
        client.chat.completions.create.return_value = response
        stock = StockInfo(
            name="HSY",
            company_name="Hershey Company",
            overall_grade="B-",
            pe="22.76",
            pe_grade="C+",
            profile="Hershey makes chocolate.",
            key_facts={"Earnings": "Nov 19 AMC"},
            analyst_ratings=[{"date": "2026-12-01", "firm": "Barclays", "action": "Upgrade", "rating": "Hold -> Buy"}],
            stock_news=[{"Article": "Cocoa prices fall", "Source": "Reuters", "Date": date.today().isoformat()}],
        )

        context = {"today": "2026-12-08", "market_this_week": {"headline": "Chip stocks slide."}}
        analysis, tokens = analyze_stock(client, "test-model", stock, context)
        messages = client.chat.completions.create.call_args.kwargs["messages"]
        self.assertIn("2026-12-08", messages[1]["content"])  # today's date and the market come first
        self.assertIn("Chip stocks slide.", messages[1]["content"])

        self.assertEqual(tokens, (900, 300))
        self.assertEqual(analysis["grade"], "B+")
        self.assertEqual(analysis["description"], "Makes chips.")
        self.assertEqual(analysis["strengths"], ["Strong brand"])
        self.assertEqual(analysis["weaknesses"], ["One weakness"])  # a lone string becomes a list
        self.assertEqual((analysis["opportunities"], analysis["threats"]), (["o1", "o2"], ["t1"]))
        self.assertEqual(analysis["catalysts"], ["Earnings Jan 28"])
        self.assertEqual(analysis["version"], PROMPT_VERSION)
        self.assertEqual(analysis["model"], "test-model")
        self.assertTrue(analysis["as_of"])  # marks it as current, so its grade counts
        sent = client.chat.completions.create.call_args.kwargs
        self.assertEqual(sent["response_format"], {"type": "json_object"})
        payload = sent["messages"][-1]["content"]
        self.assertIn('"P/E (TTM)": {"value": "22.76"', payload)
        # finviz still shows last quarter's earnings date: it's sent as already past.
        self.assertIn('"last_earnings_report": "11/19 after the close"', payload)
        self.assertNotIn("next_earnings_report", payload)
        self.assertNotIn("overall", payload.lower())  # the model never sees the overall rating
        self.assertIn("Hershey makes chocolate.", payload)
        self.assertIn("Barclays", payload)
        self.assertIn("Cocoa prices fall", payload)


@override_settings(OPENAI_API_KEY="test-key", OPENAI_MODEL="test-model")
class RunAiAnalysisTests(TestCase):
    def test_stalest_first_and_ungraded_skipped(self):
        today = date.today()

        def stock(name, grade, days_ago=None, mkt_cap=None, version=PROMPT_VERSION):
            analysis = (
                {"grade": "B", "as_of": (today - timedelta(days=days_ago)).isoformat(), "version": version}
                if days_ago
                else {}
            )
            StockInfo.objects.create(name=name, overall_grade=grade, gpt_analysis=analysis, mkt_cap=mkt_cap)

        stock("AAA", "B", days_ago=10, mkt_cap=1e12)
        stock("BBB", "C")  # never analysed: goes first
        stock("CCC", "A", days_ago=40, mkt_cap=5e12)  # biggest company of the rest
        stock("DDD", "N/A")  # no overall grade: skipped
        stock("EEE", "B", days_ago=2)  # analysed this week: skipped
        stock("FFF", "B", days_ago=2, mkt_cap=1e9, version=1)  # this week, but from the old prompt

        reply = {"metrics": "m", "news": "n", "strengths": "s", "weaknesses": "w", "thesis": "t", "grade": "B"}
        client = mock.Mock()
        client.chat.completions.create.return_value = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(reply)))],
            usage=SimpleNamespace(prompt_tokens=800, completion_tokens=500),
        )
        with mock.patch("openai.OpenAI", return_value=client):
            summary = run_ai_analysis(workers=1)

        sent = [json.loads(c.kwargs["messages"][-1]["content"])["ticker"] for c in client.chat.completions.create.call_args_list]
        self.assertEqual(sent, ["BBB", "CCC", "AAA", "FFF"])
        self.assertEqual((summary["analysed"], summary["input_tokens"], summary["output_tokens"]), (4, 3200, 2000))
        self.assertEqual(StockInfo.objects.get(name="BBB").gpt_analysis["as_of"], today.isoformat())


class AiGradeParsingTests(SimpleTestCase):
    def test_parse_grade(self):
        # The old regex turned "A+" into "A" (it tried "A" before "A+").
        self.assertEqual(parse_grade("A+"), "A+")
        self.assertEqual(parse_grade("b plus"), "B+")
        self.assertEqual(parse_grade("Grade: A-."), "A-")
        self.assertEqual(parse_grade("F-"), "F-")
        self.assertEqual(parse_grade("Excellent"), "N/A")
        self.assertEqual(parse_grade("ABC"), "N/A")
        self.assertEqual(parse_grade(None), "N/A")


class SchedulerTests(SimpleTestCase):
    def test_next_runs(self):
        prices, weekly, games = SCHEDULE
        self.assertEqual(next_run(datetime(2026, 11, 14, 6, 0, tzinfo=UTC), *games[:3]), datetime(2026, 11, 14, 5, 5, tzinfo=UTC) + timedelta(days=1))
        monday_night = datetime(2026, 11, 9, 23, 0, tzinfo=UTC)
        self.assertEqual(next_run(monday_night, *prices[:3]), datetime(2026, 11, 10, 22, 30, tzinfo=UTC))
        self.assertEqual(next_run(monday_night, *weekly[:3]), datetime(2026, 11, 14, 6, 0, tzinfo=UTC))


class UpdateAllTests(SimpleTestCase):
    def run_update_all(self, marker, **options):
        from io import StringIO

        from django.core.management import call_command

        with (
            mock.patch("myapp.management.commands.update_all.finished_marker", return_value=marker),
            mock.patch("myapp.management.commands.update_all.started_marker", return_value=marker.with_name("started.txt")),
            mock.patch("myapp.management.commands.update_all.call_command") as step,
            override_settings(OPENAI_API_KEY="test-key"),
        ):
            call_command("update_all", stdout=StringIO(), **options)
        return [c.args[0] for c in step.call_args_list]

    def test_skips_if_a_full_update_finished_recently(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as folder:
            marker = Path(folder) / "last_full_update.txt"
            marker.write_text(f"{datetime.now(UTC).isoformat()} v{DATA_VERSION}")
            self.assertEqual(self.run_update_all(marker, if_older_than=6), [])

    def test_resumes_an_update_a_restart_cut_short(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as folder:
            marker = Path(folder) / "last_full_update.txt"
            marker.write_text(f"{(datetime.now(UTC) - timedelta(days=2)).isoformat()} v{DATA_VERSION}")
            marker.with_name("started.txt").write_text(datetime.now(UTC).isoformat())
            self.assertIn("update_fundamentals", self.run_update_all(marker, if_older_than=6))

    def test_a_restart_carries_on_from_the_step_it_was_on(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as folder:
            marker = Path(folder) / "last_full_update.txt"
            marker.write_text(f"{(datetime.now(UTC) - timedelta(days=7)).isoformat()} v{DATA_VERSION}")
            started = marker.with_name("started.txt")
            started.write_text(f"{datetime.now(UTC).isoformat()} v{DATA_VERSION}\ndone 0\ndone 1\ndone 2\n")
            steps = self.run_update_all(marker, if_older_than=6)
            self.assertEqual(
                steps, ["update_news", "update_market", "ai_analysis", "update_reports", "update_earnings", "update_ebitda", "grade_stocks", "track_record"]
            )
            self.assertIn("done 7", started.read_text())
            # The weekly run (no --if-older-than) always starts from the top.
            started.write_text(f"{datetime.now(UTC).isoformat()} v{DATA_VERSION}\ndone 0\n")
            marker.write_text(f"{(datetime.now(UTC) - timedelta(days=7)).isoformat()} v{DATA_VERSION}")
            self.assertEqual(self.run_update_all(marker)[0], "update_fundamentals")

    def test_runs_after_a_release_that_needs_fresh_data(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as folder:
            marker = Path(folder) / "last_full_update.txt"
            marker.write_text(datetime.now(UTC).isoformat())  # old format: data version 1
            self.assertIn("ai_analysis", self.run_update_all(marker, if_older_than=6))
            self.assertTrue(marker.read_text().endswith(f" v{DATA_VERSION}"))

    def test_runs_every_step_then_records_that_it_finished(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as folder:
            marker = Path(folder) / "last_full_update.txt"
            steps = self.run_update_all(marker, if_older_than=6)  # no marker yet: e.g. cut short by a restart
            self.assertEqual(
                steps,
                [
                "update_fundamentals",
                "update_prices",
                "grade_stocks",
                "update_news",
                "update_market",
                "ai_analysis",
                "update_reports",
                "update_earnings",
                "update_ebitda",
                "grade_stocks",
                "track_record",
            ],
            )
            self.assertTrue(marker.exists())

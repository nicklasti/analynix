"""Tests for the economic calendar, the market brief, the new list pages and the page cache."""

import json
from datetime import date
from types import SimpleNamespace
from unittest import mock

from django.core.cache import caches
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings

from myapp.models import SiteFact, StockInfo
from myapp.page_cache import cached_page, clear_pages
from myapp.pipeline import market
from myapp.pipeline.grading_job import rebuild_summary

FED_PAGE = """
<h4>2026 FOMC Meetings</h4>
<div>January 27-28</div><div>Statement: PDF | HTML</div>
<div>March 17-18*</div><div>December 8-9*</div>
<h4>2027 FOMC Meetings</h4>
<div>January 26-27</div><div>April 30-May 1</div><div>June 8-9*</div>
"""


class CalendarParsingTests(SimpleTestCase):
    def test_fed_meetings(self):
        meetings = market.fomc_meetings(FED_PAGE)
        self.assertEqual(meetings[0], {"start": "2026-01-27", "end": "2026-01-28", "projections": False})
        self.assertIn({"start": "2026-12-08", "end": "2026-12-09", "projections": True}, meetings)
        self.assertIn({"start": "2027-04-30", "end": "2027-05-01", "projections": False}, meetings)
        upcoming = market.fomc_meetings(FED_PAGE, after=date(2026, 12, 9))
        self.assertEqual(upcoming[0]["end"], "2026-12-09")
        self.assertEqual(len(upcoming), 4)

    def test_earnings_date_picks_the_nearest_year(self):
        self.assertEqual(market.earnings_date("Nov 19 AMC", date(2026, 12, 8)), (date(2026, 11, 19), "after the close"))
        self.assertEqual(market.earnings_date("Jan 28 BMO", date(2026, 12, 8)), (date(2027, 1, 28), "before the open"))
        self.assertEqual(market.earnings_date("Feb 3", date(2026, 12, 8)), (date(2027, 2, 3), ""))
        self.assertIsNone(market.earnings_date("-", date(2026, 12, 8)))

    def test_clean_event(self):
        event = market.clean_event(
            {"calendarId": 7, "event": "Inflation Rate YoY", "date": "2026-12-10T08:30:00", "reference": "Nov",
             "actual": None, "forecast": "2.8%", "previous": "3.0%", "importance": 3, "allDay": False}
        )
        self.assertEqual(event["time"], "08:30")
        self.assertEqual(event["importance"], 3)
        self.assertEqual(event["actual"], "")

    def test_key_events_include_fed_decisions(self):
        calendar = {
            "events": [
                {"date": "2026-12-10", "event": "CPI", "importance": 3, "actual": "", "forecast": "2.8%"},
                {"date": "2026-12-10", "event": "Oil rigs", "importance": 1},
                {"date": "2027-03-01", "event": "Far away", "importance": 3},
            ],
            "fomc": [{"start": "2026-12-08", "end": "2026-12-09", "projections": True}],
        }
        events = market.key_events(calendar, date(2026, 12, 8))
        self.assertEqual([e["event"] for e in events], ["Fed interest-rate decision (FOMC meeting ends)", "CPI"])


class BriefTests(TestCase):
    def test_brief_and_trending_stock(self):
        StockInfo.objects.create(name="NVDA", company_name="NVIDIA", mkt_cap=4e12, key_facts={"Perf Week": "-8.5%"},
                                 stock_news=[{"Article": "NVIDIA probe widens", "Date": "2026-12-07 09:00"}])
        StockInfo.objects.create(name="KO", company_name="Coca-Cola", mkt_cap=3e11, key_facts={"Perf Week": "0.4%"})
        rebuild_summary(list(StockInfo.objects.all()))
        reply = {
            "headline": "AI stocks wobble.",
            "summary": "Chip makers fell.",
            "themes": [{"title": "Nvidia probe", "detail": "Regulators widened a probe."}],
            "trending": [
                {"ticker": "MADEUP", "why": "Not a candidate.", "sentiment": "bullish"},
                {"ticker": "NVDA", "why": "The probe.", "sentiment": "Bearish"},
                {"ticker": "NVDA", "why": "Twice.", "sentiment": "mixed"},
                {"ticker": "KO", "why": "Steady.", "sentiment": "sideways"},
            ],
        }
        client = mock.Mock()
        client.chat.completions.create.return_value = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(reply)))]
        )
        on = date(2026, 12, 8)
        news, moves = market._big_company_news(on)
        brief = market.write_brief(client, "m", on, {"events": [], "fomc": []}, [], news, moves)
        sent = json.loads(client.chat.completions.create.call_args.kwargs["messages"][1]["content"])
        self.assertEqual(sent["today"], "2026-12-08")
        self.assertIn("NVIDIA probe widens", json.dumps(sent))
        self.assertEqual(brief["trending"], {"ticker": "NVDA", "reason": "The probe."})
        self.assertEqual(
            [(t["ticker"], t["sentiment"], t["week_change_pct"]) for t in brief["trending_stocks"]],
            [("NVDA", "bearish", -8.5), ("KO", "mixed", 0.4)],
        )
        SiteFact.put("market_brief", brief)
        self.assertEqual(market.trending_ticker(), "NVDA")
        self.assertContains(self.client.get("/"), 'value="NVDA"')
        context = market.market_context(on)
        self.assertEqual(context["market_this_week"]["headline"], "AI stocks wobble.")

    def test_trending_must_be_a_candidate(self):
        client = mock.Mock()
        client.chat.completions.create.return_value = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps({"trending": {"ticker": "MADEUP"}})))]
        )
        moves = [{"ticker": "AAA", "company": "A", "week_change_pct": 9.0, "headlines": 3}]
        brief = market.write_brief(client, "m", date(2026, 12, 8), {}, [], [], moves)
        self.assertEqual(brief["trending"]["ticker"], "AAA")


class NewPagesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        for name, rank, inst in (("UPP", 1, "12.5%"), ("DWN", 2, "-7.25%"), ("FLAT", 3, "")):
            StockInfo.objects.create(
                name=name, company_name=f"{name} Inc", industry="Software", sector="Technology",
                overall_grade="B", overall_grade_num=90 - rank, overall_rank=rank, rated_count=3,
                mkt_cap=50e9, up_down_volume=1.5 - rank / 10,
                key_facts={"Inst Trans": inst, "Inst Own": "70.1%", "Insider Trans": "-1.2%"},
            )
        rebuild_summary(list(StockInfo.objects.all()))

    def test_fund_flows_buying_and_selling(self):
        response = self.client.get("/fundflows")
        self.assertEqual([s.name for s in response.context["stocks"]], ["UPP"])
        self.assertContains(response, "+12.50%")
        # 70.1% of $50B held now, up 12.5%: about $3.9B added.
        self.assertContains(response, "+$3.89B")
        self.assertEqual(response.context["stocks"][0].accumulation_grade, "B")  # best of three
        response = self.client.get("/fundflows", {"side": "selling"})
        self.assertEqual([s.name for s in response.context["stocks"]], ["DWN"])
        self.assertContains(response, 'name="side" value="selling"')  # filters keep the tab

    def test_calendar_page(self):
        today = market.today()
        SiteFact.put(
            "economic_calendar",
            {
                "events": [{"id": 1, "date": today.isoformat(), "time": "08:30", "event": "Retail Sales MoM",
                            "importance": 3, "period": "Nov", "actual": "0.4%", "forecast": "0.3%", "previous": "0.1%"},
                           {"id": 2, "date": today.isoformat(), "time": "08:30", "event": "Core Inflation Rate MoM",
                            "importance": 3, "period": "Nov"},
                           {"id": 3, "date": today.isoformat(), "time": "10:00", "event": "Wholesale Inventories MoM",
                            "importance": 2, "period": "Oct"},
                           {"id": 4, "date": today.isoformat(), "time": "11:00", "event": "Tiny Report",
                            "importance": 1, "period": "Oct"}],
                "fomc": [{"start": "2099-01-27", "end": "2099-01-28", "projections": True}],
                "earnings": [{"ticker": "UPP", "company": "UPP Inc", "date": today.isoformat(), "timing": "after the close", "mkt_cap": "1B"}],
            },
        )
        SiteFact.put("market_brief", {"date": today.isoformat(), "headline": "Calm week.", "summary": "Stocks drifted.",
                                      "themes": [{"title": "Quiet", "detail": "Little news."}], "trending": {"ticker": "UPP", "reason": "x"},
                                      "trending_stocks": [{"ticker": "UPP", "company": "UPP Inc", "week_change_pct": 3.2,
                                                           "why": "New product.", "sentiment": "bullish"}]})
        response = self.client.get("/calendar")
        self.assertEqual(response.status_code, 200)
        for text in ("Retail Sales MoM", "Little news.", "Trending", "New product.", "Bullish", "Fed meetings", "Jan 28",
                     "Announced at 2 pm", "Economic forecasts", "Earnings coming up", "today"):
            self.assertContains(response, text)
        self.assertNotContains(response, "Calm week.")  # the summary isn't shown
        self.assertNotContains(response, "Tiny Report")  # finviz's low ones aren't shown
        page = response.content.decode()
        order = ["Fed meetings", "Economic calendar", "Trending", "Earnings coming up", "This week in the markets"]
        found = [page.index(title) for title in order if title in page]
        self.assertEqual(found, sorted(found))
        tiers = {e["event"]: e["tier"] for week in response.context["weeks"] for day in week["days"] for e in day["events"]}
        self.assertEqual(tiers, {"Retail Sales MoM": 2, "Core Inflation Rate MoM": 3})  # low-impact reports are no longer shown


@override_settings(CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "pages-test"}})
class PageCacheTests(SimpleTestCase):
    def test_pages_are_kept_compressed_until_cleared(self):
        from django.http import HttpResponse

        caches["default"].clear()
        calls = []

        @cached_page
        def view(request):
            calls.append(1)
            return HttpResponse("<p>hello</p>" * 50)

        factory = RequestFactory()
        first = view(factory.get("/x", {"a": "1"}))
        second = view(factory.get("/x", {"a": "1"}, HTTP_ACCEPT_ENCODING="gzip, br"))
        plain = view(factory.get("/x", {"a": "1"}))
        self.assertEqual(len(calls), 1)
        self.assertEqual(second["Content-Encoding"], "gzip")
        self.assertEqual(plain.content, first.content)
        view(factory.get("/x", {"a": "2"}))
        self.assertEqual(len(calls), 2)  # another address is another page
        clear_pages()
        view(factory.get("/x", {"a": "1"}))
        self.assertEqual(len(calls), 3)


class EarningsDateTests(SimpleTestCase):
    def test_next_or_last_earnings(self):
        from myapp.views import earnings_info

        on = date(2026, 12, 8)
        upcoming = earnings_info({"Earnings": "Jan 28 AMC"}, on)
        self.assertEqual((upcoming["day"], upcoming["upcoming"], upcoming["days"]), (date(2027, 1, 28), True, 51))
        past = earnings_info({"Earnings": "Nov 19 BMO"}, on)
        self.assertFalse(past["upcoming"])
        self.assertIsNone(earnings_info({}, on))


class LinkPreviewTests(TestCase):
    def setUp(self):
        from myapp.models import StockSummary

        StockSummary.objects.create(
            name="NVDA", company_name="NVIDIA Corporation", sector="Technology", industry="Semiconductors",
            overall_grade="A-", overall_rank=3,
        )

    def test_list_and_stock_pictures(self):
        for url in ("/preview/rankings.png", "/preview/default.png", "/preview/stock/NVDA.png", "/preview/stock/ZZZZ.png"):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200, url)
            self.assertEqual(response["Content-Type"], "image/png")
            self.assertTrue(response.content.startswith(b"\x89PNG"))
        self.assertEqual(self.client.get("/preview/nope.png").status_code, 404)

    def test_pages_point_at_their_picture(self):
        self.assertContains(self.client.get("/about"), "/preview/default.png")
        self.assertContains(self.client.get("/rankings"), "/preview/rankings.png")


class AccumulationTests(SimpleTestCase):
    def test_up_down_volume(self):
        from myapp.accumulation import up_down_volume

        closes = [10 + (i % 2) for i in range(80)]  # up, down, up, down...
        volumes = [200 if i % 2 else 100 for i in range(80)]  # heavier on up days
        self.assertAlmostEqual(up_down_volume(closes, volumes), 2.0, delta=0.1)
        self.assertIsNone(up_down_volume(closes[:20], volumes[:20]))

    def test_grades_and_flow(self):
        from myapp.accumulation import accumulation_grades, institutional_flow

        grades = accumulation_grades({"A": 2.0, "B": 1.0, "C": 0.5, "D": None})
        self.assertEqual(grades["D"], "N/A")
        self.assertLess("ABCDF".index(grades["A"][0]), "ABCDF".index(grades["C"][0]))
        self.assertAlmostEqual(institutional_flow(100e9, 50, 100), 25e9)
        self.assertLess(institutional_flow(100e9, 50, -20), 0)
        self.assertIsNone(institutional_flow(None, 50, 10))


class EarningsCardTests(SimpleTestCase):
    def test_chart_and_record(self):
        from myapp.views import earnings_info

        saved = {
            "history": [
                {"date": "2026-05-01", "estimate": 1.0, "actual": 1.1, "surprise": 10.0},
                {"date": "2026-08-01", "estimate": 1.2, "actual": 1.1, "surprise": -8.3},
            ],
            "next": {"date": "2026-11-05", "estimate": 1.3},
        }
        info = earnings_info({"Earnings": "Nov 05 AMC"}, on=date(2026, 10, 20), saved=saved)
        self.assertTrue(info["upcoming"])
        self.assertEqual(info["estimate"], 1.3)
        self.assertEqual(info["chart"]["next"]["label"], "Nov 5")
        self.assertIsNotNone(info["chart"]["next"]["estimate_y"])
        first, second = info["chart"]["quarters"]
        self.assertTrue(first["beat"] and not second["beat"])
        self.assertEqual((first["label"], first["surprise"]), ("May '26", "+10%"))
        self.assertLess(first["actual_y"], first["estimate_y"])  # higher EPS is higher up

    def test_yahoo_date_when_finviz_has_none(self):
        from myapp.views import earnings_info

        info = earnings_info({}, on=date(2026, 10, 20), saved={"next": {"date": "2026-11-05", "estimate": None}})
        self.assertEqual(info["days"], 16)


class ReportDateTests(TestCase):
    def test_yahoo_next_date_used_when_finviz_shows_the_last_one(self):
        from myapp.pipeline.market import report_date
        on = date(2026, 12, 13)
        saved = {"next": {"date": "2027-01-28", "estimate": 1.2}}
        self.assertEqual(report_date({"Earnings": "Oct 30 AMC"}, saved, on), (date(2027, 1, 28), "", True))
        self.assertEqual(report_date({"Earnings": "Jan 27 AMC"}, saved, on), (date(2027, 1, 27), "after the close", True))
        self.assertEqual(report_date({"Earnings": "Oct 30 AMC"}, {}, on), (date(2026, 10, 30), "after the close", False))
        self.assertIsNone(report_date({}, None, on))

    def test_ai_payload_gets_yahoo_date_as_month_day(self):
        from myapp.models import CompanyReport
        from myapp.pipeline.ai_analysis import stock_payload
        stock = StockInfo.objects.create(name="YDT", company_name="Y Co", key_facts={"Earnings": "Oct 30 AMC"})
        CompanyReport.objects.create(name="YDT", earnings={"history": [], "next": {"date": "2027-01-28", "estimate": None}})
        payload = stock_payload(stock, on=date(2026, 12, 13))
        self.assertEqual(payload["next_earnings_report"], "1/28")


class EarningsCallTests(TestCase):
    def test_sitemap_links_by_ticker(self):
        from myapp.pipeline import earnings_calls
        xml = (
            "<loc>https://www.fool.com/earnings/call-transcripts/2026/12/10/ciena-cien-q4-2026-earnings-call-transcript/</loc>"
            "<loc>https://www.fool.com/earnings/call-transcripts/2026/09/04/ciena-cien-q3-2026-earnings-call-transcript/</loc>"
            "<loc>https://www.fool.com/investing/2026/12/10/some-article/</loc>"
        )
        with mock.patch.object(earnings_calls.requests, "get", return_value=SimpleNamespace(text=xml, raise_for_status=lambda: None)):
            links = earnings_calls.transcript_links(on=date(2026, 12, 13))
        self.assertEqual(list(links), ["CIEN"])
        self.assertEqual(links["CIEN"]["date"], "2026-12-10")
        self.assertEqual(links["CIEN"]["quarter"], "Q4 2026")

    def test_qa_part_starts_at_the_questions(self):
        from myapp.pipeline.earnings_calls import qa_part, transcript_text
        page = '<nav>menu</nav><div class="article-body">' + "Prepared remarks. " * 50 + \
            "Operator: We will now begin the question-and-answer session. Q: demand? A: strong." + \
            "</div>This article is a transcript of this conference call footer"
        text = transcript_text(page)
        self.assertNotIn("menu", text)
        self.assertNotIn("footer", text)
        self.assertTrue(qa_part(text).startswith("question-and-answer session"))

    def test_card_shows_highlights(self):
        from myapp.models import CompanyReport
        from myapp.views import call_highlights
        call = call_highlights({"url": "u", "date": "2026-12-10", "highlights": [{"q": "Demand?", "a": "Strong."}]})
        self.assertEqual(call["day"], date(2026, 12, 10))
        self.assertIsNone(call_highlights({}))


class NasdaqDateTests(TestCase):
    def test_parses_announcement(self):
        from myapp.pipeline import earnings
        body = {"data": {"announcement": "Earnings announcement* for AAPL: Feb 4, 2027"}}
        reply = SimpleNamespace(json=lambda: body, raise_for_status=lambda: None)
        with mock.patch.object(earnings.requests, "get", return_value=reply):
            self.assertEqual(earnings.nasdaq_next("AAPL", on=date(2026, 12, 13))["date"], "2027-02-04")
            self.assertIsNone(earnings.nasdaq_next("AAPL", on=date(2027, 3, 1)))

    def test_date_only_keeps_saved_quarters(self):
        from myapp.models import CompanyReport
        from myapp.pipeline import earnings
        StockInfo.objects.create(name="KEEP")
        CompanyReport.objects.create(name="KEEP", earnings={"history": [{"date": "2026-10-01", "estimate": 1, "actual": 1.1, "surprise": 10}], "next": None})
        with mock.patch.object(earnings, "fetch_earnings", side_effect=RuntimeError("yahoo down")), \
             mock.patch.object(earnings, "nasdaq_next", return_value={"date": "2027-01-20", "estimate": None, "source": "nasdaq"}):
            earnings.update_earnings(["KEEP"])
        saved = CompanyReport.objects.get(name="KEEP").earnings
        self.assertEqual(len(saved["history"]), 1)
        self.assertEqual(saved["next"]["date"], "2027-01-20")


class SurpriseTests(SimpleTestCase):
    def test_direction_depends_on_the_report(self):
        from myapp.views import surprise
        self.assertEqual(surprise({"event": "Inflation Rate YoY", "actual": "2.9%", "forecast": "3.1%"}), "good")
        self.assertEqual(surprise({"event": "Non Farm Payrolls", "actual": "120K", "forecast": "180K"}), "bad")
        self.assertEqual(surprise({"event": "Initial Jobless Claims", "actual": "240K", "forecast": "225K"}), "bad")
        self.assertEqual(surprise({"event": "GDP Growth Rate QoQ", "actual": "3.1%", "forecast": "2.5%"}), "good")
        self.assertEqual(surprise({"event": "Fed Interest Rate Decision", "actual": "4.5%", "forecast": "4.25%"}), "")
        self.assertEqual(surprise({"event": "Retail Sales MoM", "actual": "", "forecast": "0.4%"}), "")


class ClockTimeTests(SimpleTestCase):
    def test_labels(self):
        from datetime import date
        from myapp.views import clock_time
        from myapp.views import new_york_zone
        self.assertEqual(clock_time("08:30", date(2026, 12, 29)), "8:30 AM")
        self.assertEqual(clock_time("14:00", date(2026, 7, 1)), "2:00 PM")
        self.assertEqual(clock_time("00:15", date(2026, 12, 29)), "12:15 AM")
        self.assertEqual(new_york_zone(date(2026, 12, 29)), "EST")
        self.assertEqual(new_york_zone(date(2026, 7, 1)), "EDT")
        self.assertEqual(clock_time("", date(2026, 12, 29)), "")

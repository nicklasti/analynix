import json

from django.test import TestCase, override_settings

from myapp.models import StockSummary, StockInfo
from myapp.pipeline.grading_job import rebuild_summary

PLAIN_STATIC = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}


@override_settings(STORAGES=PLAIN_STATIC)
class ViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        def stock(name, grade, score, **fields):
            return StockInfo.objects.create(
                name=name,
                company_name=f"{name} Inc",
                industry="Banks - Regional",
                sector="Financial",
                overall_grade=grade,
                overall_grade_num=score,
                pe_grade="B",
                ps_grade="C",
                pb_grade="A",
                performance_grade="B",
                valuation_grade="A",
                prices=[10.0, 11.5, 12.25],
                dates=["2026-11-06", "2026-11-09", "2026-11-10"],
                **fields,
            )

        stock("GOOD", "A+", 99.0, peer_groups={"profit_margin": "sector"}, dtc=2.5)
        stock("FINE", "B", 80.0, dtc=12.0)
        stock("MEH", "C", 50.0, dtc=30.0)
        stock("POOR", "D", 20.0)
        stock("BAD", "F-", 1.0, dtc=7.25)
        # Old rows stored prices as a JSON string and may have no AI analysis.
        stock("OLD", "C+", 60.0, gpt_analysis={})
        StockInfo.objects.filter(name="OLD").update(prices=json.dumps([1.0, 2.0, 3.0]))
        # The lists read the list table, which grading normally rebuilds.
        # Ranks come from grading; set them here in score order.
        for rank, name in enumerate(StockInfo.objects.order_by("-overall_grade_num").values_list("name", flat=True), 1):
            StockInfo.objects.filter(name=name).update(overall_rank=rank, rated_count=6)
        rebuild_summary(list(StockInfo.objects.all()))

    def test_index_suggests_the_top_stock(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'value="GOOD"')

    def test_overview(self):
        response = self.client.get("/overview", {"text": "good"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "GOOD Inc")
        self.assertContains(response, '<button class="btn btn-success">A+</button>', html=True)
        self.assertContains(response, 'id="chart-data"')
        # The profit-margin median is labelled as a sector median; the others aren't.
        self.assertContains(response, ">(sector)</span>", count=1)

    def test_overview_of_old_row_without_ai_analysis(self):
        response = self.client.get("/overview", {"text": "OLD"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="chart-data"')

    def test_chart_data_is_compact_json(self):
        response = self.client.get("/overview", {"text": "GOOD"})
        self.assertEqual(response.context["chart"], [["2026-11-06", 10.0], ["2026-11-09", 11.5], ["2026-11-10", 12.25]])
        self.assertNotContains(response, "plotly")

    def test_old_prices_are_thinned_to_weekly(self):
        from myapp.views import chart_series

        dates = [f"{year}-06-{day:02d}" for year in (2015, 2026) for day in range(1, 11)]
        stock = StockInfo(name="X", prices=[float(i) for i in range(20)], dates=dates)
        days = [day for day, _ in chart_series(stock)]
        self.assertEqual([d for d in days if d.startswith("2015")], ["2015-06-01", "2015-06-06"])
        self.assertEqual(len([d for d in days if d.startswith("2026")]), 10)

    def test_ai_write_up_with_four_part_swot(self):
        StockInfo.objects.filter(name="GOOD").update(
            gpt_analysis={
                "description": "A regional bank lending to small businesses.",
                "strengths": ["Big deposit base", "Low costs"],
                "weaknesses": ["Few branches outside Ohio"],
                "opportunities": ["Rate cuts could lift lending"],
                "threats": ["Fintech competition"],
                "catalysts": ["Earnings on Jan 20"],
                "news": "No major news this week.",
                "grade": "A-",
                "as_of": "2026-12-05",
                "update_time": "Dec 5, 2026",
                "version": 2,
            }
        )
        response = self.client.get("/overview", {"text": "GOOD"})
        for text in ("The company", "A regional bank lending to small businesses.", "Opportunities", "Threats",
                     "Fintech competition", "Catalysts", "Earnings on Jan 20", "This week in short"):
            self.assertContains(response, text)
        self.assertContains(response, '<button class="btn btn-success">A-</button>', html=True)

    def test_old_ai_write_up_still_shows(self):
        StockInfo.objects.filter(name="FINE").update(
            gpt_analysis={"sando": "Good things.", "weakt": "Bad things.", "assesment": "Hold.", "grade": "B", "as_of": "2026-11-20"}
        )
        response = self.client.get("/overview", {"text": "FINE"})
        self.assertContains(response, "Strengths &amp; opportunities")
        self.assertContains(response, "Bad things.")
        self.assertContains(response, "Good things.")

    def test_no_ai_write_up_yet(self):
        response = self.client.get("/overview", {"text": "MEH"})
        self.assertContains(response, "will appear after the next update")

    def test_news_feed_is_the_past_week_with_thumbnails(self):
        from datetime import date, timedelta

        today = date.today()
        StockInfo.objects.filter(name="GOOD").update(
            stock_news=[
                {"Article": "Fresh story", "Source": "Reuters", "Link": "https://r/1", "Date": today.isoformat() + "T09:00", "Image": "https://img/1.jpg", "Via": "Yahoo"},
                {"Article": "Story without picture", "Source": "AP", "Link": "https://a/1", "Date": (today - timedelta(days=2)).isoformat()},
                {"Article": "Stale story", "Source": "AP", "Link": "https://a/2", "Date": (today - timedelta(days=30)).isoformat()},
            ]
        )
        response = self.client.get("/overview", {"text": "GOOD"})
        self.assertContains(response, "Fresh story")
        self.assertContains(response, 'src="https://img/1.jpg"')
        self.assertContains(response, "Story without picture")
        self.assertNotContains(response, "Stale story")
        self.assertContains(response, "Today")

    def test_peg_row(self):
        StockInfo.objects.filter(name="GOOD").update(peg="1.20", peg_float=1.2, avg_peg=1.8, peg_grade="B+")
        response = self.client.get("/overview", {"text": "GOOD"})
        self.assertContains(response, "PEG (Fwd)")
        self.assertContains(response, "1.20")
        self.assertContains(response, '<button class="btn btn-warning">B+</button>', html=True)

    def test_every_page_has_one_ad_loader_and_the_loading_bar(self):
        for url in ("/", "/overview?text=GOOD", "/rankings", "/fundflows", "/calendar", "/shortsqueeze", "/about", "/privacy"):
            content = self.client.get(url).content.decode()
            self.assertEqual(content.count("adsbygoogle.js"), 1, url)
            self.assertIn("app.js", content, url)
            self.assertLess(content.rindex("</body>"), content.rindex("</html>"), url)
            self.assertEqual(content.count("</body>"), 1, url)

    def test_random_stock_goes_to_a_rated_stock(self):
        StockInfo.objects.create(name="NOGRADE", overall_grade="N/A")
        seen = set()
        for _ in range(30):
            response = self.client.get("/random")
            self.assertEqual(response.status_code, 302)
            self.assertEqual(response["Cache-Control"], "no-store")
            seen.add(response["Location"].split("text=")[1])
        self.assertNotIn("NOGRADE", seen)
        self.assertGreater(len(seen), 1)
        self.assertContains(self.client.get("/"), 'href="./random"')

    def test_unknown_ticker_is_404(self):
        response = self.client.get("/overview", {"text": "NOPE"})
        self.assertEqual(response.status_code, 404)

    def test_empty_search_goes_home(self):
        self.assertRedirects(self.client.get("/overview"), "/")

    def test_rankings_best_first_then_worst_first(self):
        response = self.client.get("/rankings")
        self.assertEqual(response.status_code, 200)
        self.assertEqual([s.name for s in response.context["stocks"]], ["GOOD", "FINE", "OLD", "MEH", "POOR", "BAD"])
        response = self.client.get("/rankings", {"sort": "worst"})
        self.assertEqual([s.name for s in response.context["stocks"]][:2], ["BAD", "POOR"])

    def test_old_best_and_worst_addresses_move_to_the_rankings(self):
        self.assertRedirects(self.client.get("/beststocks"), "/rankings", status_code=301)
        self.assertRedirects(
            self.client.get("/worststocks", {"page": "2"}), "/rankings?page=2&sort=worst", status_code=301,
            fetch_redirect_response=False,
        )

    def test_list_columns_line_up(self):
        # Headers are Quality, Perf., Value, AI.
        StockSummary.objects.filter(name="GOOD").update(quality_grade="A+")
        content = self.client.get("/rankings").content.decode()
        row = content[content.index("GOOD Inc") :]
        row = row[: row.index("</tr>")]
        self.assertLess(row.index(">A+</button>"), row.index(">B</button>"))
        self.assertLess(row.index(">B</button>"), row.index(">A</button>"))
        self.assertLess(row.index(">A</button>"), row.index(">N/A</button>"))

    def test_ads_txt(self):
        response = self.client.get("/ads.txt")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "text/plain")

    def test_static_pages(self):
        for url in ("/about", "/privacy"):
            self.assertEqual(self.client.get(url).status_code, 200, url)
        self.assertEqual(self.client.get("/404").status_code, 404)

    def test_about_links_to_linkedin_and_contact_page_is_gone(self):
        self.assertContains(self.client.get("/about"), "linkedin.com/in/nick-lasti")
        self.assertEqual(self.client.get("/contact").status_code, 404)
        self.assertNotContains(self.client.get("/"), "./contact")

    def test_short_squeeze_list_is_ranked_by_days_to_cover(self):
        response = self.client.get("/shortsqueeze")
        self.assertEqual(response.status_code, 200)
        self.assertEqual([s.name for s in response.context["stocks"]], ["MEH", "FINE", "BAD", "GOOD"])
        content = response.content.decode()
        self.assertLess(content.index("<td>1</td>"), content.index("MEH Inc"))
        self.assertIn("<td>30.00</td>", content)

    def test_rankings_rows_show_the_rank(self):
        content = self.client.get("/rankings").content.decode()
        self.assertLess(content.index("<td>#1</td>"), content.index("GOOD Inc"))
        self.assertLess(content.index("<td>#2</td>"), content.index("FINE Inc"))

    def test_metric_labels_show_the_period(self):
        response = self.client.get("/overview", {"text": "GOOD"})
        for label in ("Revenue Growth (TTM)", "EBITDA Growth (TTM)", "EPS Growth (Fwd)", "P/E (Fwd)", "P/B (MRQ)"):
            self.assertContains(response, label)

    def test_web_app_files(self):
        manifest = self.client.get("/manifest.webmanifest")
        self.assertEqual(manifest["Content-Type"], "application/manifest+json")
        data = json.loads(manifest.content)
        self.assertEqual(data["display"], "standalone")
        self.assertEqual({icon["sizes"] for icon in data["icons"]}, {"192x192", "512x512"})
        worker = self.client.get("/sw.js")
        self.assertEqual(worker["Content-Type"], "text/javascript")
        self.assertIn('addEventListener("fetch"', worker.content.decode())

    def test_every_page_offers_the_home_screen_app(self):
        for url in ("/", "/about", "/rankings", "/overview?text=GOOD"):
            response = self.client.get(url)
            self.assertContains(response, 'rel="manifest"')
            self.assertContains(response, 'id="install-prompt"')
            self.assertContains(response, '<link href="/static/app.css" rel="stylesheet">')  # phone layout
            self.assertContains(response, 'width=device-width, initial-scale=1')


class SearchTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        from myapp.models import StockSummary
        StockSummary.objects.create(name="NVDA", company_name="NVIDIA Corp", mkt_cap=4e12)
        StockSummary.objects.create(name="NVDS", company_name="Some Leveraged ETF", mkt_cap=1e8)
        StockSummary.objects.create(name="N", company_name="Netsol", mkt_cap=5e7)
        StockInfo.objects.create(name="NVDA", company_name="NVIDIA Corp")

    def test_suggestions_match_ticker_and_name(self):
        results = self.client.get("/api/search", {"q": "nvidia"}).json()["results"]
        self.assertEqual(results[0], {"ticker": "NVDA", "company": "NVIDIA Corp"})
        tickers = [r["ticker"] for r in self.client.get("/api/search", {"q": "n"}).json()["results"]]
        self.assertEqual(tickers[0], "N")  # exact ticker first
        self.assertEqual(self.client.get("/api/search", {"q": " "}).json()["results"], [])

    def test_company_name_search_redirects(self):
        response = self.client.get("/overview", {"text": "Nvidia"})
        self.assertRedirects(response, "/overview?text=NVDA", fetch_redirect_response=False)

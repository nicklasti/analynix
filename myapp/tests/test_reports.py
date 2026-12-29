"""Tests for the stock page's financials, filing excerpt, statistics, ranks and list filters."""

import pandas as pd
from django.test import SimpleTestCase, TestCase

from myapp import display, stats
from myapp.grading import grade_stocks, rank_positions
from myapp.models import CompanyReport, StockInfo
from myapp.pipeline import reports
from myapp.pipeline.grading_job import rebuild_summary
from myapp.pipeline.news import parse_insider_trade
from myapp.tests.test_grading import full_stock


class RankTests(SimpleTestCase):
    def test_ties_share_a_place(self):
        self.assertEqual(rank_positions({"a": 5, "b": 9, "c": 5, "d": 1}), {"b": 1, "a": 2, "c": 2, "d": 4})

    def test_overall_and_industry_ranks_and_category_grades(self):
        stocks = [full_stock(f"B{i}", i) for i in range(1, 13)] + [
            full_stock(f"T{i}", i + 0.5, industry="Tech", sector="Technology") for i in range(1, 4)
        ]
        results = grade_stocks(stocks)
        best = results["B12"]
        self.assertEqual(best.overall_rank, 1)
        self.assertEqual(best.rated_count, 15)
        self.assertEqual(best.industry_rank, 1)
        self.assertEqual(best.industry_count, 12)
        self.assertEqual(results["T3"].industry_rank, 1)
        self.assertEqual(results["T3"].industry_count, 3)
        self.assertEqual(results["B1"].industry_rank, 12)
        self.assertIn(best.category_grades["performance"], ("A+", "A"))
        self.assertIn(best.category_grades["valuation"], ("A+", "A"))
        self.assertIn(best.category_grades["quality"], ("A+", "A"))


class StatsTests(SimpleTestCase):
    def test_fact_number(self):
        self.assertEqual(stats.fact_number("48.79%"), 48.79)
        self.assertEqual(stats.fact_number("1,024.5"), 1024.5)
        self.assertIsNone(stats.fact_number("-"))
        self.assertIsNone(stats.fact_number("1.2 3.4%"))

    def test_medians_need_enough_peers(self):
        stocks = [("Banks", "Financial", {"ROE": f"{i}%"}) for i in range(1, 12)]
        groups = stats.group_medians(stocks)
        medians, counts = groups["industry:Banks"]
        self.assertEqual(medians["ROE"], 6)
        self.assertEqual(counts["ROE"], 11)

        class Stats:
            pass

        industry = Stats()
        industry.medians, industry.counts = medians, counts
        rows = stats.fact_rows((("Return on equity", "ROE", ""), ("Book", "Book/sh", "")), {"ROE": "9%", "Book/sh": "3"}, industry)
        self.assertEqual(rows[0]["median"], "6.00%")
        self.assertEqual(rows[0]["level"], "industry")
        self.assertEqual(rows[1]["median"], "")  # no median for per-share prices
        industry.counts = {"ROE": 3}
        rows = stats.fact_rows((("Return on equity", "ROE", ""),), {"ROE": "9%"}, industry)
        self.assertEqual(rows[0]["median"], "N/A")


class StatementTests(SimpleTestCase):
    def frame(self):
        columns = pd.to_datetime(["2026-09-30", "2025-09-30", "2024-09-30", "2023-09-30", "2022-09-30"])
        return pd.DataFrame(
            {
                columns[0]: [400e9, 100e9],
                columns[1]: [380e9, 90e9],
                columns[2]: [360e9, None],
                columns[3]: [350e9, 80e9],
                columns[4]: [None, None],  # Yahoo often adds an empty year
            },
            index=["Total Revenue", "Net Income"],
        )

    def test_statement_table_oldest_first_without_empty_years(self):
        rows = (("Revenue", ("Operating Revenue", "Total Revenue"), "money"), ("Net income", ("Net Income",), "money"))
        table = reports.statement_table(self.frame(), rows)
        self.assertEqual(table["periods"], ["Sep 2023", "Sep 2024", "Sep 2025", "Sep 2026"])
        self.assertEqual(table["rows"][0]["values"], [350e9, 360e9, 380e9, 400e9])
        self.assertEqual(table["rows"][1]["values"], [80e9, None, 90e9, 100e9])
        self.assertEqual(reports.statement_table(None, rows), {"periods": [], "rows": []})

    def test_display_tables_add_growth_and_margins_and_trim_balance_sheet(self):
        financials = {
            "income": {
                "periods": ["2025", "2026"],
                "rows": [
                    {"label": "Revenue", "kind": "money", "values": [100e9, 110e9]},
                    {"label": "Net income", "kind": "money", "values": [-5e9, 11e9]},
                ],
            },
            "balance": {
                "periods": ["2023", "2024", "2025", "2026"],
                "rows": [{"label": "Cash", "kind": "money", "values": [1, 2, 3e6, 4e6]}],
            },
        }
        tables = display.statement_tables(financials, {"income": ["Sales grew."]})
        income = tables[0]
        self.assertEqual(income["rows"][0]["cells"], ["$100.00B", "$110.00B"])
        self.assertEqual(income["rows"][1]["negative"], [True, False])
        labels = [row["label"] for row in income["rows"]]
        self.assertIn("Revenue growth", labels)
        self.assertEqual(income["rows"][labels.index("Revenue growth")]["cells"], ["–", "+10.0%"])
        self.assertEqual(income["rows"][labels.index("Net margin")]["cells"], ["-5.0%", "10.0%"])
        self.assertEqual(income["notes"], ["Sales grew."])
        self.assertEqual(tables[1]["periods"], ["2025", "2026"])
        self.assertEqual(tables[1]["rows"][0]["cells"], ["$3.00M", "$4.00M"])

    def test_holder_rows(self):
        frame = pd.DataFrame(
            [
                {"Date Reported": pd.Timestamp("2026-09-30"), "Holder": "Vanguard", "pctHeld": 0.09,
                 "Shares": 1.2e9, "Value": 3e11, "pctChange": 0.01},
                {"Date Reported": pd.Timestamp("2026-09-30"), "Holder": "", "pctHeld": 0.01,
                 "Shares": 1, "Value": 1, "pctChange": 0},
            ]
        )
        rows = reports.holder_rows(frame)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["date"], "2026-09-30")
        self.assertEqual(rows[0]["shares"], 1_200_000_000)

    def test_commentary_inputs_change_with_the_filing(self):
        financials = {"income": {"periods": ["2026"], "rows": []}}
        first = reports.commentary_inputs(financials, {"accession": "1"})
        self.assertEqual(first, reports.commentary_inputs(financials, {"accession": "1"}))
        self.assertNotEqual(first, reports.commentary_inputs(financials, {"accession": "2"}))


PROSE = "Revenue rose because more customers bought our phones and services this year. " * 60


class FilingExcerptTests(SimpleTestCase):
    def test_skips_boilerplate_and_table_of_contents(self):
        text = (
            "Item 7. Management's Discussion and Analysis 41 Liquidity and Capital Resources 52 "
            "Item 7A. Quantitative 60 Item 8. Financial Statements 61 "
            "PART II Item 7. Management's Discussion and Analysis of Financial Condition and Results of Operations "
            "This section contains forward-looking statements about our plans and is boring legal text. "
            + PROSE
            + "Liquidity and Capital Resources "
            + "We had plenty of cash and paid down some of our debt during the year without trouble. " * 30
            + "Item 7A. Quantitative and Qualitative Disclosures About Market Risk "
            + "Item 8. Financial Statements and Supplementary Data more text"
        )
        excerpt = reports.mda_excerpt(text)
        self.assertTrue(excerpt.startswith("Revenue rose"))
        self.assertNotIn("forward-looking", excerpt)
        self.assertIn("[...] Liquidity and capital resources: We had plenty of cash", excerpt)

    def test_table_of_contents_liquidity_line_is_skipped(self):
        self.assertFalse(reports._reads_as_prose("106 Critical Accounting Estimates 110 112 114 TABLE OF CONTENTS"))
        self.assertFalse(reports._reads_as_prose("—Holding Company Structure,” “Item 3. Key Information"))
        self.assertTrue(reports._reads_as_prose("We had plenty of cash and paid down some of our debt."))

    def test_no_section(self):
        self.assertEqual(reports.mda_excerpt("just a cover page"), "")


class InsiderTests(SimpleTestCase):
    def test_parse_insider_trade(self):
        trade = parse_insider_trade(
            {
                "Insider Trading": "COOK TIMOTHY D",
                "Relationship": "Chief Executive Officer",
                "Date": "Dec 01 '26",
                "Transaction": "Sale",
                "Cost": "250.10",
                "#Shares": "100,000",
                "Value ($)": "25,010,000",
                "#Shares Total": "3,280,000",
                "SEC Form 4 Link": "http://www.sec.gov/Archives/form4.xml",
            }
        )
        self.assertEqual(trade["insider"], "Cook Timothy D")
        self.assertEqual(trade["date"], "2026-12-01")
        self.assertEqual(trade["shares"], 100000)
        self.assertEqual(trade["price"], 250.10)
        self.assertTrue(trade["link"].startswith("https://"))
        self.assertIsNone(parse_insider_trade({"Insider Trading": ""}))


class SqueezeTests(SimpleTestCase):
    def test_verdicts(self):
        self.assertIsNone(display.squeeze_verdict(None, None))
        self.assertEqual(display.squeeze_verdict(0.25, 6)[0], "High")
        self.assertEqual(display.squeeze_verdict(0.12, 2)[0], "Moderate")
        self.assertEqual(display.squeeze_verdict(0.02, 1)[0], "Low")

    def test_price_return(self):
        points = [["2025-01-01", 100.0], ["2025-12-01", 120.0], ["2026-01-02", 150.0]]
        self.assertAlmostEqual(display.price_return(points), 50.0)
        self.assertIsNone(display.price_return(points[:1]))


class PageSectionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        def stock(name, industry, score, **fields):
            return StockInfo.objects.create(
                name=name,
                company_name=f"{name} Inc",
                industry=industry,
                sector="Technology",
                overall_grade="B" if score > 50 else "D",
                overall_grade_num=score,
                performance_grade="A" if score > 50 else "D",
                valuation_grade="C",
                prices=[10.0, 11.0, 12.0],
                dates=["2026-11-06", "2026-11-09", "2026-11-10"],
                **fields,
            )

        stock("CHIP", "Semiconductors", 90.0, overall_rank=3, rated_count=500, industry_rank=1, industry_count=40,
              key_facts={"Target Price": "150.00", "Recom": "1.80"})
        stock("FAB", "Semiconductors", 80.0)
        stock("WAFR", "Semiconductors", 70.0)
        stock("SOFT", "Software", 20.0, short_float_float=0.3, dtc=9.0)
        rebuild_summary(list(StockInfo.objects.all()))
        CompanyReport.objects.create(
            name="CHIP",
            financials={"income": {"periods": ["2025", "2026"], "rows": [
                {"label": "Revenue", "kind": "money", "values": [1e9, 2e9]}]}},
            insiders=[{"insider": "Jane Doe", "role": "CFO", "date": "2026-11-01", "type": "Sale",
                       "price": 11.0, "shares": 100, "value": 1100, "owned": 5000, "link": ""}],
            commentary={"summary": "Growing fast."},
        )

    def test_stock_page_sections(self):
        response = self.client.get("/overview", {"text": "CHIP"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "#3")
        self.assertContains(response, "Income statement")
        self.assertContains(response, "Jane Doe")
        self.assertContains(response, 'id="compare-data"')
        self.assertContains(response, "/overview?text=FAB")

    def test_page_without_report(self):
        response = self.client.get("/overview", {"text": "SOFT"})
        self.assertEqual(response.status_code, 200)

    def test_list_filters(self):
        response = self.client.get("/rankings", {"industry": "Semiconductors"})
        self.assertContains(response, 'href="./overview?text=CHIP"')
        self.assertNotContains(response, 'href="./overview?text=SOFT"')
        response = self.client.get("/rankings", {"industry": "Semiconductors", "sort": "worst"})
        self.assertNotContains(response, 'href="./overview?text=SOFT"')
        response = self.client.get("/shortsqueeze", {"short": "20"})
        self.assertContains(response, 'href="./overview?text=SOFT"')
        response = self.client.get("/shortsqueeze", {"industry": "Semiconductors"})
        self.assertNotContains(response, 'href="./overview?text=SOFT"')

# New tables for the lists, industry statistics and company reports; group grades and
# ranks on the stock table.

from django.db import migrations, models


STOCKINFO_COLUMNS = (
    ("industry_count", "integer NOT NULL DEFAULT 0"),
    ("industry_rank", "integer NULL"),
    ("overall_rank", "integer NULL"),
    ("performance_grade", "text NOT NULL DEFAULT 'N/A'"),
    ("rated_count", "integer NOT NULL DEFAULT 0"),
    ("valuation_grade", "text NOT NULL DEFAULT 'N/A'"),
)


class Migration(migrations.Migration):

    dependencies = [
        ("myapp", "0050_index_days_to_cover"),
    ]

    operations = [
        migrations.CreateModel(
            name="CompanyReport",
            fields=[
                ("name", models.TextField(primary_key=True, serialize=False)),
                ("financials", models.JSONField(blank=True, default=dict)),
                ("financials_updated", models.DateField(blank=True, null=True)),
                ("holders", models.JSONField(blank=True, default=dict)),
                ("insiders", models.JSONField(blank=True, default=list)),
                ("filing", models.JSONField(blank=True, default=dict)),
                ("commentary", models.JSONField(blank=True, default=dict)),
                ("commentary_inputs", models.TextField(blank=True, default="")),
                ("updated", models.DateTimeField(blank=True, null=True)),
            ],
        ),
        migrations.CreateModel(
            name="GroupStats",
            fields=[
                ("key", models.TextField(primary_key=True, serialize=False)),
                ("medians", models.JSONField(default=dict)),
                ("counts", models.JSONField(default=dict)),
            ],
        ),
        # Plain ALTER TABLE ADD COLUMN: Django's own AddField copies the whole stock
        # table on SQLite (see 0049), which kept the site down for minutes.
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunSQL(
                    f'ALTER TABLE "myapp_stockinfo" ADD COLUMN "{name}" {definition};',
                    reverse_sql=f'ALTER TABLE "myapp_stockinfo" DROP COLUMN "{name}";',
                )
                for name, definition in STOCKINFO_COLUMNS
            ],
            state_operations=[
            migrations.AddField(
                model_name="stockinfo",
                name="industry_count",
                field=models.IntegerField(default=0),
            ),
            migrations.AddField(
                model_name="stockinfo",
                name="industry_rank",
                field=models.IntegerField(blank=True, null=True),
            ),
            migrations.AddField(
                model_name="stockinfo",
                name="overall_rank",
                field=models.IntegerField(blank=True, null=True),
            ),
            migrations.AddField(
                model_name="stockinfo",
                name="performance_grade",
                field=models.TextField(default="N/A"),
            ),
            migrations.AddField(
                model_name="stockinfo",
                name="rated_count",
                field=models.IntegerField(default=0),
            ),
            migrations.AddField(
                model_name="stockinfo",
                name="valuation_grade",
                field=models.TextField(default="N/A"),
            ),
            ],
        ),
        migrations.CreateModel(
            name="StockSummary",
            fields=[
                ("name", models.TextField(primary_key=True, serialize=False)),
                ("company_name", models.TextField(default="")),
                ("sector", models.TextField(default="")),
                ("industry", models.TextField(default="")),
                ("mkt_cap", models.FloatField(blank=True, null=True)),
                ("mkt_cap_short", models.TextField(default="N/A")),
                ("overall_grade", models.TextField(default="N/A")),
                ("overall_score", models.FloatField(default=0)),
                ("overall_rank", models.IntegerField(blank=True, null=True)),
                ("industry_rank", models.IntegerField(blank=True, null=True)),
                ("industry_count", models.IntegerField(default=0)),
                ("performance_grade", models.TextField(default="N/A")),
                ("valuation_grade", models.TextField(default="N/A")),
                ("ai_grade", models.TextField(default="N/A")),
                ("dtc", models.FloatField(blank=True, null=True)),
                ("short_float", models.TextField(default="N/A")),
                ("short_float_float", models.FloatField(blank=True, null=True)),
            ],
            options={
                "indexes": [
                    models.Index(
                        fields=["-overall_score", "name"], name="summary_score_idx"
                    ),
                    models.Index(
                        fields=["industry", "-overall_score"],
                        name="summary_industry_idx",
                    ),
                    models.Index(fields=["-dtc", "name"], name="summary_dtc_idx"),
                ],
            },
        ),
    ]

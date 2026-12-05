# PEG ratio, and the company facts the AI analyst reads.
#
# Django adds a column with a default on SQLite by copying the whole table, once per
# column. The stock table holds every price history, so on the server that took many
# minutes and kept the site down. Plain ALTER TABLE ADD COLUMN is instant; the
# SeparateDatabaseAndState below tells Django the result is the same.

from django.db import migrations, models

COLUMNS = (
    ("analyst_ratings", "text NOT NULL DEFAULT '[]'"),
    ("avg_peg", "real NULL"),
    ("key_facts", "text NOT NULL DEFAULT '{}'"),
    ("peg", "text NOT NULL DEFAULT 'N/A'"),
    ("peg_float", "real NULL"),
    ("peg_grade", "text NOT NULL DEFAULT 'N/A'"),
    ("profile", "text NOT NULL DEFAULT ''"),
)


class Migration(migrations.Migration):

    dependencies = [
        ("myapp", "0048_stockinfo_price_updated_at"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunSQL(
                    f'ALTER TABLE "myapp_stockinfo" ADD COLUMN "{name}" {definition};',
                    reverse_sql=f'ALTER TABLE "myapp_stockinfo" DROP COLUMN "{name}";',
                )
                for name, definition in COLUMNS
            ],
            state_operations=[
                migrations.AddField("stockinfo", "analyst_ratings", models.JSONField(blank=True, default=list)),
                migrations.AddField("stockinfo", "avg_peg", models.FloatField(blank=True, null=True)),
                migrations.AddField("stockinfo", "key_facts", models.JSONField(blank=True, default=dict)),
                migrations.AddField("stockinfo", "peg", models.TextField(default="N/A")),
                migrations.AddField("stockinfo", "peg_float", models.FloatField(blank=True, null=True)),
                migrations.AddField("stockinfo", "peg_grade", models.TextField(default="N/A")),
                migrations.AddField("stockinfo", "profile", models.TextField(blank=True, default="")),
            ],
        ),
    ]

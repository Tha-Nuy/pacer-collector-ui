# Generated manually for entries_json fields on OpenedCase.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("collector", "0005_casedocument_docket_pages"),
    ]

    operations = [
        migrations.AddField(
            model_name="openedcase",
            name="entries_json",
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.AddField(
            model_name="openedcase",
            name="entries_fetched_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="openedcase",
            name="entries_source",
            field=models.CharField(blank=True, max_length=20),
        ),
    ]

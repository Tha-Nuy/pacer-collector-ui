# Generated manually for BatchJob

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("collector", "0006_openedcase_entries_json"),
    ]

    operations = [
        migrations.CreateModel(
            name="BatchJob",
            fields=[
                ("id", models.UUIDField(editable=False, primary_key=True, serialize=False)),
                ("status", models.CharField(choices=[("queued", "Queued"), ("running", "Running"), ("done", "Done"), ("failed", "Failed")], default="queued", max_length=20)),
                ("source_name", models.CharField(blank=True, max_length=200)),
                ("policy", models.JSONField(blank=True, default=dict)),
                ("rows", models.JSONField(blank=True, default=list)),
                ("error_queue", models.JSONField(blank=True, default=list)),
                ("total_count", models.IntegerField(default=0)),
                ("done_count", models.IntegerField(default=0)),
                ("error_count", models.IntegerField(default=0)),
                ("current_label", models.CharField(blank=True, max_length=300)),
                ("message", models.CharField(blank=True, max_length=500)),
                ("log_lines", models.JSONField(blank=True, default=list)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("finished_at", models.DateTimeField(blank=True, null=True)),
            ],
            options={
                "ordering": ["-created_at"],
            },
        ),
    ]

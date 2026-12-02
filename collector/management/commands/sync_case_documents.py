"""Backfill CaseDocument rows and docket page estimates from on-disk case folders."""

from django.core.management.base import BaseCommand

from collector.models import OpenedCase
from collector.services.document_sync import ensure_case_documents_synced


class Command(BaseCommand):
    help = "Sync docket_files.json into CaseDocument (metadata + docket_pages estimates)."

    def add_arguments(self, parser):
        parser.add_argument("--case-key", help="Single case_key to sync (default: all)")

    def handle(self, *args, **options):
        qs = OpenedCase.objects.all()
        if options.get("case_key"):
            qs = qs.filter(case_key=options["case_key"])
        total_docs = 0
        for case in qs:
            files = ensure_case_documents_synced(case, case.court_id, case.docket, None)
            with_pages = case.documents.exclude(docket_pages__isnull=True).count()
            total_docs += len(files)
            self.stdout.write(
                f"{case.case_key}: {len(files)} file(s), {with_pages} with docket_pages in DB"
            )
        self.stdout.write(self.style.SUCCESS(f"Done — {total_docs} file row(s) synced."))

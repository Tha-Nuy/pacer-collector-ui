"""Backfill DownloadRecord rows from PDFs already on disk."""
from __future__ import annotations

from django.core.management.base import BaseCommand

from collector.models import DownloadRecord, OpenedCase
from collector.services.live_impl import _find_case_dir
from collector.services.pacer_runtime import cases_root


class Command(BaseCommand):
    help = "Create DownloadRecord entries from existing download/*.pdf files (no Receipt charges)."

    def handle(self, *args, **options):
        root = cases_root(None)
        created = 0
        for case in OpenedCase.objects.all():
            case_dir = _find_case_dir(case.court_id, case.docket, root)
            if not case_dir:
                continue
            dl_dir = case_dir / "download"
            if not dl_dir.is_dir():
                continue
            existing = {d.filename for d in case.downloads.all()}
            for pdf in sorted(dl_dir.glob("*.pdf")):
                if pdf.name in existing:
                    continue
                DownloadRecord.objects.create(
                    case=case,
                    pick_key=pdf.stem,
                    entry_no="",
                    short_description=pdf.stem,
                    filename=pdf.name,
                    filepath=str(pdf),
                    source="cmecf",
                    pages=0,
                    cost=0,
                )
                created += 1
        self.stdout.write(self.style.SUCCESS(f"Backfilled {created} download record(s)."))

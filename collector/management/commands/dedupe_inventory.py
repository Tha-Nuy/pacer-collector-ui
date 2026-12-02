"""Merge duplicate OpenedCase rows that refer to the same court/docket."""
from __future__ import annotations

from django.core.management.base import BaseCommand
from django.db import transaction

from collector.models import OpenedCase, Receipt
from collector.services.case_identity import case_key, normalize_court, normalize_docket
from collector.services.document_sync import sync_case_documents


class Command(BaseCommand):
    help = "Merge inventory rows that share the same normalized court and docket."

    def handle(self, *args, **options):
        groups: dict[str, list[OpenedCase]] = {}
        for obj in OpenedCase.objects.all():
            gk = case_key(obj.court_id, obj.docket)
            groups.setdefault(gk, []).append(obj)

        merged = 0
        deleted = 0
        with transaction.atomic():
            for gk, rows in groups.items():
                rows.sort(key=lambda o: o.last_opened, reverse=True)
                survivor = rows[0]

                for dup in rows[1:]:
                    survivor.docs_downloaded_count += dup.docs_downloaded_count
                    dup_files = (dup.cached_run or {}).get("files") or []
                    surv_files = (survivor.cached_run or {}).get("files") or []
                    if len(dup_files) > len(surv_files):
                        survivor.cached_run = {**(survivor.cached_run or {}), **(dup.cached_run or {})}
                    Receipt.objects.filter(case_key=dup.case_key).update(case_key=gk)
                    dup.delete()
                    deleted += 1
                    merged += 1

                old_key = survivor.case_key
                survivor.case_key = gk
                survivor.court_id = normalize_court(survivor.court_id)
                if survivor.docket:
                    survivor.docket = normalize_docket(survivor.docket)
                survivor.save()
                if old_key != gk:
                    Receipt.objects.filter(case_key=old_key).update(case_key=gk)

            for obj in OpenedCase.objects.all():
                sync_case_documents(obj, (obj.cached_run or {}).get("files") or [])

        self.stdout.write(self.style.SUCCESS(
            f"Done — merged {merged} duplicate row(s), deleted {deleted}, "
            f"{OpenedCase.objects.count()} case(s) remain."
        ))

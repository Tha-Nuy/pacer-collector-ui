from pathlib import Path
from unittest.mock import patch
import tempfile
import uuid

from django.test import TestCase
from django.urls import reverse

from collector.services.batch_runner import (
    SESSION_JOB_KEY,
    _run_job,
    job_status_payload,
    request_job_cancel,
    start_associated_cases_job,
    start_single_case_job,
)
from collector.services.fetch_layer import run_fetch_layer
from collector.models import BatchJob, CaseLink, OpenedCase
from collector.services.associated_cases import (
    AssociatedCasesPageError,
    _replace_sql_projection,
    parse_associated_cases_html,
)
from collector.services.bulk_draft import get_draft


class BackgroundSingleCaseTests(TestCase):
    @patch("collector.services.batch_runner.threading.Thread")
    def test_single_case_job_is_one_row_and_session_active(self, thread_cls):
        session = {
            "auth": {"login_id": "test-user"},
            "pacer_password": "secret",
        }

        job = start_single_case_job(session, "OHND", "1:08-hc-60000")

        self.assertEqual(job.total_count, 1)
        self.assertEqual(job.policy["job_mode"], "single_case")
        self.assertEqual(job.rows[0]["court_id"], "ohnd")
        self.assertEqual(session[SESSION_JOB_KEY], str(job.id))
        thread_cls.return_value.start.assert_called_once()

        with self.assertRaisesMessage(ValueError, "already running"):
            start_single_case_job(session, "ohnd", "1:08-hc-60001")

    def test_completed_single_case_links_to_cached_case(self):
        session = {}
        with patch("collector.services.batch_runner.threading.Thread"):
            job = start_single_case_job(session, "ohnd", "1:08-hc-60000")
        row = dict(job.rows[0])
        row["status"] = "done"
        job.rows = [row]
        job.status = "done"
        job.done_count = 1
        job.save(update_fields=["rows", "status", "done_count"])

        payload = job_status_payload(job)

        self.assertEqual(payload["job_mode"], "single_case")
        self.assertIn("/case/run/", payload["results_url"])
        self.assertIn("cached=1", payload["results_url"])

    def test_failed_single_case_links_to_results(self):
        session = {}
        with patch("collector.services.batch_runner.threading.Thread"):
            job = start_single_case_job(session, "ohnd", "1:08-hc-60000")
        row = dict(job.rows[0])
        row["status"] = "error"
        row["error"] = "not found"
        job.rows = [row]
        job.status = "done"
        job.error_count = 1
        job.save(update_fields=["rows", "status", "error_count"])

        payload = job_status_payload(job)

        self.assertIn(f"/bulk/job/{job.id}/results/", payload["results_url"])

    @patch("collector.views.start_single_case_job")
    def test_live_case_route_starts_background_and_redirects(self, start_job):
        start_job.return_value.id = uuid.uuid4()
        session = self.client.session
        session["auth"] = {"login_id": "test-user"}
        session.save()

        response = self.client.get(
            reverse("case_run"),
            {"court": "nced", "docket": "9:99-cv-99999"},
        )

        self.assertRedirects(
            response,
            f"{reverse('inventory')}?case_job={start_job.return_value.id}",
            fetch_redirect_response=False,
        )
        start_job.assert_called_once()


class AssociatedCasesTests(TestCase):
    HTML = """
    <html><body><h2>Associated Cases</h2>
      <table>
        <tr><th colspan="4">Lead/Member Cases</th></tr>
        <tr><th>Lead Case</th><th>Member Case</th><th>Start Date</th><th>End Date</th></tr>
        <tr>
          <td><a href="DktRpt.pl?111">1:08-hc-60000</a></td>
          <td><a href="DktRpt.pl?222">1:08-hc-60001-JG Smith v. Acme</a></td>
          <td>01/02/2009</td><td>&nbsp;</td>
        </tr>
      </table>
      <table>
        <tr><th>Related Cases</th><th>Start Date</th><th>End Date</th></tr>
        <tr><td><a href="DktRpt.pl?333">1:09-cv-00012 Other matter</a></td>
            <td>02/03/2009</td><td></td></tr>
      </table>
      <table>
        <tr><th>Other Court Information</th><th>Case Number</th><th>Start Date</th><th>End Date</th></tr>
        <tr><td>4th Circuit Court of Appeals</td><td>16-2163</td>
            <td>09/30/2016</td><td>02/14/2017</td></tr>
      </table>
    </body></html>
    """

    def setUp(self):
        self.case = OpenedCase.objects.create(
            case_key="ohnd|1-08-hc-60000",
            court_id="ohnd",
            docket="1:08-hc-60000",
            title="Lead case",
        )

    def test_parser_reads_all_typed_tables_and_strips_judge_suffix(self):
        links = parse_associated_cases_html(
            self.HTML, court_id="ohnd", docket="1:08-hc-60000"
        )

        self.assertEqual(len(links), 3)
        self.assertEqual(
            {row["kind"] for row in links},
            {"cmecf_associated", "cmecf_related", "cmecf_other_court"},
        )
        member = next(row for row in links if row["kind"] == "cmecf_associated")
        self.assertEqual(member["target_docket"], "1:08-hc-60001")
        self.assertEqual(member["target"], "ohnd|1-08-hc-60001")
        other = next(row for row in links if row["kind"] == "cmecf_other_court")
        self.assertEqual(other["target_court_id"], "ca4")

    def test_valid_empty_page_is_success_but_invalid_page_is_error(self):
        self.assertEqual(
            parse_associated_cases_html(
                "<html><h2>Associated Cases</h2></html>",
                court_id="ohnd",
                docket="1:08-hc-60000",
            ),
            [],
        )
        with self.assertRaises(AssociatedCasesPageError):
            parse_associated_cases_html(
                "<html><h2>Case Query</h2></html>",
                court_id="ohnd",
                docket="1:08-hc-60000",
            )

    def test_sql_projection_stores_snapshot_and_observation(self):
        links = parse_associated_cases_html(
            self.HTML, court_id="ohnd", docket="1:08-hc-60000"
        )
        payload = {
            "fetched_at": "2026-08-14T12:00:00+00:00",
            "source_url": "https://example.test/qryAscCases.pl?111",
            "links": links,
        }

        _replace_sql_projection(self.case, payload)

        self.case.refresh_from_db()
        self.assertEqual(len(self.case.associated_json["links"]), 3)
        self.assertEqual(CaseLink.objects.count(), 3)
        self.assertEqual(
            CaseLink.objects.first().observations[0]["queried_case_key"],
            self.case.case_key,
        )

    @patch("collector.services.batch_runner.threading.Thread")
    def test_background_job_and_enqueue_action(self, thread_cls):
        session = self.client.session
        session["auth"] = {"login_id": "test-user"}
        session.save()
        job = start_associated_cases_job(session, self.case.case_key)
        self.assertEqual(job.policy["job_mode"], "associated_cases")
        thread_cls.return_value.start.assert_called_once()

        self.case.associated_json = {
            "fetched_at": "2026-08-14T12:00:00+00:00",
            "links": parse_associated_cases_html(
                self.HTML, court_id="ohnd", docket=self.case.docket
            ),
        }
        self.case.save(update_fields=["associated_json"])
        detail = self.client.get(
            reverse("inventory_detail", args=[self.case.case_key])
        )
        self.assertContains(detail, "Fetch Associated Cases")
        self.assertContains(detail, "Lead / member")
        session = self.client.session
        session["auth"] = {"login_id": "test-user"}
        session.pop(SESSION_JOB_KEY, None)
        session.save()
        response = self.client.post(
            reverse("case_associated_enqueue"),
            {"case_key": self.case.case_key, "selected": ["0"]},
        )
        self.assertRedirects(response, reverse("bulk_landing"))
        draft = get_draft(self.client.session)
        self.assertEqual(draft["rows"][0]["docket"], "1:08-hc-60001")


class BackgroundTasksPageTests(TestCase):
    def test_tasks_tab_lists_running_queued_and_recent_jobs(self):
        for status, name in (
            ("running", "Running case"),
            ("queued", "Waiting batch"),
            ("done", "Finished estimates"),
        ):
            BatchJob.objects.create(
                id=uuid.uuid4(),
                status=status,
                source_name=name,
                policy={"job_mode": "batch"},
                rows=[],
                total_count=2,
                done_count=1 if status != "queued" else 0,
            )
        session = self.client.session
        session["auth"] = {"login_id": "test-user"}
        session.save()

        response = self.client.get(reverse("background_tasks"))

        self.assertContains(response, "Running case")
        self.assertContains(response, "Waiting batch")
        self.assertContains(response, "Finished estimates")
        self.assertContains(response, "Tasks (2)")

    def test_cancel_queued_immediately_and_request_running_cancel(self):
        queued = BatchJob.objects.create(
            id=uuid.uuid4(),
            status="queued",
            source_name="Waiting",
            policy={"job_mode": "batch"},
        )
        running = BatchJob.objects.create(
            id=uuid.uuid4(),
            status="running",
            source_name="Working",
            policy={"job_mode": "batch"},
        )
        session = self.client.session
        session["auth"] = {"login_id": "test-user"}
        session.save()

        response = self.client.post(
            reverse("background_task_cancel", args=[queued.id])
        )
        self.assertRedirects(response, reverse("background_tasks"))
        queued.refresh_from_db()
        self.assertEqual(queued.status, "canceled")
        self.assertTrue(queued.cancel_requested)
        self.assertIsNotNone(queued.finished_at)

        self.client.post(reverse("background_task_cancel", args=[running.id]))
        running.refresh_from_db()
        self.assertEqual(running.status, "running")
        self.assertTrue(running.cancel_requested)
        self.assertIn("Cancellation requested", running.message)

        response = self.client.post(
            reverse("background_task_cancel", args=[running.id]),
            {"force": "1"},
        )
        self.assertRedirects(response, reverse("background_tasks"))
        running.refresh_from_db()
        self.assertEqual(running.status, "canceled")
        self.assertIsNotNone(running.finished_at)
        self.assertIn("Force stopped by user", running.message)


class OrphanJobReapTests(TestCase):
    def test_reap_closes_pre_boot_jobs_with_no_live_worker(self):
        from datetime import timedelta

        from collector.services import batch_runner

        orphan = BatchJob.objects.create(
            id=uuid.uuid4(),
            status="running",
            source_name="Estimates",
            policy={"job_mode": "estimate_prefetch"},
            cancel_requested=True,
            total_count=100,
            done_count=10,
        )
        BatchJob.objects.filter(pk=orphan.pk).update(
            updated_at=batch_runner._PROCESS_STARTED_AT - timedelta(minutes=5)
        )

        reaped = batch_runner.reap_orphaned_jobs()

        self.assertEqual(reaped, 1)
        orphan.refresh_from_db()
        self.assertEqual(orphan.status, "canceled")
        self.assertIsNotNone(orphan.finished_at)
        self.assertIn("server restart", orphan.message)

    def test_reap_skips_jobs_with_a_live_worker(self):
        from datetime import timedelta

        from collector.services import batch_runner

        live = BatchJob.objects.create(
            id=uuid.uuid4(),
            status="running",
            source_name="Live",
            policy={"job_mode": "batch"},
        )
        BatchJob.objects.filter(pk=live.pk).update(
            updated_at=batch_runner._PROCESS_STARTED_AT - timedelta(minutes=5)
        )
        batch_runner._mark_live(live.id)
        try:
            self.assertEqual(batch_runner.reap_orphaned_jobs(), 0)
            live.refresh_from_db()
            self.assertEqual(live.status, "running")
        finally:
            batch_runner._mark_not_live(live.id)


class MidRunCancelTests(TestCase):
    def _job(self, rows):
        return BatchJob.objects.create(
            id=uuid.uuid4(),
            status="queued",
            source_name="Bulk",
            policy={"job_mode": "batch"},
            rows=rows,
            total_count=len(rows),
        )

    @patch("collector.services.batch_runner._process_row")
    def test_cancel_during_a_row_stops_remaining_rows(self, process_row):
        job = self._job([
            {"court_id": "ohnd", "docket": "1:08-hc-60000", "status": "pending"},
            {"court_id": "ohnd", "docket": "1:08-hc-60001", "status": "pending"},
        ])

        def cancel_while_working(job_id, row, policy, snap):
            request_job_cancel(job_id)
            return {**row, "status": "done"}

        process_row.side_effect = cancel_while_working

        _run_job(job.id, {})

        job.refresh_from_db()
        self.assertEqual(job.status, "canceled")
        self.assertEqual(process_row.call_count, 1)
        self.assertEqual(job.rows[1]["status"], "pending")

    @patch("collector.services.batch_runner._process_row")
    def test_row_reporting_canceled_marks_job_canceled(self, process_row):
        job = self._job([{"court_id": "ohnd", "docket": "1:08-hc-60000", "status": "pending"}])
        process_row.side_effect = lambda job_id, row, policy, snap: {
            **row, "status": "canceled",
        }

        _run_job(job.id, {})

        job.refresh_from_db()
        self.assertEqual(job.status, "canceled")
        self.assertIsNotNone(job.finished_at)

    def test_entries_layer_skips_paid_fallback_once_canceled(self):
        from collector.services.entries_layer import run_entries_layer

        with patch("collector.services.entries_layer.live_impl.cmecf_scrape") as scrape:
            result = run_entries_layer(
                "ohnd", "1:08-hc-60000", should_cancel=lambda: True,
            )

        self.assertTrue(result.canceled)
        self.assertFalse(result.found)
        scrape.assert_not_called()

    def test_case_fetch_raises_before_writing_docket_metadata(self):
        from pacer_collector.exceptions import CaseFetchCanceled
        from pacer_collector.fetch_case import fetch_case

        out_root = Path(tempfile.mkdtemp())
        with patch("pacer_collector.fetch_case.resolve_case") as resolve:
            with self.assertRaises(CaseFetchCanceled):
                fetch_case(
                    "ohnd",
                    "1:08-hc-60000",
                    output_root=out_root,
                    session=object(),
                    should_cancel=lambda: True,
                )
        resolve.assert_not_called()
        self.assertEqual(list(out_root.rglob("docket_meta.json")), [])

    def test_attachment_enrichment_stops_early_but_keeps_entries(self):
        from pacer_collector.docket_attachments import enrich_docket_attachments

        entries = [
            {
                "pacer_doc_id": str(i),
                "description": "Order (Attachments: # 1 Exhibit)",
            }
            for i in range(4)
        ]
        seen = []

        class FakePage:
            def __init__(self, court_id, session):
                pass

            def query(self, doc_id):
                seen.append(doc_id)

            data = {"attachments": [{"n": 1}]}
            response = None

        with patch(
            "pacer_collector.docket_attachments.AttachmentPage", FakePage
        ):
            out = enrich_docket_attachments(
                "ohnd", entries, object(),
                should_cancel=lambda: len(seen) >= 2,
            )

        self.assertEqual(seen, ["0", "1"])
        self.assertEqual(len(out), 4)

    def test_fetch_layer_stops_between_documents_and_keeps_saved_files(self):
        calls = []
        state = {"cancel": False}

        def fake_download(court, docket, pick, src, meta, django_session=None):
            calls.append(pick)
            state["cancel"] = True
            return {"ok": True, "path": f"/tmp/{pick}.pdf"}

        file_map = {"1": {"available": True}, "2": {"available": True}}
        with patch(
            "collector.services.fetch_layer.live_impl.download_document",
            side_effect=fake_download,
        ):
            result = run_fetch_layer(
                "ohnd", "1:08-hc-60000", ["1", "2"], file_map,
                should_cancel=lambda: state["cancel"],
            )

        self.assertTrue(result.canceled)
        self.assertEqual(calls, ["1"])
        self.assertEqual(result.saved, ["/tmp/1.pdf"])

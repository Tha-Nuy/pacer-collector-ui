import json
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse

from collector.models import BatchJob, MdlMatter, MdlMemberCase, OpenedCase
from collector.services.batch_runner import _run_job
from collector.services.mdl.doc_filter import doc_matches_filter
from collector.services.mdl.documents import SelectionError, members_for_request
from collector.services.mdl.jobs import start_discovery_job, start_download_job
from collector.services.mdl.merge import merge_member_rows


class MdlSeparationTests(TestCase):
    def setUp(self):
        self.matter = MdlMatter.objects.create(
            key="avandia",
            name="Avandia",
            court_id="paed",
            lead_docket="2:07-md-01871",
            mdl_number="1871",
        )
        self.member = MdlMemberCase.objects.create(
            matter=self.matter,
            court_id="flsd",
            docket="1:09-cv-21643",
            title="Jones",
        )
        self.other = MdlMatter.objects.create(
            key="hip",
            name="Hip implants",
            court_id="njd",
            lead_docket="9:99-md-9001",
        )
        MdlMemberCase.objects.create(
            matter=self.other,
            court_id="njd",
            docket="9:99-cv-1001",
            title="Sample",
        )

    def test_merge_keeps_one_row_per_docket(self):
        rows = merge_member_rows(
            [{"court_id": "jpml", "docket": "1:09-cv-21643", "title": "", "source": "pcl"}],
            [{"court_id": "flsd", "docket": "1:09-CV-21643", "title": "Jones", "source": "associated"}],
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["court_id"], "flsd")
        self.assertEqual(rows[0]["title"], "Jones")

    def test_empty_filter_matches_every_description(self):
        self.assertTrue(doc_matches_filter("notice of appearance", [], []))
        self.assertTrue(doc_matches_filter("amended complaint", ["AMENDED COMPLAINT"], []))
        self.assertFalse(doc_matches_filter("answer", ["COMPLAINT"], []))

    def test_member_is_not_collector_inventory(self):
        self.assertEqual(OpenedCase.objects.count(), 0)
        self.assertEqual(self.matter.members.count(), 1)

    def test_cross_matter_selection_is_rejected(self):
        foreign = self.other.members.get().id
        with self.assertRaises(SelectionError):
            members_for_request(self.matter, [self.member.id, foreign])

    @patch("collector.services.batch_runner.threading.Thread")
    def test_snapshot_discovery_does_not_call_pacer(self, _thread):
        session = {"auth": {"login_id": "test-user"}}
        with patch("collector.services.mdl.jobs.live_member_rows") as live:
            job = start_discovery_job(
                session,
                self.matter,
                allow_paid=False,
                member_rows=[{
                    "court_id": "flsd",
                    "docket": "0:08-cv-61743",
                    "title": "Beaver",
                    "source": "snapshot",
                }],
            )
            _run_job(job.id, session)
            live.assert_not_called()
        job.refresh_from_db()
        self.assertEqual(job.status, "done")
        self.assertTrue(self.matter.members.filter(docket="0:08-cv-61743").exists())
        self.assertEqual(OpenedCase.objects.count(), 0)

    @patch("collector.services.batch_runner.threading.Thread")
    def test_unconfirmed_live_search_does_not_import_case_fetch(self, _thread):
        session = {"auth": {"login_id": "test-user"}}
        job = start_discovery_job(session, self.matter, allow_paid=False)
        with patch("collector.services.mdl.discovery.run", create=True) as live_run:
            _run_job(job.id, session)
            live_run.assert_not_called()
        job.refresh_from_db()
        self.assertEqual(job.status, "failed")
        self.assertIn("bill", job.message.lower())

    @patch("collector.services.batch_runner.threading.Thread")
    def test_unpaid_download_never_calls_the_docket_pipeline(self, _thread):
        session = {"auth": {"login_id": "test-user"}}
        with patch("collector.services.mdl.jobs.live_process_member") as live:
            job = start_download_job(
                session,
                self.matter,
                [self.member.id],
                {"allow_paid": False, "doc_types": ["COMPLAINT"]},
            )
            _run_job(job.id, session)
            live.assert_not_called()
        job.refresh_from_db()
        self.assertEqual(job.status, "done")
        self.assertEqual(OpenedCase.objects.count(), 0)
        self.assertEqual(job.policy["job_mode"], "mdl_download")

    def test_pages_keep_mdl_inventory_separate(self):
        session = self.client.session
        session["auth"] = {"login_id": "test-user"}
        session.save()
        portal = self.client.get(reverse("mdl_portal"))
        inventory = self.client.get(reverse("mdl_inventory"))
        matter = self.client.get(reverse("mdl_matter", args=["avandia"]))
        landing = self.client.get(reverse("landing"))
        self.assertContains(portal, 'href="/mdl/inventory/"')
        self.assertNotContains(portal, 'href="/inventory/"')
        self.assertContains(inventory, "Update member cases")
        self.assertNotContains(matter, 'href="/inventory/"')
        self.assertContains(landing, reverse("mdl_portal"))
        self.assertContains(matter, "Jones")

    def test_download_rejects_a_case_from_another_mdl(self):
        session = self.client.session
        session["auth"] = {"login_id": "test-user"}
        session.save()
        foreign = self.other.members.get().id
        response = self.client.get(
            reverse("mdl_download", args=["avandia"]) + f"?cases={foreign}"
        )
        self.assertEqual(response.status_code, 302)
        self.assertIn("/mdl/avandia/", response["Location"])
        self.assertEqual(BatchJob.objects.count(), 0)

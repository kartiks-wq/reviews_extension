"""
Test Suite for the Independent Google Maps Review Collector Backend (No Authentication).
Covers health, extension registration, domain validation, duplicate job conflict,
batch idempotency, full job lifecycle, CSV/JSON exports, and rate limiting.
"""
import json
import os
import sys
import tempfile
import time
import unittest
from unittest.mock import patch, MagicMock

_tmp_db = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
_tmp_db.close()

os.environ["DATABASE_URL"] = f"sqlite:///{_tmp_db.name}"
os.environ["RATE_LIMIT_MAX_REQUESTS"] = "60"
os.environ["PR_REVIEWS_API_KEY"] = "test-pr-shared-key"

SERVER_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, SERVER_ROOT)

from app.main import create_app  # noqa: E402
from app.rate_limit import limiter  # noqa: E402


class IndependentServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_app()
        cls.client = cls.app.test_client()

    @classmethod
    def tearDownClass(cls):
        try:
            os.unlink(_tmp_db.name)
        except OSError:
            pass

    def test_01_health_and_dashboard_open_without_auth(self):
        health = self.client.get("/api/health")
        self.assertEqual(health.status_code, 200)
        self.assertTrue(health.get_json()["success"])

        dash = self.client.get("/dashboard")
        self.assertEqual(dash.status_code, 200)

        jobs = self.client.get("/api/reviews/jobs")
        self.assertEqual(jobs.status_code, 200)

    def test_02_domain_validation_and_duplicate_active_job(self):
        for bad in ["", "x", "javascript:alert(1)", "bad..domain", ".com", "http://"]:
            resp = self.client.post(
                "/api/reviews/create-job",
                json={"domain": bad, "requested_count": 50},
            )
            self.assertEqual(resp.status_code, 400, f"Should reject invalid domain: {bad!r}")

        ok = self.client.post(
            "/api/reviews/create-job",
            json={"domain": "acme-coffee.com", "requested_count": 40},
        )
        self.assertEqual(ok.status_code, 201)
        data = ok.get_json()
        self.assertTrue(data["success"])
        self.assertEqual(data["status"], "waiting_for_extension")
        self.assertEqual(data["requested_count"], 40)

        dup = self.client.post(
            "/api/reviews/create-job",
            json={"domain": "acme-coffee.com", "requested_count": 40},
        )
        self.assertEqual(dup.status_code, 409)
        self.assertEqual(dup.get_json()["error"], "job_already_running")

        # Normalize https://www.example.com/path -> example.com
        norm = self.client.post(
            "/api/reviews/create-job",
            json={"domain": "https://www.bebotechnologies.com/about", "requested_count": 20},
        )
        self.assertEqual(norm.status_code, 201)
        self.assertEqual(norm.get_json()["domain"], "bebotechnologies.com")

        # Preserve Google Maps URLs untouched
        maps_url = "https://www.google.com/maps/place/IndeedSEO/@30.7,76.7,15z"
        gmaps = self.client.post(
            "/api/reviews/create-job",
            json={"domain": maps_url, "requested_count": 15},
        )
        self.assertEqual(gmaps.status_code, 201)
        self.assertEqual(gmaps.get_json()["domain"], maps_url)

    def test_03_extension_register_batch_idempotency_and_completion(self):
        reg = self.client.post(
            "/api/extension/register",
            json={"instance_id": "ext_local_01", "extension_version": "2.6.0"},
        )
        self.assertEqual(reg.status_code, 200)
        self.assertEqual(reg.get_json()["extension_id"], "ext_local_01")

        created = self.client.post(
            "/api/reviews/create-job",
            json={"domain": "Vishal Mega Mart", "requested_count": 100},
        ).get_json()
        job_id = created["job_id"]

        pending = self.client.get(
            "/api/reviews/jobs/pending?claim=true&instance_id=ext_local_01",
        ).get_json()
        self.assertTrue(pending["claimed"])
        self.assertEqual(pending["jobs"][0]["status"], "running")

        prog = self.client.post(
            "/api/reviews/progress",
            json={"job_id": job_id, "business_name": "Vishal Mega Mart", "business_rating": 4.0, "total_on_maps": 372, "collected_count": 2},
        ).get_json()
        self.assertFalse(prog["cancelled"])

        batch_payload = {
            "job_id": job_id,
            "batch_number": 1,
            "idempotency_key": f"{job_id}_batch_1",
            "collected_count": 2,
            "reviews": [
                {"review_id": "r1", "author_name": "John", "rating": 5, "text": "Great store", "publish_time": "2 days ago", "reply_text": None},
                {"review_id": "r2", "author_name": "Priya", "rating": 4, "text": "Good prices", "publish_time": "1 week ago", "reply_text": "Thanks!"},
            ],
        }
        b1 = self.client.post("/api/reviews/submit-batch", json=batch_payload).get_json()
        self.assertTrue(b1["success"])
        self.assertFalse(b1["duplicate"])
        self.assertEqual(b1["inserted_count"], 2)

        b1_retry = self.client.post("/api/reviews/submit-batch", json=batch_payload).get_json()
        self.assertTrue(b1_retry["success"])
        self.assertTrue(b1_retry["duplicate"])

        comp = self.client.post(
            "/api/reviews/complete",
            json={"job_id": job_id, "collected_count": 2, "business_name": "Vishal Mega Mart"},
        ).get_json()
        self.assertEqual(comp["job"]["status"], "completed")
        self.assertEqual(comp["job"]["collected_count"], 2)

        results = self.client.get(f"/api/reviews/results/{job_id}").get_json()
        self.assertEqual(results["total_reviews"], 2)

        csv_resp = self.client.get(f"/api/reviews/results/{job_id}/export?format=csv")
        self.assertEqual(csv_resp.status_code, 200)
        self.assertIn("Good prices", csv_resp.get_data(as_text=True))

        json_resp = self.client.get(f"/api/reviews/results/{job_id}/export?format=json")
        self.assertEqual(json_resp.status_code, 200)
        self.assertEqual(len(json.loads(json_resp.get_data(as_text=True))["reviews"]), 2)

    def test_04_cancel_and_partial_failure_lifecycle(self):
        job_id = self.client.post(
            "/api/reviews/create-job",
            json={"domain": "cancel-biz.com", "requested_count": 50},
        ).get_json()["job_id"]

        cancel = self.client.post("/api/reviews/cancel", json={"job_id": job_id}).get_json()
        self.assertEqual(cancel["job"]["status"], "cancelled")

        b_after_cancel = self.client.post(
            "/api/reviews/submit-batch",
            json={"job_id": job_id, "batch_number": 1, "reviews": [{"review_id": "x1", "rating": 5}]},
        ).get_json()
        self.assertEqual(b_after_cancel["status"], "cancelled")

        job_2 = self.client.post(
            "/api/reviews/create-job",
            json={"domain": "partial-biz.com", "requested_count": 50},
        ).get_json()["job_id"]
        self.client.post(
            "/api/reviews/submit-batch",
            json={"job_id": job_2, "batch_number": 1, "reviews": [{"review_id": "p1", "rating": 4, "text": "Nice"}]},
        )
        fail_partial = self.client.post(
            "/api/reviews/fail",
            json={"job_id": job_2, "error_message": "Tab closed early", "partial": True},
        ).get_json()
        self.assertEqual(fail_partial["job"]["status"], "partial")
        self.assertEqual(fail_partial["job"]["collected_count"], 1)

    def test_05_pr_agency_fetch_reviews_and_callback_flow(self):
        # Wrong API key must return 401
        unauth = self.client.post("/fetch-reviews", json={})
        self.assertEqual(unauth.status_code, 401)
        self.assertEqual(unauth.get_json()["error"], "unauthorized")

        bad_key = self.client.post("/fetch-reviews", headers={"X-API-Key": "wrong"}, json={})
        self.assertEqual(bad_key.status_code, 401)

        # Valid WordPress payload queues job and returns 200 immediately
        wp_payload = {
            "page_id": 123,
            "page_url": "https://staging.example.com/list/top-pr-agencies/",
            "callback_url": "https://staging.example.com/list/wp-json/pr-reviews/v1/reviews",
            "agencies": [
                {
                    "agency_key": "morismedia.in",
                    "title": "Moris Media",
                    "website_url": "https://www.morismedia.in",
                    "rating": 4.8,
                    "reviews_to_fetch": 2,
                },
                {
                    "agency_key": "skipped.in",
                    "title": "Skipped Agency",
                    "website_url": "https://skipped.in",
                    "reviews_to_fetch": 0,
                },
            ],
        }
        queued = self.client.post(
            "/fetch-reviews",
            headers={"X-API-Key": "test-pr-shared-key"},
            json=wp_payload,
        )
        self.assertEqual(queued.status_code, 200)
        qdata = queued.get_json()
        self.assertEqual(qdata["status"], "queued")
        self.assertEqual(qdata["agencies_queued"], 1)
        job_id = qdata["queued_jobs"][0]["job_id"]

        # Repeat call for same agency must succeed (WordPress sends on every page update)
        repeat_queued = self.client.post(
            "/fetch-reviews",
            headers={"X-API-Key": "test-pr-shared-key"},
            json=wp_payload,
        )
        self.assertEqual(repeat_queued.status_code, 200)

        # Submit batch with 1 empty-text review + 3 text reviews -> callback must skip empty & cap at 2!
        self.client.post(
            "/api/reviews/submit-batch",
            json={
                "job_id": job_id,
                "batch_number": 1,
                "reviews": [
                    {"review_id": "g0", "author_name": "Silent User", "rating": 5, "text": "", "publish_time": "1 day ago"},
                    {"review_id": "g1", "author_name": "Jane Doe", "rating": 5, "text": "Great team!", "publish_time": "2 weeks ago"},
                    {"review_id": "g2", "author_name": "John Roe", "rating": 4, "text": "Solid reporting.", "publish_time": "2026-11-20"},
                    {"review_id": "g3", "author_name": "Extra User", "rating": 5, "text": "Should be capped.", "publish_time": "1 month ago"},
                ],
            },
        )

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.text = '{"ok":true,"results":[{"agency":"morismedia.in","stored":2}]}'

        with patch("app.routes.pr_reviews_routes.requests.post", return_value=mock_resp) as mock_post:
            comp = self.client.post("/api/reviews/complete", json={"job_id": job_id})
            self.assertEqual(comp.status_code, 200)

            # Wait briefly for background callback thread
            for _ in range(20):
                if mock_post.called:
                    break
                time.sleep(0.05)

            self.assertTrue(mock_post.called, "Callback POST should be dispatched on job completion")
            call_args = mock_post.call_args
            self.assertEqual(call_args.args[0], "https://staging.example.com/list/wp-json/pr-reviews/v1/reviews")
            self.assertEqual(call_args.kwargs["headers"]["X-API-Key"], "test-pr-shared-key")
            sent_agencies = call_args.kwargs["json"]["agencies"]
            self.assertEqual(len(sent_agencies), 1)
            self.assertEqual(sent_agencies[0]["agency_key"], "morismedia.in")
            sent_reviews = sent_agencies[0]["reviews"]
            self.assertEqual(len(sent_reviews), 2)
            self.assertEqual(sent_reviews[0]["id"], "g1")
            self.assertEqual(sent_reviews[0]["source"], "Google")
            self.assertRegex(sent_reviews[0]["date"], r"^\d{4}-\d{2}-\d{2}$")
            self.assertEqual(sent_reviews[1]["date"], "2026-11-20")

    def test_06_rate_limiting(self):
        limiter._buckets.clear()
        from app.config import Settings
        got_429 = False
        for _ in range(Settings.RATE_LIMIT_MAX_REQUESTS + 5):
            r = self.client.get("/api/reviews/jobs")
            if r.status_code == 429:
                got_429 = True
                break
        self.assertTrue(got_429)
        limiter._buckets.clear()


if __name__ == "__main__":
    unittest.main(verbosity=2)

"""
Rankyfy Google Business Reviews Analyzer - Test Suite
Tests:
1. ReviewAnalyzer: Sentiment scoring, aspects detection, rating balance, aggregate reports.
2. Google Places & Business Profile API Integration: Mode A limits notice, Mode B pagination and reply structure.
3. Auth & API Endpoints: Token decoding, API key auth, business detection, job creation and polling.
"""
import unittest
import json
import time
from app.core.config import Config
from app.services.analyzer import ReviewAnalyzer
from app.services.google_api import GoogleIntegrationService
from app.main import create_app

class TestReviewAnalyzer(unittest.TestCase):
    def test_sentiment_positive(self):
        text = "Absolutely fantastic experience! Friendly and delicious food."
        res = ReviewAnalyzer.analyze_single_review(text, rating=5)
        self.assertEqual(res["sentiment_label"], "Positive")
        self.assertGreater(res["sentiment_score"], 0.2)
        self.assertIn("customer_service", res["aspects"])
        self.assertIn("quality_and_taste", res["aspects"])

    def test_sentiment_negative(self):
        text = "Terrible service, slow wait time and rude manager. Worst experience ever."
        res = ReviewAnalyzer.analyze_single_review(text, rating=1)
        self.assertEqual(res["sentiment_label"], "Negative")
        self.assertLess(res["sentiment_score"], -0.2)
        self.assertIn("customer_service", res["aspects"])
        self.assertIn("wait_time", res["aspects"])

    def test_aggregate_analysis(self):
        sample_reviews = [
            {"rating": 5, "sentiment_label": "Positive", "text": "Loved the service", "aspects": {"customer_service": {"sentiment": "Positive"}}},
            {"rating": 4, "sentiment_label": "Positive", "text": "Good atmosphere", "aspects": {"cleanliness_and_ambience": {"sentiment": "Positive"}}},
            {"rating": 1, "sentiment_label": "Negative", "text": "Slow wait time", "aspects": {"wait_time": {"sentiment": "Negative"}}}
        ]
        agg = ReviewAnalyzer.generate_aggregated_analysis({"name": "Test Bistro"}, sample_reviews)
        self.assertEqual(agg["total_reviews_analyzed"], 3)
        self.assertIn("actionable_recommendations", agg)
        self.assertGreaterEqual(len(agg["reply_templates"]), 2)

class TestGoogleIntegration(unittest.TestCase):
    def test_mode_a_places_notice(self):
        res = GoogleIntegrationService.fetch_places_api_details(place_id="ChIJtest123")
        self.assertEqual(res["mode"], "public")
        self.assertIn("api_notice", res)
        self.assertIn("Mode A Notice", res["api_notice"])
        self.assertLessEqual(len(res["reviews"]), 5)

    def test_mode_b_connected_reviews_and_replies(self):
        res = GoogleIntegrationService.fetch_connected_reviews(location_id="locations/1849204829104", access_token="token")
        self.assertEqual(res["mode"], "connected")
        self.assertTrue(len(res["reviews"]) >= 5)

        # Test posting a reply
        reply_res = GoogleIntegrationService.post_review_reply(
            location_id="locations/1849204829104",
            review_id="gmb_101",
            reply_text="Thank you for visiting!",
            access_token="token"
        )
        self.assertEqual(reply_res["status"], "success")
        self.assertEqual(reply_res["reply"]["comment"], "Thank you for visiting!")

class TestBackendAPI(unittest.TestCase):
    def setUp(self):
        self.app = create_app()
        self.client = self.app.test_client()
        self.api_key = "rfy_live_demo_key_778899"

    def test_health_endpoint(self):
        resp = self.client.get("/api/health")
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertEqual(data["status"], "online")

    def test_auth_failure_without_credentials(self):
        resp = self.client.get("/api/auth/me")
        self.assertEqual(resp.status_code, 401)

    def test_auth_success_with_api_key(self):
        resp = self.client.get("/api/auth/me", headers={"X-Rankyfy-API-Key": self.api_key})
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertEqual(data["user"]["email"], "demo@rankyfy.com")

    def test_business_detection(self):
        resp = self.client.post("/api/businesses/detect",
            headers={"X-Rankyfy-API-Key": self.api_key},
            json={"business_name": "Blue Harbor Bistro & Grill", "maps_url": "https://maps.google.com/?cid=123"}
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertEqual(data["status"], "success")
        self.assertIn("detected", data)
        self.assertEqual(len(data["available_modes"]), 2)

    def test_analysis_job_lifecycle(self):
        # 1. Start Job
        start_resp = self.client.post("/api/analysis/start",
            headers={"X-Rankyfy-API-Key": self.api_key},
            json={
                "mode": "public",
                "business": {
                    "name": "Integration Test Cafe",
                    "place_id": "ChIJ_test_place_999",
                    "maps_url": "https://maps.google.com/?q=test"
                }
            }
        )
        self.assertEqual(start_resp.status_code, 200)
        job_id = start_resp.get_json()["job_id"]
        self.assertTrue(job_id.startswith("job_"))

        # 2. Wait for completion
        time.sleep(1.0)
        status_resp = self.client.get(f"/api/analysis/jobs/{job_id}", headers={"X-Rankyfy-API-Key": self.api_key})
        self.assertEqual(status_resp.status_code, 200)
        job_data = status_resp.get_json()["job"]
        self.assertEqual(job_data["status"], "completed")
        self.assertIn("result", job_data)
        self.assertIn("analysis", job_data["result"])

if __name__ == "__main__":
    unittest.main()

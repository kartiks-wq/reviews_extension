"""
Rankyfy Flask Application and API Endpoints
Provides comprehensive REST endpoints for:
1. Authentication (/api/auth/login, /api/auth/me)
2. Business Detection & Ingestion (/api/businesses/detect)
3. Asynchronous Analysis Jobs (/api/analysis/start, /api/analysis/jobs/<id>)
4. Review Management & Dashboard Data (/api/businesses, /api/businesses/<id>/reviews)
5. Mode B Google Business Profile API & Replies (/api/connected/accounts, /api/reviews/<id>/reply)
6. System Health Check (/api/health)
"""
import os
import hashlib
from flask import Flask, request, jsonify, g, send_from_directory
from werkzeug.middleware.proxy_fix import ProxyFix

from app.core.config import Config
from app.core.db import init_db, get_db
from app.api.auth import require_auth, create_access_token, authenticate_request
from app.services.job_runner import JobManager
from app.services.google_api import GoogleIntegrationService
from app.services.analyzer import ReviewAnalyzer
from app.workers.queue_manager import QueueManager, DOWNLOADS_DIR

def create_app():
    # Serve dashboard if static folder is present
    dashboard_dist = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "dashboard", "public"))
    app = Flask(__name__, static_folder=dashboard_dist, static_url_path="")
    app.config.from_object(Config)

    # Initialize DB tables
    init_db()

    # CORS support
    @app.after_request
    def add_cors_headers(response):
        response.headers["Access-Control-Allow-Origin"] = "*"
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, DELETE, OPTIONS"
        response.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization, X-Rankyfy-API-Key"
        return response

    @app.route("/api/health", methods=["GET"])
    def health():
        return jsonify({
            "status": "online",
            "service": "Rankyfy Google Business Reviews Engine",
            "version": "2.4.0",
            "mode_a_places_api": "active",
            "mode_b_business_profile_api": "active"
        })

    # ==========================================
    # AUTHENTICATION
    # ==========================================
    @app.route("/api/auth/login", methods=["POST"])
    def login():
        data = request.get_json(silent=True) or {}
        email = data.get("email")
        password = data.get("password")
        
        if not email or not password:
            return jsonify({"status": "error", "message": "Email and password are required."}), 400

        pwd_hash = hashlib.sha256(password.encode()).hexdigest()
        conn = get_db()
        cursor = conn.cursor()
        cursor.execute("SELECT id, email, name, api_key, password_hash FROM users WHERE email = ?", (email,))
        user = cursor.fetchone()
        conn.close()

        if not user or user["password_hash"] != pwd_hash:
            return jsonify({"status": "error", "message": "Invalid email or password."}), 401

        token = create_access_token(user["id"], user["email"])
        return jsonify({
            "status": "success",
            "token": token,
            "user": {
                "id": user["id"],
                "email": user["email"],
                "name": user["name"],
                "api_key": user["api_key"]
            }
        })

    @app.route("/api/auth/me", methods=["GET"])
    @require_auth
    def me():
        return jsonify({
            "status": "success",
            "user": g.current_user
        })

    # ==========================================
    # BUSINESS DETECTION & METADATA EXTRACTION
    # ==========================================
    @app.route("/api/businesses/detect", methods=["POST"])
    @require_auth
    def detect_business():
        """
        Receives payload from Chrome Extension content script / popup:
        - maps_url
        - place_id (if extracted)
        - business_name
        - address
        Returns verified place information and available mode options.
        """
        data = request.get_json(silent=True) or {}
        maps_url = data.get("maps_url")
        place_id = data.get("place_id")
        business_name = data.get("business_name")
        
        if not maps_url and not place_id and not business_name:
            return jsonify({"status": "error", "message": "Must provide maps_url, place_id, or business_name"}), 400

        # Query Places API for verified business details
        places_data = GoogleIntegrationService.fetch_places_api_details(
            place_id=place_id,
            query=business_name
        )

        return jsonify({
            "status": "success",
            "detected": {
                "name": places_data.get("name") or business_name,
                "place_id": places_data.get("place_id") or place_id,
                "address": places_data.get("address"),
                "rating": places_data.get("rating"),
                "user_ratings_total": places_data.get("user_ratings_total"),
                "maps_url": places_data.get("maps_url") or maps_url,
                "sample_reviews_available": len(places_data.get("reviews", []))
            },
            "available_modes": [
                {
                    "mode": "public",
                    "title": "Mode A: Public Business Analysis",
                    "description": "Instant public analysis via Places API. Retrieves up to 5 most helpful reviews.",
                    "is_ready": True
                },
                {
                    "mode": "connected",
                    "title": "Mode B: Connected Business Profile Analysis",
                    "description": "Authorized Google Business Profile OAuth. Complete paginated reviews and reply capabilities.",
                    "is_ready": True
                }
            ]
        })

    # ==========================================
    # ASYNCHRONOUS ANALYSIS JOBS
    # ==========================================
    @app.route("/api/analysis/start", methods=["POST"])
    @require_auth
    def start_analysis():
        """
        Starts an asynchronous analysis job for a detected business.
        """
        data = request.get_json(silent=True) or {}
        mode = data.get("mode", "public")
        business_data = data.get("business") or {}
        
        if not business_data.get("name") and not business_data.get("place_id"):
            return jsonify({"status": "error", "message": "Business name or Place ID is required."}), 400

        job_id = JobManager.create_job(
            user_id=g.current_user["id"],
            mode=mode,
            business_data=business_data
        )

        return jsonify({
            "status": "success",
            "job_id": job_id,
            "mode": mode,
            "message": "Analysis job initiated successfully."
        })

    @app.route("/api/analysis/jobs/<job_id>", methods=["GET"])
    @require_auth
    def get_job_status(job_id):
        job = JobManager.get_job_status(job_id, user_id=g.current_user["id"])
        if not job:
            return jsonify({"status": "error", "message": "Job not found or access denied."}), 404
        return jsonify({"status": "success", "job": job})

    # ==========================================
    # BUSINESSES & DASHBOARD VIEWS
    # ==========================================
    @app.route("/api/businesses", methods=["GET"])
    @require_auth
    def list_businesses():
        conn = get_db()
        cursor = conn.cursor()
        cursor.execute("""
            SELECT b.*, COUNT(r.id) as review_count
            FROM businesses b
            LEFT JOIN reviews r ON b.id = r.business_id
            WHERE b.user_id = ?
            GROUP BY b.id
            ORDER BY b.updated_at DESC
        """, (g.current_user["id"],))
        rows = cursor.fetchall()
        conn.close()

        businesses = [dict(r) for r in rows]
        return jsonify({"status": "success", "businesses": businesses})

    @app.route("/api/businesses/<int:business_id>", methods=["GET"])
    @require_auth
    def get_business_details(business_id):
        conn = get_db()
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM businesses WHERE id = ? AND user_id = ?", (business_id, g.current_user["id"]))
        business = cursor.fetchone()
        if not business:
            conn.close()
            return jsonify({"status": "error", "message": "Business not found."}), 404

        cursor.execute("SELECT * FROM reviews WHERE business_id = ? ORDER BY publish_time DESC", (business_id,))
        reviews = [dict(r) for r in cursor.fetchall()]
        conn.close()

        # Compute full analysis report
        aggregated = ReviewAnalyzer.generate_aggregated_analysis(dict(business), reviews)

        return jsonify({
            "status": "success",
            "business": dict(business),
            "reviews": reviews,
            "analysis": aggregated
        })

    # ==========================================
    # MODE B: CONNECTED OAUTH & REPLIES
    # ==========================================
    @app.route("/api/connected/accounts", methods=["GET"])
    @require_auth
    def list_connected_accounts():
        conn = get_db()
        cursor = conn.cursor()
        cursor.execute("SELECT id, google_account_id, email, status, created_at FROM connected_accounts WHERE user_id = ?", (g.current_user["id"],))
        accounts = [dict(r) for r in cursor.fetchall()]
        conn.close()

        locations = GoogleIntegrationService.list_connected_locations(access_token="mock_token")

        return jsonify({
            "status": "success",
            "connected_accounts": accounts,
            "authorized_locations": locations
        })

    @app.route("/api/reviews/<review_id>/reply", methods=["POST"])
    @require_auth
    def reply_to_review(review_id):
        """
        Mode B: Post an authorized reply to a business review.
        """
        data = request.get_json(silent=True) or {}
        reply_text = data.get("reply_text")
        location_id = data.get("location_id", "locations/1849204829104")

        if not reply_text:
            return jsonify({"status": "error", "message": "reply_text is required."}), 400

        try:
            result = GoogleIntegrationService.post_review_reply(
                location_id=location_id,
                review_id=review_id,
                reply_text=reply_text,
                access_token="mock_token"
            )
            
            # Update in local DB
            conn = get_db()
            cursor = conn.cursor()
            cursor.execute("""
                UPDATE reviews 
                SET reply_text = ?, reply_time = CURRENT_TIMESTAMP 
                WHERE review_id = ?
            """, (reply_text, review_id))
            conn.commit()
            conn.close()

            return jsonify({
                "status": "success",
                "message": "Reply posted successfully.",
                "reply": result["reply"]
            })
        except Exception as e:
            return jsonify({"status": "error", "message": str(e)}), 400

    # ========================================================
    # EXTENSION BACKGROUND WORKER QUEUE ENDPOINTS
    # ========================================================
    @app.route("/api/scrape/jobs", methods=["POST"])
    @require_auth
    def dispatch_scrape_job():
        """
        Dashboard API trigger:
        Enqueues scrape task for Chrome Extension background worker to process on Google Maps.
        """
        data = request.get_json(silent=True) or {}
        business_name = data.get("business_name") or "Google Business"
        maps_url = data.get("maps_url", "")
        max_reviews = int(data.get("max_reviews", 100))

        job_id = QueueManager.create_job(
            user_id=g.current_user["id"],
            business_name=business_name,
            maps_url=maps_url,
            max_reviews=max_reviews
        )

        return jsonify({
            "status": "success",
            "job_id": job_id,
            "engine_path": "extension_worker",
            "business_name": business_name,
            "message": "Job queued successfully for Chrome Extension background worker"
        })

    @app.route("/api/scrape/jobs/<job_id>", methods=["GET"])
    def check_scrape_job(job_id):
        job = QueueManager.get_job(job_id)
        if not job:
            return jsonify({"status": "error", "message": "Job not found"}), 404
        return jsonify({"status": "success", "job": job})

    @app.route("/api/scrape/jobs", methods=["GET"])
    @require_auth
    def list_scrape_jobs():
        jobs = QueueManager.list_jobs()
        return jsonify({"status": "success", "jobs": jobs})

    # --- Path B: Extension Bridge Polling Endpoints ---
    @app.route("/api/extension/poll", methods=["GET"])
    def extension_poll_pending_job():
        """Called by Chrome Extension background worker to fetch next queued task"""
        job = QueueManager.get_pending_extension_job()
        if job:
            return jsonify({"status": "job_available", "job": job})
        return jsonify({"status": "idle"})

    @app.route("/api/extension/submit", methods=["POST"])
    def extension_submit_results():
        """Called by Chrome Extension when finished auto-scrolling to persist file on server"""
        data = request.get_json(silent=True) or {}
        job_id = data.get("job_id")
        business_name = data.get("business_name")
        reviews = data.get("reviews", [])

        if not job_id:
            return jsonify({"status": "error", "message": "job_id is required"}), 400

        result = QueueManager.submit_extension_results(job_id, business_name, reviews)
        return jsonify(result)

    # --- File Download Endpoint for Generated CSV/JSON ---
    @app.route("/api/downloads/<path:filename>", methods=["GET"])
    def download_file(filename):
        return send_from_directory(DOWNLOADS_DIR, filename, as_attachment=True)

    # Serve dashboard index
    @app.route("/", methods=["GET"])
    @app.route("/dashboard", methods=["GET"])
    def serve_dashboard():
        index_file = os.path.join(dashboard_dist, "index.html")
        if os.path.exists(index_file):
            return send_from_directory(dashboard_dist, "index.html")
        return jsonify({
            "status": "online",
            "message": "Rankyfy Google Business Reviews Analyzer Backend is running.",
            "api_documentation": "/api/health"
        })

    return app

if __name__ == "__main__":
    app = create_app()
    app.run(host="0.0.0.0", port=5000, debug=True)

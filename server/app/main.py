"""
Independent Google Maps Review Collector Backend Server (Open / No Authentication).
Completely independent of RankyFy: own database, rate limiting, SSE updates, and dashboard.
"""
import os
from flask import Flask, jsonify, request, send_from_directory

from app.config import Settings
from app.database import init_db
from app.routes.extension_routes import extension_bp
from app.routes.review_routes import review_bp
from app.routes.pr_reviews_routes import pr_reviews_bp

DASHBOARD_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "dashboard"))


def create_app():
    app = Flask(__name__, static_folder=None)
    init_db()

    app.register_blueprint(extension_bp)
    app.register_blueprint(review_bp)
    app.register_blueprint(pr_reviews_bp)

    @app.after_request
    def apply_cors_and_security_headers(response):
        origin = request.headers.get("Origin", "")
        if origin and (
            origin in Settings.ALLOWED_ORIGINS
            or origin.startswith("chrome-extension://")
            or origin.startswith("http://localhost:")
            or origin.startswith("http://127.0.0.1:")
        ):
            response.headers["Access-Control-Allow-Origin"] = origin
            response.headers["Vary"] = "Origin"

        response.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, DELETE, OPTIONS"
        response.headers["Access-Control-Allow-Headers"] = "Content-Type, Idempotency-Key, X-API-Key"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        return response

    @app.route("/api/<path:unused>", methods=["OPTIONS"])
    def handle_options(unused):
        return ("", 204)

    @app.route("/api/health", methods=["GET"])
    def health():
        return jsonify({
            "success": True,
            "service": "Independent Reviews Collector API",
            "version": "1.0.0",
            "status": "online",
        })

    @app.route("/", methods=["GET"])
    @app.route("/dashboard", methods=["GET"])
    def serve_dashboard():
        return send_from_directory(DASHBOARD_DIR, "index.html")

    @app.route("/dashboard/<path:filename>", methods=["GET"])
    def serve_dashboard_assets(filename):
        return send_from_directory(DASHBOARD_DIR, filename)

    return app


app = create_app()

if __name__ == "__main__":
    print(f"Independent Review Collector API starting on http://{Settings.SERVER_HOST}:{Settings.SERVER_PORT}")
    app.run(host=Settings.SERVER_HOST, port=Settings.SERVER_PORT, debug=Settings.DEBUG, threaded=True)

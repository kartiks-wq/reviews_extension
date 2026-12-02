"""
Independent Server Configuration.
Reads settings from environment variables / optional .env file with safe local defaults
and zero hardcoded production URLs or RankyFy dependencies.
"""
import os
import secrets


def _load_dotenv(env_path):
    if not os.path.exists(env_path):
        return
    with open(env_path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            os.environ.setdefault(key, val)


BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
_load_dotenv(os.path.join(BASE_DIR, ".env"))


class Settings:
    API_BASE_URL = os.environ.get("API_BASE_URL", "http://localhost:8000").rstrip("/")
    SERVER_HOST = os.environ.get("SERVER_HOST", "0.0.0.0")
    SERVER_PORT = int(os.environ.get("SERVER_PORT", "8000"))
    DEBUG = os.environ.get("FLASK_DEBUG", "false").lower() == "true"

    # Ephemeral fallback only for local test runs if JWT_SECRET_KEY is not set in env
    JWT_SECRET_KEY = os.environ.get("JWT_SECRET_KEY") or secrets.token_hex(32)
    JWT_ACCESS_EXPIRES_MINUTES = int(os.environ.get("JWT_ACCESS_EXPIRES_MINUTES", "30"))
    JWT_REFRESH_EXPIRES_DAYS = int(os.environ.get("JWT_REFRESH_EXPIRES_DAYS", "7"))

    _default_db = f"sqlite:///{os.path.join(BASE_DIR, 'reviews_collector.db')}"
    _raw_db_url = os.environ.get("DATABASE_URL", _default_db)
    DATABASE_URL = _raw_db_url.replace("postgres://", "postgresql://", 1) if _raw_db_url.startswith("postgres://") else _raw_db_url

    ALLOWED_ORIGINS = [
        o.strip()
        for o in os.environ.get("ALLOWED_ORIGINS", "http://localhost:8000,http://127.0.0.1:8000").split(",")
        if o.strip()
    ]

    RATE_LIMIT_WINDOW_SECONDS = int(os.environ.get("RATE_LIMIT_WINDOW_SECONDS", "60"))
    RATE_LIMIT_MAX_REQUESTS = int(os.environ.get("RATE_LIMIT_MAX_REQUESTS", "300"))
    AUTH_RATE_LIMIT_MAX_REQUESTS = int(os.environ.get("AUTH_RATE_LIMIT_MAX_REQUESTS", "40"))

    # Shared secret key for WordPress PR Agency Reviews API (/fetch-reviews & callback)
    PR_REVIEWS_API_KEY = os.environ.get("PR_REVIEWS_API_KEY", "pr-reviews-shared-key")

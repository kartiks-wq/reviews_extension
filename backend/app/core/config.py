"""
Rankyfy Configuration Module
"""
import os

class Config:
    SECRET_KEY = os.environ.get("RANKYFY_SECRET_KEY", "rankyfy-dev-secret-key-super-secure-2026")
    JWT_ALGORITHM = "HS256"
    JWT_EXPIRATION_HOURS = 24
    
    # Google API Keys / Credentials
    GOOGLE_PLACES_API_KEY = os.environ.get("GOOGLE_PLACES_API_KEY", "MOCK_GOOGLE_PLACES_KEY")
    GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID", "mock-google-client-id.apps.googleusercontent.com")
    GOOGLE_CLIENT_SECRET = os.environ.get("GOOGLE_CLIENT_SECRET", "mock-google-client-secret")
    
    # DB configuration
    DB_PATH = os.environ.get("RANKYFY_DB_PATH", os.path.join(os.path.dirname(__file__), "..", "rankyfy.db"))

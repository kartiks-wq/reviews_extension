"""
Rankyfy Authentication & JWT Helper
Provides token verification, API Key authentication, and user retrieval.
"""
import jwt
import hashlib
from datetime import datetime, timedelta
from functools import wraps
from flask import request, jsonify, g
from app.core.config import Config
from app.core.db import get_db

def create_access_token(user_id, email):
    payload = {
        "sub": str(user_id),
        "email": email,
        "iat": datetime.utcnow(),
        "exp": datetime.utcnow() + timedelta(hours=Config.JWT_EXPIRATION_HOURS)
    }
    return jwt.encode(payload, Config.SECRET_KEY, algorithm=Config.JWT_ALGORITHM)

def decode_token(token):
    try:
        return jwt.decode(token, Config.SECRET_KEY, algorithms=[Config.JWT_ALGORITHM])
    except Exception:
        return None

def authenticate_request():
    """
    Accepts:
    1. Authorization: Bearer <jwt_token>
    2. X-Rankyfy-API-Key: <api_key>
    3. Query param ?api_key=<api_key>
    """
    auth_header = request.headers.get("Authorization")
    api_key_header = request.headers.get("X-Rankyfy-API-Key") or request.args.get("api_key")
    
    conn = get_db()
    cursor = conn.cursor()
    user = None
    
    if auth_header and auth_header.startswith("Bearer "):
        token = auth_header.split(" ")[1]
        decoded = decode_token(token)
        if decoded:
            cursor.execute("SELECT id, email, name, api_key FROM users WHERE id = ?", (decoded["sub"],))
            user = cursor.fetchone()
            
    elif api_key_header:
        cursor.execute("SELECT id, email, name, api_key FROM users WHERE api_key = ?", (api_key_header,))
        user = cursor.fetchone()

    conn.close()
    return dict(user) if user else None

def require_auth(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        user = authenticate_request()
        if not user:
            return jsonify({
                "status": "error",
                "message": "Authentication required. Provide valid Authorization Bearer token or X-Rankyfy-API-Key."
            }), 401
        g.current_user = user
        return f(*args, **kwargs)
    return decorated

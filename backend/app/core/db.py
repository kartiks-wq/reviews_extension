"""
Rankyfy SQLite Database layer
Handles users, business profiles, review records, analysis jobs, and OAuth tokens.
"""
import sqlite3
import json
import os
from app.core.config import Config

def get_db():
    conn = sqlite3.connect(Config.DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    os.makedirs(os.path.dirname(os.path.abspath(Config.DB_PATH)), exist_ok=True)
    conn = get_db()
    cursor = conn.cursor()
    
    # Users table (Rankyfy accounts)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        email TEXT UNIQUE NOT NULL,
        password_hash TEXT NOT NULL,
        name TEXT NOT NULL,
        api_key TEXT UNIQUE NOT NULL,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """)
    
    # Connected Google Accounts (OAuth tokens for Business Profile API)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS connected_accounts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        google_account_id TEXT NOT NULL,
        email TEXT NOT NULL,
        access_token TEXT NOT NULL,
        refresh_token TEXT,
        expires_at INTEGER NOT NULL,
        scope TEXT NOT NULL,
        status TEXT DEFAULT 'active',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY(user_id) REFERENCES users(id),
        UNIQUE(user_id, google_account_id)
    )
    """)
    
    # Businesses tracked or analyzed
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS businesses (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        mode TEXT NOT NULL, -- 'public' or 'connected'
        place_id TEXT,
        gmb_location_id TEXT,
        name TEXT NOT NULL,
        address TEXT,
        maps_url TEXT,
        phone_number TEXT,
        website TEXT,
        rating REAL DEFAULT 0.0,
        user_ratings_total INTEGER DEFAULT 0,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY(user_id) REFERENCES users(id)
    )
    """)
    
    # Reviews
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS reviews (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        business_id INTEGER NOT NULL,
        review_id TEXT NOT NULL, -- google review id or hash
        author_name TEXT,
        author_photo_url TEXT,
        rating INTEGER NOT NULL,
        text TEXT,
        publish_time TIMESTAMP,
        sentiment_score REAL,
        sentiment_label TEXT,
        aspects_json TEXT,
        reply_text TEXT,
        reply_time TIMESTAMP,
        is_mode_b INTEGER DEFAULT 0,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY(business_id) REFERENCES businesses(id),
        UNIQUE(business_id, review_id)
    )
    """)
    
    # Asynchronous Analysis Jobs
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS analysis_jobs (
        job_id TEXT PRIMARY KEY,
        user_id INTEGER NOT NULL,
        business_id INTEGER,
        mode TEXT NOT NULL,
        status TEXT NOT NULL, -- 'pending', 'processing', 'completed', 'failed'
        progress INTEGER DEFAULT 0,
        result_json TEXT,
        error_message TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        completed_at TIMESTAMP,
        FOREIGN KEY(user_id) REFERENCES users(id),
        FOREIGN KEY(business_id) REFERENCES businesses(id)
    )
    """)
    
    # Seed default Rankyfy demo user if not exists
    cursor.execute("SELECT id FROM users WHERE email = 'demo@rankyfy.com'")
    if not cursor.fetchone():
        # SHA256 of 'rankyfy123'
        import hashlib
        pwd_hash = hashlib.sha256("rankyfy123".encode()).hexdigest()
        api_key = "rfy_live_demo_key_778899"
        cursor.execute(
            "INSERT INTO users (email, password_hash, name, api_key) VALUES (?, ?, ?, ?)",
            ("demo@rankyfy.com", pwd_hash, "Rankyfy Pro User", api_key)
        )
    
    conn.commit()
    conn.close()

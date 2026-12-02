"""
Rankyfy Chrome Extension Background Worker Queue Manager:
- Manages asynchronous scraping jobs queued from the Dashboard or API.
- Chrome Extension service worker polls /api/extension/poll, auto-scrolls the Google Maps listing in a tab,
  and submits the extracted DOM reviews back to /api/extension/submit.
- Generates downloadable <Business_Name>_reviews_<id>.csv and .json files in backend/downloads/.
"""
import threading
import uuid
import time
import json
import os
import csv
import re
from app.core.config import Config
from app.core.db import get_db

DOWNLOADS_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "downloads"))
os.makedirs(DOWNLOADS_DIR, exist_ok=True)

class QueueManager:
    # In-memory queue for Extension worker polling and live status tracking
    _extension_job_queue = []
    _active_jobs = {}
    _lock = threading.Lock()

    @classmethod
    def sanitize_filename(cls, name):
        clean = re.sub(r'[^\w\s-]', '', name or 'google_reviews').strip()
        return re.sub(r'\s+', '_', clean)[:40]

    # ========================================================
    # JOB DISPATCHER (EXTENSION WORKER ONLY)
    # ========================================================
    @classmethod
    def create_job(cls, user_id, business_name, maps_url="", max_reviews=100):
        job_id = f"job_{uuid.uuid4().hex[:12]}"
        created_at = time.strftime('%Y-%m-%d %H:%M:%S')

        conn = get_db()
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO analysis_jobs (job_id, user_id, mode, status, progress, result_json)
            VALUES (?, ?, 'extension_worker', 'queued', 0, ?)
        """, (job_id, user_id, json.dumps({
            "business_name": business_name,
            "maps_url": maps_url,
            "engine_path": "extension_worker",
            "max_reviews": max_reviews,
            "collected_count": 0
        })))
        conn.commit()
        conn.close()

        with cls._lock:
            job_obj = {
                "job_id": job_id,
                "user_id": user_id,
                "engine_path": "extension_worker",
                "business_name": business_name,
                "maps_url": maps_url,
                "max_reviews": max_reviews,
                "status": "queued",
                "progress": 0,
                "collected_count": 0,
                "created_at": created_at
            }
            cls._active_jobs[job_id] = job_obj
            # Push into extension bridge queue for Chrome Extension worker to pick up
            cls._extension_job_queue.append(job_obj)

        return job_id

    # ========================================================
    # EXTENSION WORKER QUEUE ENDPOINTS
    # ========================================================
    @classmethod
    def get_pending_extension_job(cls):
        """Called by Chrome Extension background service worker polling for queued jobs"""
        with cls._lock:
            if cls._extension_job_queue:
                return cls._extension_job_queue.pop(0)
            return None

    @classmethod
    def submit_extension_results(cls, job_id, business_name, reviews):
        """Called by Chrome Extension when finished auto-scrolling to save server-side files"""
        try:
            safe_name = cls.sanitize_filename(business_name)
            csv_filename = f"{safe_name}_reviews_{job_id[-6:]}.csv"
            json_filename = f"{safe_name}_reviews_{job_id[-6:]}.json"
            
            csv_path = os.path.join(DOWNLOADS_DIR, csv_filename)
            json_path = os.path.join(DOWNLOADS_DIR, json_filename)

            # Write CSV
            with open(csv_path, mode='w', newline='', encoding='utf-8') as f:
                writer = csv.writer(f)
                writer.writerow(['Review ID', 'Author Name', 'Rating', 'Review Text', 'Date', 'Owner Reply'])
                for r in reviews:
                    writer.writerow([
                        r.get('review_id', ''),
                        r.get('author_name', ''),
                        r.get('rating', 5),
                        r.get('text', ''),
                        r.get('publish_time', ''),
                        r.get('reply_text') or ''
                    ])

            # Write JSON
            with open(json_path, mode='w', encoding='utf-8') as f:
                json.dump({
                    "business_name": business_name,
                    "job_id": job_id,
                    "engine_path": "extension_worker",
                    "total_reviews": len(reviews),
                    "reviews": reviews
                }, f, indent=2)

            cls.complete_job(job_id, reviews, csv_filename, json_filename)
            return {"status": "success", "csv_file": csv_filename, "json_file": json_filename}
        except Exception as e:
            cls.fail_job(job_id, str(e))
            return {"status": "error", "message": str(e)}

    # ========================================================
    # STATUS & COMPLETION HANDLERS
    # ========================================================
    @classmethod
    def update_job_progress(cls, job_id, status=None, progress=None, collected_count=None):
        conn = get_db()
        cursor = conn.cursor()
        updates = []
        params = []
        if status:
            updates.append("status = ?")
            params.append(status)
        if progress is not None:
            updates.append("progress = ?")
            params.append(progress)
            
        params.append(job_id)
        if updates:
            cursor.execute(f"UPDATE analysis_jobs SET {', '.join(updates)} WHERE job_id = ?", tuple(params))
            conn.commit()
        conn.close()

        with cls._lock:
            if job_id in cls._active_jobs:
                if status: cls._active_jobs[job_id]["status"] = status
                if progress is not None: cls._active_jobs[job_id]["progress"] = progress
                if collected_count is not None: cls._active_jobs[job_id]["collected_count"] = collected_count

    @classmethod
    def complete_job(cls, job_id, reviews, csv_filename, json_filename):
        result_payload = {
            "reviews": reviews,
            "total_count": len(reviews),
            "csv_download_url": f"/api/downloads/{csv_filename}",
            "json_download_url": f"/api/downloads/{json_filename}",
            "csv_filename": csv_filename,
            "json_filename": json_filename
        }
        conn = get_db()
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE analysis_jobs 
            SET status = 'completed', progress = 100, result_json = ?, completed_at = CURRENT_TIMESTAMP
            WHERE job_id = ?
        """, (json.dumps(result_payload), job_id))
        conn.commit()
        conn.close()

        with cls._lock:
            if job_id in cls._active_jobs:
                cls._active_jobs[job_id]["status"] = "completed"
                cls._active_jobs[job_id]["progress"] = 100
                cls._active_jobs[job_id]["collected_count"] = len(reviews)
                cls._active_jobs[job_id]["result"] = result_payload

    @classmethod
    def fail_job(cls, job_id, error_message):
        conn = get_db()
        cursor = conn.cursor()
        cursor.execute("UPDATE analysis_jobs SET status = 'failed', error_message = ? WHERE job_id = ?", (error_message, job_id))
        conn.commit()
        conn.close()

        with cls._lock:
            if job_id in cls._active_jobs:
                cls._active_jobs[job_id]["status"] = "failed"
                cls._active_jobs[job_id]["error_message"] = error_message

    @classmethod
    def get_job(cls, job_id):
        conn = get_db()
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM analysis_jobs WHERE job_id = ?", (job_id,))
        row = cursor.fetchone()
        conn.close()

        if not row:
            return None
        res = dict(row)
        if res.get("result_json"):
            try: res["result"] = json.loads(res["result_json"])
            except: pass
        return res

    @classmethod
    def list_jobs(cls, limit=20):
        conn = get_db()
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM analysis_jobs ORDER BY created_at DESC LIMIT ?", (limit,))
        rows = cursor.fetchall()
        conn.close()
        jobs = []
        for r in rows:
            d = dict(r)
            if d.get("result_json"):
                try: d["result"] = json.loads(d["result_json"])
                except: pass
            jobs.append(d)
        return jobs

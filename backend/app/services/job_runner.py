"""
Rankyfy Asynchronous Job Runner
Handles background analysis jobs with progress updates, error management, and concurrent task execution.
"""
import threading
import uuid
import time
import json
from app.core.db import get_db
from app.services.google_api import GoogleIntegrationService
from app.services.analyzer import ReviewAnalyzer

class JobManager:
    _lock = threading.Lock()

    @classmethod
    def create_job(cls, user_id, mode, business_data):
        job_id = f"job_{uuid.uuid4().hex[:12]}"
        conn = get_db()
        cursor = conn.cursor()
        
        # Check or create business
        place_id = business_data.get("place_id")
        name = business_data.get("name", "Unknown Business")
        maps_url = business_data.get("maps_url", "")
        
        cursor.execute("SELECT id FROM businesses WHERE user_id = ? AND (place_id = ? OR name = ?)", (user_id, place_id, name))
        b_row = cursor.fetchone()
        if b_row:
            business_id = b_row["id"]
        else:
            cursor.execute(
                "INSERT INTO businesses (user_id, mode, place_id, name, maps_url) VALUES (?, ?, ?, ?, ?)",
                (user_id, mode, place_id, name, maps_url)
            )
            business_id = cursor.lastrowid

        cursor.execute(
            "INSERT INTO analysis_jobs (job_id, user_id, business_id, mode, status, progress) VALUES (?, ?, ?, ?, 'pending', 0)",
            (job_id, user_id, business_id, mode)
        )
        conn.commit()
        conn.close()

        # Launch worker thread
        t = threading.Thread(target=cls._run_worker, args=(job_id, user_id, business_id, mode, business_data))
        t.daemon = True
        t.start()

        return job_id

    @classmethod
    def _update_job(cls, job_id, status=None, progress=None, result=None, error=None):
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
        if result is not None:
            updates.append("result_json = ?")
            params.append(json.dumps(result))
            updates.append("completed_at = CURRENT_TIMESTAMP")
        if error is not None:
            updates.append("error_message = ?")
            params.append(str(error))
            updates.append("completed_at = CURRENT_TIMESTAMP")
            
        params.append(job_id)
        cursor.execute(f"UPDATE analysis_jobs SET {', '.join(updates)} WHERE job_id = ?", tuple(params))
        conn.commit()
        conn.close()

    @classmethod
    def _run_worker(cls, job_id, user_id, business_id, mode, business_data):
        try:
            cls._update_job(job_id, status="processing", progress=15)
            time.sleep(0.3) # Simulate network dispatch
            
            # 1. Fetch data depending on mode
            if mode == "free_dom" and business_data.get("reviews"):
                cls._update_job(job_id, progress=40)
                reviews = business_data["reviews"]
                business_info = {
                    "id": business_id,
                    "name": business_data.get("name") or "Identified Business",
                    "rating": business_data.get("rating", 4.7),
                    "address": business_data.get("address", "Google Maps Listing"),
                    "maps_url": business_data.get("maps_url", ""),
                    "mode": "free_dom",
                    "api_notice": "Mode: 100% Free Live DOM Scraper (Extracted directly from Google Maps page)"
                }
            elif mode == "connected":
                loc_id = business_data.get("location_id") or "locations/1849204829104"
                cls._update_job(job_id, progress=40)
                data = GoogleIntegrationService.fetch_connected_reviews(loc_id, access_token="mock_oauth_token")
                reviews = data["reviews"]
                business_info = {
                    "id": business_id,
                    "name": business_data.get("name") or "Connected Business Profile",
                    "rating": 4.5,
                    "mode": "connected"
                }
            else:
                cls._update_job(job_id, progress=40)
                data = GoogleIntegrationService.fetch_places_api_details(
                    place_id=business_data.get("place_id"),
                    query=business_data.get("name")
                )
                # If places API mock returns default name but user searched for specific name, preserve it
                if business_data.get("name"):
                    data["name"] = business_data.get("name")
                reviews = data["reviews"]
                business_info = {
                    "id": business_id,
                    "name": data.get("name"),
                    "rating": data.get("rating"),
                    "address": data.get("address"),
                    "phone_number": data.get("phone_number"),
                    "website": data.get("website"),
                    "maps_url": data.get("maps_url"),
                    "mode": "public",
                    "api_notice": data.get("api_notice")
                }

            cls._update_job(job_id, progress=65)

            # 2. Analyze reviews individually and persist
            conn = get_db()
            cursor = conn.cursor()
            analyzed_reviews = []
            
            for rev in reviews:
                analysis = ReviewAnalyzer.analyze_single_review(rev.get("text"), rev.get("rating", 3))
                rev["sentiment_score"] = analysis["sentiment_score"]
                rev["sentiment_label"] = analysis["sentiment_label"]
                rev["aspects"] = analysis["aspects"]
                analyzed_reviews.append(rev)

                cursor.execute("""
                INSERT OR REPLACE INTO reviews 
                (business_id, review_id, author_name, author_photo_url, rating, text, publish_time, sentiment_score, sentiment_label, aspects_json, reply_text, reply_time, is_mode_b)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    business_id,
                    rev.get("review_id"),
                    rev.get("author_name"),
                    rev.get("author_photo_url"),
                    rev.get("rating"),
                    rev.get("text"),
                    rev.get("publish_time"),
                    analysis["sentiment_score"],
                    analysis["sentiment_label"],
                    json.dumps(analysis["aspects"]),
                    rev.get("reply_text"),
                    rev.get("reply_time"),
                    1 if mode == "connected" else 0
                ))

            # Update business rating info in DB
            cursor.execute("""
            UPDATE businesses SET 
                name = COALESCE(?, name),
                address = COALESCE(?, address),
                rating = ?,
                user_ratings_total = ?,
                maps_url = COALESCE(?, maps_url),
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """, (
                business_info.get("name"),
                business_info.get("address"),
                business_info.get("rating", 4.5),
                business_data.get("user_ratings_total", len(analyzed_reviews)),
                business_info.get("maps_url"),
                business_id
            ))
            conn.commit()
            conn.close()

            cls._update_job(job_id, progress=85)

            # 3. Generate aggregated report
            aggregated = ReviewAnalyzer.generate_aggregated_analysis(business_info, analyzed_reviews)
            
            final_result = {
                "business": business_info,
                "analysis": aggregated,
                "reviews": analyzed_reviews,
                "mode": mode,
                "mode_notice": business_info.get("api_notice")
            }

            cls._update_job(job_id, status="completed", progress=100, result=final_result)

        except Exception as e:
            import traceback
            traceback.print_exc()
            cls._update_job(job_id, status="failed", error=str(e))

    @classmethod
    def get_job_status(cls, job_id, user_id=None):
        conn = get_db()
        cursor = conn.cursor()
        if user_id:
            cursor.execute("SELECT * FROM analysis_jobs WHERE job_id = ? AND user_id = ?", (job_id, user_id))
        else:
            cursor.execute("SELECT * FROM analysis_jobs WHERE job_id = ?", (job_id,))
        row = cursor.fetchone()
        conn.close()
        
        if not row:
            return None
            
        res = dict(row)
        if res.get("result_json"):
            res["result"] = json.loads(res["result_json"])
            del res["result_json"]
        return res

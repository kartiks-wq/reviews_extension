"""
PR Agency Reviews API Integration (/fetch-reviews & WordPress Callback Dispatcher)
Implements the WordPress PR Agency Reviews Integration Guide:
- POST /fetch-reviews (X-API-Key validated, returns 200 {"status": "queued"} immediately)
- Queues Google Maps CollectionJobs for each agency with reviews_to_fetch > 0
- Automatically POSTs formatted reviews back to callback_url upon completion
"""
import hmac
import re
import threading
import uuid
from datetime import datetime, timedelta
from urllib.parse import urlparse

import requests
from flask import Blueprint, request, jsonify

from app.config import Settings
from app.database import SessionLocal, CollectionJob, PrAgencyTask, ReviewItem
from app.rate_limit import rate_limit
from app.routes.review_routes import validate_target_domain, _publish_job_event

pr_reviews_bp = Blueprint("pr_reviews", __name__)

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_REL_DATE_RE = re.compile(
    r"^(?:a|an|\d+)\s+(minute|hour|day|week|month|year)s?\s+ago$",
    re.IGNORECASE,
)


def normalize_review_date(raw_date: str):
    """
    Convert Google Maps relative date strings (e.g. '2 weeks ago', 'a month ago')
    into YYYY-MM-DD strings (newest first), or pass through existing YYYY-MM-DD.
    """
    val = (raw_date or "").strip()
    if not val:
        return None
    if _ISO_DATE_RE.match(val):
        return val

    now = datetime.utcnow().date()
    low = val.lower()
    if low in ("just now", "today", "recent", "moments ago"):
        return now.isoformat()
    if low == "yesterday":
        return (now - timedelta(days=1)).isoformat()

    m = _REL_DATE_RE.match(low)
    if m:
        num_word = low.split()[0]
        count = 1 if num_word in ("a", "an") else int(num_word)
        unit = m.group(1).lower()
        days_map = {
            "minute": 0,
            "hour": 0,
            "day": count,
            "week": count * 7,
            "month": count * 30,
            "year": count * 365,
        }
        return (now - timedelta(days=days_map.get(unit, 0))).isoformat()

    return None


def _is_valid_api_key(provided_key: str) -> bool:
    expected = Settings.PR_REVIEWS_API_KEY or ""
    if not expected or not provided_key:
        return False
    return hmac.compare_digest(provided_key.strip(), expected.strip())


def format_reviews_for_wordpress(reviews, limit: int):
    """
    Formats ReviewItem objects strictly to PR Agency Reviews API spec:
    - Skips reviews with empty text (required by WordPress)
    - Truncates id/author to 191 chars, clamps rating 0-5
    - Never returns more than reviews_to_fetch items
    """
    formatted = []
    for r in reviews:
        text = (r.text or "").strip()
        if not text:
            continue

        item = {
            "id": str(r.external_review_id)[:191],
            "text": text,
            "rating": round(max(0.0, min(5.0, float(r.rating or 5))), 1),
            "source": "Google",
        }
        author = (r.author_name or "").strip()
        if author:
            item["author"] = author[:191]

        iso_date = normalize_review_date(r.publish_time)
        if iso_date:
            item["date"] = iso_date

        formatted.append(item)
        if len(formatted) >= limit:
            break

    return formatted


def _send_callback_worker(job_id: str):
    db = SessionLocal()
    try:
        task = db.query(PrAgencyTask).filter(PrAgencyTask.job_id == job_id).first()
        if not task or task.callback_status == "delivered":
            return

        reviews = (
            db.query(ReviewItem)
            .filter(ReviewItem.job_id == job_id)
            .order_by(ReviewItem.id.asc())
            .all()
        )
        formatted = format_reviews_for_wordpress(reviews, task.reviews_to_fetch)

        # If job failed with 0 reviews, do not wipe existing stored reviews on WordPress
        job = db.query(CollectionJob).filter(CollectionJob.job_id == job_id).first()
        if job and job.status == "failed" and len(formatted) == 0:
            task.callback_status = "skipped"
            task.callback_response = f"Job failed with 0 reviews: {job.error_message or 'unknown'}"
            task.delivered_at = datetime.utcnow()
            db.commit()
            return

        payload = {
            "agencies": [
                {
                    "agency_key": task.agency_key,
                    "reviews": formatted,
                }
            ]
        }

        try:
            resp = requests.post(
                task.callback_url,
                json=payload,
                headers={
                    "Content-Type": "application/json",
                    "X-API-Key": Settings.PR_REVIEWS_API_KEY,
                },
                timeout=30,
            )
            task.callback_http_code = resp.status_code
            task.callback_response = (resp.text or "")[:1000]
            task.delivered_count = len(formatted)
            task.callback_status = "delivered" if 200 <= resp.status_code < 300 else "failed"
        except Exception as exc:
            task.callback_status = "failed"
            task.callback_response = str(exc)[:1000]

        task.delivered_at = datetime.utcnow()
        db.commit()
    finally:
        SessionLocal.remove()


def dispatch_pr_callback_if_needed(job_id: str):
    """Non-blocking callback trigger called when a CollectionJob completes or fails."""
    t = threading.Thread(target=_send_callback_worker, args=(job_id,), daemon=True)
    t.start()


@pr_reviews_bp.route("/fetch-reviews", methods=["POST"])
@pr_reviews_bp.route("/api/pr-reviews/fetch", methods=["POST"])
@rate_limit(Settings.RATE_LIMIT_MAX_REQUESTS, Settings.RATE_LIMIT_WINDOW_SECONDS)
def fetch_reviews():
    provided_key = request.headers.get("X-API-Key", "")
    if not _is_valid_api_key(provided_key):
        return jsonify({"error": "unauthorized"}), 401

    data = request.get_json(silent=True) or {}
    callback_url = (data.get("callback_url") or "").strip()
    agencies = data.get("agencies")

    parsed_cb = urlparse(callback_url)
    if parsed_cb.scheme not in ("http", "https") or not parsed_cb.netloc:
        return jsonify({"success": False, "message": "A valid http/https callback_url is required."}), 400

    if not isinstance(agencies, list) or len(agencies) == 0:
        return jsonify({"success": False, "message": "agencies must be a non-empty list."}), 400

    page_id = data.get("page_id")
    page_url = (data.get("page_url") or "").strip()[:1024] or None
    batch_id = f"prb_{uuid.uuid4().hex[:10]}"

    db = SessionLocal()
    queued_jobs = []
    try:
        now = datetime.utcnow()
        for entry in agencies:
            if not isinstance(entry, dict):
                continue

            agency_key = (entry.get("agency_key") or "").strip()[:255]
            title = (entry.get("title") or "").strip()[:255]
            website_url = (entry.get("website_url") or "").strip()[:512]
            try:
                reviews_to_fetch = int(entry.get("reviews_to_fetch", 0))
            except (TypeError, ValueError):
                reviews_to_fetch = 0

            if not agency_key or reviews_to_fetch <= 0:
                continue

            reviews_to_fetch = min(max(reviews_to_fetch, 1), 50)

            # Prefer normalized website_url / agency_key for Maps search, falling back to title
            raw_target = website_url or agency_key or title
            domain, err = validate_target_domain(raw_target)
            if err:
                domain, err = validate_target_domain(title or agency_key)
            if err:
                continue

            # Request a small buffer (+5) so rating-only reviews with empty text don't shortchange reviews_to_fetch
            scrape_target = min(reviews_to_fetch + 5, 60)
            job_id = f"rev_{uuid.uuid4().hex[:10]}"

            job = CollectionJob(
                job_id=job_id,
                domain=domain,
                business_name=title or agency_key,
                requested_count=scrape_target,
                collected_count=0,
                status="waiting_for_extension",
                created_at=now,
            )
            db.add(job)
            db.flush()

            pr_task = PrAgencyTask(
                batch_id=batch_id,
                job_id=job_id,
                page_id=int(page_id) if isinstance(page_id, int) else None,
                page_url=page_url,
                callback_url=callback_url,
                agency_key=agency_key,
                title=title or None,
                website_url=website_url or None,
                reviews_to_fetch=reviews_to_fetch,
                callback_status="pending",
                created_at=now,
            )
            db.add(pr_task)
            queued_jobs.append({
                "agency_key": agency_key,
                "job_id": job_id,
                "reviews_to_fetch": reviews_to_fetch,
            })

        db.commit()

        for q in queued_jobs:
            job_obj = db.query(CollectionJob).filter(CollectionJob.job_id == q["job_id"]).first()
            if job_obj:
                _publish_job_event(q["job_id"], "job_created", {"job": job_obj.to_dict()})

        return jsonify({
            "status": "queued",
            "batch_id": batch_id,
            "agencies_queued": len(queued_jobs),
            "queued_jobs": queued_jobs,
        }), 200
    finally:
        SessionLocal.remove()


@pr_reviews_bp.route("/api/pr-reviews/tasks", methods=["GET"])
@rate_limit(Settings.RATE_LIMIT_MAX_REQUESTS, Settings.RATE_LIMIT_WINDOW_SECONDS)
def list_pr_tasks():
    db = SessionLocal()
    try:
        tasks = db.query(PrAgencyTask).order_by(PrAgencyTask.created_at.desc()).limit(50).all()
        return jsonify({
            "success": True,
            "tasks": [t.to_dict() for t in tasks],
        })
    finally:
        SessionLocal.remove()

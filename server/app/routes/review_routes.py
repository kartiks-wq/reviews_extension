"""
Review Collection Job Lifecycle, Batch Ingestion, Idempotency, SSE Streaming, and Export Routes (/api/reviews/*)
No authentication required.
"""
import csv
import io
import json
import queue
import re
import threading
import uuid
from datetime import datetime
from urllib.parse import urlparse

from flask import Blueprint, request, jsonify, Response, stream_with_context

from app.config import Settings
from app.database import SessionLocal, CollectionJob, ReviewBatch, ReviewItem, ExtensionInstance
from app.rate_limit import rate_limit

review_bp = Blueprint("reviews", __name__, url_prefix="/api/reviews")

_sse_subscribers = {}
_sse_lock = threading.Lock()


def _publish_job_event(job_id: str, event_type: str, payload: dict):
    msg = json.dumps({"event": event_type, "job_id": job_id, **payload})
    with _sse_lock:
        queues = list(_sse_subscribers.get(job_id, []))
    for q in queues:
        try:
            q.put_nowait(msg)
        except queue.Full:
            pass


_DOMAIN_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$", re.IGNORECASE)
_UNSAFE_RE = re.compile(r"[\x00-\x1f<>\"'`;{}]")
_MAPS_HOST_RE = re.compile(r"^(?:[^/]+\.)?(?:google\.[a-z.]+|maps\.google\.[a-z.]+|maps\.app\.goo\.gl|goo\.gl)$", re.IGNORECASE)


def _is_google_maps_url(parsed) -> bool:
    host = (parsed.hostname or "").lower()
    path = (parsed.path or "").lower()
    if host.startswith("maps.google.") or host in ("maps.app.goo.gl",):
        return True
    if host == "goo.gl" and path.startswith("/maps"):
        return True
    if "google." in host and path.startswith("/maps"):
        return True
    return False


def validate_target_domain(raw_value: str):
    val = (raw_value or "").strip()
    if len(val) < 2 or len(val) > 500:
        return None, "Domain or business query must be between 2 and 500 characters."
    if _UNSAFE_RE.search(val):
        return None, "Domain contains invalid characters."

    lowered = val.lower()
    if lowered.startswith(("javascript:", "data:", "vbscript:", "file:")):
        return None, "Unsupported URL scheme."

    if "://" in val:
        parsed = urlparse(val)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            return None, "Invalid URL format."
        # Preserve actual Google Maps URLs; normalize regular website URLs to clean root domain
        if _is_google_maps_url(parsed):
            return val, None
        host = (parsed.hostname or "").lower()
        if host.startswith("www."):
            host = host[4:]
        if not host or "." not in host or host.startswith(".") or host.endswith(".") or ".." in host:
            return None, "Invalid URL hostname."
        labels = host.split(".")
        if any(not _DOMAIN_LABEL_RE.match(lbl) for lbl in labels) or len(labels[-1]) < 2:
            return None, "Invalid URL hostname."
        return host, None

    if "." in val and " " not in val:
        host = val.split("/")[0].split(":")[0].lower()
        if host.startswith("www."):
            host = host[4:]
        if host.startswith(".") or host.endswith(".") or ".." in host:
            return None, "Invalid domain format."
        labels = host.split(".")
        if len(labels) < 2 or any(not _DOMAIN_LABEL_RE.match(lbl) for lbl in labels) or len(labels[-1]) < 2:
            return None, "Invalid domain hostname."
        return host, None

    return val, None


def _get_job_or_404(db, job_id: str):
    job = db.query(CollectionJob).filter(CollectionJob.job_id == job_id).first()
    if not job:
        return None, (jsonify({"success": False, "error": "job_not_found", "message": "Job not found."}), 404)
    return job, None


def _touch_extension(db, instance_id: str):
    if not instance_id:
        return
    inst = db.query(ExtensionInstance).filter(ExtensionInstance.instance_id == instance_id).first()
    if inst:
        inst.last_seen_at = datetime.utcnow()
        inst.status = "online"


@review_bp.route("/create-job", methods=["POST"])
@rate_limit(Settings.RATE_LIMIT_MAX_REQUESTS, Settings.RATE_LIMIT_WINDOW_SECONDS)
def create_job():
    data = request.get_json(silent=True) or {}
    domain, err = validate_target_domain(data.get("domain"))
    if err:
        return jsonify({"success": False, "error": "invalid_domain", "message": err}), 400

    try:
        requested_count = int(data.get("requested_count", 100))
    except (TypeError, ValueError):
        return jsonify({"success": False, "error": "invalid_count", "message": "requested_count must be an integer."}), 400

    if requested_count < 1 or requested_count > 5000:
        return jsonify({"success": False, "error": "invalid_count", "message": "requested_count must be between 1 and 5000."}), 400

    maps_url = (data.get("maps_url") or "").strip()[:1024] or None
    source = (data.get("source") or "dashboard").strip()
    force = bool(data.get("force", False))

    db = SessionLocal()
    try:
        if not force and source != "extension_manual":
            existing = (
                db.query(CollectionJob)
                .filter(
                    CollectionJob.domain == domain,
                    CollectionJob.status.in_(["queued", "waiting_for_extension", "running"]),
                )
                .first()
            )
            if existing:
                return jsonify({
                    "success": False,
                    "error": "job_already_running",
                    "message": f"A collection job for '{domain}' is already active.",
                    "job_id": existing.job_id,
                    "status": existing.status,
                }), 409

        initial_status = "running" if source == "extension_manual" else "waiting_for_extension"
        job_id = f"rev_{uuid.uuid4().hex[:10]}"
        now = datetime.utcnow()

        job = CollectionJob(
            job_id=job_id,
            extension_instance_id=(data.get("instance_id") or "").strip()[:120] or None,
            domain=domain,
            maps_url=maps_url,
            business_name=(data.get("business_name") or "").strip()[:255] or None,
            requested_count=requested_count,
            collected_count=0,
            status=initial_status,
            created_at=now,
            started_at=now if initial_status == "running" else None,
        )
        db.add(job)
        db.commit()
        db.refresh(job)

        _publish_job_event(job_id, "job_created", {"job": job.to_dict()})

        return jsonify({
            "success": True,
            "job_id": job.job_id,
            "status": job.status,
            "requested_count": job.requested_count,
            "domain": job.domain,
        }), 201
    finally:
        SessionLocal.remove()


@review_bp.route("/jobs", methods=["GET"])
@rate_limit(Settings.RATE_LIMIT_MAX_REQUESTS, Settings.RATE_LIMIT_WINDOW_SECONDS)
def list_jobs():
    limit = min(max(int(request.args.get("limit", 25)), 1), 100)
    db = SessionLocal()
    try:
        jobs = (
            db.query(CollectionJob)
            .order_by(CollectionJob.created_at.desc())
            .limit(limit)
            .all()
        )
        return jsonify({
            "success": True,
            "jobs": [j.to_dict() for j in jobs],
        })
    finally:
        SessionLocal.remove()


@review_bp.route("/jobs/pending", methods=["GET"])
@rate_limit(Settings.RATE_LIMIT_MAX_REQUESTS, Settings.RATE_LIMIT_WINDOW_SECONDS)
def get_pending_jobs():
    claim = request.args.get("claim", "false").lower() == "true"
    instance_id = (request.args.get("instance_id") or "").strip()[:120] or None
    db = SessionLocal()
    try:
        if instance_id:
            _touch_extension(db, instance_id)

        pending = (
            db.query(CollectionJob)
            .filter(CollectionJob.status.in_(["queued", "waiting_for_extension"]))
            .order_by(CollectionJob.created_at.asc())
            .all()
        )

        if claim and pending:
            job = pending[0]
            job.status = "running"
            job.started_at = job.started_at or datetime.utcnow()
            if instance_id:
                job.extension_instance_id = instance_id
            db.commit()
            db.refresh(job)
            _publish_job_event(job.job_id, "job_started", {"job": job.to_dict()})
            return jsonify({
                "success": True,
                "claimed": True,
                "jobs": [job.to_dict()],
            })

        db.commit()
        return jsonify({
            "success": True,
            "claimed": False,
            "jobs": [j.to_dict() for j in pending],
        })
    finally:
        SessionLocal.remove()


@review_bp.route("/submit-batch", methods=["POST"])
@rate_limit(Settings.RATE_LIMIT_MAX_REQUESTS, Settings.RATE_LIMIT_WINDOW_SECONDS)
def submit_batch():
    data = request.get_json(silent=True) or {}
    job_id = (data.get("job_id") or "").strip()
    if not job_id:
        return jsonify({"success": False, "message": "job_id is required."}), 400

    db = SessionLocal()
    try:
        job, err_resp = _get_job_or_404(db, job_id)
        if err_resp:
            return err_resp

        if job.status == "cancelled":
            return jsonify({
                "success": False,
                "error": "job_cancelled",
                "status": "cancelled",
                "message": "Job was cancelled by user.",
            }), 200

        try:
            batch_number = int(data.get("batch_number", 1))
        except (TypeError, ValueError):
            return jsonify({"success": False, "message": "batch_number must be an integer."}), 400

        idempotency_key = (
            request.headers.get("Idempotency-Key")
            or data.get("idempotency_key")
            or f"{job_id}_b{batch_number}"
        ).strip()[:128]

        reviews = data.get("reviews")
        if not isinstance(reviews, list):
            return jsonify({"success": False, "message": "reviews must be a list."}), 400

        existing_batch = (
            db.query(ReviewBatch)
            .filter(
                ReviewBatch.job_id == job_id,
                (ReviewBatch.idempotency_key == idempotency_key) | (ReviewBatch.batch_number == batch_number),
            )
            .first()
        )
        if existing_batch:
            return jsonify({
                "success": True,
                "duplicate": True,
                "job_id": job_id,
                "batch_number": existing_batch.batch_number,
                "collected_count": job.collected_count,
                "status": job.status,
            })

        existing_ids = set(
            row[0]
            for row in db.query(ReviewItem.external_review_id)
            .filter(ReviewItem.job_id == job_id)
            .all()
        )

        inserted_items = []
        for idx, r in enumerate(reviews):
            if not isinstance(r, dict):
                continue
            ext_id = str(r.get("review_id") or f"b{batch_number}_{idx}_{uuid.uuid4().hex[:6]}")[:255]
            if ext_id in existing_ids:
                continue
            existing_ids.add(ext_id)

            try:
                rating_val = int(round(float(r.get("rating", 5))))
            except (TypeError, ValueError):
                rating_val = 5
            rating_val = max(1, min(5, rating_val))

            item = ReviewItem(
                job_id=job_id,
                external_review_id=ext_id,
                author_name=str(r.get("author_name") or "Anonymous")[:255],
                rating=rating_val,
                text=str(r.get("text") or ""),
                publish_time=str(r.get("publish_time") or "Recent")[:128],
                reply_text=str(r["reply_text"]) if r.get("reply_text") else None,
                batch_number=batch_number,
            )
            db.add(item)
            inserted_items.append(item.to_dict())

        batch_rec = ReviewBatch(
            job_id=job_id,
            batch_number=batch_number,
            idempotency_key=idempotency_key,
            review_count=len(inserted_items),
        )
        db.add(batch_rec)

        if job.status in ("queued", "waiting_for_extension"):
            job.status = "running"
            job.started_at = job.started_at or datetime.utcnow()

        reported_total = data.get("collected_count")
        actual_total = len(existing_ids)
        job.collected_count = max(actual_total, int(reported_total) if isinstance(reported_total, int) else 0, job.collected_count)

        db.commit()
        db.refresh(job)

        _publish_job_event(job_id, "batch_received", {
            "job": job.to_dict(),
            "new_reviews": inserted_items,
        })

        return jsonify({
            "success": True,
            "duplicate": False,
            "job_id": job_id,
            "batch_number": batch_number,
            "inserted_count": len(inserted_items),
            "collected_count": job.collected_count,
            "status": job.status,
        })
    finally:
        SessionLocal.remove()


@review_bp.route("/progress", methods=["POST"])
@rate_limit(Settings.RATE_LIMIT_MAX_REQUESTS, Settings.RATE_LIMIT_WINDOW_SECONDS)
def update_progress():
    data = request.get_json(silent=True) or {}
    job_id = (data.get("job_id") or "").strip()
    if not job_id:
        return jsonify({"success": False, "message": "job_id is required."}), 400

    db = SessionLocal()
    try:
        job, err_resp = _get_job_or_404(db, job_id)
        if err_resp:
            return err_resp

        if job.status == "cancelled":
            return jsonify({"success": True, "job_id": job_id, "status": "cancelled", "cancelled": True})

        if job.status in ("queued", "waiting_for_extension"):
            job.status = "running"
            job.started_at = job.started_at or datetime.utcnow()

        if isinstance(data.get("collected_count"), int):
            job.collected_count = max(job.collected_count, data["collected_count"])
        if data.get("business_name"):
            job.business_name = str(data["business_name"])[:255]
        if data.get("business_rating") is not None:
            try:
                job.business_rating = float(data["business_rating"])
            except (TypeError, ValueError):
                pass
        if data.get("total_on_maps") is not None:
            try:
                job.total_on_maps = int(data["total_on_maps"])
            except (TypeError, ValueError):
                pass
        if data.get("maps_url"):
            job.maps_url = str(data["maps_url"])[:1024]

        db.commit()
        db.refresh(job)

        _publish_job_event(job_id, "progress", {"job": job.to_dict()})

        return jsonify({
            "success": True,
            "job_id": job.job_id,
            "status": job.status,
            "collected_count": job.collected_count,
            "cancelled": False,
        })
    finally:
        SessionLocal.remove()


@review_bp.route("/complete", methods=["POST"])
@rate_limit(Settings.RATE_LIMIT_MAX_REQUESTS, Settings.RATE_LIMIT_WINDOW_SECONDS)
def complete_job():
    data = request.get_json(silent=True) or {}
    job_id = (data.get("job_id") or "").strip()
    if not job_id:
        return jsonify({"success": False, "message": "job_id is required."}), 400

    db = SessionLocal()
    try:
        job, err_resp = _get_job_or_404(db, job_id)
        if err_resp:
            return err_resp

        if job.status == "cancelled":
            return jsonify({"success": True, "job_id": job_id, "status": "cancelled"})

        stored_count = db.query(ReviewItem).filter(ReviewItem.job_id == job_id).count()
        reported_count = data.get("collected_count")
        job.collected_count = max(stored_count, int(reported_count) if isinstance(reported_count, int) else 0, job.collected_count)

        is_partial = bool(data.get("partial", False))
        job.status = "partial" if is_partial else "completed"
        job.completed_at = datetime.utcnow()
        if data.get("business_name"):
            job.business_name = str(data["business_name"])[:255]

        db.commit()
        db.refresh(job)

        _publish_job_event(job_id, "job_completed", {"job": job.to_dict()})
        from app.routes.pr_reviews_routes import dispatch_pr_callback_if_needed
        dispatch_pr_callback_if_needed(job_id)
        return jsonify({"success": True, "job": job.to_dict()})
    finally:
        SessionLocal.remove()


@review_bp.route("/fail", methods=["POST"])
@rate_limit(Settings.RATE_LIMIT_MAX_REQUESTS, Settings.RATE_LIMIT_WINDOW_SECONDS)
def fail_job():
    data = request.get_json(silent=True) or {}
    job_id = (data.get("job_id") or "").strip()
    if not job_id:
        return jsonify({"success": False, "message": "job_id is required."}), 400

    db = SessionLocal()
    try:
        job, err_resp = _get_job_or_404(db, job_id)
        if err_resp:
            return err_resp

        if job.status == "cancelled":
            return jsonify({"success": True, "job_id": job_id, "status": "cancelled"})

        stored_count = db.query(ReviewItem).filter(ReviewItem.job_id == job_id).count()
        job.collected_count = max(stored_count, job.collected_count)
        job.error_message = str(data.get("error_message") or "Collection failed.")[:1000]

        if data.get("partial") and job.collected_count > 0:
            job.status = "partial"
        else:
            job.status = "failed"
        job.completed_at = datetime.utcnow()

        db.commit()
        db.refresh(job)

        _publish_job_event(job_id, "job_failed", {"job": job.to_dict()})
        from app.routes.pr_reviews_routes import dispatch_pr_callback_if_needed
        dispatch_pr_callback_if_needed(job_id)
        return jsonify({"success": True, "job": job.to_dict()})
    finally:
        SessionLocal.remove()


@review_bp.route("/cancel", methods=["POST"])
@rate_limit(Settings.RATE_LIMIT_MAX_REQUESTS, Settings.RATE_LIMIT_WINDOW_SECONDS)
def cancel_job():
    data = request.get_json(silent=True) or {}
    job_id = (data.get("job_id") or "").strip()
    if not job_id:
        return jsonify({"success": False, "message": "job_id is required."}), 400

    db = SessionLocal()
    try:
        job, err_resp = _get_job_or_404(db, job_id)
        if err_resp:
            return err_resp

        if job.status in ("completed", "failed", "cancelled"):
            return jsonify({"success": True, "job": job.to_dict()})

        job.status = "cancelled"
        job.error_message = str(data.get("reason") or "Cancelled by user.")[:1000]
        job.completed_at = datetime.utcnow()
        db.commit()
        db.refresh(job)

        _publish_job_event(job_id, "job_cancelled", {"job": job.to_dict()})
        return jsonify({"success": True, "job": job.to_dict()})
    finally:
        SessionLocal.remove()


@review_bp.route("/results/<job_id>", methods=["GET"])
@rate_limit(Settings.RATE_LIMIT_MAX_REQUESTS, Settings.RATE_LIMIT_WINDOW_SECONDS)
def get_results(job_id):
    db = SessionLocal()
    try:
        job, err_resp = _get_job_or_404(db, job_id)
        if err_resp:
            return err_resp

        reviews = (
            db.query(ReviewItem)
            .filter(ReviewItem.job_id == job_id)
            .order_by(ReviewItem.id.asc())
            .all()
        )

        return jsonify({
            "success": True,
            "job": job.to_dict(),
            "total_reviews": len(reviews),
            "reviews": [r.to_dict() for r in reviews],
        })
    finally:
        SessionLocal.remove()


@review_bp.route("/results/<job_id>/export", methods=["GET"])
@rate_limit(Settings.RATE_LIMIT_MAX_REQUESTS, Settings.RATE_LIMIT_WINDOW_SECONDS)
def export_results(job_id):
    db = SessionLocal()
    try:
        job, err_resp = _get_job_or_404(db, job_id)
        if err_resp:
            return err_resp

        fmt = (request.args.get("format") or "csv").lower()
        reviews = (
            db.query(ReviewItem)
            .filter(ReviewItem.job_id == job_id)
            .order_by(ReviewItem.id.asc())
            .all()
        )

        safe_name = re.sub(r"[^\w\s-]", "", job.business_name or job.domain or "reviews").strip()
        safe_name = re.sub(r"\s+", "_", safe_name)[:40] or "reviews"

        if fmt == "json":
            payload = {
                "job": job.to_dict(),
                "total_reviews": len(reviews),
                "reviews": [r.to_dict() for r in reviews],
            }
            return Response(
                json.dumps(payload, indent=2),
                mimetype="application/json",
                headers={"Content-Disposition": f'attachment; filename="{safe_name}_{job_id}.json"'},
            )

        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(["Review ID", "Author Name", "Rating", "Review Text", "Publish Time", "Owner Reply", "Batch"])
        for r in reviews:
            writer.writerow([
                r.external_review_id,
                r.author_name or "",
                r.rating,
                r.text or "",
                r.publish_time or "",
                r.reply_text or "",
                r.batch_number,
            ])

        return Response(
            output.getvalue(),
            mimetype="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{safe_name}_{job_id}.csv"'},
        )
    finally:
        SessionLocal.remove()


@review_bp.route("/stream/<job_id>", methods=["GET"])
def stream_job_updates(job_id):
    """Server-Sent Events (SSE) stream for live dashboard job progress and reviews."""
    db = SessionLocal()
    try:
        job, err_resp = _get_job_or_404(db, job_id)
        if err_resp:
            return err_resp
        initial_snapshot = json.dumps({
            "event": "snapshot",
            "job_id": job_id,
            "job": job.to_dict(),
        })
    finally:
        SessionLocal.remove()

    sub_queue = queue.Queue(maxsize=100)
    with _sse_lock:
        _sse_subscribers.setdefault(job_id, []).append(sub_queue)

    def event_stream():
        try:
            yield f"data: {initial_snapshot}\n\n"
            while True:
                try:
                    msg = sub_queue.get(timeout=15)
                    yield f"data: {msg}\n\n"
                    parsed = json.loads(msg)
                    evt = parsed.get("event")
                    if evt in ("job_completed", "job_failed", "job_cancelled"):
                        break
                except queue.Empty:
                    yield ": keepalive\n\n"
        finally:
            with _sse_lock:
                listeners = _sse_subscribers.get(job_id, [])
                if sub_queue in listeners:
                    listeners.remove(sub_queue)
                if not listeners and job_id in _sse_subscribers:
                    _sse_subscribers.pop(job_id, None)

    return Response(
        stream_with_context(event_stream()),
        mimetype="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )

"""
Extension Registration & Availability Routes (/api/extension/*)
"""
from datetime import datetime
from flask import Blueprint, request, jsonify
from sqlalchemy.exc import IntegrityError

from app.config import Settings
from app.database import SessionLocal, ExtensionInstance
from app.rate_limit import rate_limit

extension_bp = Blueprint("extension", __name__, url_prefix="/api/extension")


@extension_bp.route("/register", methods=["POST"])
@rate_limit(Settings.RATE_LIMIT_MAX_REQUESTS, Settings.RATE_LIMIT_WINDOW_SECONDS)
def register_extension():
    data = request.get_json(silent=True) or {}
    instance_id = (data.get("instance_id") or "").strip()[:120]
    extension_version = (data.get("extension_version") or "1.0.0").strip()[:32]

    if not instance_id or len(instance_id) < 6:
        return jsonify({
            "success": False,
            "message": "A valid instance_id (>= 6 characters) is required.",
        }), 400

    db = SessionLocal()
    try:
        existing = db.query(ExtensionInstance).filter(ExtensionInstance.instance_id == instance_id).first()
        now = datetime.utcnow()

        if existing:
            existing.extension_version = extension_version
            existing.status = "online"
            existing.last_seen_at = now
            db.commit()
            rec = existing
        else:
            rec = ExtensionInstance(
                instance_id=instance_id,
                extension_version=extension_version,
                status="online",
                last_seen_at=now,
            )
            db.add(rec)
            try:
                db.commit()
                db.refresh(rec)
            except IntegrityError:
                db.rollback()
                rec = db.query(ExtensionInstance).filter(ExtensionInstance.instance_id == instance_id).first()
                rec.extension_version = extension_version
                rec.status = "online"
                rec.last_seen_at = now
                db.commit()

        return jsonify({
            "success": True,
            "extension_id": rec.instance_id,
            "status": rec.status,
            "registered_at": rec.last_seen_at.isoformat() + "Z",
        })
    finally:
        SessionLocal.remove()


@extension_bp.route("/instances", methods=["GET"])
@rate_limit(Settings.RATE_LIMIT_MAX_REQUESTS, Settings.RATE_LIMIT_WINDOW_SECONDS)
def list_instances():
    db = SessionLocal()
    try:
        instances = (
            db.query(ExtensionInstance)
            .order_by(ExtensionInstance.last_seen_at.desc())
            .all()
        )
        now = datetime.utcnow()
        items = []
        for inst in instances:
            age_sec = (now - inst.last_seen_at).total_seconds()
            items.append({
                "instance_id": inst.instance_id,
                "extension_version": inst.extension_version,
                "status": "online" if age_sec < 180 else "idle",
                "last_seen_at": inst.last_seen_at.isoformat() + "Z",
            })
        return jsonify({"success": True, "instances": items})
    finally:
        SessionLocal.remove()

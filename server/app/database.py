"""
Independent SQLAlchemy Database Models & Session Management (No Authentication).
Supports SQLite (local) and PostgreSQL (production) with job lifecycle tracking,
batch idempotency keys, and deduplicated review storage.
"""
from datetime import datetime
from sqlalchemy import (
    create_engine,
    Column,
    Integer,
    String,
    Text,
    Float,
    DateTime,
    ForeignKey,
    UniqueConstraint,
)
from sqlalchemy.orm import declarative_base, sessionmaker, scoped_session
from app.config import Settings

Base = declarative_base()

_connect_args = {"check_same_thread": False} if Settings.DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(Settings.DATABASE_URL, connect_args=_connect_args, future=True)
SessionLocal = scoped_session(sessionmaker(bind=engine, autoflush=False, autocommit=False))


class ExtensionInstance(Base):
    __tablename__ = "extension_instances"

    id = Column(Integer, primary_key=True, autoincrement=True)
    instance_id = Column(String(120), unique=True, nullable=False, index=True)
    extension_version = Column(String(32), default="1.0.0")
    status = Column(String(32), default="online", nullable=False)
    last_seen_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class CollectionJob(Base):
    __tablename__ = "collection_jobs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    job_id = Column(String(64), unique=True, nullable=False, index=True)
    extension_instance_id = Column(String(120), nullable=True)

    domain = Column(String(512), nullable=False)
    maps_url = Column(Text, nullable=True)
    business_name = Column(String(255), nullable=True)
    business_rating = Column(Float, nullable=True)
    total_on_maps = Column(Integer, nullable=True)

    requested_count = Column(Integer, default=100, nullable=False)
    collected_count = Column(Integer, default=0, nullable=False)
    status = Column(String(32), default="waiting_for_extension", nullable=False, index=True)
    error_message = Column(Text, nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    started_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    def to_dict(self):
        pct = 0
        if self.status == "completed":
            pct = 100
        elif self.requested_count and self.requested_count > 0:
            pct = min(99, int((self.collected_count / self.requested_count) * 100))
        return {
            "job_id": self.job_id,
            "extension_instance_id": self.extension_instance_id,
            "domain": self.domain,
            "maps_url": self.maps_url,
            "business_name": self.business_name,
            "business_rating": self.business_rating,
            "total_on_maps": self.total_on_maps,
            "requested_count": self.requested_count,
            "collected_count": self.collected_count,
            "progress_percent": pct,
            "status": self.status,
            "error_message": self.error_message,
            "created_at": self.created_at.isoformat() + "Z" if self.created_at else None,
            "started_at": self.started_at.isoformat() + "Z" if self.started_at else None,
            "completed_at": self.completed_at.isoformat() + "Z" if self.completed_at else None,
            "updated_at": self.updated_at.isoformat() + "Z" if self.updated_at else None,
        }


class ReviewBatch(Base):
    __tablename__ = "review_batches"
    __table_args__ = (
        UniqueConstraint("job_id", "idempotency_key", name="uq_job_idempotency"),
        UniqueConstraint("job_id", "batch_number", name="uq_job_batch_number"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    job_id = Column(String(64), ForeignKey("collection_jobs.job_id", ondelete="CASCADE"), nullable=False, index=True)
    batch_number = Column(Integer, nullable=False)
    idempotency_key = Column(String(128), nullable=False)
    review_count = Column(Integer, default=0, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class ReviewItem(Base):
    __tablename__ = "reviews"
    __table_args__ = (
        UniqueConstraint("job_id", "external_review_id", name="uq_job_external_review"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    job_id = Column(String(64), ForeignKey("collection_jobs.job_id", ondelete="CASCADE"), nullable=False, index=True)
    external_review_id = Column(String(255), nullable=False)
    author_name = Column(String(255), nullable=True)
    rating = Column(Integer, default=5, nullable=False)
    text = Column(Text, nullable=True)
    publish_time = Column(String(128), nullable=True)
    reply_text = Column(Text, nullable=True)
    batch_number = Column(Integer, default=1, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    def to_dict(self):
        return {
            "review_id": self.external_review_id,
            "author_name": self.author_name,
            "rating": self.rating,
            "text": self.text or "",
            "publish_time": self.publish_time,
            "reply_text": self.reply_text,
            "batch_number": self.batch_number,
        }


class PrAgencyTask(Base):
    __tablename__ = "pr_agency_tasks"

    id = Column(Integer, primary_key=True, autoincrement=True)
    batch_id = Column(String(64), nullable=False, index=True)
    job_id = Column(String(64), ForeignKey("collection_jobs.job_id", ondelete="CASCADE"), unique=True, nullable=False, index=True)

    page_id = Column(Integer, nullable=True)
    page_url = Column(Text, nullable=True)
    callback_url = Column(Text, nullable=False)

    agency_key = Column(String(255), nullable=False, index=True)
    title = Column(String(255), nullable=True)
    website_url = Column(String(512), nullable=True)
    reviews_to_fetch = Column(Integer, nullable=False)

    callback_status = Column(String(32), default="pending", nullable=False)
    callback_http_code = Column(Integer, nullable=True)
    callback_response = Column(Text, nullable=True)
    delivered_count = Column(Integer, default=0, nullable=False)

    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    delivered_at = Column(DateTime, nullable=True)

    def to_dict(self):
        return {
            "batch_id": self.batch_id,
            "job_id": self.job_id,
            "page_id": self.page_id,
            "page_url": self.page_url,
            "callback_url": self.callback_url,
            "agency_key": self.agency_key,
            "title": self.title,
            "website_url": self.website_url,
            "reviews_to_fetch": self.reviews_to_fetch,
            "callback_status": self.callback_status,
            "callback_http_code": self.callback_http_code,
            "callback_response": self.callback_response,
            "delivered_count": self.delivered_count,
            "created_at": self.created_at.isoformat() + "Z" if self.created_at else None,
            "delivered_at": self.delivered_at.isoformat() + "Z" if self.delivered_at else None,
        }


def init_db():
    Base.metadata.create_all(bind=engine)

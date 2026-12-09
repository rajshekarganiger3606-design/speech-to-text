from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, Float, Integer, String, Text

from .db import Base


def _now():
    return datetime.now(timezone.utc)


class Transcription(Base):
    """One row = one saved transcription (a recording session or a manual note)."""

    __tablename__ = "transcriptions"

    id = Column(Integer, primary_key=True, index=True)
    title = Column(String(200), nullable=False, default="Untitled")
    text = Column(Text, nullable=False, default="")
    language = Column(String(20), nullable=True)  # e.g. "hi", "en", "auto"
    duration_seconds = Column(Float, nullable=True)
    source = Column(String(20), nullable=False, default="live")  # "live" or "manual"
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=_now, onupdate=_now, nullable=False)

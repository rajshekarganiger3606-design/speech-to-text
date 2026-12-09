from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, ConfigDict, Field


class TranscriptionCreate(BaseModel):
    title: str = Field(default="Untitled", max_length=200)
    text: str = ""
    language: Optional[str] = None
    duration_seconds: Optional[float] = None


class TranscriptionUpdate(BaseModel):
    title: Optional[str] = Field(default=None, max_length=200)
    text: Optional[str] = None
    language: Optional[str] = None


class TranscriptionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    text: str
    language: Optional[str]
    duration_seconds: Optional[float]
    source: str
    created_at: datetime
    updated_at: datetime


class TranscriptionPage(BaseModel):
    total: int
    items: List[TranscriptionOut]

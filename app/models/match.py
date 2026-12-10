"""Match domain models."""

from datetime import datetime, timezone
from typing import Optional
from uuid import uuid4

from pydantic import BaseModel, Field

from app.models.item import ItemPublic, ItemStatus


class ScoreBreakdown(BaseModel):
    """Individual component scores on a 0-100 scale before weighting."""

    attribute_visual_score: float = Field(ge=0.0, le=100.0)
    description_embedding_score: float = Field(ge=0.0, le=100.0)
    time_proximity_score: float = Field(ge=0.0, le=100.0)
    location_proximity_score: float = Field(ge=0.0, le=100.0)
    weighted_total: float = Field(ge=0.0, le=100.0)
    distance_km: Optional[float] = None
    time_delta_hours: Optional[float] = None


class MatchRecord(BaseModel):
    """Persisted candidate match between a lost item and a found item."""

    id: str = Field(default_factory=lambda: f"match_{uuid4().hex[:12]}")
    lost_item_id: str
    found_item_id: str
    confidence_score: float = Field(ge=0.0, le=100.0)
    breakdown: ScoreBreakdown
    explanation: str
    matching_mode: str = Field(default="fallback")
    status: ItemStatus = ItemStatus.MATCHED
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class MatchPublic(BaseModel):
    """Hydrated match view for templates and JSON responses (no hidden details)."""

    id: str
    lost_item: ItemPublic
    found_item: ItemPublic
    confidence_score: float
    breakdown: ScoreBreakdown
    explanation: str
    matching_mode: str
    status: ItemStatus
    verification_attempts_used: int = 0
    verification_max_attempts: int = 3
    verification_passed: bool = False
    verification_locked: bool = False
    created_at: datetime
    updated_at: datetime

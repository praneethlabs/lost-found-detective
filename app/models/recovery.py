"""Recovery coordination and handover lifecycle models."""

from datetime import datetime, timezone
from typing import Optional
from uuid import uuid4

from pydantic import BaseModel, Field

from app.models.item import ItemStatus


class RecoveryPlan(BaseModel):
    """Pickup point, time slot, and lifecycle tracking for a verified match."""

    id: str = Field(default_factory=lambda: f"rec_{uuid4().hex[:12]}")
    match_id: str
    lost_item_id: str
    found_item_id: str
    pickup_point: str
    pickup_slot: str
    handover_code: str
    instructions: str
    status: ItemStatus = ItemStatus.VERIFIED
    owner_confirmed: bool = False
    finder_confirmed: bool = False
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    closed_at: Optional[datetime] = None


class RecoveryStatusUpdate(BaseModel):
    """Request payload to advance a recovery plan's lifecycle status."""

    action: str = Field(..., pattern="^(handover|close)$")
    actor_note: Optional[str] = Field(default=None, max_length=240)

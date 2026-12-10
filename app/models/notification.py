"""In-app notification models."""

from datetime import datetime, timezone
from enum import Enum
from typing import Optional
from uuid import uuid4

from pydantic import BaseModel, Field


class NotificationType(str, Enum):
    """Notification category."""

    MATCH_FOUND = "match_found"
    VERIFICATION_REQUIRED = "verification_required"
    VERIFICATION_PASSED = "verification_passed"
    VERIFICATION_FAILED = "verification_failed"
    RECOVERY_SCHEDULED = "recovery_scheduled"
    ITEM_CLOSED = "item_closed"


class NotificationRecord(BaseModel):
    """In-app notification addressed to owner or finder."""

    id: str = Field(default_factory=lambda: f"notif_{uuid4().hex[:12]}")
    recipient_email: str
    recipient_role: str = Field(default="owner")  # owner | finder
    notification_type: NotificationType
    title: str
    message: str
    match_id: Optional[str] = None
    item_id: Optional[str] = None
    email_dispatched: bool = True
    is_read: bool = False
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

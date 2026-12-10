"""Item domain models with strict internal/public separation."""

import json
from datetime import datetime, timezone
from enum import Enum
from typing import Any, List, Optional
from uuid import uuid4

from pydantic import BaseModel, Field, field_validator

from app.constants import CAMPUS_ZONES, ITEM_CATEGORIES


class ItemType(str, Enum):
    """Whether the report describes a lost or a found item."""

    LOST = "lost"
    FOUND = "found"


class ItemStatus(str, Enum):
    """Unified recovery lifecycle states across items and matches."""

    REPORTED = "reported"
    MATCHED = "matched"
    VERIFYING = "verifying"
    VERIFIED = "verified"
    HANDED_OVER = "handed_over"
    CLOSED = "closed"


class ExtractedAttributes(BaseModel):
    """Structured item attributes extracted by the Intake Agent."""

    category: str = Field(default="other", description="Normalized item category")
    brand: Optional[str] = Field(default=None, max_length=100)
    color: Optional[str] = Field(default=None, max_length=100)
    material: Optional[str] = Field(default=None, max_length=100)
    distinguishing_marks: List[str] = Field(default_factory=list)
    visible_text: Optional[str] = Field(default=None, max_length=300)
    summary: str = Field(default="", max_length=500)

    @field_validator("category")
    @classmethod
    def normalize_category(cls, value: str) -> str:
        cleaned = value.strip().lower().replace(" ", "_")
        return cleaned if cleaned in ITEM_CATEGORIES else "other"


class ItemCreate(BaseModel):
    """Validated payload when creating a lost or found item report."""

    item_type: ItemType
    title: str = Field(..., min_length=3, max_length=120)
    description: str = Field(..., min_length=10, max_length=2000)
    private_verification_clues: List[str] = Field(
        default_factory=list,
        max_length=2,
        description="1-2 private distinguishing clues supplied by the finder, stored separately.",
    )
    category_hint: Optional[str] = Field(default=None, max_length=50)
    campus_zone: str = Field(..., min_length=2, max_length=60)
    location_detail: Optional[str] = Field(default=None, max_length=200)
    latitude: Optional[float] = Field(default=None, ge=-90.0, le=90.0)
    longitude: Optional[float] = Field(default=None, ge=-180.0, le=180.0)
    event_time: datetime
    reporter_name: str = Field(..., min_length=2, max_length=80)
    reporter_email: str = Field(..., min_length=5, max_length=120)

    @field_validator("private_verification_clues", mode="before")
    @classmethod
    def parse_private_clues(cls, value: Any) -> List[str]:
        if value is None or value == "":
            return []
        raw_items: List[str]
        if isinstance(value, str):
            stripped = value.strip()
            if stripped.startswith("["):
                try:
                    loaded = json.loads(stripped)
                    if isinstance(loaded, list):
                        raw_items = [str(x) for x in loaded]
                    else:
                        raw_items = [stripped]
                except json.JSONDecodeError:
                    raw_items = [part for line in stripped.splitlines() for part in line.split(";")]
            else:
                raw_items = [part for line in stripped.splitlines() for part in line.split(";")]
        elif isinstance(value, (list, tuple)):
            raw_items = [str(x) for x in value]
        else:
            raise ValueError("private_verification_clues must be a list of strings or text.")

        cleaned = [item.strip() for item in raw_items if item and item.strip()]
        if len(cleaned) > 2:
            raise ValueError("Please provide at most 2 private verification clues.")
        for clue in cleaned:
            if len(clue) < 3 or len(clue) > 200:
                raise ValueError(
                    "Each private verification clue must be between 3 and 200 characters."
                )
        return cleaned

    @field_validator("campus_zone")
    @classmethod
    def validate_zone(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if cleaned not in CAMPUS_ZONES:
            raise ValueError(f"Unsupported campus zone: {value}")
        return cleaned

    @field_validator("reporter_email")
    @classmethod
    def validate_email_format(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if "@" not in cleaned or "." not in cleaned.split("@")[-1]:
            raise ValueError("Please provide a valid email address.")
        return cleaned


class PrivateItemClues(BaseModel):
    """Private verification clues stored separately from public item records."""

    item_id: str
    clues: List[str] = Field(default_factory=list, max_length=2)
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class ItemInternal(BaseModel):
    """Internal item record containing ordinary description and extracted public attributes (no private clues)."""

    id: str = Field(default_factory=lambda: f"item_{uuid4().hex[:12]}")
    item_type: ItemType
    status: ItemStatus = ItemStatus.REPORTED
    title: str
    description: str
    campus_zone: str
    location_detail: Optional[str] = None
    latitude: float
    longitude: float
    event_time: datetime
    reporter_name: str
    reporter_email: str
    image_path: Optional[str] = None
    image_url: Optional[str] = None
    attributes: ExtractedAttributes = Field(default_factory=ExtractedAttributes)
    has_private_clues: bool = False
    intake_mode: str = Field(default="fallback")
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    def to_public(self) -> "ItemPublic":
        """Project internal record to a safe public DTO."""
        return ItemPublic(
            id=self.id,
            item_type=self.item_type,
            status=self.status,
            title=self.title,
            description=self.description,
            campus_zone=self.campus_zone,
            campus_zone_label=str(
                CAMPUS_ZONES.get(self.campus_zone, {}).get("label", self.campus_zone)
            ),
            location_detail=self.location_detail,
            latitude=self.latitude,
            longitude=self.longitude,
            event_time=self.event_time,
            reporter_name=self.reporter_name,
            reporter_email=self.reporter_email,
            image_url=self.image_url,
            attributes=self.attributes,
            intake_mode=self.intake_mode,
            has_private_clues=self.has_private_clues,
            created_at=self.created_at,
            updated_at=self.updated_at,
        )


class ItemPublic(BaseModel):
    """Client-safe item representation without any private clues."""

    id: str
    item_type: ItemType
    status: ItemStatus
    title: str
    description: str
    campus_zone: str
    campus_zone_label: str
    location_detail: Optional[str] = None
    latitude: float
    longitude: float
    event_time: datetime
    reporter_name: str
    reporter_email: str
    image_url: Optional[str] = None
    attributes: ExtractedAttributes
    intake_mode: str
    has_private_clues: bool = False
    created_at: datetime
    updated_at: datetime

"""Plain URL builders for Google Maps and Google Calendar (no API keys required)."""

import re
from datetime import datetime, timedelta, timezone
from typing import Dict, Optional, Tuple
from urllib.parse import urlencode

from app.models.recovery import RecoveryPlan

SLOT_PATTERN = re.compile(r"^(\d{4}-\d{2}-\d{2})\s+(\d{2}:\d{2})\s*-\s*(\d{2}:\d{2})\s*UTC$")


def build_google_maps_url(
    latitude: float,
    longitude: float,
    label: Optional[str] = None,
) -> str:
    """Build a key-free Google Maps URL pointing to the reported coordinates."""
    query = f"{latitude:.6f},{longitude:.6f}"
    params: Dict[str, str] = {"api": "1", "query": query}
    if label:
        params["query_place_id"] = ""
        params.pop("query_place_id", None)
    return f"https://www.google.com/maps/search/?{urlencode(params)}"


def parse_pickup_slot_window(
    pickup_slot: str, fallback_start: Optional[datetime] = None
) -> Tuple[datetime, datetime]:
    """Parse a formatted UTC pickup slot into (start_utc, end_utc) datetimes."""
    match = SLOT_PATTERN.match(pickup_slot.strip())
    if match:
        date_part, start_hm, end_hm = match.groups()
        start_dt = datetime.strptime(f"{date_part} {start_hm}", "%Y-%m-%d %H:%M").replace(
            tzinfo=timezone.utc
        )
        end_dt = datetime.strptime(f"{date_part} {end_hm}", "%Y-%m-%d %H:%M").replace(
            tzinfo=timezone.utc
        )
        if end_dt <= start_dt:
            end_dt = start_dt + timedelta(hours=1)
        return start_dt, end_dt

    base = (fallback_start or datetime.now(timezone.utc)).astimezone(timezone.utc)
    start_dt = (base + timedelta(hours=2)).replace(minute=0, second=0, microsecond=0)
    return start_dt, start_dt + timedelta(hours=1)


def build_google_calendar_url(
    title: str,
    location: str,
    start_utc: datetime,
    end_utc: datetime,
    details: str = "",
) -> str:
    """Build a key-free Google Calendar template URL for scheduling item pickup."""
    fmt = "%Y%m%dT%H%M%SZ"
    dates = f"{start_utc.astimezone(timezone.utc).strftime(fmt)}/{end_utc.astimezone(timezone.utc).strftime(fmt)}"
    params = {
        "action": "TEMPLATE",
        "text": title,
        "dates": dates,
        "location": location,
        "details": details,
    }
    return f"https://calendar.google.com/calendar/render?{urlencode(params)}"


def build_recovery_calendar_url(plan: RecoveryPlan, item_title: str) -> str:
    """Build a Google Calendar link directly from a RecoveryPlan and item title."""
    start_dt, end_dt = parse_pickup_slot_window(plan.pickup_slot, fallback_start=plan.created_at)
    return build_google_calendar_url(
        title=f"Lost & Found Pickup: {item_title}",
        location=plan.pickup_point,
        start_utc=start_dt,
        end_utc=end_dt,
        details=f"Handover code: {plan.handover_code}. {plan.instructions}",
    )

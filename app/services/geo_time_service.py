"""Geographic distance, campus-zone proximity, and chronological time-window scoring."""

import math
from datetime import datetime, timezone
from typing import Optional, Tuple

from app.constants import CAMPUS_ZONES, DEFAULT_ZONE_KEY, MAX_TIME_SKEW_SECONDS

EARTH_RADIUS_KM = 6371.0


def ensure_utc(dt: datetime) -> datetime:
    """Normalize a naive or timezone-aware datetime to UTC."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def resolve_coordinates(
    campus_zone: str, latitude: Optional[float], longitude: Optional[float]
) -> Tuple[float, float]:
    """Use explicit coordinates when provided, else fall back to campus zone centroid."""
    if latitude is not None and longitude is not None:
        return float(latitude), float(longitude)
    zone = CAMPUS_ZONES.get(campus_zone, CAMPUS_ZONES[DEFAULT_ZONE_KEY])
    return float(zone["lat"]), float(zone["lon"])  # type: ignore[arg-type]


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Calculate great-circle distance in kilometers between two WGS84 coordinates."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)

    a = math.sin(d_phi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2.0) ** 2
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))
    return round(EARTH_RADIUS_KM * c, 4)


def compute_location_proximity(
    zone_a: str,
    lat_a: float,
    lon_a: float,
    zone_b: str,
    lat_b: float,
    lon_b: float,
) -> Tuple[float, float]:
    """Return (0-100 location score, distance_km) combining campus-zone topology and haversine distance."""
    distance_km = haversine_km(lat_a, lon_a, lat_b, lon_b)

    # Haversine decay: 0 km -> 100, 0.5 km -> ~82, 1.5 km -> ~55, >= 5 km -> ~10
    geo_score = 100.0 * math.exp(-distance_km / 2.2)

    if zone_a == zone_b:
        zone_bonus = 100.0
    else:
        adjacent = CAMPUS_ZONES.get(zone_a, {}).get("adjacent", [])
        if isinstance(adjacent, list) and zone_b in adjacent:
            zone_bonus = 78.0
        else:
            zone_bonus = 35.0

    blended = 0.6 * geo_score + 0.4 * zone_bonus
    return round(max(0.0, min(100.0, blended)), 2), distance_km


def is_valid_time_window(
    lost_time: datetime,
    found_time: datetime,
    max_window_days: int = 90,
) -> bool:
    """Ensure found_time is chronologically at or after lost_time and within the max matching window."""
    lost_utc = ensure_utc(lost_time)
    found_utc = ensure_utc(found_time)
    delta_seconds = (found_utc - lost_utc).total_seconds()
    # Allow small clock skew / reporting rounding tolerance, reject clearly before lost
    if delta_seconds < -MAX_TIME_SKEW_SECONDS:
        return False
    return delta_seconds <= max_window_days * 86400


def compute_time_proximity(
    lost_time: datetime,
    found_time: datetime,
    max_window_days: int = 90,
) -> Tuple[float, float]:
    """Return (0-100 time proximity score, delta_hours). Found before lost scores 0."""
    lost_utc = ensure_utc(lost_time)
    found_utc = ensure_utc(found_time)
    delta_hours = (found_utc - lost_utc).total_seconds() / 3600.0

    if delta_hours < -0.25:
        return 0.0, round(delta_hours, 2)

    clamped_hours = max(0.0, delta_hours)
    if clamped_hours > max_window_days * 24.0:
        return 0.0, round(delta_hours, 2)

    # Half-life around 72 hours (3 days): 1h -> ~99, 24h -> ~80, 72h -> ~50, 7d -> ~25
    score = 100.0 * math.exp(-clamped_hours / 96.0)
    return round(max(5.0, min(100.0, score)), 2), round(delta_hours, 2)

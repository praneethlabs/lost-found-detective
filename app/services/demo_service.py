"""Demo dataset generator with lightweight Pillow-rendered photos and runtime-generated clues."""

import io
import logging
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Tuple

from PIL import Image, ImageDraw

from app.agents.orchestrator import AgentOrchestrator
from app.models.item import ItemCreate, ItemType
from app.repositories.base import DataRepository

logger = logging.getLogger(__name__)

_MOTIF_POOL = (
    "comet decal",
    "pine tree emblem",
    "geometric hexagon mark",
    "compass rose stamp",
    "wave pattern tag",
    "mountain crest badge",
)
_COLOR_POOL = ("cobalt", "amber", "emerald", "crimson", "slate", "ochre")
_SURFACE_POOL = ("inside lid", "underneath base", "inner seam", "back corner", "interior lining")


def _generate_runtime_demo_clues() -> List[str]:
    """Generate unpredictable private verification clues at runtime (never hardcoded)."""
    color = secrets.choice(_COLOR_POOL)
    motif = secrets.choice(_MOTIF_POOL)
    surface = secrets.choice(_SURFACE_POOL)
    tag_code = f"K{secrets.token_hex(2).upper()}"
    pin_code = f"R{secrets.token_hex(2).upper()}"
    return [
        f"{color} {motif} located on {surface}",
        f"Custom tag code {tag_code} paired with mark {pin_code}",
    ]


def _render_demo_png(
    bg_rgb: Tuple[int, int, int],
    accent_rgb: Tuple[int, int, int],
    label: str,
    shape: str = "rounded",
) -> bytes:
    """Create a compact (<10 KB) synthetic PNG photo for demo items."""
    img = Image.new("RGB", (480, 320), bg_rgb)
    draw = ImageDraw.Draw(img)
    draw.rectangle([28, 28, 452, 292], outline=(230, 236, 245), width=3)
    _draw_demo_shape(draw, accent_rgb, shape)
    draw.text((48, 260), label, fill=(240, 244, 250))

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def _draw_demo_shape(
    draw: ImageDraw.ImageDraw, accent_rgb: Tuple[int, int, int], shape: str
) -> None:
    """Draw a simple recognizable icon silhouette for demo item thumbnails."""
    if shape == "bottle":
        draw.rounded_rectangle([195, 78, 285, 255], radius=16, fill=accent_rgb)
        draw.rectangle([215, 55, 265, 82], fill=(45, 55, 72))
    elif shape == "earbuds":
        draw.rounded_rectangle(
            [165, 90, 315, 230], radius=34, fill=accent_rgb, outline=(180, 190, 205), width=4
        )
        draw.line([168, 145, 312, 145], fill=(160, 172, 188), width=3)
    elif shape == "wallet":
        draw.rounded_rectangle(
            [135, 95, 345, 225], radius=14, fill=accent_rgb, outline=(95, 75, 60), width=4
        )
        draw.line([135, 160, 345, 160], fill=(95, 75, 60), width=2)
    else:
        draw.ellipse([155, 115, 230, 190], outline=accent_rgb, width=8)
        draw.ellipse([250, 115, 325, 190], outline=accent_rgb, width=8)
        draw.line([230, 145, 250, 145], fill=accent_rgb, width=6)


def _build_demo_reports(now: datetime) -> List[Dict[str, Any]]:
    """Assemble synthetic lost and found item payloads for demonstration."""
    return [
        {
            "payload": ItemCreate(
                item_type=ItemType.LOST,
                title="Apple AirPods Pro Wireless Earbuds",
                description=(
                    "Lost my white Apple AirPods Pro charging case near the 2nd floor study tables "
                    "at Main Library. White plastic case with a small scuff on the back hinge."
                ),
                category_hint="electronics",
                campus_zone="main_library",
                location_detail="2nd Floor Quiet Study Wing",
                event_time=now - timedelta(hours=7),
                reporter_name="Maya Lin",
                reporter_email="maya@campus.edu",
            ),
            "image": _render_demo_png(
                (30, 41, 59), (248, 250, 252), "Lost: AirPods Pro Case", "earbuds"
            ),
        },
        {
            "payload": ItemCreate(
                item_type=ItemType.FOUND,
                title="White Apple AirPods Pro Charging Case",
                description=(
                    "Found a white Apple wireless earbuds charging case on a desk at Main Library "
                    "with minor scuffing on the back hinge. Turned in to the library desk."
                ),
                private_verification_clues=_generate_runtime_demo_clues(),
                category_hint="electronics",
                campus_zone="main_library",
                location_detail="2nd Floor Carrel B-14",
                event_time=now - timedelta(hours=5),
                reporter_name="Sam Patel",
                reporter_email="sam@campus.edu",
            ),
            "image": _render_demo_png(
                (23, 37, 64), (241, 245, 249), "Found: White Earbuds Case", "earbuds"
            ),
        },
        {
            "payload": ItemCreate(
                item_type=ItemType.LOST,
                title="Navy HydroFlask 32oz Water Bottle",
                description=(
                    "Left my navy blue stainless steel HydroFlask 32oz insulated bottle outside the "
                    "Engineering lecture hall. Has a black screw cap."
                ),
                category_hint="bottle_tumbler",
                campus_zone="science_quad",
                location_detail="Gates Hall Room 104",
                event_time=now - timedelta(hours=20),
                reporter_name="Alex Kim",
                reporter_email="alex@campus.edu",
            ),
            "image": _render_demo_png(
                (24, 38, 56), (30, 64, 175), "Lost: Navy HydroFlask", "bottle"
            ),
        },
        {
            "payload": ItemCreate(
                item_type=ItemType.FOUND,
                title="Blue Stainless Steel Insulated Bottle (HydroFlask)",
                description=(
                    "Picked up a navy blue HydroFlask stainless steel water bottle with a black cap "
                    "along the walkway between Science Quad and Main Library."
                ),
                private_verification_clues=_generate_runtime_demo_clues(),
                category_hint="bottle_tumbler",
                campus_zone="main_library",
                location_detail="West Walkway Bench",
                event_time=now - timedelta(hours=14),
                reporter_name="Jordan Lee",
                reporter_email="jordan@campus.edu",
            ),
            "image": _render_demo_png(
                (20, 35, 58), (29, 78, 216), "Found: Navy Insulated Bottle", "bottle"
            ),
        },
        {
            "payload": ItemCreate(
                item_type=ItemType.LOST,
                title="Black Leather Bifold Wallet",
                description=(
                    "Lost a slim black leather bifold wallet near the Student Union food court around lunch. "
                    "Contains campus transit pass and coffee punch card."
                ),
                category_hint="wallet_bag",
                campus_zone="student_union",
                location_detail="Cafeteria Patio",
                event_time=now - timedelta(hours=3),
                reporter_name="Priya Nair",
                reporter_email="priya@campus.edu",
            ),
            "image": _render_demo_png(
                (34, 34, 46), (30, 30, 36), "Lost: Black Leather Wallet", "wallet"
            ),
        },
        {
            "payload": ItemCreate(
                item_type=ItemType.FOUND,
                title="Tortoiseshell Ray-Ban Sunglasses",
                description=(
                    "Found classic brown tortoiseshell Ray-Ban sunglasses on a bench at the Campus Transit "
                    "Shuttle Plaza."
                ),
                private_verification_clues=_generate_runtime_demo_clues(),
                category_hint="eyewear",
                campus_zone="transit_plaza",
                location_detail="Shuttle Stop B",
                event_time=now - timedelta(hours=2),
                reporter_name="Chris Wu",
                reporter_email="chris@campus.edu",
            ),
            "image": _render_demo_png(
                (40, 32, 28), (180, 110, 48), "Found: Tortoiseshell Sunglasses", "glasses"
            ),
        },
    ]


async def seed_demo_data(repo: DataRepository, orchestrator: AgentOrchestrator) -> Dict[str, int]:
    """Reset and populate realistic lost/found items through the live multi-agent pipeline."""
    await repo.clear_all()
    items_created = 0
    matches_created = 0
    for entry in _build_demo_reports(datetime.now(timezone.utc)):
        outcome = await orchestrator.submit_report(
            payload=entry["payload"],
            image_bytes=entry["image"],
            declared_content_type="image/png",
        )
        items_created += 1
        matches_created += len(outcome["matches"])  # type: ignore[arg-type]

    return {"items_created": items_created, "matches_created": matches_created}


async def ensure_demo_seeded_if_empty(
    repo: DataRepository, orchestrator: AgentOrchestrator
) -> bool:
    """Idempotently seed demo data on startup only when the repository is empty."""
    existing = await repo.list_items()
    if existing:
        return False
    # Temporarily bypass remote Gemini calls during startup seeding to avoid cold-start timeouts.
    gemini = orchestrator.intake._gemini
    saved_client = gemini._client
    gemini._client = None
    try:
        counts = await seed_demo_data(repo, orchestrator)
    finally:
        gemini._client = saved_client
    logger.info(
        "Auto-seeded %s demo items and %s candidate matches on empty startup store.",
        counts["items_created"],
        counts["matches_created"],
    )
    return True

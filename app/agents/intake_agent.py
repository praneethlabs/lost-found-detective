"""Intake Agent: extracts structured public attributes without inventing private clues."""

import re
from typing import List, Optional, Tuple

from app.constants import BRAND_ALIASES, CATEGORY_KEYWORDS, COMMON_COLORS, COMMON_MATERIALS
from app.models.item import ExtractedAttributes, ItemCreate, ItemInternal
from app.services.gemini_client import GeminiClient, GeminiUnavailableError
from app.services.geo_time_service import ensure_utc, resolve_coordinates
from app.services.image_service import ImageService

QUOTED_RE = re.compile(r"['\"]([^'\"]{2,80})['\"]")
DETAIL_CUE_RE = re.compile(
    r"(?:sticker|engraved|initials|scratch|dent|crack|inside|pocket|keychain|wallpaper|charm|tag|serial|pin|badge)[^.;!\n]{0,70}",
    re.IGNORECASE,
)


def _detect_category(lowered: str, category_hint: Optional[str]) -> str:
    """Resolve normalized item category from explicit hint or description keywords."""
    if category_hint and category_hint.strip().lower() in CATEGORY_KEYWORDS:
        return category_hint.strip().lower()
    for cat, keywords in CATEGORY_KEYWORDS.items():
        if any(kw in lowered for kw in keywords):
            return cat
    return "other"


def _detect_brand(lowered: str) -> Optional[str]:
    """Resolve canonical brand name from aliases or brand mentions."""
    for alias, canonical in BRAND_ALIASES.items():
        if re.search(rf"\b{re.escape(alias)}\b", lowered):
            return canonical
    return None


def _detect_colors_and_material(lowered: str) -> Tuple[Optional[str], Optional[str]]:
    """Extract up to two color terms and primary material from text."""
    found_colors = [c for c in COMMON_COLORS if re.search(rf"\b{re.escape(c)}\b", lowered)]
    color = ", ".join(dict.fromkeys(found_colors[:2])) if found_colors else None
    material = next((mat for mat in COMMON_MATERIALS if mat in lowered), None)
    return color, material


class IntakeAgent:
    """Single-responsibility agent for multimodal public attribute extraction."""

    def __init__(self, gemini_client: GeminiClient, image_service: ImageService) -> None:
        """Initialize IntakeAgent with Gemini client and image processing service."""
        self._gemini = gemini_client
        self._images = image_service

    async def process_report(
        self,
        payload: ItemCreate,
        image_bytes: Optional[bytes] = None,
        declared_content_type: Optional[str] = None,
    ) -> Tuple[ItemInternal, List[str], str, str]:
        """Validate/resize image, extract public attributes, and separate private clues."""
        processed_bytes, mime_type, image_path, image_url = self._handle_image(
            image_bytes, declared_content_type
        )
        attributes, mode = await self._extract_attributes(payload, processed_bytes, mime_type)
        private_clues = [c.strip() for c in payload.private_verification_clues if c.strip()][:2]

        lat, lon = resolve_coordinates(payload.campus_zone, payload.latitude, payload.longitude)
        item = ItemInternal(
            item_type=payload.item_type,
            title=payload.title.strip(),
            description=payload.description.strip(),
            campus_zone=payload.campus_zone,
            location_detail=payload.location_detail.strip() if payload.location_detail else None,
            latitude=lat,
            longitude=lon,
            event_time=ensure_utc(payload.event_time),
            reporter_name=payload.reporter_name.strip(),
            reporter_email=payload.reporter_email.strip().lower(),
            image_path=image_path,
            image_url=image_url,
            attributes=attributes,
            has_private_clues=len(private_clues) > 0,
            intake_mode=mode,
        )
        summary = (
            f"Extracted category='{attributes.category}', brand='{attributes.brand or 'unknown'}', "
            f"color='{attributes.color or 'unknown'}' (private clues stored separately: {len(private_clues)})."
        )
        return item, private_clues, mode, summary

    def _handle_image(
        self, image_bytes: Optional[bytes], declared_content_type: Optional[str]
    ) -> Tuple[Optional[bytes], Optional[str], Optional[str], Optional[str]]:
        """Validate, resize, and store an optional uploaded image."""
        if not image_bytes:
            return None, None, None, None
        processed_bytes, mime_type = self._images.validate_and_process(
            image_bytes, declared_content_type
        )
        image_path, image_url = self._images.save_image(processed_bytes, mime_type)
        return processed_bytes, mime_type, image_path, image_url

    async def _extract_attributes(
        self,
        payload: ItemCreate,
        processed_bytes: Optional[bytes],
        mime_type: Optional[str],
    ) -> Tuple[ExtractedAttributes, str]:
        """Extract public attributes via Gemini vision, falling back to deterministic rules."""
        if self._gemini.is_configured:
            try:
                vision_result = await self._gemini.extract_item_intake(
                    title=payload.title,
                    description=payload.description,
                    item_type=payload.item_type.value,
                    image_bytes=processed_bytes,
                    mime_type=mime_type,
                )
                return vision_result.attributes, "gemini"
            except GeminiUnavailableError:
                pass
        return self._rule_based_extract(payload), "fallback"

    def _rule_based_extract(self, payload: ItemCreate) -> ExtractedAttributes:
        """Deterministic offline public attribute extractor when Gemini is unavailable."""
        combined = f"{payload.title} {payload.description}".strip()
        lowered = combined.lower()

        category = _detect_category(lowered, payload.category_hint)
        brand = _detect_brand(lowered)
        color, material = _detect_colors_and_material(lowered)

        marks: List[str] = []
        for match in DETAIL_CUE_RE.findall(combined):
            cleaned = match.strip(" ,.")
            if cleaned and cleaned not in marks:
                marks.append(cleaned)

        quoted = QUOTED_RE.findall(combined)
        visible_text = ", ".join(quoted[:2]) if quoted else None

        return ExtractedAttributes(
            category=category,
            brand=brand,
            color=color,
            material=material,
            distinguishing_marks=marks[:4],
            visible_text=visible_text,
            summary=f"{color or ''} {brand or ''} {payload.title}".strip()[:300],
        )

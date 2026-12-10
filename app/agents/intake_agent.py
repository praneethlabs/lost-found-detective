"""Intake Agent: extracts structured public attributes without inventing private clues."""

import re
from typing import List, Optional, Tuple

from app.constants import CATEGORY_KEYWORDS, COMMON_COLORS, COMMON_MATERIALS
from app.models.item import ExtractedAttributes, ItemCreate, ItemInternal
from app.services.gemini_client import GeminiClient, GeminiUnavailableError
from app.services.geo_time_service import ensure_utc, resolve_coordinates
from app.services.image_service import ImageService

KNOWN_BRANDS: Tuple[str, ...] = (
    "Apple",
    "MacBook",
    "iPhone",
    "AirPods",
    "Samsung",
    "Sony",
    "Bose",
    "Dell",
    "HP",
    "Lenovo",
    "HydroFlask",
    "Hydro Flask",
    "Yeti",
    "Nalgene",
    "Ray-Ban",
    "Oakley",
    "Herschel",
    "Patagonia",
    "North Face",
    "Nike",
    "Adidas",
    "Fjallraven",
    "Tile",
    "Anker",
    "Logitech",
    "Nintendo",
    "Kindle",
    "Casio",
    "Seiko",
)

QUOTED_RE = re.compile(r"['\"]([^'\"]{2,80})['\"]")
DETAIL_CUE_RE = re.compile(
    r"(?:sticker|engraved|initials|scratch|dent|crack|inside|pocket|keychain|wallpaper|charm|tag|serial|pin|badge)[^.;!\n]{0,70}",
    re.IGNORECASE,
)


class IntakeAgent:
    """Single-responsibility agent for multimodal public attribute extraction."""

    def __init__(self, gemini_client: GeminiClient, image_service: ImageService) -> None:
        self._gemini = gemini_client
        self._images = image_service

    async def process_report(
        self,
        payload: ItemCreate,
        image_bytes: Optional[bytes] = None,
        declared_content_type: Optional[str] = None,
    ) -> Tuple[ItemInternal, List[str], str, str]:
        """Validate/resize image, extract public attributes (never inventing hidden clues), and separate private clues."""
        image_path: Optional[str] = None
        image_url: Optional[str] = None
        processed_bytes: Optional[bytes] = None
        mime_type: Optional[str] = None

        if image_bytes is not None and len(image_bytes) > 0:
            processed_bytes, mime_type = self._images.validate_and_process(
                image_bytes, declared_content_type
            )
            image_path, image_url = self._images.save_image(processed_bytes, mime_type)

        mode = "fallback"
        attributes: ExtractedAttributes

        if self._gemini.is_configured:
            try:
                vision_result = await self._gemini.extract_item_intake(
                    title=payload.title,
                    description=payload.description,
                    item_type=payload.item_type.value,
                    image_bytes=processed_bytes,
                    mime_type=mime_type,
                )
                attributes = vision_result.attributes
                mode = "gemini"
            except GeminiUnavailableError:
                attributes = self._rule_based_extract(payload)
        else:
            attributes = self._rule_based_extract(payload)

        # Private clues come strictly from the dedicated finder-supplied field—never invented from image analysis.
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

    def _rule_based_extract(self, payload: ItemCreate) -> ExtractedAttributes:
        """Deterministic offline public attribute extractor when Gemini is unconfigured or errors."""
        combined = f"{payload.title} {payload.description}".strip()
        lowered = combined.lower()

        category = "other"
        if payload.category_hint and payload.category_hint.strip().lower() in CATEGORY_KEYWORDS:
            category = payload.category_hint.strip().lower()
        else:
            for cat, keywords in CATEGORY_KEYWORDS.items():
                if any(kw in lowered for kw in keywords):
                    category = cat
                    break

        brand: Optional[str] = None
        for b in KNOWN_BRANDS:
            if b.lower() in lowered:
                brand = b
                break

        found_colors = [c for c in COMMON_COLORS if re.search(rf"\b{re.escape(c)}\b", lowered)]
        color = ", ".join(dict.fromkeys(found_colors[:2])) if found_colors else None

        material: Optional[str] = None
        for mat in COMMON_MATERIALS:
            if mat in lowered:
                material = mat
                break

        marks: List[str] = []
        for match in DETAIL_CUE_RE.findall(combined):
            cleaned = match.strip(" ,.")
            if cleaned and cleaned not in marks:
                marks.append(cleaned)
        marks = marks[:4]

        quoted = QUOTED_RE.findall(combined)
        visible_text = ", ".join(quoted[:2]) if quoted else None

        return ExtractedAttributes(
            category=category,
            brand=brand,
            color=color,
            material=material,
            distinguishing_marks=marks,
            visible_text=visible_text,
            summary=f"{color or ''} {brand or ''} {payload.title}".strip()[:300],
        )

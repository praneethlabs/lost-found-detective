"""Matching Agent: pre-filters open opposite items, caches embeddings, scores 0-100."""

from typing import List, Optional, Tuple

from app.constants import FALLBACK_EMBEDDING_KEY
from app.models.item import ItemInternal, ItemStatus, ItemType
from app.models.match import MatchRecord, ScoreBreakdown
from app.repositories.base import DataRepository
from app.services.gemini_client import GeminiClient, GeminiUnavailableError
from app.services.geo_time_service import (
    compute_location_proximity,
    compute_time_proximity,
    is_valid_time_window,
)
from app.services.scoring_service import (
    build_cache_key,
    categories_compatible,
    compute_weighted_breakdown,
    cosine_similarity,
    deterministic_fallback_embedding,
    item_embedding_text,
    rule_based_attribute_similarity,
)


class MatchingAgent:
    """Single-responsibility agent matching a new report against open opposite-type reports."""

    def __init__(
        self,
        repo: DataRepository,
        gemini_client: GeminiClient,
        embedding_model: str = "text-embedding-004",
        match_threshold: float = 60.0,
        max_window_days: int = 90,
    ) -> None:
        """Initialize MatchingAgent with repository, Gemini client, and scoring thresholds."""
        self._repo = repo
        self._gemini = gemini_client
        self._embedding_model = embedding_model
        self._match_threshold = match_threshold
        self._max_window_days = max_window_days

    async def match_item(self, new_item: ItemInternal) -> Tuple[List[MatchRecord], str, str]:
        """Compare new_item against pre-filtered open opposite items and persist matches above threshold."""
        opposite_items = await self._repo.list_open_opposite_items(new_item.item_type)
        if not opposite_items:
            return [], "system", "No open opposite-type items available to compare."

        new_vec, emb_mode = await self._get_or_compute_embedding(new_item)
        used_gemini = emb_mode == "gemini"
        pre_filtered = 0
        created: List[MatchRecord] = []

        for candidate in opposite_items:
            lost_item, found_item = self._order_pair(new_item, candidate)
            if not await self._is_eligible_candidate(lost_item, found_item):
                continue

            pre_filtered += 1
            match_record, pair_used_gemini = await self._evaluate_pair(
                new_item, candidate, new_vec, lost_item, found_item
            )
            used_gemini = used_gemini or pair_used_gemini
            if match_record is not None:
                created.append(match_record)

        mode = "gemini" if used_gemini else "fallback"
        summary = (
            f"Scanned {len(opposite_items)} open opposite item(s); pre-filtered {pre_filtered} "
            f"compatible candidate(s); created {len(created)} match(es) above {self._match_threshold:.0f}%."
        )
        return created, mode, summary

    @staticmethod
    def _order_pair(
        new_item: ItemInternal, candidate: ItemInternal
    ) -> Tuple[ItemInternal, ItemInternal]:
        """Return (lost_item, found_item) regardless of which item triggered matching."""
        if new_item.item_type == ItemType.LOST:
            return new_item, candidate
        return candidate, new_item

    async def _is_eligible_candidate(
        self, lost_item: ItemInternal, found_item: ItemInternal
    ) -> bool:
        """Pre-filter by category compatibility, valid chronological window, and deduplication."""
        if not categories_compatible(lost_item.attributes.category, found_item.attributes.category):
            return False
        if not is_valid_time_window(
            lost_item.event_time, found_item.event_time, self._max_window_days
        ):
            return False
        return (await self._repo.get_match_by_pair(lost_item.id, found_item.id)) is None

    async def _evaluate_pair(
        self,
        new_item: ItemInternal,
        candidate: ItemInternal,
        new_vec: List[float],
        lost_item: ItemInternal,
        found_item: ItemInternal,
    ) -> Tuple[Optional[MatchRecord], bool]:
        """Compute 4-signal score for one candidate pair and persist match if above threshold."""
        cand_vec, cand_mode = await self._get_or_compute_embedding(candidate)
        emb_sim = (
            cosine_similarity(new_vec, cand_vec)
            if new_item.item_type == ItemType.LOST
            else cosine_similarity(cand_vec, new_vec)
        ) * 100.0

        time_score, time_delta = compute_time_proximity(
            lost_item.event_time, found_item.event_time, self._max_window_days
        )
        loc_score, distance_km = compute_location_proximity(
            lost_item.campus_zone,
            lost_item.latitude,
            lost_item.longitude,
            found_item.campus_zone,
            found_item.latitude,
            found_item.longitude,
        )
        attr_score, attr_reason, vis_mode = await self._score_visual_attributes(
            lost_item, found_item
        )
        breakdown = compute_weighted_breakdown(
            attribute_visual_score=attr_score,
            description_embedding_score=emb_sim,
            time_proximity_score=time_score,
            location_proximity_score=loc_score,
            distance_km=distance_km,
            time_delta_hours=time_delta,
        )
        used_gemini = cand_mode == "gemini" or vis_mode == "gemini"
        if breakdown.weighted_total <= self._match_threshold:
            return None, used_gemini

        record = await self._persist_match(
            lost_item, found_item, breakdown, attr_reason, vis_mode, time_delta, distance_km
        )
        return record, used_gemini

    async def _persist_match(
        self,
        lost_item: ItemInternal,
        found_item: ItemInternal,
        breakdown: ScoreBreakdown,
        attr_reason: str,
        vis_mode: str,
        time_delta: float,
        distance_km: float,
    ) -> MatchRecord:
        """Create a candidate MatchRecord and advance both items to MATCHED."""
        explanation = (
            f"{attr_reason} Text similarity is {breakdown.description_embedding_score:.0f}%, "
            f"reported {abs(time_delta):.1f}h apart, and located {distance_km:.2f} km apart "
            f"(location match {breakdown.location_proximity_score:.0f}%)."
        )
        match_record = MatchRecord(
            lost_item_id=lost_item.id,
            found_item_id=found_item.id,
            confidence_score=breakdown.weighted_total,
            breakdown=breakdown,
            explanation=explanation,
            matching_mode="gemini" if vis_mode == "gemini" else "fallback",
            status=ItemStatus.MATCHED,
        )
        await self._repo.save_match(match_record)
        await self._repo.update_item_status(lost_item.id, ItemStatus.MATCHED)
        await self._repo.update_item_status(found_item.id, ItemStatus.MATCHED)
        return match_record

    async def _get_or_compute_embedding(self, item: ItemInternal) -> Tuple[List[float], str]:
        """Return cached embedding or compute via Gemini with deterministic fallback."""
        text = item_embedding_text(item)
        if self._gemini.is_configured:
            cache_key = build_cache_key(text, self._embedding_model)
            cached = await self._repo.get_embedding(cache_key)
            if cached is not None:
                return cached, "gemini"
            try:
                vec = await self._gemini.embed_text(text)
                await self._repo.set_embedding(cache_key, vec)
                return vec, "gemini"
            except GeminiUnavailableError:
                pass

        fallback_key = build_cache_key(text, FALLBACK_EMBEDDING_KEY)
        cached_fb = await self._repo.get_embedding(fallback_key)
        if cached_fb is not None:
            return cached_fb, "fallback"
        fb_vec = deterministic_fallback_embedding(text)
        await self._repo.set_embedding(fallback_key, fb_vec)
        return fb_vec, "fallback"

    async def _score_visual_attributes(
        self, lost_item: ItemInternal, found_item: ItemInternal
    ) -> Tuple[float, str, str]:
        """Compare visual & structured attributes without passing private clues."""
        if self._gemini.is_configured:
            try:
                lost_summary = {
                    "title": lost_item.title,
                    "description": lost_item.description,
                    "attributes": lost_item.attributes.model_dump(),
                }
                found_summary = {
                    "title": found_item.title,
                    "description": found_item.description,
                    "attributes": found_item.attributes.model_dump(),
                }
                score, reason = await self._gemini.compare_items_visual_and_attributes(
                    lost_summary=lost_summary,
                    found_summary=found_summary,
                    lost_image_path=lost_item.image_path,
                    found_image_path=found_item.image_path,
                )
                return score, reason, "gemini"
            except GeminiUnavailableError:
                pass

        score, reason = rule_based_attribute_similarity(
            lost_item.attributes, found_item.attributes, lost_item.title, found_item.title
        )
        return score, reason, "fallback"

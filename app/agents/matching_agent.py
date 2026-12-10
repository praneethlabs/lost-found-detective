"""Matching Agent: pre-filters open opposite items, caches embeddings, scores 0-100, creates matches > threshold."""

from typing import List, Tuple

from app.models.item import ItemInternal, ItemStatus, ItemType
from app.models.match import MatchRecord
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
    """Single-responsibility agent that matches a new report against open opposite-type reports."""

    def __init__(
        self,
        repo: DataRepository,
        gemini_client: GeminiClient,
        embedding_model: str = "text-embedding-004",
        match_threshold: float = 60.0,
        max_window_days: int = 90,
    ) -> None:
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

        created_matches: List[MatchRecord] = []
        pre_filtered_count = 0
        used_gemini = False

        new_vec, emb_mode = await self._get_or_compute_embedding(new_item)
        if emb_mode == "gemini":
            used_gemini = True

        for candidate in opposite_items:
            lost_item, found_item = (
                (new_item, candidate)
                if new_item.item_type == ItemType.LOST
                else (candidate, new_item)
            )

            # Efficiency pre-filter 1: category compatibility
            if not categories_compatible(
                lost_item.attributes.category, found_item.attributes.category
            ):
                continue

            # Efficiency pre-filter 2: chronological validity (found >= lost within window)
            if not is_valid_time_window(
                lost_item.event_time, found_item.event_time, self._max_window_days
            ):
                continue

            # Skip if match already exists for this pair
            existing = await self._repo.get_match_by_pair(lost_item.id, found_item.id)
            if existing is not None:
                continue

            pre_filtered_count += 1

            cand_vec, cand_emb_mode = await self._get_or_compute_embedding(candidate)
            if cand_emb_mode == "gemini":
                used_gemini = True

            if new_item.item_type == ItemType.LOST:
                emb_sim = cosine_similarity(new_vec, cand_vec) * 100.0
            else:
                emb_sim = cosine_similarity(cand_vec, new_vec) * 100.0

            time_score, time_delta_hours = compute_time_proximity(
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
            if vis_mode == "gemini":
                used_gemini = True

            breakdown = compute_weighted_breakdown(
                attribute_visual_score=attr_score,
                description_embedding_score=emb_sim,
                time_proximity_score=time_score,
                location_proximity_score=loc_score,
                distance_km=distance_km,
                time_delta_hours=time_delta_hours,
            )

            if breakdown.weighted_total > self._match_threshold:
                explanation = (
                    f"{attr_reason} Text similarity is {breakdown.description_embedding_score:.0f}%, "
                    f"reported {abs(time_delta_hours):.1f}h apart, and located {distance_km:.2f} km apart "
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
                created_matches.append(match_record)

        mode = "gemini" if used_gemini else "fallback"
        summary = (
            f"Scanned {len(opposite_items)} open opposite item(s); pre-filtered {pre_filtered_count} "
            f"compatible candidate(s); created {len(created_matches)} match(es) above {self._match_threshold:.0f}%."
        )
        return created_matches, mode, summary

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

        fallback_key = build_cache_key(text, "deterministic-fallback-v1")
        cached_fb = await self._repo.get_embedding(fallback_key)
        if cached_fb is not None:
            return cached_fb, "fallback"
        fb_vec = deterministic_fallback_embedding(text)
        await self._repo.set_embedding(fallback_key, fb_vec)
        return fb_vec, "fallback"

    async def _score_visual_attributes(
        self, lost_item: ItemInternal, found_item: ItemInternal
    ) -> Tuple[float, str, str]:
        """Compare visual & structured attributes (without ever passing hidden_details)."""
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
            lost_item.attributes,
            found_item.attributes,
            lost_item.title,
            found_item.title,
        )
        return score, reason, "fallback"

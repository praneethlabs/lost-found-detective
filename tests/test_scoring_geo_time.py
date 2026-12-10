"""Unit tests for geographic distance, campus zones, chronological time windows, and weighted scoring."""

from datetime import datetime, timedelta, timezone

from app.services.geo_time_service import (
    compute_location_proximity,
    compute_time_proximity,
    haversine_km,
    is_valid_time_window,
)
from app.services.scoring_service import (
    categories_compatible,
    compute_weighted_breakdown,
    cosine_similarity,
    deterministic_fallback_embedding,
)


def test_haversine_distance_zero_and_positive() -> None:
    assert haversine_km(37.4275, -122.1700, 37.4275, -122.1700) == 0.0
    dist = haversine_km(37.4275, -122.1700, 37.4335, -122.1680)
    assert 0.5 < dist < 1.0


def test_location_proximity_prefers_same_and_adjacent_zones() -> None:
    same_score, same_km = compute_location_proximity(
        "main_library", 37.4275, -122.1700, "main_library", 37.4275, -122.1700
    )
    adj_score, _ = compute_location_proximity(
        "main_library", 37.4275, -122.1700, "science_quad", 37.4289, -122.1742
    )
    far_score, _ = compute_location_proximity(
        "main_library", 37.4275, -122.1700, "sports_complex", 37.4310, -122.1620
    )
    assert same_km == 0.0
    assert same_score > adj_score > far_score


def test_time_window_rejects_found_before_lost() -> None:
    lost = datetime(2026, 5, 10, 12, 0, tzinfo=timezone.utc)
    found_before = lost - timedelta(hours=3)
    found_after = lost + timedelta(hours=4)
    found_too_late = lost + timedelta(days=120)

    assert is_valid_time_window(lost, found_before, max_window_days=90) is False
    assert is_valid_time_window(lost, found_after, max_window_days=90) is True
    assert is_valid_time_window(lost, found_too_late, max_window_days=90) is False

    score_before, _ = compute_time_proximity(lost, found_before)
    score_after, delta_h = compute_time_proximity(lost, found_after)
    assert score_before == 0.0
    assert delta_h == 4.0
    assert score_after > 90.0


def test_cosine_similarity_and_fallback_embeddings() -> None:
    vec_a = deterministic_fallback_embedding("navy blue hydroflask 32oz water bottle")
    vec_b = deterministic_fallback_embedding("blue stainless hydroflask bottle 32oz")
    vec_c = deterministic_fallback_embedding("black leather wallet transit card")

    sim_ab = cosine_similarity(vec_a, vec_b)
    sim_ac = cosine_similarity(vec_a, vec_c)
    assert sim_ab > sim_ac
    assert 0.0 <= sim_ab <= 1.0


def test_category_compatibility_and_weighted_breakdown() -> None:
    assert categories_compatible("electronics", "electronics") is True
    assert categories_compatible("wallet_bag", "id_card") is True
    assert categories_compatible("electronics", "bottle_tumbler") is False

    bd = compute_weighted_breakdown(
        attribute_visual_score=90.0,
        description_embedding_score=80.0,
        time_proximity_score=95.0,
        location_proximity_score=100.0,
        distance_km=0.1,
        time_delta_hours=2.0,
    )
    # 0.35*90 + 0.30*80 + 0.15*95 + 0.20*100 = 31.5 + 24 + 14.25 + 20 = 89.75
    assert bd.weighted_total == 89.75

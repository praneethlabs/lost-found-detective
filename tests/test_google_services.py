"""Tests for Google service helpers, structured Cloud Logging, Secret Manager, and auto-seeding."""

import json
import logging
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.dependencies import build_container
from app.main import create_app
from app.models.item import ItemStatus
from app.models.recovery import RecoveryPlan
from app.repositories.memory import InMemoryRepository
from app.services.demo_service import ensure_demo_seeded_if_empty
from app.services.google_links import (
    build_google_calendar_url,
    build_google_maps_url,
    build_recovery_calendar_url,
    parse_pickup_slot_window,
)
from app.services.logging_service import CloudJsonFormatter, log_agent_event
from app.services.secrets_service import resolve_gemini_api_key


def test_google_maps_and_calendar_url_builders() -> None:
    """Google Maps and Google Calendar URLs should be valid key-free template URLs."""
    maps_url = build_google_maps_url(37.4275, -122.1700, "Main Library")
    assert maps_url.startswith("https://www.google.com/maps/search/?")
    assert "37.427500" in maps_url
    assert "-122.170000" in maps_url

    start = datetime(2026, 12, 10, 14, 0, tzinfo=timezone.utc)
    end = datetime(2026, 12, 10, 15, 0, tzinfo=timezone.utc)
    cal_url = build_google_calendar_url(
        title="Lost & Found Pickup",
        location="Main Library Desk",
        start_utc=start,
        end_utc=end,
        details="Code ABC123",
    )
    assert cal_url.startswith("https://calendar.google.com/calendar/render?")
    assert "action=TEMPLATE" in cal_url
    assert "20261210T140000Z%2F20261210T150000Z" in cal_url

    parsed_start, parsed_end = parse_pickup_slot_window("2026-12-10 14:00 - 15:00 UTC")
    assert parsed_start == start and parsed_end == end

    plan = RecoveryPlan(
        match_id="match_1",
        lost_item_id="item_1",
        found_item_id="item_2",
        pickup_point="Main Library Front Information Desk",
        pickup_slot="2026-12-10 14:00 - 15:00 UTC",
        handover_code="AB12CD",
        instructions="Meet at desk.",
        status=ItemStatus.VERIFIED,
    )
    rec_cal = build_recovery_calendar_url(plan, "Apple AirPods Pro")
    assert "Main+Library+Front+Information+Desk" in rec_cal
    assert "AB12CD" in rec_cal


def test_config_loading_and_secret_manager_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    """Settings should honor GCS_BUCKET alias and Secret Manager resolution should fall back safely."""
    monkeypatch.setenv("GCS_BUCKET", "my-lfd-bucket")
    monkeypatch.setenv("GEMINI_API_KEY", "")
    cfg = Settings()
    assert cfg.gcs_bucket_name == "my-lfd-bucket"

    cfg_env_key = Settings(gemini_api_key="env-secret-key")
    assert resolve_gemini_api_key(cfg_env_key) == "env-secret-key"

    cfg_sm = Settings(
        gemini_api_key="",
        gemini_api_key_secret_name="gemini-api-key",
        google_cloud_project="nonexistent-project",
    )
    assert resolve_gemini_api_key(cfg_sm) == ""


def test_cloud_json_logging_formatter() -> None:
    """CloudJsonFormatter should output valid JSON with severity and agent metadata."""
    formatter = CloudJsonFormatter()
    test_logger = logging.getLogger("test.cloud_logging")
    record = test_logger.makeRecord(
        name="test.cloud_logging",
        level=logging.INFO,
        fn="test.py",
        lno=10,
        msg="Matched item",
        args=(),
        exc_info=None,
        extra={
            "agent": "Matching Agent",
            "item_id": "item_1",
            "match_id": "match_1",
            "mode": "fallback",
        },
    )
    parsed = json.loads(formatter.format(record))
    assert parsed["severity"] == "INFO"
    assert parsed["message"] == "Matched item"
    assert parsed["agent"] == "Matching Agent"
    assert parsed["item_id"] == "item_1"
    assert parsed["match_id"] == "match_1"
    assert parsed["mode"] == "fallback"

    # Also verify log_agent_event emits cleanly without raising
    log_agent_event(test_logger, agent="Intake Agent", action="extract", summary="ok", item_id="i1")


@pytest.mark.asyncio
async def test_auto_seed_on_startup_is_idempotent(tmp_path: Path) -> None:
    """ensure_demo_seeded_if_empty should seed once when empty and skip on subsequent calls."""
    settings = Settings(local_upload_dir=str(tmp_path / "uploads"), auto_seed_on_startup=True)
    repo = InMemoryRepository()
    container = build_container(settings=settings, repo_override=repo)

    first = await ensure_demo_seeded_if_empty(repo, container.orchestrator)
    second = await ensure_demo_seeded_if_empty(repo, container.orchestrator)
    assert first is True
    assert second is False
    assert len(await repo.list_items()) == 6


def test_startup_auto_seed_maps_calendar_and_status_badges(tmp_path: Path) -> None:
    """Startup with auto_seed_on_startup=True renders status pill, Powered by Google, Maps, and Calendar links."""
    settings = Settings(local_upload_dir=str(tmp_path / "uploads"), auto_seed_on_startup=True)
    app = create_app(settings=settings)
    with TestClient(app) as client:
        home = client.get("/")
        assert home.status_code == 200
        assert "Gemini: offline (rule-based matching)" in home.text
        assert "Powered by Google:" in home.text

        matches_page = client.get("/matches")
        assert matches_page.status_code == 200
        assert "Open in Google Maps" in matches_page.text
        assert "https://www.google.com/maps/search/" in matches_page.text

        matches = client.get("/api/v1/matches").json()
        assert len(matches) >= 2
        match_id = matches[0]["id"]

        # Retrieve private clues server-side to verify recovery page renders Google Calendar link
        import asyncio

        repo = client.app.state.container.repo  # type: ignore[attr-defined]
        clues = asyncio.run(repo.get_private_clues(matches[0]["found_item"]["id"]))
        res = client.post(
            f"/api/v1/matches/{match_id}/verify",
            json={"answers": [clues[0], clues[1], "Apple white electronics"]},
        )
        assert res.status_code == 200 and res.json()["result"]["passed"] is True

        verify_html = client.get(f"/matches/{match_id}/verify").text
        assert "Open in Google Maps" in verify_html
        assert "Add to Google Calendar" in verify_html
        assert "https://calendar.google.com/calendar/render?" in verify_html

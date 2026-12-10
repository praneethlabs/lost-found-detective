"""Unit tests for all 5 agents, Orchestrator, Gemini mocks, caching, and graceful degradation."""

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.config import Settings
from app.dependencies import build_container
from app.models.item import ItemCreate, ItemStatus, ItemType
from app.models.recovery import RecoveryStatusUpdate
from app.models.verification import VerificationSubmit
from app.repositories.memory import InMemoryRepository
from tests.conftest import FailingGeminiClient, FakeGeminiClient, make_test_image_bytes


@pytest.mark.asyncio
async def test_full_agent_pipeline_with_mocked_gemini_and_caching(tmp_path: Path) -> None:
    settings = Settings(local_upload_dir=str(tmp_path / "uploads"), match_threshold=60.0)
    fake_gemini = FakeGeminiClient()
    repo = InMemoryRepository()
    container = build_container(settings=settings, gemini_override=fake_gemini, repo_override=repo)
    orch = container.orchestrator

    now = datetime.now(timezone.utc)
    img_bytes = make_test_image_bytes("PNG")

    lost_res = await orch.submit_report(
        payload=ItemCreate(
            item_type=ItemType.LOST,
            title="Apple AirPods Pro",
            description="Lost white Apple AirPods Pro case in Main Library.",
            campus_zone="main_library",
            event_time=now - timedelta(hours=5),
            reporter_name="Maya Lin",
            reporter_email="maya@campus.edu",
        ),
        image_bytes=img_bytes,
        declared_content_type="image/png",
    )
    assert lost_res["matches"] == []
    assert fake_gemini.calls["intake"] == 1

    # Found item in same zone & after lost_time -> triggers match + verification prep + notifications
    found_res = await orch.submit_report(
        payload=ItemCreate(
            item_type=ItemType.FOUND,
            title="White Apple AirPods Pro Case",
            description="Found white Apple AirPods Pro case at Main Library desk.",
            private_verification_clues=[
                "SECRET_FOX_STICKER inside lid",
                "Engraved SECRET_ML initials",
            ],
            campus_zone="main_library",
            event_time=now - timedelta(hours=2),
            reporter_name="Sam Patel",
            reporter_email="sam@campus.edu",
        ),
        image_bytes=img_bytes,
        declared_content_type="image/png",
    )
    matches = found_res["matches"]
    assert len(matches) == 1
    match = matches[0]  # type: ignore[index]
    assert match.confidence_score > 60.0
    assert fake_gemini.calls["gen_questions"] == 1

    # Private clues must be stored separately (and NOT invented for lost items)
    assert await repo.get_private_clues(lost_res["item"].id) == []  # type: ignore[union-attr]
    assert await repo.get_private_clues(found_res["item"].id) == [  # type: ignore[union-attr]
        "SECRET_FOX_STICKER inside lid",
        "Engraved SECRET_ML initials",
    ]

    # Verify notifications sent to both owner and finder
    notifs = await repo.list_notifications()
    assert {n.recipient_email for n in notifs} == {"maya@campus.edu", "sam@campus.edu"}
    assert len(container.email_notifier.sent_emails) == 2

    # Check verification question prompts do NOT expose expected answers
    challenge = await repo.get_verification_by_match(match.id)
    assert challenge is not None
    for q in challenge.questions:
        assert "SECRET_FOX_STICKER" not in q.prompt
        assert "SECRET_ML" not in q.prompt

    # Wrong answers fail attempt 1
    fail_out = await orch.verify_match(
        match.id, VerificationSubmit(answers=["blue star", "ZZ", "Samsung"])
    )
    assert fail_out["result"].passed is False  # type: ignore[union-attr]
    assert fail_out["recovery_plan"] is None

    # Correct answers pass attempt 2 and trigger Recovery Coordinator
    pass_out = await orch.verify_match(
        match.id, VerificationSubmit(answers=["SECRET_FOX_STICKER", "SECRET_ML", "white apple"])
    )
    assert pass_out["result"].passed is True  # type: ignore[union-attr]
    plan = pass_out["recovery_plan"]
    assert plan is not None
    assert "Main Library" in plan.pickup_point  # type: ignore[union-attr]

    # Handover -> Close closes both lost and found items
    await orch.update_recovery(match.id, RecoveryStatusUpdate(action="handover"))
    closed_plan = await orch.update_recovery(match.id, RecoveryStatusUpdate(action="close"))
    assert closed_plan.status == ItemStatus.CLOSED

    lost_after = await repo.get_item(match.lost_item_id)
    found_after = await repo.get_item(match.found_item_id)
    assert lost_after is not None and lost_after.status == ItemStatus.CLOSED
    assert found_after is not None and found_after.status == ItemStatus.CLOSED


@pytest.mark.asyncio
async def test_prefilter_skips_ai_on_incompatible_category_or_invalid_time(tmp_path: Path) -> None:
    settings = Settings(local_upload_dir=str(tmp_path / "uploads"), match_threshold=60.0)
    fake_gemini = FakeGeminiClient()
    container = build_container(
        settings=settings, gemini_override=fake_gemini, repo_override=InMemoryRepository()
    )
    orch = container.orchestrator

    now = datetime.now(timezone.utc)
    # Lost electronics
    await orch.submit_report(
        ItemCreate(
            item_type=ItemType.LOST,
            title="Apple AirPods Pro",
            description="Lost white AirPods Pro near library.",
            campus_zone="main_library",
            event_time=now - timedelta(hours=3),
            reporter_name="Maya",
            reporter_email="maya@campus.edu",
        )
    )
    # Found bottle_tumbler (category mismatch -> compare should NOT be called)
    await orch.submit_report(
        ItemCreate(
            item_type=ItemType.FOUND,
            title="HydroFlask Bottle",
            description="Found navy HydroFlask water bottle.",
            campus_zone="main_library",
            event_time=now - timedelta(hours=1),
            reporter_name="Jordan",
            reporter_email="jordan@campus.edu",
        )
    )
    # Found electronics BEFORE lost_time (time mismatch -> compare should NOT be called)
    await orch.submit_report(
        ItemCreate(
            item_type=ItemType.FOUND,
            title="White AirPods Pro",
            description="Found AirPods Pro earlier.",
            campus_zone="main_library",
            event_time=now - timedelta(hours=12),
            reporter_name="Chris",
            reporter_email="chris@campus.edu",
        )
    )
    assert fake_gemini.calls["compare"] == 0


@pytest.mark.asyncio
async def test_graceful_degradation_when_gemini_fails(tmp_path: Path) -> None:
    settings = Settings(local_upload_dir=str(tmp_path / "uploads"), match_threshold=60.0)
    failing_gemini = FailingGeminiClient()
    repo = InMemoryRepository()
    container = build_container(
        settings=settings, gemini_override=failing_gemini, repo_override=repo
    )
    orch = container.orchestrator

    now = datetime.now(timezone.utc)
    await orch.submit_report(
        ItemCreate(
            item_type=ItemType.LOST,
            title="Navy HydroFlask 32oz Bottle",
            description="Lost navy stainless steel HydroFlask bottle with Mars sticker.",
            campus_zone="main_library",
            event_time=now - timedelta(hours=4),
            reporter_name="Alex",
            reporter_email="alex@campus.edu",
        )
    )
    found = await orch.submit_report(
        ItemCreate(
            item_type=ItemType.FOUND,
            title="Navy HydroFlask 32oz Bottle",
            description="Found navy stainless steel HydroFlask bottle with Mars sticker at library.",
            private_verification_clues=["Mountain peak sticker near base", "Dent on bottom rim"],
            campus_zone="main_library",
            event_time=now - timedelta(hours=1),
            reporter_name="Jordan",
            reporter_email="jordan@campus.edu",
        ),
    )
    matches = found["matches"]
    assert len(matches) == 1
    assert matches[0].matching_mode == "fallback"  # type: ignore[index]

    # Verification fallback grading + lockout after 3 wrong attempts
    match_id = matches[0].id  # type: ignore[index]
    for _ in range(3):
        out = await orch.verify_match(
            match_id, VerificationSubmit(answers=["wrong", "none", "unknown"])
        )
    assert out["result"].locked is True  # type: ignore[union-attr]
    assert out["result"].attempts_remaining == 0  # type: ignore[union-attr]


@pytest.mark.asyncio
async def test_intake_never_invents_hidden_details_from_image_analysis(tmp_path: Path) -> None:
    settings = Settings(local_upload_dir=str(tmp_path / "uploads"))
    fake_gemini = FakeGeminiClient()
    repo = InMemoryRepository()
    container = build_container(settings=settings, gemini_override=fake_gemini, repo_override=repo)
    orch = container.orchestrator

    now = datetime.now(timezone.utc)
    res = await orch.submit_report(
        payload=ItemCreate(
            item_type=ItemType.FOUND,
            title="Black Backpack",
            description="Found black canvas backpack near Student Union.",
            campus_zone="student_union",
            event_time=now,
            reporter_name="Sam",
            reporter_email="sam@campus.edu",
        ),
        image_bytes=make_test_image_bytes("PNG"),
        declared_content_type="image/png",
    )
    item = res["item"]
    assert fake_gemini.calls["intake"] == 1
    assert await repo.get_private_clues(item.id) == []  # type: ignore[union-attr]


@pytest.mark.asyncio
async def test_real_owner_passes_with_stems_initials_swapped_order_and_impostor_fails(
    tmp_path: Path,
) -> None:
    settings = Settings(local_upload_dir=str(tmp_path / "uploads"), match_threshold=60.0)
    repo = InMemoryRepository()
    container = build_container(settings=settings, repo_override=repo)
    orch = container.orchestrator

    now = datetime.now(timezone.utc)
    # Use brand alias ("iPhone" vs "Apple") to verify real-time brand normalization
    await orch.submit_report(
        ItemCreate(
            item_type=ItemType.LOST,
            title="iPhone 15 Pro",
            description="Lost silver Apple iPhone 15 Pro near Main Library.",
            campus_zone="main_library",
            event_time=now - timedelta(hours=3),
            reporter_name="Maya",
            reporter_email="maya@campus.edu",
        )
    )
    found = await orch.submit_report(
        ItemCreate(
            item_type=ItemType.FOUND,
            title="Silver Apple Smartphone",
            description="Found silver Apple phone near Main Library study tables.",
            private_verification_clues=[
                "Scratched corner near camera",
                "Initials M.L. inside case",
            ],
            campus_zone="main_library",
            event_time=now - timedelta(hours=1),
            reporter_name="Sam",
            reporter_email="sam@campus.edu",
        )
    )
    matches = found["matches"]
    assert len(matches) == 1
    match_id = matches[0].id  # type: ignore[index]

    # Impostor who only knows public info ("silver Apple Main Library") MUST fail
    impostor = await orch.verify_match(
        match_id,
        VerificationSubmit(answers=["no idea", "nothing", "silver apple library"]),
    )
    assert impostor["result"].passed is False  # type: ignore[union-attr]

    # Real owner swaps Q1/Q2 order, uses stem ("scratch" vs "scratched") and compact initials ("ML" vs "M.L.")
    owner = await orch.verify_match(
        match_id,
        VerificationSubmit(answers=["ML", "scratch on corner", "silver Apple Main Library"]),
    )
    assert owner["result"].passed is True  # type: ignore[union-attr]
    assert owner["recovery_plan"] is not None

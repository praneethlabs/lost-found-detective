"""Shared pytest fixtures for unit, agent, security, and API tests."""

import io
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.config import Settings
from app.dependencies import build_container
from app.main import create_app
from app.models.item import ExtractedAttributes
from app.repositories.memory import InMemoryRepository
from app.services.gemini_client import (
    GeminiClient,
    GeminiUnavailableError,
    GeneratedQuestionItem,
    IntakeVisionPayload,
    VerificationGradePayload,
    VerificationQuestionsPayload,
)


def make_test_image_bytes(
    fmt: str = "PNG",
    size: Tuple[int, int] = (200, 150),
    color: Tuple[int, int, int] = (40, 90, 180),
) -> bytes:
    """Create valid in-memory image bytes in PNG, JPEG, or WEBP format."""
    img = Image.new("RGB", size, color)
    buf = io.BytesIO()
    img.save(buf, format=fmt)
    return buf.getvalue()


class FakeGeminiClient(GeminiClient):
    """Deterministic mocked GeminiClient tracking call counts without network I/O."""

    def __init__(self) -> None:
        super().__init__(api_key="")
        self.calls: Dict[str, int] = {
            "intake": 0,
            "embed": 0,
            "compare": 0,
            "gen_questions": 0,
            "grade": 0,
        }

    @property
    def is_configured(self) -> bool:
        return True

    async def extract_item_intake(
        self,
        title: str,
        description: str,
        item_type: str,
        image_bytes: Optional[bytes] = None,
        mime_type: Optional[str] = None,
    ) -> IntakeVisionPayload:
        self.calls["intake"] += 1
        lowered = f"{title} {description}".lower()
        category = "electronics" if "airpod" in lowered or "laptop" in lowered else "bottle_tumbler"
        brand = (
            "Apple"
            if "airpod" in lowered
            else ("HydroFlask" if "hydroflask" in lowered else "Generic")
        )
        color = "white" if "white" in lowered else ("navy" if "navy" in lowered else "black")
        return IntakeVisionPayload(
            attributes=ExtractedAttributes(
                category=category,
                brand=brand,
                color=color,
                material="plastic" if category == "electronics" else "stainless steel",
                distinguishing_marks=["scuff on hinge"],
                visible_text="ML",
                summary=f"{color} {brand} {title}",
            ),
        )

    async def embed_text(self, text: str) -> List[float]:
        self.calls["embed"] += 1
        lowered = text.lower()
        return [
            1.0 if "airpod" in lowered or "earbud" in lowered else 0.1,
            1.0 if "white" in lowered else 0.2,
            1.0 if "library" in lowered or "scuff" in lowered else 0.3,
            0.5,
        ]

    async def compare_items_visual_and_attributes(
        self,
        lost_summary: Dict[str, Any],
        found_summary: Dict[str, Any],
        lost_image_path: Optional[str] = None,
        found_image_path: Optional[str] = None,
    ) -> Tuple[float, str]:
        self.calls["compare"] += 1
        return 92.0, "Both reports describe a white Apple earbuds case with matching hinge scuff."

    async def generate_verification_questions(
        self,
        item_title: str,
        item_description: str,
        private_clues: List[str],
    ) -> VerificationQuestionsPayload:
        self.calls["gen_questions"] += 1
        clue_1 = private_clues[0] if len(private_clues) >= 1 else "SECRET_FOX_STICKER"
        clue_2 = private_clues[1] if len(private_clues) >= 2 else "SECRET_ML"
        return VerificationQuestionsPayload(
            questions=[
                GeneratedQuestionItem(
                    prompt="What sticker or private detail is placed inside the item?",
                    expected_answer=clue_1,
                    expected_keywords=[w.lower() for w in clue_1.split() if len(w) >= 2]
                    or ["fox", "sticker"],
                ),
                GeneratedQuestionItem(
                    prompt="What engraved initials or secondary hidden mark appear on the item?",
                    expected_answer=clue_2,
                    expected_keywords=[w.lower() for w in clue_2.split() if len(w) >= 2] or ["ml"],
                ),
                GeneratedQuestionItem(
                    prompt="What brand and color is the charging case?",
                    expected_answer="White Apple",
                    expected_keywords=["white", "apple"],
                ),
            ]
        )

    async def grade_verification_answers(
        self,
        qa_pairs: List[Dict[str, Any]],
    ) -> VerificationGradePayload:
        self.calls["grade"] += 1
        hits = 0
        for pair in qa_pairs:
            ans = str(pair.get("claimant_answer", "")).lower()
            keywords = [str(k).lower() for k in pair.get("expected_keywords", [])]
            if any(k in ans for k in keywords):
                hits += 1
        passed = hits >= 2
        score = round((hits / max(1, len(qa_pairs))) * 100.0, 2)
        return VerificationGradePayload(
            passed=passed,
            score_percent=score,
            feedback="Verified via Gemini reasoning." if passed else "Details did not match.",
        )


class FailingGeminiClient(GeminiClient):
    """Simulates Gemini outage to verify graceful rule-based fallback."""

    def __init__(self) -> None:
        super().__init__(api_key="")

    @property
    def is_configured(self) -> bool:
        return True

    async def extract_item_intake(self, *args: Any, **kwargs: Any) -> IntakeVisionPayload:
        raise GeminiUnavailableError("Simulated Gemini outage")

    async def embed_text(self, text: str) -> List[float]:
        raise GeminiUnavailableError("Simulated Gemini outage")

    async def compare_items_visual_and_attributes(
        self, *args: Any, **kwargs: Any
    ) -> Tuple[float, str]:
        raise GeminiUnavailableError("Simulated Gemini outage")

    async def generate_verification_questions(
        self, *args: Any, **kwargs: Any
    ) -> VerificationQuestionsPayload:
        raise GeminiUnavailableError("Simulated Gemini outage")

    async def grade_verification_answers(
        self, *args: Any, **kwargs: Any
    ) -> VerificationGradePayload:
        raise GeminiUnavailableError("Simulated Gemini outage")


@pytest.fixture
def test_settings(tmp_path: Path) -> Settings:
    return Settings(
        gemini_api_key="",
        use_firestore=False,
        auto_seed_on_startup=False,
        local_upload_dir=str(tmp_path / "uploads"),
        rate_limit_requests=200,
        rate_limit_window_seconds=60,
        match_threshold=60.0,
        max_verification_attempts=3,
    )


@pytest.fixture
def fallback_client(test_settings: Settings) -> TestClient:
    container = build_container(
        settings=test_settings,
        repo_override=InMemoryRepository(),
    )
    app = create_app(settings=test_settings, container_override=container)
    with TestClient(app) as client:
        yield client


@pytest.fixture
def mocked_gemini_client(test_settings: Settings) -> Tuple[TestClient, FakeGeminiClient]:
    fake = FakeGeminiClient()
    container = build_container(
        settings=test_settings,
        gemini_override=fake,
        repo_override=InMemoryRepository(),
    )
    app = create_app(settings=test_settings, container_override=container)
    with TestClient(app) as client:
        yield client, fake

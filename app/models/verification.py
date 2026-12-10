"""Ownership verification models (answers/keywords never sent to clients)."""

from datetime import datetime, timezone
from typing import List, Optional
from uuid import uuid4

from pydantic import BaseModel, Field


class VerificationQuestion(BaseModel):
    """A single ownership challenge question."""

    id: str
    prompt: str


class VerificationQuestionInternal(BaseModel):
    """Internal representation holding the expected answer/keywords privately."""

    id: str
    prompt: str
    expected_answer: str
    expected_keywords: List[str] = Field(default_factory=list)


class VerificationChallengeInternal(BaseModel):
    """Internal verification state for a match (never exposed directly)."""

    id: str = Field(default_factory=lambda: f"ver_{uuid4().hex[:12]}")
    match_id: str
    found_item_id: str
    questions: List[VerificationQuestionInternal] = Field(default_factory=list)
    attempts_used: int = 0
    max_attempts: int = 3
    passed: bool = False
    locked: bool = False
    last_score: Optional[float] = None
    last_feedback: Optional[str] = None
    generation_mode: str = Field(default="fallback")
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    def to_public(self) -> "VerificationPublic":
        """Project to client-safe DTO without expected answers or keywords."""
        return VerificationPublic(
            match_id=self.match_id,
            questions=[VerificationQuestion(id=q.id, prompt=q.prompt) for q in self.questions],
            attempts_used=self.attempts_used,
            max_attempts=self.max_attempts,
            attempts_remaining=max(0, self.max_attempts - self.attempts_used),
            passed=self.passed,
            locked=self.locked,
            last_score=self.last_score,
            last_feedback=self.last_feedback,
        )


class VerificationPublic(BaseModel):
    """Public verification challenge DTO shown to the claimant."""

    match_id: str
    questions: List[VerificationQuestion]
    attempts_used: int
    max_attempts: int
    attempts_remaining: int
    passed: bool
    locked: bool
    last_score: Optional[float] = None
    last_feedback: Optional[str] = None


class VerificationSubmit(BaseModel):
    """Claimant answers submitted for grading."""

    claimant_email: Optional[str] = Field(default=None, max_length=120)
    answers: List[str] = Field(..., min_length=1, max_length=5)


class VerificationResult(BaseModel):
    """Grading outcome returned after verification submission."""

    match_id: str
    passed: bool
    locked: bool
    score_percent: float
    attempts_used: int
    attempts_remaining: int
    feedback: str
    grading_mode: str

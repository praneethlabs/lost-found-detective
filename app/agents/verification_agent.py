"""Verification Agent: generates 3 non-spoiling ownership questions and grades claimant attempts."""

import re
from typing import List, Optional, Set, Tuple

from app.constants import (
    CAMPUS_ZONES,
    DEFAULT_ZONE_KEY,
    MIN_PASS_MATCH_COUNT,
    MIN_PASS_SCORE_PERCENT,
    MIN_SINGLE_CHECK_PASS_SCORE,
)
from app.models.item import ItemInternal, ItemStatus
from app.models.match import MatchRecord
from app.models.verification import (
    VerificationChallengeInternal,
    VerificationQuestionInternal,
    VerificationResult,
    VerificationSubmit,
)
from app.repositories.base import DataRepository
from app.services.gemini_client import GeminiClient, GeminiUnavailableError
from app.services.scoring_service import tokenize, tokens_match, verification_tokens


class VerificationAgent:
    """Single-responsibility agent guarding handover behind private ownership verification."""

    def __init__(
        self,
        repo: DataRepository,
        gemini_client: GeminiClient,
        max_attempts: int = 3,
    ) -> None:
        """Initialize VerificationAgent with repository, Gemini client, and attempt limit."""
        self._repo = repo
        self._gemini = gemini_client
        self._max_attempts = max_attempts

    async def prepare_challenge(
        self, match: MatchRecord, found_item: ItemInternal
    ) -> Tuple[VerificationChallengeInternal, str, str]:
        """Generate and privately store 3 ownership questions without exposing answers in prompts."""
        existing = await self._repo.get_verification_by_match(match.id)
        if existing is not None:
            return existing, existing.generation_mode, "Loaded existing verification challenge."

        private_clues = await self._repo.get_private_clues(found_item.id)
        questions, mode = await self._build_questions(found_item, private_clues)

        challenge = VerificationChallengeInternal(
            match_id=match.id,
            found_item_id=found_item.id,
            questions=questions,
            max_attempts=self._max_attempts,
            generation_mode=mode,
        )
        await self._repo.save_verification(challenge)
        summary = (
            f"Prepared {len(questions)} non-spoiling ownership questions for match {match.id}."
        )
        return challenge, mode, summary

    async def _build_questions(
        self, found_item: ItemInternal, private_clues: List[str]
    ) -> Tuple[List[VerificationQuestionInternal], str]:
        """Generate 3 non-spoiling questions via Gemini with deterministic fallback."""
        if self._gemini.is_configured:
            try:
                payload = await self._gemini.generate_verification_questions(
                    item_title=found_item.title,
                    item_description=found_item.description,
                    private_clues=private_clues,
                )
                questions: List[VerificationQuestionInternal] = []
                for idx, q in enumerate(payload.questions[:3], start=1):
                    safe_prompt = self._sanitize_prompt(q.prompt, q.expected_answer, private_clues)
                    keywords = [k.lower() for k in q.expected_keywords if k.strip()] or tokenize(
                        q.expected_answer
                    )
                    questions.append(
                        VerificationQuestionInternal(
                            id=f"q{idx}",
                            prompt=safe_prompt,
                            expected_answer=q.expected_answer,
                            expected_keywords=keywords,
                        )
                    )
                return questions, "gemini"
            except GeminiUnavailableError:
                pass
        return self._fallback_questions(found_item, private_clues), "fallback"

    async def grade_submission(
        self, match: MatchRecord, submission: VerificationSubmit
    ) -> Tuple[VerificationResult, str, str]:
        """Grade claimant answers, enforce max attempt limit, and unlock recovery only on pass."""
        challenge = await self._load_or_prepare_challenge(match)
        short_circuit = await self._check_terminal_state(match.id, challenge)
        if short_circuit is not None:
            return short_circuit

        padded_answers = [
            submission.answers[i].strip() if i < len(submission.answers) else ""
            for i in range(len(challenge.questions))
        ]
        challenge.attempts_used += 1

        passed, score_percent, feedback, mode = await self._evaluate_answers(
            challenge, padded_answers
        )
        await self._apply_grade_outcome(match, challenge, passed, score_percent, feedback)
        result = self._to_result(match.id, challenge, score_percent, feedback, mode)
        summary = (
            f"Graded attempt {challenge.attempts_used}/{challenge.max_attempts} for match {match.id}: "
            f"score={score_percent:.0f}%, passed={challenge.passed}, locked={challenge.locked}."
        )
        return result, mode, summary

    async def _load_or_prepare_challenge(self, match: MatchRecord) -> VerificationChallengeInternal:
        """Load an existing challenge or generate one from the found item."""
        challenge = await self._repo.get_verification_by_match(match.id)
        if challenge is not None:
            return challenge
        found_item = await self._repo.get_item(match.found_item_id)
        if found_item is None:
            raise ValueError("Associated found item not found.")
        challenge, _, _ = await self.prepare_challenge(match, found_item)
        return challenge

    async def _check_terminal_state(
        self, match_id: str, challenge: VerificationChallengeInternal
    ) -> Optional[Tuple[VerificationResult, str, str]]:
        """Return an immediate result if the challenge has already passed or is locked."""
        if challenge.passed:
            res = self._to_result(
                match_id,
                challenge,
                challenge.last_score or 100.0,
                "Ownership has already been verified for this match.",
                challenge.generation_mode,
            )
            return res, "system", "Verification already passed."

        if challenge.locked or challenge.attempts_used >= challenge.max_attempts:
            challenge.locked = True
            await self._repo.save_verification(challenge)
            res = self._to_result(
                match_id,
                challenge,
                challenge.last_score or 0.0,
                "Maximum verification attempts reached. This claim is locked to protect the item.",
                "system",
            )
            return res, "system", f"Blocked verification attempt on locked match {match_id}."
        return None

    async def _evaluate_answers(
        self, challenge: VerificationChallengeInternal, padded_answers: List[str]
    ) -> Tuple[bool, float, str, str]:
        """Evaluate claimant answers via Gemini reasoning with rule-based fallback."""
        if self._gemini.is_configured:
            try:
                qa_pairs = [
                    {
                        "question": q.prompt,
                        "expected_answer": q.expected_answer,
                        "expected_keywords": q.expected_keywords,
                        "claimant_answer": ans,
                    }
                    for q, ans in zip(challenge.questions, padded_answers)
                ]
                grade = await self._gemini.grade_verification_answers(qa_pairs)
                return grade.passed, round(grade.score_percent, 2), grade.feedback, "gemini"
            except GeminiUnavailableError:
                pass

        private_clues = await self._repo.get_private_clues(challenge.found_item_id)
        passed, score_percent, feedback = self._rule_based_grade(
            challenge.questions, padded_answers, private_clues
        )
        return passed, score_percent, feedback, "fallback"

    async def _apply_grade_outcome(
        self,
        match: MatchRecord,
        challenge: VerificationChallengeInternal,
        passed: bool,
        score_percent: float,
        feedback: str,
    ) -> None:
        """Persist updated attempt counts, lock state, and lifecycle statuses."""
        challenge.last_score = score_percent
        challenge.last_feedback = feedback
        if passed:
            challenge.passed = True
            target_status = ItemStatus.VERIFIED
        else:
            if challenge.attempts_used >= challenge.max_attempts:
                challenge.locked = True
                challenge.last_feedback = (
                    f"{feedback} Maximum attempts reached; verification is now locked."
                )
            target_status = ItemStatus.VERIFYING

        await self._repo.update_match_status(match.id, target_status)
        await self._repo.update_item_status(match.lost_item_id, target_status)
        await self._repo.update_item_status(match.found_item_id, target_status)
        await self._repo.save_verification(challenge)

    @staticmethod
    def _to_result(
        match_id: str,
        challenge: VerificationChallengeInternal,
        score_percent: float,
        feedback: str,
        mode: str,
    ) -> VerificationResult:
        """Construct a client-safe VerificationResult DTO."""
        return VerificationResult(
            match_id=match_id,
            passed=challenge.passed,
            locked=challenge.locked,
            score_percent=score_percent,
            attempts_used=challenge.attempts_used,
            attempts_remaining=max(0, challenge.max_attempts - challenge.attempts_used),
            feedback=challenge.last_feedback or feedback,
            grading_mode=mode,
        )

    def _fallback_questions(
        self, found_item: ItemInternal, private_clues: List[str]
    ) -> List[VerificationQuestionInternal]:
        """Generate 3 safe, non-spoiling questions directly from private clues & public attributes."""
        attr_fallback = (
            found_item.attributes.visible_text
            or ", ".join(found_item.attributes.distinguishing_marks)
            or found_item.attributes.brand
            or found_item.title
        )
        detail_1 = private_clues[0] if len(private_clues) >= 1 else attr_fallback
        detail_2 = private_clues[1] if len(private_clues) >= 2 else attr_fallback
        zone_meta = CAMPUS_ZONES.get(found_item.campus_zone, CAMPUS_ZONES[DEFAULT_ZONE_KEY])
        detail_3_parts = [
            p
            for p in (
                found_item.attributes.brand,
                found_item.attributes.color,
                found_item.attributes.material,
                found_item.attributes.category.replace("_", " "),
                str(zone_meta.get("label", found_item.campus_zone)),
                found_item.title,
            )
            if p
        ]
        detail_3 = " ".join(detail_3_parts)

        return [
            VerificationQuestionInternal(
                id="q1",
                prompt="Describe the primary private distinguishing detail (sticker, engraving, mark, or hidden feature) on your item.",
                expected_answer=detail_1,
                expected_keywords=sorted(verification_tokens(detail_1)),
            ),
            VerificationQuestionInternal(
                id="q2",
                prompt="Mention any secondary clue, initials, visible text, accessory, or contents inside your item.",
                expected_answer=detail_2,
                expected_keywords=sorted(verification_tokens(detail_2)),
            ),
            VerificationQuestionInternal(
                id="q3",
                prompt="Confirm the item's brand, color, material, or campus zone where it was lost.",
                expected_answer=detail_3,
                expected_keywords=sorted(verification_tokens(detail_3)),
            ),
        ]

    def _sanitize_prompt(self, prompt: str, expected_answer: str, private_clues: List[str]) -> str:
        """Defense-in-depth guard ensuring secret tokens are never leaked inside a prompt."""
        sanitized = prompt.strip()
        secret_tokens = set(tokenize(expected_answer))
        for clue in private_clues:
            secret_tokens.update(tokenize(clue))
        for tok in secret_tokens:
            if len(tok) >= 3:
                sanitized = re.sub(
                    rf"\b{re.escape(tok)}\b", "[detail]", sanitized, flags=re.IGNORECASE
                )
        return sanitized

    def _score_single_answer(
        self, answer: str, expected_text: str, expected_keywords: List[str]
    ) -> float:
        """Score a single claimant answer (0-100) using stem-normalized and fuzzy matching."""
        ans_tokens = verification_tokens(answer)
        exp_tokens = verification_tokens(expected_text) | {
            t for kw in expected_keywords for t in verification_tokens(kw)
        }
        if not ans_tokens or not exp_tokens:
            return 0.0
        overlap = tokens_match(ans_tokens, exp_tokens)
        if overlap == 0:
            return 0.0
        denominator = max(1, min(len(exp_tokens), 2))
        return min(100.0, (overlap / denominator) * 100.0)

    def _rule_based_grade(
        self,
        questions: List[VerificationQuestionInternal],
        answers: List[str],
        private_clues: Optional[List[str]] = None,
    ) -> Tuple[bool, float, str]:
        """Grade claimant answers with stem/typo tolerance and order-independent clue matching."""
        if not questions:
            return False, 0.0, "No verification questions configured."

        clues = [c for c in (private_clues or []) if c.strip()]
        question_scores: List[float] = []
        matched_count = 0
        matched_private = 0
        used_indices: Set[int] = set()

        for idx, (q, ans) in enumerate(zip(questions, answers)):
            q_score = self._score_single_answer(ans, q.expected_answer, q.expected_keywords)
            if clues and idx < 2:
                q_score, clue_hit = self._match_against_clue_pool(
                    ans, q_score, clues, used_indices, is_first=(idx == 0)
                )
                matched_private += clue_hit
            if q_score >= MIN_SINGLE_CHECK_PASS_SCORE:
                matched_count += 1
            question_scores.append(q_score)

        avg_score = round(sum(question_scores) / len(questions), 2)
        has_private = (not clues) or (matched_private >= 1)
        passed = has_private and (
            matched_count >= MIN_PASS_MATCH_COUNT or avg_score >= MIN_PASS_SCORE_PERCENT
        )
        return (
            passed,
            avg_score,
            self._format_grade_feedback(
                passed, matched_count, len(questions), avg_score, clues, matched_private
            ),
        )

    def _match_against_clue_pool(
        self,
        answer: str,
        base_score: float,
        clues: List[str],
        used_indices: Set[int],
        is_first: bool,
    ) -> Tuple[float, int]:
        """Check answer against unused private clues for order-independent verification."""
        best_idx = -1
        best_score = 0.0
        for c_idx, clue_text in enumerate(clues):
            if c_idx in used_indices:
                continue
            score = self._score_single_answer(answer, clue_text, [])
            if score > best_score:
                best_score = score
                best_idx = c_idx
        if best_score >= MIN_SINGLE_CHECK_PASS_SCORE and best_idx >= 0:
            used_indices.add(best_idx)
            return max(base_score, best_score), 1
        if base_score >= MIN_SINGLE_CHECK_PASS_SCORE and len(clues) == 1 and is_first:
            return base_score, 1
        return base_score, 0

    @staticmethod
    def _format_grade_feedback(
        passed: bool,
        matched_count: int,
        total_questions: int,
        avg_score: float,
        clues: List[str],
        matched_private: int,
    ) -> str:
        """Build a concise user-facing verification feedback message."""
        if passed:
            return (
                f"Ownership verified ({matched_count}/{total_questions} checks matched, "
                f"confidence {avg_score:.0f}%). Handover step unlocked."
            )
        if clues and matched_private == 0:
            return "Verification unsuccessful: your answers did not match the finder's private verification clues."
        return (
            f"Verification unsuccessful ({matched_count}/{total_questions} checks matched, "
            f"confidence {avg_score:.0f}%). Please provide more specific identifying details."
        )

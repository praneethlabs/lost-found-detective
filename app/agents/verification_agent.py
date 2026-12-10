"""Verification Agent: generates 3 non-spoiling ownership questions and grades claimant attempts."""

import re
from typing import List, Tuple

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
from app.services.scoring_service import tokenize


class VerificationAgent:
    """Single-responsibility agent guarding handover behind private ownership verification."""

    def __init__(
        self,
        repo: DataRepository,
        gemini_client: GeminiClient,
        max_attempts: int = 3,
    ) -> None:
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

        questions: List[VerificationQuestionInternal] = []
        mode = "fallback"
        private_clues = await self._repo.get_private_clues(found_item.id)

        if self._gemini.is_configured:
            try:
                payload = await self._gemini.generate_verification_questions(
                    item_title=found_item.title,
                    item_description=found_item.description,
                    private_clues=private_clues,
                )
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
                mode = "gemini"
            except GeminiUnavailableError:
                questions = self._fallback_questions(found_item, private_clues)
        else:
            questions = self._fallback_questions(found_item, private_clues)

        challenge = VerificationChallengeInternal(
            match_id=match.id,
            found_item_id=found_item.id,
            questions=questions,
            max_attempts=self._max_attempts,
            generation_mode=mode,
        )
        await self._repo.save_verification(challenge)
        summary = f"Prepared {len(questions)} non-spoiling ownership questions for match {match.id}."
        return challenge, mode, summary

    async def grade_submission(
        self, match: MatchRecord, submission: VerificationSubmit
    ) -> Tuple[VerificationResult, str, str]:
        """Grade claimant answers, enforce max attempt limit, and unlock recovery only on pass."""
        challenge = await self._repo.get_verification_by_match(match.id)
        if challenge is None:
            found_item = await self._repo.get_item(match.found_item_id)
            if found_item is None:
                raise ValueError("Associated found item not found.")
            challenge, _, _ = await self.prepare_challenge(match, found_item)

        if challenge.passed:
            result = VerificationResult(
                match_id=match.id,
                passed=True,
                locked=False,
                score_percent=challenge.last_score or 100.0,
                attempts_used=challenge.attempts_used,
                attempts_remaining=max(0, challenge.max_attempts - challenge.attempts_used),
                feedback="Ownership has already been verified for this match.",
                grading_mode=challenge.generation_mode,
            )
            return result, "system", "Verification already passed."

        if challenge.locked or challenge.attempts_used >= challenge.max_attempts:
            challenge.locked = True
            await self._repo.save_verification(challenge)
            result = VerificationResult(
                match_id=match.id,
                passed=False,
                locked=True,
                score_percent=challenge.last_score or 0.0,
                attempts_used=challenge.attempts_used,
                attempts_remaining=0,
                feedback="Maximum verification attempts reached. This claim is locked to protect the item.",
                grading_mode="system",
            )
            return result, "system", f"Blocked verification attempt on locked match {match.id}."

        padded_answers = [
            submission.answers[i].strip() if i < len(submission.answers) else ""
            for i in range(len(challenge.questions))
        ]
        challenge.attempts_used += 1

        mode = "fallback"
        passed = False
        score_percent = 0.0
        feedback = ""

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
                passed = grade.passed
                score_percent = round(grade.score_percent, 2)
                feedback = grade.feedback
                mode = "gemini"
            except GeminiUnavailableError:
                passed, score_percent, feedback = self._rule_based_grade(
                    challenge.questions, padded_answers
                )
        else:
            passed, score_percent, feedback = self._rule_based_grade(
                challenge.questions, padded_answers
            )

        challenge.last_score = score_percent
        challenge.last_feedback = feedback
        if passed:
            challenge.passed = True
            await self._repo.update_match_status(match.id, ItemStatus.VERIFIED)
            await self._repo.update_item_status(match.lost_item_id, ItemStatus.VERIFIED)
            await self._repo.update_item_status(match.found_item_id, ItemStatus.VERIFIED)
        else:
            if challenge.attempts_used >= challenge.max_attempts:
                challenge.locked = True
                feedback += " Maximum attempts reached; verification is now locked."
                challenge.last_feedback = feedback
            await self._repo.update_match_status(match.id, ItemStatus.VERIFYING)
            await self._repo.update_item_status(match.lost_item_id, ItemStatus.VERIFYING)
            await self._repo.update_item_status(match.found_item_id, ItemStatus.VERIFYING)

        await self._repo.save_verification(challenge)
        result = VerificationResult(
            match_id=match.id,
            passed=challenge.passed,
            locked=challenge.locked,
            score_percent=score_percent,
            attempts_used=challenge.attempts_used,
            attempts_remaining=max(0, challenge.max_attempts - challenge.attempts_used),
            feedback=feedback,
            grading_mode=mode,
        )
        summary = (
            f"Graded attempt {challenge.attempts_used}/{challenge.max_attempts} for match {match.id}: "
            f"score={score_percent:.0f}%, passed={challenge.passed}, locked={challenge.locked}."
        )
        return result, mode, summary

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
        detail_3_parts = [
            p
            for p in (
                found_item.attributes.brand,
                found_item.attributes.color,
                found_item.attributes.material,
            )
            if p
        ]
        detail_3 = " ".join(detail_3_parts) if detail_3_parts else found_item.title

        return [
            VerificationQuestionInternal(
                id="q1",
                prompt="Describe the primary distinguishing private detail (sticker, engraving, mark, or hidden feature) on your item.",
                expected_answer=detail_1,
                expected_keywords=tokenize(detail_1),
            ),
            VerificationQuestionInternal(
                id="q2",
                prompt="Mention any secondary clue, initials, visible text, accessory, or contents inside your item.",
                expected_answer=detail_2,
                expected_keywords=tokenize(detail_2),
            ),
            VerificationQuestionInternal(
                id="q3",
                prompt="Confirm the exact brand, color, or material of the item you lost.",
                expected_answer=detail_3,
                expected_keywords=tokenize(detail_3),
            ),
        ]

    def _sanitize_prompt(
        self, prompt: str, expected_answer: str, private_clues: List[str]
    ) -> str:
        """Defense-in-depth guard to ensure secret tokens are never leaked inside a question prompt."""
        sanitized = prompt.strip()
        secret_tokens = set(tokenize(expected_answer))
        for clue in private_clues:
            secret_tokens.update(tokenize(clue))
        for tok in secret_tokens:
            if len(tok) >= 3:
                sanitized = re.sub(rf"\b{re.escape(tok)}\b", "[detail]", sanitized, flags=re.IGNORECASE)
        return sanitized

    def _rule_based_grade(
        self,
        questions: List[VerificationQuestionInternal],
        answers: List[str],
    ) -> Tuple[bool, float, str]:
        """Deterministic fallback grading checking keyword/token overlap across the 3 questions."""
        if not questions:
            return False, 0.0, "No verification questions configured."

        question_scores: List[float] = []
        matched_count = 0

        for q, ans in zip(questions, answers):
            ans_tokens = set(tokenize(ans))
            exp_tokens = set(q.expected_keywords) or set(tokenize(q.expected_answer))
            if not ans_tokens or not exp_tokens:
                question_scores.append(0.0)
                continue

            overlap = len(ans_tokens & exp_tokens)
            # Match if at least one meaningful secret keyword matches or >= 40% of expected tokens appear
            ratio = overlap / max(1, min(len(exp_tokens), 3))
            q_score = min(100.0, ratio * 100.0)
            if overlap >= 1 and q_score >= 33.0:
                matched_count += 1
            question_scores.append(q_score)

        avg_score = round(sum(question_scores) / len(questions), 2)
        passed = matched_count >= 2 or avg_score >= 60.0
        if passed:
            feedback = (
                f"Ownership verified ({matched_count}/{len(questions)} checks matched, "
                f"confidence {avg_score:.0f}%). Handover step unlocked."
            )
        else:
            feedback = (
                f"Verification unsuccessful ({matched_count}/{len(questions)} checks matched, "
                f"confidence {avg_score:.0f}%). Please provide more specific identifying details."
            )
        return passed, avg_score, feedback

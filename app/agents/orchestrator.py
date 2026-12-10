"""Orchestrator coordinating all 5 autonomous agents and emitting Cloud Logging entries."""

import logging
from typing import Dict, Optional

from app.agents.intake_agent import IntakeAgent
from app.agents.matching_agent import MatchingAgent
from app.agents.notification_agent import NotificationAgent
from app.agents.recovery_agent import RecoveryCoordinatorAgent
from app.agents.verification_agent import VerificationAgent
from app.models.agent_log import AgentLogEntry, AgentName
from app.models.item import ItemCreate, ItemInternal, ItemType
from app.models.match import MatchRecord
from app.models.recovery import RecoveryPlan, RecoveryStatusUpdate
from app.models.verification import VerificationResult, VerificationSubmit
from app.repositories.base import DataRepository
from app.services.logging_service import log_agent_event

logger = logging.getLogger(__name__)


class AgentOrchestrator:
    """Coordinates Intake -> Matching -> Verification -> Notification -> Recovery with audit logging."""

    def __init__(
        self,
        repo: DataRepository,
        intake_agent: IntakeAgent,
        matching_agent: MatchingAgent,
        verification_agent: VerificationAgent,
        notification_agent: NotificationAgent,
        recovery_agent: RecoveryCoordinatorAgent,
    ) -> None:
        """Bind repository and all five specialized worker agents."""
        self._repo = repo
        self.intake = intake_agent
        self.matching = matching_agent
        self.verification = verification_agent
        self.notification = notification_agent
        self.recovery = recovery_agent

    async def _log(
        self,
        agent: AgentName,
        action: str,
        summary: str,
        mode: str = "system",
        item_id: Optional[str] = None,
        match_id: Optional[str] = None,
        metadata: Optional[Dict[str, object]] = None,
    ) -> None:
        """Persist an AgentLogEntry and emit a structured Cloud Logging JSON line."""
        entry = AgentLogEntry(
            agent=agent,
            action=action,
            summary=summary,
            mode=mode,
            item_id=item_id,
            match_id=match_id,
            metadata=metadata or {},
        )
        await self._repo.save_log(entry)
        log_agent_event(
            logger=logger,
            agent=agent.value,
            action=action,
            summary=summary,
            mode=mode,
            item_id=item_id,
            match_id=match_id,
        )

    async def submit_report(
        self,
        payload: ItemCreate,
        image_bytes: Optional[bytes] = None,
        declared_content_type: Optional[str] = None,
    ) -> Dict[str, object]:
        """Run Intake -> Matching -> Verification prep -> Notifications for a new report."""
        item, private_clues, intake_mode, intake_summary = await self.intake.process_report(
            payload=payload,
            image_bytes=image_bytes,
            declared_content_type=declared_content_type,
        )
        await self._repo.save_item(item)
        if private_clues:
            await self._repo.save_private_clues(item.id, private_clues)

        await self._log(
            AgentName.ORCHESTRATOR,
            "workflow_started",
            f"Started autonomous pipeline for {item.item_type.value} report '{item.title}'.",
            item_id=item.id,
        )
        await self._log(
            AgentName.INTAKE,
            "extract_attributes",
            intake_summary,
            mode=intake_mode,
            item_id=item.id,
        )

        matches, match_mode, match_summary = await self.matching.match_item(item)
        await self._log(
            AgentName.MATCHING,
            "evaluate_candidates",
            match_summary,
            mode=match_mode,
            item_id=item.id,
        )

        for match in matches:
            await self._prepare_match_handoff(item, match)

        refreshed = await self._repo.get_item(item.id) or item
        return {"item": refreshed, "matches": matches}

    async def _prepare_match_handoff(self, trigger_item: ItemInternal, match: MatchRecord) -> None:
        """Prepare ownership verification questions and notify both parties for a new match."""
        lost_item = (
            trigger_item
            if trigger_item.item_type == ItemType.LOST
            else await self._repo.get_item(match.lost_item_id)
        )
        found_item = (
            trigger_item
            if trigger_item.item_type == ItemType.FOUND
            else await self._repo.get_item(match.found_item_id)
        )
        if not lost_item or not found_item:
            return

        _, ver_mode, ver_summary = await self.verification.prepare_challenge(match, found_item)
        await self._log(
            AgentName.VERIFICATION,
            "generate_questions",
            ver_summary,
            mode=ver_mode,
            item_id=found_item.id,
            match_id=match.id,
        )
        notifs = await self.notification.notify_match_created(match, lost_item, found_item)
        await self._log(
            AgentName.NOTIFICATION,
            "notify_match",
            f"Dispatched {len(notifs)} in-app + email match notifications to owner and finder.",
            match_id=match.id,
        )

    async def verify_match(
        self, match_id: str, submission: VerificationSubmit
    ) -> Dict[str, object]:
        """Grade claimant answers; if passed, notify and trigger Recovery Coordinator."""
        match = await self._repo.get_match(match_id)
        if match is None:
            raise ValueError("Match not found.")

        lost_item = await self._repo.get_item(match.lost_item_id)
        found_item = await self._repo.get_item(match.found_item_id)
        if not lost_item or not found_item:
            raise ValueError("Match items could not be located.")

        result, ver_mode, ver_summary = await self.verification.grade_submission(match, submission)
        await self._log(
            AgentName.VERIFICATION, "grade_answers", ver_summary, mode=ver_mode, match_id=match.id
        )
        await self._notify_verification(match, lost_item, found_item, result)

        recovery_plan: Optional[RecoveryPlan] = None
        if result.passed:
            recovery_plan = await self._schedule_and_notify_recovery(match, lost_item, found_item)

        return {"result": result, "recovery_plan": recovery_plan}

    async def _notify_verification(
        self,
        match: MatchRecord,
        lost_item: ItemInternal,
        found_item: ItemInternal,
        result: VerificationResult,
    ) -> None:
        """Notify both users of verification pass/fail outcome."""
        await self.notification.notify_verification_outcome(
            match=match,
            lost_item=lost_item,
            found_item=found_item,
            passed=result.passed,
            locked=result.locked,
        )
        await self._log(
            AgentName.NOTIFICATION,
            "notify_verification",
            f"Notified parties of verification outcome (passed={result.passed}, locked={result.locked}).",
            match_id=match.id,
        )

    async def _schedule_and_notify_recovery(
        self, match: MatchRecord, lost_item: ItemInternal, found_item: ItemInternal
    ) -> RecoveryPlan:
        """Schedule campus pickup via Recovery Coordinator and notify both parties."""
        plan, rec_summary = await self.recovery.propose_recovery(
            match=match, lost_item=lost_item, found_item=found_item
        )
        await self._log(AgentName.RECOVERY, "propose_recovery", rec_summary, match_id=match.id)
        await self.notification.notify_recovery_scheduled(
            plan=plan, lost_item=lost_item, found_item=found_item
        )
        await self._log(
            AgentName.NOTIFICATION,
            "notify_recovery",
            "Sent pickup point, time slot, and handover code to owner and finder.",
            match_id=match.id,
        )
        return plan

    async def update_recovery(self, match_id: str, update: RecoveryStatusUpdate) -> RecoveryPlan:
        """Advance recovery lifecycle to handed_over or closed."""
        plan, rec_summary = await self.recovery.advance_status(
            match_id=match_id, action=update.action
        )
        await self._log(
            AgentName.RECOVERY, f"recovery_{update.action}", rec_summary, match_id=match_id
        )

        if update.action == "close":
            lost_item = await self._repo.get_item(plan.lost_item_id)
            found_item = await self._repo.get_item(plan.found_item_id)
            if lost_item and found_item:
                await self.notification.notify_recovery_closed(plan, lost_item, found_item)
                await self._log(
                    AgentName.NOTIFICATION,
                    "notify_closed",
                    "Notified owner and finder that both reports are closed.",
                    match_id=match_id,
                )
        return plan

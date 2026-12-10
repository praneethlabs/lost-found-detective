"""Orchestrator coordinating all 5 autonomous agents and recording the Agent Activity Log."""

from typing import Dict, Optional

from app.agents.intake_agent import IntakeAgent
from app.agents.matching_agent import MatchingAgent
from app.agents.notification_agent import NotificationAgent
from app.agents.recovery_agent import RecoveryCoordinatorAgent
from app.agents.verification_agent import VerificationAgent
from app.models.agent_log import AgentLogEntry, AgentName
from app.models.item import ItemCreate, ItemType
from app.models.recovery import RecoveryPlan, RecoveryStatusUpdate
from app.models.verification import VerificationSubmit
from app.repositories.base import DataRepository


class AgentOrchestrator:
    """Coordinates Intake -> Matching -> Verification -> Notification -> Recovery with full audit logging."""

    def __init__(
        self,
        repo: DataRepository,
        intake_agent: IntakeAgent,
        matching_agent: MatchingAgent,
        verification_agent: VerificationAgent,
        notification_agent: NotificationAgent,
        recovery_agent: RecoveryCoordinatorAgent,
    ) -> None:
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
        await self._repo.save_log(
            AgentLogEntry(
                agent=agent,
                action=action,
                summary=summary,
                mode=mode,
                item_id=item_id,
                match_id=match_id,
                metadata=metadata or {},
            )
        )

    async def submit_report(
        self,
        payload: ItemCreate,
        image_bytes: Optional[bytes] = None,
        declared_content_type: Optional[str] = None,
    ) -> Dict[str, object]:
        """Run Intake -> Matching -> Verification prep -> Notifications for a new lost or found report."""
        item, private_clues, intake_mode, intake_summary = await self.intake.process_report(
            payload=payload,
            image_bytes=image_bytes,
            declared_content_type=declared_content_type,
        )
        await self._repo.save_item(item)
        if private_clues:
            await self._repo.save_private_clues(item.id, private_clues)
        await self._log(
            agent=AgentName.ORCHESTRATOR,
            action="workflow_started",
            summary=f"Started autonomous pipeline for {item.item_type.value} report '{item.title}'.",
            item_id=item.id,
        )
        await self._log(
            agent=AgentName.INTAKE,
            action="extract_attributes",
            summary=intake_summary,
            mode=intake_mode,
            item_id=item.id,
        )

        matches, match_mode, match_summary = await self.matching.match_item(item)
        await self._log(
            agent=AgentName.MATCHING,
            action="evaluate_candidates",
            summary=match_summary,
            mode=match_mode,
            item_id=item.id,
        )

        for match in matches:
            lost_item = (
                item if item.item_type == ItemType.LOST else await self._repo.get_item(match.lost_item_id)
            )
            found_item = (
                item if item.item_type == ItemType.FOUND else await self._repo.get_item(match.found_item_id)
            )
            if not lost_item or not found_item:
                continue

            _, ver_mode, ver_summary = await self.verification.prepare_challenge(match, found_item)
            await self._log(
                agent=AgentName.VERIFICATION,
                action="generate_questions",
                summary=ver_summary,
                mode=ver_mode,
                item_id=found_item.id,
                match_id=match.id,
            )

            notifs = await self.notification.notify_match_created(match, lost_item, found_item)
            await self._log(
                agent=AgentName.NOTIFICATION,
                action="notify_match",
                summary=f"Dispatched {len(notifs)} in-app + email match notifications to owner and finder.",
                mode="system",
                match_id=match.id,
            )

        refreshed = await self._repo.get_item(item.id) or item
        return {
            "item": refreshed,
            "matches": matches,
        }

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
            agent=AgentName.VERIFICATION,
            action="grade_answers",
            summary=ver_summary,
            mode=ver_mode,
            match_id=match.id,
        )

        await self.notification.notify_verification_outcome(
            match=match,
            lost_item=lost_item,
            found_item=found_item,
            passed=result.passed,
            locked=result.locked,
        )
        await self._log(
            agent=AgentName.NOTIFICATION,
            action="notify_verification",
            summary=f"Notified parties of verification outcome (passed={result.passed}, locked={result.locked}).",
            match_id=match.id,
        )

        recovery_plan: Optional[RecoveryPlan] = None
        if result.passed:
            recovery_plan, rec_summary = await self.recovery.propose_recovery(
                match=match,
                lost_item=lost_item,
                found_item=found_item,
            )
            await self._log(
                agent=AgentName.RECOVERY,
                action="propose_recovery",
                summary=rec_summary,
                match_id=match.id,
            )
            await self.notification.notify_recovery_scheduled(
                plan=recovery_plan,
                lost_item=lost_item,
                found_item=found_item,
            )
            await self._log(
                agent=AgentName.NOTIFICATION,
                action="notify_recovery",
                summary="Sent pickup point, time slot, and handover code to owner and finder.",
                match_id=match.id,
            )

        return {
            "result": result,
            "recovery_plan": recovery_plan,
        }

    async def update_recovery(
        self, match_id: str, update: RecoveryStatusUpdate
    ) -> RecoveryPlan:
        """Advance recovery lifecycle to handed_over or closed."""
        plan, rec_summary = await self.recovery.advance_status(match_id=match_id, action=update.action)
        await self._log(
            agent=AgentName.RECOVERY,
            action=f"recovery_{update.action}",
            summary=rec_summary,
            match_id=match_id,
        )

        if update.action == "close":
            lost_item = await self._repo.get_item(plan.lost_item_id)
            found_item = await self._repo.get_item(plan.found_item_id)
            if lost_item and found_item:
                await self.notification.notify_recovery_closed(plan, lost_item, found_item)
                await self._log(
                    agent=AgentName.NOTIFICATION,
                    action="notify_closed",
                    summary="Notified owner and finder that both reports are closed.",
                    match_id=match_id,
                )
        return plan

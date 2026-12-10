"""Notification Agent: dispatches in-app notifications and pluggable email alerts."""

from typing import List

from app.models.item import ItemInternal
from app.models.match import MatchRecord
from app.models.notification import NotificationRecord, NotificationType
from app.models.recovery import RecoveryPlan
from app.repositories.base import DataRepository
from app.services.email_service import EmailNotifier


class NotificationAgent:
    """Single-responsibility agent notifying both owner and finder across workflow milestones."""

    def __init__(self, repo: DataRepository, email_notifier: EmailNotifier) -> None:
        """Initialize NotificationAgent with repository and pluggable EmailNotifier."""
        self._repo = repo
        self._email = email_notifier

    async def notify_match_created(
        self,
        match: MatchRecord,
        lost_item: ItemInternal,
        found_item: ItemInternal,
    ) -> List[NotificationRecord]:
        """Notify both owner and finder when a candidate match exceeds the confidence threshold."""
        score = f"{match.confidence_score:.0f}%"
        owner_msg = (
            f"A found item ('{found_item.title}') matched your lost report '{lost_item.title}' "
            f"with {score} confidence. Complete ownership verification to unlock pickup."
        )
        finder_msg = (
            f"Your found submission ('{found_item.title}') matched a lost report ('{lost_item.title}') "
            f"at {score} confidence. The claimant is being verified."
        )
        return await self._notify_pair(
            lost_item=lost_item,
            found_item=found_item,
            match_id=match.id,
            ntype=NotificationType.MATCH_FOUND,
            owner_title=f"Potential match found ({score})",
            owner_msg=owner_msg,
            finder_title=f"Match detected for found item ({score})",
            finder_msg=finder_msg,
        )

    async def notify_verification_outcome(
        self,
        match: MatchRecord,
        lost_item: ItemInternal,
        found_item: ItemInternal,
        passed: bool,
        locked: bool,
    ) -> List[NotificationRecord]:
        """Notify owner and finder after ownership quiz grading."""
        if passed:
            return await self._notify_pair(
                lost_item=lost_item,
                found_item=found_item,
                match_id=match.id,
                ntype=NotificationType.VERIFICATION_PASSED,
                owner_title="Ownership verified",
                owner_msg=f"Your ownership of '{lost_item.title}' is verified. Pickup details are ready.",
                finder_title="Claimant passed ownership verification",
                finder_msg=f"The owner of '{found_item.title}' passed verification. Recovery coordination has started.",
            )
        status_note = (
            "Claim is now locked after max attempts." if locked else "Additional attempts remain."
        )
        failed_notif = await self._dispatch(
            recipient_email=lost_item.reporter_email,
            role="owner",
            ntype=NotificationType.VERIFICATION_FAILED,
            title="Verification attempt unsuccessful",
            message=f"Verification failed for '{lost_item.title}'. {status_note}",
            match_id=match.id,
            item_id=lost_item.id,
        )
        return [failed_notif]

    async def notify_recovery_scheduled(
        self,
        plan: RecoveryPlan,
        lost_item: ItemInternal,
        found_item: ItemInternal,
    ) -> List[NotificationRecord]:
        """Notify owner and finder with proposed pickup location, slot, and handover code."""
        msg = (
            f"Pickup scheduled at {plan.pickup_point} ({plan.pickup_slot}). "
            f"Handover code: {plan.handover_code}."
        )
        return await self._notify_pair(
            lost_item=lost_item,
            found_item=found_item,
            match_id=plan.match_id,
            ntype=NotificationType.RECOVERY_SCHEDULED,
            owner_title="Pickup point & slot proposed",
            owner_msg=msg,
            finder_title="Handover point & slot proposed",
            finder_msg=msg,
        )

    async def notify_recovery_closed(
        self,
        plan: RecoveryPlan,
        lost_item: ItemInternal,
        found_item: ItemInternal,
    ) -> List[NotificationRecord]:
        """Notify both users when handover completes and both reports are closed."""
        msg = (
            f"Recovery completed for '{lost_item.title}' at {plan.pickup_point}. "
            "Both lost and found reports are now closed."
        )
        return await self._notify_pair(
            lost_item=lost_item,
            found_item=found_item,
            match_id=plan.match_id,
            ntype=NotificationType.ITEM_CLOSED,
            owner_title="Item recovered & report closed",
            owner_msg=msg,
            finder_title="Handover complete & report closed",
            finder_msg=msg,
        )

    async def _notify_pair(
        self,
        lost_item: ItemInternal,
        found_item: ItemInternal,
        match_id: str,
        ntype: NotificationType,
        owner_title: str,
        owner_msg: str,
        finder_title: str,
        finder_msg: str,
    ) -> List[NotificationRecord]:
        """Dispatch symmetric notifications to both the lost-item owner and finder."""
        owner_n = await self._dispatch(
            recipient_email=lost_item.reporter_email,
            role="owner",
            ntype=ntype,
            title=owner_title,
            message=owner_msg,
            match_id=match_id,
            item_id=lost_item.id,
        )
        finder_n = await self._dispatch(
            recipient_email=found_item.reporter_email,
            role="finder",
            ntype=ntype,
            title=finder_title,
            message=finder_msg,
            match_id=match_id,
            item_id=found_item.id,
        )
        return [owner_n, finder_n]

    async def _dispatch(
        self,
        recipient_email: str,
        role: str,
        ntype: NotificationType,
        title: str,
        message: str,
        match_id: str,
        item_id: str,
    ) -> NotificationRecord:
        """Send email via EmailNotifier and persist in-app NotificationRecord."""
        email_ok = await self._email.send_email(
            recipient=recipient_email,
            subject=f"[Lost & Found Detective] {title}",
            body=message,
        )
        record = NotificationRecord(
            recipient_email=recipient_email,
            recipient_role=role,
            notification_type=ntype,
            title=title,
            message=message,
            match_id=match_id,
            item_id=item_id,
            email_dispatched=email_ok,
        )
        await self._repo.save_notification(record)
        return record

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
        self._repo = repo
        self._email = email_notifier

    async def notify_match_created(
        self,
        match: MatchRecord,
        lost_item: ItemInternal,
        found_item: ItemInternal,
    ) -> List[NotificationRecord]:
        """Notify both owner and finder when a candidate match exceeds the confidence threshold."""
        notifications: List[NotificationRecord] = []

        owner_msg = (
            f"A found item ('{found_item.title}') matched your lost report '{lost_item.title}' "
            f"with {match.confidence_score:.0f}% confidence. Complete ownership verification to unlock pickup."
        )
        finder_msg = (
            f"Your found submission ('{found_item.title}') matched a lost report ('{lost_item.title}') "
            f"at {match.confidence_score:.0f}% confidence. The claimant is being verified."
        )

        owner_notif = await self._dispatch(
            recipient_email=lost_item.reporter_email,
            role="owner",
            ntype=NotificationType.MATCH_FOUND,
            title=f"Potential match found ({match.confidence_score:.0f}%)",
            message=owner_msg,
            match_id=match.id,
            item_id=lost_item.id,
        )
        finder_notif = await self._dispatch(
            recipient_email=found_item.reporter_email,
            role="finder",
            ntype=NotificationType.MATCH_FOUND,
            title=f"Match detected for found item ({match.confidence_score:.0f}%)",
            message=finder_msg,
            match_id=match.id,
            item_id=found_item.id,
        )
        notifications.extend([owner_notif, finder_notif])
        return notifications

    async def notify_verification_outcome(
        self,
        match: MatchRecord,
        lost_item: ItemInternal,
        found_item: ItemInternal,
        passed: bool,
        locked: bool,
    ) -> List[NotificationRecord]:
        """Notify owner and finder after ownership quiz grading."""
        notifications: List[NotificationRecord] = []
        if passed:
            notifications.append(
                await self._dispatch(
                    recipient_email=lost_item.reporter_email,
                    role="owner",
                    ntype=NotificationType.VERIFICATION_PASSED,
                    title="Ownership verified",
                    message=f"Your ownership of '{lost_item.title}' is verified. Pickup details are ready.",
                    match_id=match.id,
                    item_id=lost_item.id,
                )
            )
            notifications.append(
                await self._dispatch(
                    recipient_email=found_item.reporter_email,
                    role="finder",
                    ntype=NotificationType.VERIFICATION_PASSED,
                    title="Claimant passed ownership verification",
                    message=f"The owner of '{found_item.title}' passed verification. Recovery coordination has started.",
                    match_id=match.id,
                    item_id=found_item.id,
                )
            )
        else:
            status_note = "Claim is now locked after max attempts." if locked else "Additional attempts remain."
            notifications.append(
                await self._dispatch(
                    recipient_email=lost_item.reporter_email,
                    role="owner",
                    ntype=NotificationType.VERIFICATION_FAILED,
                    title="Verification attempt unsuccessful",
                    message=f"Verification failed for '{lost_item.title}'. {status_note}",
                    match_id=match.id,
                    item_id=lost_item.id,
                )
            )
        return notifications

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
        owner_n = await self._dispatch(
            recipient_email=lost_item.reporter_email,
            role="owner",
            ntype=NotificationType.RECOVERY_SCHEDULED,
            title="Pickup point & slot proposed",
            message=msg,
            match_id=plan.match_id,
            item_id=lost_item.id,
        )
        finder_n = await self._dispatch(
            recipient_email=found_item.reporter_email,
            role="finder",
            ntype=NotificationType.RECOVERY_SCHEDULED,
            title="Handover point & slot proposed",
            message=msg,
            match_id=plan.match_id,
            item_id=found_item.id,
        )
        return [owner_n, finder_n]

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
        owner_n = await self._dispatch(
            recipient_email=lost_item.reporter_email,
            role="owner",
            ntype=NotificationType.ITEM_CLOSED,
            title="Item recovered & report closed",
            message=msg,
            match_id=plan.match_id,
            item_id=lost_item.id,
        )
        finder_n = await self._dispatch(
            recipient_email=found_item.reporter_email,
            role="finder",
            ntype=NotificationType.ITEM_CLOSED,
            title="Handover complete & report closed",
            message=msg,
            match_id=plan.match_id,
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

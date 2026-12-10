"""Recovery Coordinator Agent: schedules pickup, tracks handover lifecycle, and closes both reports."""

import secrets
from datetime import datetime, timezone
from typing import Tuple

from app.constants import CAMPUS_ZONES, DEFAULT_PICKUP_SLOTS
from app.models.item import ItemInternal, ItemStatus
from app.models.match import MatchRecord
from app.models.recovery import RecoveryPlan
from app.repositories.base import DataRepository


class RecoveryCoordinatorAgent:
    """Single-responsibility agent managing post-verification pickup and lifecycle closure."""

    def __init__(self, repo: DataRepository) -> None:
        self._repo = repo

    async def propose_recovery(
        self,
        match: MatchRecord,
        lost_item: ItemInternal,
        found_item: ItemInternal,
    ) -> Tuple[RecoveryPlan, str]:
        """Propose a safe campus pickup point and time slot after ownership verification passes."""
        existing = await self._repo.get_recovery_by_match(match.id)
        if existing is not None:
            return existing, f"Loaded existing recovery plan at {existing.pickup_point}."

        zone_meta = CAMPUS_ZONES.get(found_item.campus_zone, CAMPUS_ZONES["student_union"])
        pickup_point = str(zone_meta.get("pickup_point", "Student Union Central Lost & Found Counter"))
        pickup_slot = DEFAULT_PICKUP_SLOTS[0]
        handover_code = secrets.token_hex(3).upper()

        plan = RecoveryPlan(
            match_id=match.id,
            lost_item_id=lost_item.id,
            found_item_id=found_item.id,
            pickup_point=pickup_point,
            pickup_slot=pickup_slot,
            handover_code=handover_code,
            instructions=(
                f"Finder drops off or meets claimant at {pickup_point} during '{pickup_slot}'. "
                f"Both parties confirm handover code {handover_code} before closing."
            ),
            status=ItemStatus.VERIFIED,
        )
        await self._repo.save_recovery(plan)
        summary = (
            f"Proposed pickup at '{pickup_point}' ({pickup_slot}) with handover code {handover_code}."
        )
        return plan, summary

    async def advance_status(
        self, match_id: str, action: str
    ) -> Tuple[RecoveryPlan, str]:
        """Advance recovery lifecycle: verified -> handed_over -> closed (closing both items)."""
        plan = await self._repo.get_recovery_by_match(match_id)
        if plan is None:
            raise ValueError("Recovery plan not found; ownership must be verified first.")

        if action == "handover":
            plan.status = ItemStatus.HANDED_OVER
            plan.owner_confirmed = True
            plan.finder_confirmed = True
            await self._repo.save_recovery(plan)
            await self._repo.update_match_status(match_id, ItemStatus.HANDED_OVER)
            await self._repo.update_item_status(plan.lost_item_id, ItemStatus.HANDED_OVER)
            await self._repo.update_item_status(plan.found_item_id, ItemStatus.HANDED_OVER)
            return plan, f"Marked match {match_id} and both items as handed_over."

        if action == "close":
            plan.status = ItemStatus.CLOSED
            plan.owner_confirmed = True
            plan.finder_confirmed = True
            plan.closed_at = datetime.now(timezone.utc)
            await self._repo.save_recovery(plan)
            await self._repo.update_match_status(match_id, ItemStatus.CLOSED)
            await self._repo.update_item_status(plan.lost_item_id, ItemStatus.CLOSED)
            await self._repo.update_item_status(plan.found_item_id, ItemStatus.CLOSED)
            return plan, (
                f"Closed match {match_id}, lost item {plan.lost_item_id}, and found item {plan.found_item_id}."
            )

        raise ValueError(f"Unsupported recovery action: {action}")

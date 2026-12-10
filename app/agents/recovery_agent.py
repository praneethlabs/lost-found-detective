"""Recovery Coordinator Agent: schedules pickup, tracks handover lifecycle, and closes reports."""

import secrets
from datetime import datetime, timedelta, timezone
from typing import Tuple

from app.constants import (
    CAMPUS_ZONES,
    DEFAULT_ZONE_KEY,
    PICKUP_SLOT_DURATION_HOURS,
    PICKUP_SLOT_LEAD_HOURS,
)
from app.models.item import ItemInternal, ItemStatus
from app.models.match import MatchRecord
from app.models.recovery import RecoveryPlan
from app.repositories.base import DataRepository


def _next_realtime_pickup_slot() -> str:
    """Compute the next upcoming 1-hour campus pickup window based on current UTC time."""
    now = datetime.now(timezone.utc)
    start = (now + timedelta(hours=PICKUP_SLOT_LEAD_HOURS)).replace(
        minute=0, second=0, microsecond=0
    )
    end = start + timedelta(hours=PICKUP_SLOT_DURATION_HOURS)
    return f"{start.strftime('%Y-%m-%d %H:%M')} - {end.strftime('%H:%M UTC')}"


class RecoveryCoordinatorAgent:
    """Single-responsibility agent managing post-verification pickup and lifecycle closure."""

    def __init__(self, repo: DataRepository) -> None:
        """Initialize RecoveryCoordinatorAgent with persistence repository."""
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

        zone_meta = CAMPUS_ZONES.get(found_item.campus_zone, CAMPUS_ZONES[DEFAULT_ZONE_KEY])
        pickup_point = str(
            zone_meta.get("pickup_point", "Student Union Central Lost & Found Counter")
        )
        pickup_slot = _next_realtime_pickup_slot()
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
        summary = f"Proposed pickup at '{pickup_point}' ({pickup_slot}) with handover code {handover_code}."
        return plan, summary

    async def advance_status(self, match_id: str, action: str) -> Tuple[RecoveryPlan, str]:
        """Advance recovery lifecycle: verified -> handed_over -> closed (closing both items)."""
        plan = await self._repo.get_recovery_by_match(match_id)
        if plan is None:
            raise ValueError("Recovery plan not found; ownership must be verified first.")

        if action == "handover":
            return await self._apply_status(plan, ItemStatus.HANDED_OVER)
        if action == "close":
            plan.closed_at = datetime.now(timezone.utc)
            return await self._apply_status(plan, ItemStatus.CLOSED)
        raise ValueError(f"Unsupported recovery action: {action}")

    async def _apply_status(
        self, plan: RecoveryPlan, target_status: ItemStatus
    ) -> Tuple[RecoveryPlan, str]:
        """Persist lifecycle status across recovery plan, match, and both items."""
        plan.status = target_status
        plan.owner_confirmed = True
        plan.finder_confirmed = True
        await self._repo.save_recovery(plan)
        await self._repo.update_match_status(plan.match_id, target_status)
        await self._repo.update_item_status(plan.lost_item_id, target_status)
        await self._repo.update_item_status(plan.found_item_id, target_status)
        return plan, (
            f"Transitioned match {plan.match_id} and both items ({plan.lost_item_id}, "
            f"{plan.found_item_id}) to {target_status.value}."
        )

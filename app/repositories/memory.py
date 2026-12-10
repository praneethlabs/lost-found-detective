"""Thread-safe in-memory repository fallback when Firestore is unavailable."""

import asyncio
from datetime import datetime, timezone
from typing import Dict, List, Optional

from app.models.agent_log import AgentLogEntry
from app.models.item import ItemInternal, ItemStatus, ItemType, PrivateItemClues
from app.models.match import MatchRecord
from app.models.notification import NotificationRecord
from app.models.recovery import RecoveryPlan
from app.models.verification import VerificationChallengeInternal
from app.repositories.base import DataRepository

OPEN_MATCHABLE_STATUSES = {ItemStatus.REPORTED, ItemStatus.MATCHED}


class InMemoryRepository(DataRepository):
    """In-memory async repository ensuring zero-dependency local execution."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._items: Dict[str, ItemInternal] = {}
        self._private_clues: Dict[str, PrivateItemClues] = {}
        self._matches: Dict[str, MatchRecord] = {}
        self._verifications: Dict[str, VerificationChallengeInternal] = {}
        self._recoveries: Dict[str, RecoveryPlan] = {}
        self._notifications: Dict[str, NotificationRecord] = {}
        self._logs: List[AgentLogEntry] = []
        self._embeddings: Dict[str, List[float]] = {}

    @property
    def backend_name(self) -> str:
        return "in-memory"

    async def save_item(self, item: ItemInternal) -> ItemInternal:
        async with self._lock:
            item.updated_at = datetime.now(timezone.utc)
            self._items[item.id] = item.model_copy(deep=True)
            return item

    async def get_item(self, item_id: str) -> Optional[ItemInternal]:
        async with self._lock:
            item = self._items.get(item_id)
            return item.model_copy(deep=True) if item else None

    async def list_items(
        self,
        item_type: Optional[ItemType] = None,
        status: Optional[ItemStatus] = None,
        reporter_email: Optional[str] = None,
    ) -> List[ItemInternal]:
        async with self._lock:
            results = list(self._items.values())
            if item_type is not None:
                results = [i for i in results if i.item_type == item_type]
            if status is not None:
                results = [i for i in results if i.status == status]
            if reporter_email:
                target = reporter_email.strip().lower()
                results = [i for i in results if i.reporter_email.lower() == target]
            results.sort(key=lambda i: i.created_at, reverse=True)
            return [i.model_copy(deep=True) for i in results]

    async def list_open_opposite_items(self, item_type: ItemType) -> List[ItemInternal]:
        opposite = ItemType.FOUND if item_type == ItemType.LOST else ItemType.LOST
        async with self._lock:
            results = [
                i.model_copy(deep=True)
                for i in self._items.values()
                if i.item_type == opposite and i.status in OPEN_MATCHABLE_STATUSES
            ]
            results.sort(key=lambda i: i.created_at, reverse=True)
            return results

    async def update_item_status(self, item_id: str, status: ItemStatus) -> Optional[ItemInternal]:
        async with self._lock:
            item = self._items.get(item_id)
            if not item:
                return None
            item.status = status
            item.updated_at = datetime.now(timezone.utc)
            return item.model_copy(deep=True)

    async def save_private_clues(self, item_id: str, clues: List[str]) -> PrivateItemClues:
        async with self._lock:
            record = PrivateItemClues(item_id=item_id, clues=list(clues[:2]))
            self._private_clues[item_id] = record.model_copy(deep=True)
            return record

    async def get_private_clues(self, item_id: str) -> List[str]:
        async with self._lock:
            record = self._private_clues.get(item_id)
            return list(record.clues) if record else []

    async def save_match(self, match: MatchRecord) -> MatchRecord:
        async with self._lock:
            match.updated_at = datetime.now(timezone.utc)
            self._matches[match.id] = match.model_copy(deep=True)
            return match

    async def get_match(self, match_id: str) -> Optional[MatchRecord]:
        async with self._lock:
            match = self._matches.get(match_id)
            return match.model_copy(deep=True) if match else None

    async def get_match_by_pair(
        self, lost_item_id: str, found_item_id: str
    ) -> Optional[MatchRecord]:
        async with self._lock:
            for m in self._matches.values():
                if m.lost_item_id == lost_item_id and m.found_item_id == found_item_id:
                    return m.model_copy(deep=True)
            return None

    async def list_matches(self, status: Optional[ItemStatus] = None) -> List[MatchRecord]:
        async with self._lock:
            results = list(self._matches.values())
            if status is not None:
                results = [m for m in results if m.status == status]
            results.sort(key=lambda m: (m.confidence_score, m.created_at), reverse=True)
            return [m.model_copy(deep=True) for m in results]

    async def update_match_status(self, match_id: str, status: ItemStatus) -> Optional[MatchRecord]:
        async with self._lock:
            match = self._matches.get(match_id)
            if not match:
                return None
            match.status = status
            match.updated_at = datetime.now(timezone.utc)
            return match.model_copy(deep=True)

    async def save_verification(
        self, challenge: VerificationChallengeInternal
    ) -> VerificationChallengeInternal:
        async with self._lock:
            challenge.updated_at = datetime.now(timezone.utc)
            self._verifications[challenge.match_id] = challenge.model_copy(deep=True)
            return challenge

    async def get_verification_by_match(
        self, match_id: str
    ) -> Optional[VerificationChallengeInternal]:
        async with self._lock:
            v = self._verifications.get(match_id)
            return v.model_copy(deep=True) if v else None

    async def save_recovery(self, plan: RecoveryPlan) -> RecoveryPlan:
        async with self._lock:
            plan.updated_at = datetime.now(timezone.utc)
            self._recoveries[plan.match_id] = plan.model_copy(deep=True)
            return plan

    async def get_recovery_by_match(self, match_id: str) -> Optional[RecoveryPlan]:
        async with self._lock:
            r = self._recoveries.get(match_id)
            return r.model_copy(deep=True) if r else None

    async def list_recoveries(self) -> List[RecoveryPlan]:
        async with self._lock:
            results = [r.model_copy(deep=True) for r in self._recoveries.values()]
            results.sort(key=lambda r: r.created_at, reverse=True)
            return results

    async def save_notification(self, notification: NotificationRecord) -> NotificationRecord:
        async with self._lock:
            self._notifications[notification.id] = notification.model_copy(deep=True)
            return notification

    async def list_notifications(
        self, recipient_email: Optional[str] = None
    ) -> List[NotificationRecord]:
        async with self._lock:
            results = list(self._notifications.values())
            if recipient_email:
                target = recipient_email.strip().lower()
                results = [n for n in results if n.recipient_email.lower() == target]
            results.sort(key=lambda n: n.created_at, reverse=True)
            return [n.model_copy(deep=True) for n in results]

    async def mark_notification_read(self, notification_id: str) -> Optional[NotificationRecord]:
        async with self._lock:
            n = self._notifications.get(notification_id)
            if not n:
                return None
            n.is_read = True
            return n.model_copy(deep=True)

    async def count_unread_notifications(self, recipient_email: Optional[str] = None) -> int:
        async with self._lock:
            results = list(self._notifications.values())
            if recipient_email:
                target = recipient_email.strip().lower()
                results = [n for n in results if n.recipient_email.lower() == target]
            return sum(1 for n in results if not n.is_read)

    async def save_log(self, entry: AgentLogEntry) -> AgentLogEntry:
        async with self._lock:
            self._logs.append(entry.model_copy(deep=True))
            if len(self._logs) > 500:
                self._logs = self._logs[-500:]
            return entry

    async def list_logs(self, limit: int = 100) -> List[AgentLogEntry]:
        async with self._lock:
            sliced = list(reversed(self._logs[-limit:]))
            return [entry.model_copy(deep=True) for entry in sliced]

    async def get_embedding(self, cache_key: str) -> Optional[List[float]]:
        async with self._lock:
            vec = self._embeddings.get(cache_key)
            return list(vec) if vec is not None else None

    async def set_embedding(self, cache_key: str, vector: List[float]) -> None:
        async with self._lock:
            self._embeddings[cache_key] = list(vector)

    async def clear_all(self) -> None:
        async with self._lock:
            self._items.clear()
            self._private_clues.clear()
            self._matches.clear()
            self._verifications.clear()
            self._recoveries.clear()
            self._notifications.clear()
            self._logs.clear()
            self._embeddings.clear()

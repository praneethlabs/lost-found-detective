"""Google Cloud Firestore repository implementation."""

import asyncio
import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from app.models.agent_log import AgentLogEntry
from app.models.item import ItemInternal, ItemStatus, ItemType, PrivateItemClues
from app.models.match import MatchRecord
from app.models.notification import NotificationRecord
from app.models.recovery import RecoveryPlan
from app.models.verification import VerificationChallengeInternal
from app.repositories.base import DataRepository

logger = logging.getLogger(__name__)

OPEN_MATCHABLE_STATUSES = {ItemStatus.REPORTED.value, ItemStatus.MATCHED.value}


class FirestoreRepository(DataRepository):
    """Firestore-backed repository using AsyncClient (runs blocking ops safely in async context)."""

    def __init__(self, project_id: Optional[str] = None, collection_prefix: str = "lfd_") -> None:
        import google.auth

        # Verify credentials before importing gRPC-backed Firestore client so missing ADC fails fast.
        credentials, detected_project = google.auth.default()
        from google.cloud import firestore  # Imported lazily so local fallback works without gRPC

        self._prefix = collection_prefix
        self._client = firestore.AsyncClient(
            project=project_id or detected_project or None,
            credentials=credentials,
        )

    @property
    def backend_name(self) -> str:
        return "firestore"

    def _col(self, name: str) -> Any:
        return self._client.collection(f"{self._prefix}{name}")

    async def save_item(self, item: ItemInternal) -> ItemInternal:
        item.updated_at = datetime.now(timezone.utc)
        await self._col("items").document(item.id).set(item.model_dump(mode="json"))
        return item

    async def get_item(self, item_id: str) -> Optional[ItemInternal]:
        snap = await self._col("items").document(item_id).get()
        if not snap.exists:
            return None
        return ItemInternal.model_validate(snap.to_dict())

    async def list_items(
        self,
        item_type: Optional[ItemType] = None,
        status: Optional[ItemStatus] = None,
        reporter_email: Optional[str] = None,
    ) -> List[ItemInternal]:
        query: Any = self._col("items")
        if item_type is not None:
            query = query.where("item_type", "==", item_type.value)
        if status is not None:
            query = query.where("status", "==", status.value)
        docs = [ItemInternal.model_validate(doc.to_dict()) async for doc in query.stream()]
        if reporter_email:
            target = reporter_email.strip().lower()
            docs = [d for d in docs if d.reporter_email.lower() == target]
        docs.sort(key=lambda i: i.created_at, reverse=True)
        return docs

    async def list_open_opposite_items(self, item_type: ItemType) -> List[ItemInternal]:
        opposite = ItemType.FOUND if item_type == ItemType.LOST else ItemType.LOST
        query = (
            self._col("items")
            .where("item_type", "==", opposite.value)
            .where("status", "in", list(OPEN_MATCHABLE_STATUSES))
        )
        docs = [ItemInternal.model_validate(doc.to_dict()) async for doc in query.stream()]
        docs.sort(key=lambda i: i.created_at, reverse=True)
        return docs

    async def update_item_status(self, item_id: str, status: ItemStatus) -> Optional[ItemInternal]:
        doc_ref = self._col("items").document(item_id)
        snap = await doc_ref.get()
        if not snap.exists:
            return None
        item = ItemInternal.model_validate(snap.to_dict())
        item.status = status
        item.updated_at = datetime.now(timezone.utc)
        await doc_ref.set(item.model_dump(mode="json"))
        return item

    async def save_private_clues(self, item_id: str, clues: List[str]) -> PrivateItemClues:
        record = PrivateItemClues(item_id=item_id, clues=list(clues[:2]))
        await self._col("private_clues").document(item_id).set(record.model_dump(mode="json"))
        return record

    async def get_private_clues(self, item_id: str) -> List[str]:
        snap = await self._col("private_clues").document(item_id).get()
        if not snap.exists:
            return []
        record = PrivateItemClues.model_validate(snap.to_dict())
        return list(record.clues)

    async def save_match(self, match: MatchRecord) -> MatchRecord:
        match.updated_at = datetime.now(timezone.utc)
        await self._col("matches").document(match.id).set(match.model_dump(mode="json"))
        return match

    async def get_match(self, match_id: str) -> Optional[MatchRecord]:
        snap = await self._col("matches").document(match_id).get()
        if not snap.exists:
            return None
        return MatchRecord.model_validate(snap.to_dict())

    async def get_match_by_pair(
        self, lost_item_id: str, found_item_id: str
    ) -> Optional[MatchRecord]:
        query = (
            self._col("matches")
            .where("lost_item_id", "==", lost_item_id)
            .where("found_item_id", "==", found_item_id)
            .limit(1)
        )
        async for doc in query.stream():
            return MatchRecord.model_validate(doc.to_dict())
        return None

    async def list_matches(self, status: Optional[ItemStatus] = None) -> List[MatchRecord]:
        query: Any = self._col("matches")
        if status is not None:
            query = query.where("status", "==", status.value)
        docs = [MatchRecord.model_validate(doc.to_dict()) async for doc in query.stream()]
        docs.sort(key=lambda m: (m.confidence_score, m.created_at), reverse=True)
        return docs

    async def update_match_status(self, match_id: str, status: ItemStatus) -> Optional[MatchRecord]:
        doc_ref = self._col("matches").document(match_id)
        snap = await doc_ref.get()
        if not snap.exists:
            return None
        match = MatchRecord.model_validate(snap.to_dict())
        match.status = status
        match.updated_at = datetime.now(timezone.utc)
        await doc_ref.set(match.model_dump(mode="json"))
        return match

    async def save_verification(
        self, challenge: VerificationChallengeInternal
    ) -> VerificationChallengeInternal:
        challenge.updated_at = datetime.now(timezone.utc)
        await self._col("verifications").document(challenge.match_id).set(
            challenge.model_dump(mode="json")
        )
        return challenge

    async def get_verification_by_match(
        self, match_id: str
    ) -> Optional[VerificationChallengeInternal]:
        snap = await self._col("verifications").document(match_id).get()
        if not snap.exists:
            return None
        return VerificationChallengeInternal.model_validate(snap.to_dict())

    async def save_recovery(self, plan: RecoveryPlan) -> RecoveryPlan:
        plan.updated_at = datetime.now(timezone.utc)
        await self._col("recoveries").document(plan.match_id).set(plan.model_dump(mode="json"))
        return plan

    async def get_recovery_by_match(self, match_id: str) -> Optional[RecoveryPlan]:
        snap = await self._col("recoveries").document(match_id).get()
        if not snap.exists:
            return None
        return RecoveryPlan.model_validate(snap.to_dict())

    async def list_recoveries(self) -> List[RecoveryPlan]:
        docs = [
            RecoveryPlan.model_validate(doc.to_dict())
            async for doc in self._col("recoveries").stream()
        ]
        docs.sort(key=lambda r: r.created_at, reverse=True)
        return docs

    async def save_notification(self, notification: NotificationRecord) -> NotificationRecord:
        await self._col("notifications").document(notification.id).set(
            notification.model_dump(mode="json")
        )
        return notification

    async def list_notifications(
        self, recipient_email: Optional[str] = None
    ) -> List[NotificationRecord]:
        docs = [
            NotificationRecord.model_validate(doc.to_dict())
            async for doc in self._col("notifications").stream()
        ]
        if recipient_email:
            target = recipient_email.strip().lower()
            docs = [n for n in docs if n.recipient_email.lower() == target]
        docs.sort(key=lambda n: n.created_at, reverse=True)
        return docs

    async def mark_notification_read(self, notification_id: str) -> Optional[NotificationRecord]:
        doc_ref = self._col("notifications").document(notification_id)
        snap = await doc_ref.get()
        if not snap.exists:
            return None
        notif = NotificationRecord.model_validate(snap.to_dict())
        notif.is_read = True
        await doc_ref.set(notif.model_dump(mode="json"))
        return notif

    async def count_unread_notifications(self, recipient_email: Optional[str] = None) -> int:
        notifications = await self.list_notifications(recipient_email=recipient_email)
        return sum(1 for n in notifications if not n.is_read)

    async def save_log(self, entry: AgentLogEntry) -> AgentLogEntry:
        await self._col("agent_logs").document(entry.id).set(entry.model_dump(mode="json"))
        return entry

    async def list_logs(self, limit: int = 100) -> List[AgentLogEntry]:
        docs = [
            AgentLogEntry.model_validate(doc.to_dict())
            async for doc in self._col("agent_logs").stream()
        ]
        docs.sort(key=lambda e: e.created_at, reverse=True)
        return docs[:limit]

    async def get_embedding(self, cache_key: str) -> Optional[List[float]]:
        snap = await self._col("embeddings").document(cache_key).get()
        if not snap.exists:
            return None
        data: Dict[str, Any] = snap.to_dict() or {}
        vec = data.get("vector")
        return list(vec) if isinstance(vec, list) else None

    async def set_embedding(self, cache_key: str, vector: List[float]) -> None:
        await self._col("embeddings").document(cache_key).set({"vector": list(vector)})

    async def clear_all(self) -> None:
        for col_name in (
            "items",
            "private_clues",
            "matches",
            "verifications",
            "recoveries",
            "notifications",
            "agent_logs",
            "embeddings",
        ):
            refs = [doc.reference async for doc in self._col(col_name).stream()]
            await asyncio.gather(*(ref.delete() for ref in refs))

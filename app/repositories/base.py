"""Abstract repository interface decoupling domain logic from persistence."""

from abc import ABC, abstractmethod
from typing import List, Optional

from app.models.agent_log import AgentLogEntry
from app.models.item import ItemInternal, ItemStatus, ItemType, PrivateItemClues
from app.models.match import MatchRecord
from app.models.notification import NotificationRecord
from app.models.recovery import RecoveryPlan
from app.models.verification import VerificationChallengeInternal


class DataRepository(ABC):
    """Unified async persistence contract for items, matches, verifications, recoveries, notifications, logs, and embedding cache."""

    @property
    @abstractmethod
    def backend_name(self) -> str:
        """Human-readable identifier of the active storage backend."""

    # --- Items ---
    @abstractmethod
    async def save_item(self, item: ItemInternal) -> ItemInternal:
        """Create or update an item record."""

    @abstractmethod
    async def get_item(self, item_id: str) -> Optional[ItemInternal]:
        """Fetch an item by ID."""

    @abstractmethod
    async def list_items(
        self,
        item_type: Optional[ItemType] = None,
        status: Optional[ItemStatus] = None,
        reporter_email: Optional[str] = None,
    ) -> List[ItemInternal]:
        """List items optionally filtered by type, status, or reporter email."""

    @abstractmethod
    async def list_open_opposite_items(self, item_type: ItemType) -> List[ItemInternal]:
        """Return open items (REPORTED or MATCHED) of the opposite type to avoid O(N^2) scans."""

    @abstractmethod
    async def update_item_status(self, item_id: str, status: ItemStatus) -> Optional[ItemInternal]:
        """Update an item's status and timestamp."""

    # --- Private Verification Clues (stored separately from public items) ---
    @abstractmethod
    async def save_private_clues(self, item_id: str, clues: List[str]) -> PrivateItemClues:
        """Persist private verification clues in a dedicated private store."""

    @abstractmethod
    async def get_private_clues(self, item_id: str) -> List[str]:
        """Retrieve private verification clues for an item (Verification Agent only)."""

    # --- Matches ---
    @abstractmethod
    async def save_match(self, match: MatchRecord) -> MatchRecord:
        """Create or update a match record."""

    @abstractmethod
    async def get_match(self, match_id: str) -> Optional[MatchRecord]:
        """Fetch a match by ID."""

    @abstractmethod
    async def get_match_by_pair(
        self, lost_item_id: str, found_item_id: str
    ) -> Optional[MatchRecord]:
        """Fetch an existing match for a lost/found pair if one exists."""

    @abstractmethod
    async def list_matches(self, status: Optional[ItemStatus] = None) -> List[MatchRecord]:
        """List matches ordered newest/highest confidence first."""

    @abstractmethod
    async def update_match_status(self, match_id: str, status: ItemStatus) -> Optional[MatchRecord]:
        """Update a match's lifecycle status."""

    # --- Verifications ---
    @abstractmethod
    async def save_verification(
        self, challenge: VerificationChallengeInternal
    ) -> VerificationChallengeInternal:
        """Persist a verification challenge."""

    @abstractmethod
    async def get_verification_by_match(
        self, match_id: str
    ) -> Optional[VerificationChallengeInternal]:
        """Fetch the verification challenge associated with a match."""

    # --- Recoveries ---
    @abstractmethod
    async def save_recovery(self, plan: RecoveryPlan) -> RecoveryPlan:
        """Persist a recovery plan."""

    @abstractmethod
    async def get_recovery_by_match(self, match_id: str) -> Optional[RecoveryPlan]:
        """Fetch recovery plan for a match."""

    @abstractmethod
    async def list_recoveries(self) -> List[RecoveryPlan]:
        """List all recovery plans."""

    # --- Notifications ---
    @abstractmethod
    async def save_notification(self, notification: NotificationRecord) -> NotificationRecord:
        """Persist a notification."""

    @abstractmethod
    async def list_notifications(
        self, recipient_email: Optional[str] = None
    ) -> List[NotificationRecord]:
        """List notifications, optionally filtered by recipient email."""

    @abstractmethod
    async def mark_notification_read(self, notification_id: str) -> Optional[NotificationRecord]:
        """Mark a single notification as read."""

    @abstractmethod
    async def count_unread_notifications(self, recipient_email: Optional[str] = None) -> int:
        """Count unread notifications."""

    # --- Agent Logs ---
    @abstractmethod
    async def save_log(self, entry: AgentLogEntry) -> AgentLogEntry:
        """Append an agent activity log entry."""

    @abstractmethod
    async def list_logs(self, limit: int = 100) -> List[AgentLogEntry]:
        """List recent agent activity log entries."""

    # --- Embedding Cache ---
    @abstractmethod
    async def get_embedding(self, cache_key: str) -> Optional[List[float]]:
        """Retrieve a cached embedding vector by content hash key."""

    @abstractmethod
    async def set_embedding(self, cache_key: str, vector: List[float]) -> None:
        """Store an embedding vector in cache."""

    # --- Reset / Demo support ---
    @abstractmethod
    async def clear_all(self) -> None:
        """Clear all stored entities (used for tests and demo re-seeding)."""

"""Application dependency container wiring repositories, services, agents, and orchestrator."""

import logging
from dataclasses import dataclass

from app.agents.intake_agent import IntakeAgent
from app.agents.matching_agent import MatchingAgent
from app.agents.notification_agent import NotificationAgent
from app.agents.orchestrator import AgentOrchestrator
from app.agents.recovery_agent import RecoveryCoordinatorAgent
from app.agents.verification_agent import VerificationAgent
from app.config import Settings, get_settings
from app.repositories.base import DataRepository
from app.repositories.firestore import FirestoreRepository
from app.repositories.memory import InMemoryRepository
from app.services.email_service import MockEmailNotifier
from app.services.gemini_client import GeminiClient
from app.services.image_service import ImageService

logger = logging.getLogger(__name__)


@dataclass
class AppContainer:
    """Central dependency bundle attached to FastAPI app.state."""

    settings: Settings
    repo: DataRepository
    gemini: GeminiClient
    image_service: ImageService
    email_notifier: MockEmailNotifier
    orchestrator: AgentOrchestrator


def _build_repository(settings: Settings) -> DataRepository:
    if settings.use_firestore:
        try:
            repo = FirestoreRepository(
                project_id=settings.google_cloud_project or None,
                collection_prefix=settings.firestore_collection_prefix,
            )
            logger.info("Initialized Google Firestore repository.")
            return repo
        except Exception as exc:
            logger.warning(
                "Firestore requested but unavailable (%s); falling back to InMemoryRepository.", exc
            )
    return InMemoryRepository()


def build_container(
    settings: Settings | None = None,
    gemini_override: GeminiClient | None = None,
    repo_override: DataRepository | None = None,
) -> AppContainer:
    """Build and wire all application dependencies."""
    cfg = settings or get_settings()
    repo = repo_override or _build_repository(cfg)
    gemini = gemini_override or GeminiClient(
        api_key=cfg.gemini_api_key,
        vision_model=cfg.gemini_vision_model,
        embedding_model=cfg.gemini_embedding_model,
        timeout_seconds=cfg.gemini_timeout_seconds,
    )
    image_service = ImageService(
        local_dir=cfg.local_upload_dir,
        max_upload_bytes=cfg.max_upload_bytes,
        gcs_bucket_name=cfg.gcs_bucket_name,
    )
    email_notifier = MockEmailNotifier()

    intake_agent = IntakeAgent(gemini_client=gemini, image_service=image_service)
    matching_agent = MatchingAgent(
        repo=repo,
        gemini_client=gemini,
        embedding_model=cfg.gemini_embedding_model,
        match_threshold=cfg.match_threshold,
        max_window_days=cfg.max_time_window_days,
    )
    verification_agent = VerificationAgent(
        repo=repo,
        gemini_client=gemini,
        max_attempts=cfg.max_verification_attempts,
    )
    notification_agent = NotificationAgent(repo=repo, email_notifier=email_notifier)
    recovery_agent = RecoveryCoordinatorAgent(repo=repo)

    orchestrator = AgentOrchestrator(
        repo=repo,
        intake_agent=intake_agent,
        matching_agent=matching_agent,
        verification_agent=verification_agent,
        notification_agent=notification_agent,
        recovery_agent=recovery_agent,
    )
    return AppContainer(
        settings=cfg,
        repo=repo,
        gemini=gemini,
        image_service=image_service,
        email_notifier=email_notifier,
        orchestrator=orchestrator,
    )

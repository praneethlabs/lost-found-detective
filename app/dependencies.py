"""Application dependency container wiring repositories, services, agents, and orchestrator."""

import logging
from dataclasses import dataclass
from typing import Optional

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
from app.services.secrets_service import resolve_gemini_api_key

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
    """Select Firestore when configured and credentials exist, else fall back to in-memory."""
    should_try_firestore = settings.use_firestore or bool(
        settings.app_env == "production" and settings.google_cloud_project.strip()
    )
    if should_try_firestore:
        try:
            repo = FirestoreRepository(
                project_id=settings.google_cloud_project or None,
                collection_prefix=settings.firestore_collection_prefix,
            )
            logger.info(
                "Active storage backend: firestore",
                extra={"storage_backend": "firestore"},
            )
            return repo
        except Exception as exc:
            logger.warning(
                "Firestore unavailable (%s); falling back to in-memory storage.",
                exc,
                extra={"storage_backend": "in-memory"},
            )
    logger.info("Active storage backend: in-memory", extra={"storage_backend": "in-memory"})
    return InMemoryRepository()


def build_container(
    settings: Optional[Settings] = None,
    gemini_override: Optional[GeminiClient] = None,
    repo_override: Optional[DataRepository] = None,
) -> AppContainer:
    """Build and wire all application dependencies."""
    cfg = settings or get_settings()
    repo = repo_override or _build_repository(cfg)
    resolved_api_key = resolve_gemini_api_key(cfg)
    gemini = gemini_override or GeminiClient(
        api_key=resolved_api_key,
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
    orchestrator = _build_orchestrator(cfg, repo, gemini, image_service, email_notifier)
    return AppContainer(
        settings=cfg,
        repo=repo,
        gemini=gemini,
        image_service=image_service,
        email_notifier=email_notifier,
        orchestrator=orchestrator,
    )


def _build_orchestrator(
    cfg: Settings,
    repo: DataRepository,
    gemini: GeminiClient,
    image_service: ImageService,
    email_notifier: MockEmailNotifier,
) -> AgentOrchestrator:
    """Wire the five single-responsibility agents under AgentOrchestrator."""
    return AgentOrchestrator(
        repo=repo,
        intake_agent=IntakeAgent(gemini_client=gemini, image_service=image_service),
        matching_agent=MatchingAgent(
            repo=repo,
            gemini_client=gemini,
            embedding_model=cfg.gemini_embedding_model,
            match_threshold=cfg.match_threshold,
            max_window_days=cfg.max_time_window_days,
        ),
        verification_agent=VerificationAgent(
            repo=repo,
            gemini_client=gemini,
            max_attempts=cfg.max_verification_attempts,
        ),
        notification_agent=NotificationAgent(repo=repo, email_notifier=email_notifier),
        recovery_agent=RecoveryCoordinatorAgent(repo=repo),
    )

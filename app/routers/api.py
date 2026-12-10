"""JSON REST API endpoints for Lost & Found Detective."""

from datetime import datetime
from typing import Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from pydantic import ValidationError

from app.constants import DEFAULT_LOG_LIMIT, MAX_LOG_LIMIT
from app.dependencies import AppContainer
from app.models.agent_log import AgentLogEntry
from app.models.item import ItemCreate, ItemPublic, ItemStatus, ItemType
from app.models.match import MatchPublic, MatchRecord
from app.models.notification import NotificationRecord
from app.models.recovery import RecoveryPlan, RecoveryStatusUpdate
from app.models.verification import VerificationPublic, VerificationSubmit
from app.services.demo_service import seed_demo_data
from app.services.image_service import ImageValidationError

router = APIRouter(prefix="/api/v1", tags=["api"])


def get_container(request: Request) -> AppContainer:
    """Resolve the wired AppContainer from FastAPI app state."""
    return request.app.state.container  # type: ignore[no-any-return]


async def read_optional_upload(
    image: Optional[UploadFile], max_bytes: int
) -> Tuple[Optional[bytes], Optional[str]]:
    """Read an optional uploaded image up to max_bytes + 1 without exhausting memory."""
    if image is None or not image.filename:
        return None, None
    return await image.read(max_bytes + 1), image.content_type


async def hydrate_match(container: AppContainer, match: MatchRecord) -> Optional[MatchPublic]:
    """Hydrate a MatchRecord into a client-safe MatchPublic DTO."""
    lost_item = await container.repo.get_item(match.lost_item_id)
    found_item = await container.repo.get_item(match.found_item_id)
    if not lost_item or not found_item:
        return None
    challenge = await container.repo.get_verification_by_match(match.id)
    return MatchPublic(
        id=match.id,
        lost_item=lost_item.to_public(),
        found_item=found_item.to_public(),
        confidence_score=match.confidence_score,
        breakdown=match.breakdown,
        explanation=match.explanation,
        matching_mode=match.matching_mode,
        status=match.status,
        verification_attempts_used=challenge.attempts_used if challenge else 0,
        verification_max_attempts=(
            challenge.max_attempts if challenge else container.settings.max_verification_attempts
        ),
        verification_passed=challenge.passed if challenge else False,
        verification_locked=challenge.locked if challenge else False,
        created_at=match.created_at,
        updated_at=match.updated_at,
    )


@router.get("/health")
async def api_health(container: AppContainer = Depends(get_container)) -> Dict[str, object]:
    """Return service health and active AI/storage modes."""
    return {
        "status": "ok",
        "storage_backend": container.repo.backend_name,
        "gemini_configured": container.gemini.is_configured,
    }


@router.post("/demo/seed")
async def api_seed_demo(container: AppContainer = Depends(get_container)) -> Dict[str, int]:
    """Reset state and seed realistic demo items through the multi-agent pipeline."""
    return await seed_demo_data(container.repo, container.orchestrator)


@router.post("/items", status_code=status.HTTP_201_CREATED)
async def api_create_item(
    item_type: ItemType = Form(...),
    title: str = Form(...),
    description: str = Form(...),
    private_verification_clues: Optional[str] = Form(default=None),
    campus_zone: str = Form(...),
    event_time: datetime = Form(...),
    reporter_name: str = Form(...),
    reporter_email: str = Form(...),
    category_hint: Optional[str] = Form(default=None),
    location_detail: Optional[str] = Form(default=None),
    latitude: Optional[float] = Form(default=None),
    longitude: Optional[float] = Form(default=None),
    image: Optional[UploadFile] = File(default=None),
    container: AppContainer = Depends(get_container),
) -> Dict[str, object]:
    """Create a lost or found item report and trigger the autonomous multi-agent workflow."""
    payload = _validate_api_item_payload(
        item_type=item_type,
        title=title,
        description=description,
        private_verification_clues=private_verification_clues,
        category_hint=category_hint,
        campus_zone=campus_zone,
        location_detail=location_detail,
        latitude=latitude,
        longitude=longitude,
        event_time=event_time,
        reporter_name=reporter_name,
        reporter_email=reporter_email,
    )
    image_bytes, content_type = await read_optional_upload(
        image, container.settings.max_upload_bytes
    )
    try:
        outcome = await container.orchestrator.submit_report(
            payload=payload, image_bytes=image_bytes, declared_content_type=content_type
        )
    except ImageValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    item_internal = outcome["item"]
    raw_matches: List[MatchRecord] = outcome["matches"]  # type: ignore[assignment]
    hydrated_matches = [
        hm for m in raw_matches if (hm := await hydrate_match(container, m)) is not None
    ]
    return {"item": item_internal.to_public(), "matches": hydrated_matches}  # type: ignore[attr-defined]


def _validate_api_item_payload(**kwargs: object) -> ItemCreate:
    """Build and validate ItemCreate from multipart form fields."""
    raw_clues = kwargs.pop("private_verification_clues", None)
    item_type = kwargs["item_type"]
    clues_value: object = raw_clues if item_type == ItemType.FOUND else []
    try:
        return ItemCreate(
            **kwargs,  # type: ignore[arg-type]
            private_verification_clues=clues_value,  # type: ignore[arg-type]
        )
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.errors()) from exc


@router.get("/items", response_model=List[ItemPublic])
async def api_list_items(
    item_type: Optional[ItemType] = None,
    item_status: Optional[ItemStatus] = None,
    reporter_email: Optional[str] = None,
    container: AppContainer = Depends(get_container),
) -> List[ItemPublic]:
    """List reported items (client-safe DTOs without private clues)."""
    items = await container.repo.list_items(
        item_type=item_type, status=item_status, reporter_email=reporter_email
    )
    return [i.to_public() for i in items]


@router.get("/items/{item_id}", response_model=ItemPublic)
async def api_get_item(
    item_id: str,
    container: AppContainer = Depends(get_container),
) -> ItemPublic:
    """Fetch a single item without private clues."""
    item = await container.repo.get_item(item_id)
    if not item:
        raise HTTPException(status_code=404, detail="Item not found.")
    return item.to_public()


@router.get("/matches", response_model=List[MatchPublic])
async def api_list_matches(
    match_status: Optional[ItemStatus] = None,
    container: AppContainer = Depends(get_container),
) -> List[MatchPublic]:
    """List candidate and active matches."""
    matches = await container.repo.list_matches(status=match_status)
    results: List[MatchPublic] = []
    for m in matches:
        hm = await hydrate_match(container, m)
        if hm is not None:
            results.append(hm)
    return results


@router.get("/matches/{match_id}/verification", response_model=VerificationPublic)
async def api_get_verification(
    match_id: str,
    container: AppContainer = Depends(get_container),
) -> VerificationPublic:
    """Get the 3 non-spoiling ownership questions for a match (answers never exposed)."""
    match = await container.repo.get_match(match_id)
    if not match:
        raise HTTPException(status_code=404, detail="Match not found.")
    challenge = await container.repo.get_verification_by_match(match_id)
    if challenge is None:
        found_item = await container.repo.get_item(match.found_item_id)
        if not found_item:
            raise HTTPException(status_code=404, detail="Found item not found.")
        challenge, _, _ = await container.orchestrator.verification.prepare_challenge(
            match, found_item
        )
    return challenge.to_public()


@router.post("/matches/{match_id}/verify")
async def api_submit_verification(
    match_id: str,
    submission: VerificationSubmit,
    container: AppContainer = Depends(get_container),
) -> Dict[str, object]:
    """Submit claimant answers to Verification Agent; pass triggers Recovery Coordinator."""
    try:
        return await container.orchestrator.verify_match(match_id, submission)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/matches/{match_id}/recovery", response_model=RecoveryPlan)
async def api_get_recovery(
    match_id: str,
    container: AppContainer = Depends(get_container),
) -> RecoveryPlan:
    """Return the recovery plan once ownership verification has passed."""
    plan = await container.repo.get_recovery_by_match(match_id)
    if not plan:
        raise HTTPException(
            status_code=404,
            detail="Recovery plan unavailable until ownership verification passes.",
        )
    return plan


@router.post("/matches/{match_id}/recovery/status", response_model=RecoveryPlan)
async def api_update_recovery_status(
    match_id: str,
    update: RecoveryStatusUpdate,
    container: AppContainer = Depends(get_container),
) -> RecoveryPlan:
    """Advance recovery lifecycle to handed_over or closed."""
    try:
        return await container.orchestrator.update_recovery(match_id, update)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/notifications", response_model=List[NotificationRecord])
async def api_list_notifications(
    recipient_email: Optional[str] = None,
    container: AppContainer = Depends(get_container),
) -> List[NotificationRecord]:
    """List in-app notifications."""
    return await container.repo.list_notifications(recipient_email=recipient_email)


@router.post("/notifications/{notification_id}/read", response_model=NotificationRecord)
async def api_mark_notification_read(
    notification_id: str,
    container: AppContainer = Depends(get_container),
) -> NotificationRecord:
    """Mark a notification as read."""
    notif = await container.repo.mark_notification_read(notification_id)
    if not notif:
        raise HTTPException(status_code=404, detail="Notification not found.")
    return notif


@router.get("/agent-logs", response_model=List[AgentLogEntry])
async def api_list_agent_logs(
    limit: int = DEFAULT_LOG_LIMIT,
    container: AppContainer = Depends(get_container),
) -> List[AgentLogEntry]:
    """Return recent autonomous agent activity entries."""
    safe_limit = max(1, min(limit, MAX_LOG_LIMIT))
    return await container.repo.list_logs(limit=safe_limit)

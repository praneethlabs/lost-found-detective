"""Server-rendered Jinja2 HTML page routes."""

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import quote_plus

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pydantic import ValidationError

from app.constants import CAMPUS_ZONES, ITEM_CATEGORIES
from app.dependencies import AppContainer
from app.models.item import ItemCreate, ItemStatus, ItemType
from app.models.recovery import RecoveryStatusUpdate
from app.models.verification import VerificationSubmit
from app.routers.api import get_container, hydrate_match
from app.services.demo_service import seed_demo_data
from app.services.image_service import ImageValidationError

TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
# Explicit security guarantee: Jinja2 autoescape is always active for HTML templates.
templates.env.autoescape = True

router = APIRouter(tags=["pages"])


async def _base_context(request: Request, container: AppContainer, active_page: str) -> Dict[str, Any]:
    unread_count = await container.repo.count_unread_notifications()
    matches = await container.repo.list_matches()
    open_matches_count = sum(1 for m in matches if m.status != ItemStatus.CLOSED)
    return {
        "request": request,
        "active_page": active_page,
        "unread_notifications": unread_count,
        "open_matches_count": open_matches_count,
        "gemini_configured": container.gemini.is_configured,
        "storage_backend": container.repo.backend_name,
        "flash_message": request.query_params.get("msg", ""),
        "flash_type": request.query_params.get("msg_type", "info"),
    }


@router.get("/", response_class=HTMLResponse)
async def home_dashboard(
    request: Request,
    container: AppContainer = Depends(get_container),
) -> HTMLResponse:
    """Home dashboard with platform KPIs, quick actions, matches, and recent agent activity."""
    ctx = await _base_context(request, container, "home")
    all_items = await container.repo.list_items()
    matches = await container.repo.list_matches()
    logs = await container.repo.list_logs(limit=8)

    open_lost = sum(
        1 for i in all_items if i.item_type == ItemType.LOST and i.status != ItemStatus.CLOSED
    )
    open_found = sum(
        1 for i in all_items if i.item_type == ItemType.FOUND and i.status != ItemStatus.CLOSED
    )
    verified_or_recovered = sum(
        1
        for m in matches
        if m.status in {ItemStatus.VERIFIED, ItemStatus.HANDED_OVER, ItemStatus.CLOSED}
    )

    hydrated_matches = []
    for m in matches[:4]:
        hm = await hydrate_match(container, m)
        if hm is not None:
            hydrated_matches.append(hm)

    ctx.update(
        {
            "stats": {
                "open_lost": open_lost,
                "open_found": open_found,
                "total_matches": len(matches),
                "recovered_count": verified_or_recovered,
            },
            "recent_matches": hydrated_matches,
            "recent_logs": logs,
        }
    )
    return templates.TemplateResponse(request, "index.html", ctx)


@router.post("/demo/seed")
async def page_seed_demo(container: AppContainer = Depends(get_container)) -> RedirectResponse:
    """Seed realistic demo items and redirect to dashboard."""
    counts = await seed_demo_data(container.repo, container.orchestrator)
    msg = quote_plus(
        f"Seeded {counts['items_created']} demo items and detected {counts['matches_created']} autonomous match(es)."
    )
    return RedirectResponse(url=f"/?msg={msg}&msg_type=success", status_code=303)


@router.get("/report/{item_type_str}", response_class=HTMLResponse)
async def report_item_page(
    request: Request,
    item_type_str: str,
    container: AppContainer = Depends(get_container),
) -> HTMLResponse:
    """Render Report Lost or Report Found page."""
    if item_type_str not in ("lost", "found"):
        ctx = await _base_context(request, container, "home")
        ctx["error_message"] = "Invalid report type."
        return templates.TemplateResponse(request, "error.html", ctx, status_code=404)

    ctx = await _base_context(request, container, f"report_{item_type_str}")
    now_local = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M")
    ctx.update(
        {
            "item_type": item_type_str,
            "campus_zones": CAMPUS_ZONES,
            "categories": ITEM_CATEGORIES,
            "default_event_time": now_local,
            "form_values": {},
            "errors": [],
        }
    )
    return templates.TemplateResponse(request, "report.html", ctx)


@router.post("/report/{item_type_str}", response_class=HTMLResponse)
async def submit_report_page(
    request: Request,
    item_type_str: str,
    title: str = Form(""),
    description: str = Form(""),
    private_verification_clues: str = Form(""),
    category_hint: Optional[str] = Form(default=None),
    campus_zone: str = Form(""),
    location_detail: Optional[str] = Form(default=None),
    latitude: Optional[str] = Form(default=None),
    longitude: Optional[str] = Form(default=None),
    event_time: str = Form(""),
    reporter_name: str = Form(""),
    reporter_email: str = Form(""),
    image: Optional[UploadFile] = File(default=None),
    container: AppContainer = Depends(get_container),
) -> Any:
    """Validate and submit a lost or found report through the Orchestrator."""
    if item_type_str not in ("lost", "found"):
        ctx = await _base_context(request, container, "home")
        ctx["error_message"] = "Invalid report type."
        return templates.TemplateResponse(request, "error.html", ctx, status_code=404)

    errors: List[str] = []
    parsed_lat: Optional[float] = None
    parsed_lon: Optional[float] = None
    parsed_time: Optional[datetime] = None

    try:
        if latitude and latitude.strip():
            parsed_lat = float(latitude)
        if longitude and longitude.strip():
            parsed_lon = float(longitude)
    except ValueError:
        errors.append("Latitude and longitude must be valid numbers.")

    try:
        parsed_time = datetime.fromisoformat(event_time)
    except ValueError:
        errors.append("Please enter a valid date and time.")

    payload: Optional[ItemCreate] = None
    if not errors and parsed_time is not None:
        try:
            payload = ItemCreate(
                item_type=ItemType(item_type_str),
                title=title,
                description=description,
                private_verification_clues=private_verification_clues if item_type_str == "found" else [],  # type: ignore[arg-type]
                category_hint=category_hint or None,
                campus_zone=campus_zone,
                location_detail=location_detail or None,
                latitude=parsed_lat,
                longitude=parsed_lon,
                event_time=parsed_time,
                reporter_name=reporter_name,
                reporter_email=reporter_email,
            )
            if item_type_str == "found" and not payload.private_verification_clues:
                errors.append(
                    "private_verification_clues: Please provide 1–2 private verification clues for found items."
                )
                payload = None
        except ValidationError as exc:
            for err in exc.errors():
                loc = ".".join(str(x) for x in err.get("loc", []))
                errors.append(f"{loc}: {err.get('msg')}")

    image_bytes: Optional[bytes] = None
    content_type: Optional[str] = None
    if image is not None and image.filename:
        image_bytes = await image.read(container.settings.max_upload_bytes + 1)
        content_type = image.content_type

    if not errors and payload is not None:
        try:
            outcome = await container.orchestrator.submit_report(
                payload=payload,
                image_bytes=image_bytes,
                declared_content_type=content_type,
            )
            matches_found = len(outcome["matches"])  # type: ignore[arg-type]
            if matches_found > 0:
                msg = quote_plus(
                    f"Report submitted! Intake & Matching Agents found {matches_found} candidate match(es)."
                )
                return RedirectResponse(url=f"/matches?msg={msg}&msg_type=success", status_code=303)
            msg = quote_plus("Report submitted! Intake Agent stored attributes and is monitoring for matches.")
            return RedirectResponse(
                url=f"/my-items?email={quote_plus(payload.reporter_email)}&msg={msg}&msg_type=success",
                status_code=303,
            )
        except ImageValidationError as exc:
            errors.append(str(exc))

    ctx = await _base_context(request, container, f"report_{item_type_str}")
    ctx.update(
        {
            "item_type": item_type_str,
            "campus_zones": CAMPUS_ZONES,
            "categories": ITEM_CATEGORIES,
            "default_event_time": event_time or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M"),
            "form_values": {
                "title": title,
                "description": description,
                "private_verification_clues": private_verification_clues,
                "category_hint": category_hint or "",
                "campus_zone": campus_zone,
                "location_detail": location_detail or "",
                "latitude": latitude or "",
                "longitude": longitude or "",
                "event_time": event_time,
                "reporter_name": reporter_name,
                "reporter_email": reporter_email,
            },
            "errors": errors,
        }
    )
    return templates.TemplateResponse(request, "report.html", ctx, status_code=400)


@router.get("/my-items", response_class=HTMLResponse)
async def my_items_page(
    request: Request,
    email: Optional[str] = None,
    item_type: Optional[str] = None,
    container: AppContainer = Depends(get_container),
) -> HTMLResponse:
    """List user's items (or all items) with lifecycle status badges and without hidden details."""
    ctx = await _base_context(request, container, "my_items")
    all_items = await container.repo.list_items()
    known_emails = sorted({i.reporter_email for i in all_items})

    parsed_type = ItemType(item_type) if item_type in ("lost", "found") else None
    filtered = await container.repo.list_items(
        item_type=parsed_type,
        reporter_email=email.strip() if email and email.strip() else None,
    )
    ctx.update(
        {
            "items": [i.to_public() for i in filtered],
            "selected_email": (email or "").strip(),
            "selected_type": item_type or "",
            "known_emails": known_emails,
        }
    )
    return templates.TemplateResponse(request, "my_items.html", ctx)


@router.get("/matches", response_class=HTMLResponse)
async def matches_page(
    request: Request,
    container: AppContainer = Depends(get_container),
) -> HTMLResponse:
    """Show candidate matches with 0-100 confidence, score breakdown, and plain-English explanation."""
    ctx = await _base_context(request, container, "matches")
    raw_matches = await container.repo.list_matches()
    hydrated = []
    for m in raw_matches:
        hm = await hydrate_match(container, m)
        if hm is not None:
            hydrated.append(hm)
    ctx["matches"] = hydrated
    return templates.TemplateResponse(request, "matches.html", ctx)


@router.get("/matches/{match_id}/verify", response_class=HTMLResponse)
async def verify_match_page(
    request: Request,
    match_id: str,
    container: AppContainer = Depends(get_container),
) -> HTMLResponse:
    """Render ownership verification questions and recovery status card."""
    ctx = await _base_context(request, container, "matches")
    match = await container.repo.get_match(match_id)
    if not match:
        ctx["error_message"] = "Match not found."
        return templates.TemplateResponse(request, "error.html", ctx, status_code=404)

    hm = await hydrate_match(container, match)
    if hm is None:
        ctx["error_message"] = "Associated match items could not be found."
        return templates.TemplateResponse(request, "error.html", ctx, status_code=404)
    challenge = await container.repo.get_verification_by_match(match_id)
    if challenge is None:
        found_item = await container.repo.get_item(match.found_item_id)
        if found_item:
            challenge, _, _ = await container.orchestrator.verification.prepare_challenge(
                match, found_item
            )
    recovery_plan = await container.repo.get_recovery_by_match(match_id)

    ctx.update(
        {
            "match": hm,
            "verification": challenge.to_public() if challenge else None,
            "recovery": recovery_plan,
        }
    )
    return templates.TemplateResponse(request, "verify.html", ctx)


@router.post("/matches/{match_id}/verify", response_class=HTMLResponse)
async def submit_verify_page(
    request: Request,
    match_id: str,
    answer_1: str = Form(""),
    answer_2: str = Form(""),
    answer_3: str = Form(""),
    claimant_email: Optional[str] = Form(default=None),
    container: AppContainer = Depends(get_container),
) -> Any:
    """Grade verification answers and redirect with outcome."""
    try:
        outcome = await container.orchestrator.verify_match(
            match_id,
            VerificationSubmit(
                claimant_email=claimant_email or None,
                answers=[answer_1, answer_2, answer_3],
            ),
        )
        result = outcome["result"]
        msg_type = "success" if result.passed else "warning"  # type: ignore[attr-defined]
        msg = quote_plus(result.feedback)  # type: ignore[attr-defined]
        return RedirectResponse(
            url=f"/matches/{match_id}/verify?msg={msg}&msg_type={msg_type}",
            status_code=303,
        )
    except ValueError as exc:
        ctx = await _base_context(request, container, "matches")
        ctx["error_message"] = str(exc)
        return templates.TemplateResponse(request, "error.html", ctx, status_code=404)


@router.post("/matches/{match_id}/recovery")
async def update_recovery_page(
    match_id: str,
    action: str = Form(...),
    container: AppContainer = Depends(get_container),
) -> RedirectResponse:
    """Advance recovery lifecycle (handover or close) from the UI."""
    try:
        plan = await container.orchestrator.update_recovery(
            match_id, RecoveryStatusUpdate(action=action)
        )
        msg = quote_plus(f"Recovery status updated to '{plan.status.value}'.")
        return RedirectResponse(
            url=f"/matches/{match_id}/verify?msg={msg}&msg_type=success",
            status_code=303,
        )
    except (ValueError, ValidationError) as exc:
        msg = quote_plus(str(exc))
        return RedirectResponse(
            url=f"/matches/{match_id}/verify?msg={msg}&msg_type=warning",
            status_code=303,
        )


@router.get("/notifications", response_class=HTMLResponse)
async def notifications_page(
    request: Request,
    email: Optional[str] = None,
    container: AppContainer = Depends(get_container),
) -> HTMLResponse:
    """Render owner & finder notifications page."""
    ctx = await _base_context(request, container, "notifications")
    all_notifs = await container.repo.list_notifications()
    known_emails = sorted({n.recipient_email for n in all_notifs})
    filtered = await container.repo.list_notifications(
        recipient_email=email.strip() if email and email.strip() else None
    )
    ctx.update(
        {
            "notifications": filtered,
            "selected_email": (email or "").strip(),
            "known_emails": known_emails,
        }
    )
    return templates.TemplateResponse(request, "notifications.html", ctx)


@router.post("/notifications/{notification_id}/read")
async def mark_notification_read_page(
    notification_id: str,
    email: Optional[str] = Form(default=None),
    container: AppContainer = Depends(get_container),
) -> RedirectResponse:
    """Mark notification read and return to notifications page."""
    await container.repo.mark_notification_read(notification_id)
    suffix = f"?email={quote_plus(email)}" if email else ""
    return RedirectResponse(url=f"/notifications{suffix}", status_code=303)


@router.get("/agent-log", response_class=HTMLResponse)
async def agent_log_page(
    request: Request,
    container: AppContainer = Depends(get_container),
) -> HTMLResponse:
    """Render the autonomous Agent Activity Log for judges and operators."""
    ctx = await _base_context(request, container, "agent_log")
    ctx["logs"] = await container.repo.list_logs(limit=120)
    return templates.TemplateResponse(request, "agent_log.html", ctx)

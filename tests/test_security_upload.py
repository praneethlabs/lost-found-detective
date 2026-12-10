"""Security tests: upload validation, image resizing, hidden detail redaction, headers, and rate limiting."""

from datetime import datetime, timezone
from pathlib import Path
from typing import Tuple

from fastapi.testclient import TestClient
from PIL import Image

from app.config import Settings
from app.dependencies import build_container
from app.main import create_app
from app.repositories.memory import InMemoryRepository
from tests.conftest import make_test_image_bytes


def test_rejects_spoofed_non_image_upload(fallback_client: TestClient) -> None:
    resp = fallback_client.post(
        "/api/v1/items",
        data={
            "item_type": "found",
            "title": "Suspicious Upload Item",
            "description": "Testing rejection of fake JPEG content.",
            "campus_zone": "main_library",
            "event_time": datetime.now(timezone.utc).isoformat(),
            "reporter_name": "Tester",
            "reporter_email": "tester@campus.edu",
        },
        files={"image": ("evil.jpg", b"#!/bin/sh\nrm -rf /", "image/jpeg")},
    )
    assert resp.status_code == 400
    assert "Only JPEG, PNG, and WEBP" in resp.json()["detail"]


def test_rejects_oversized_upload(tmp_path: Path) -> None:
    small_limit_settings = Settings(
        local_upload_dir=str(tmp_path / "uploads"),
        auto_seed_on_startup=False,
        max_upload_bytes=500,
    )
    container = build_container(settings=small_limit_settings, repo_override=InMemoryRepository())
    app = create_app(settings=small_limit_settings, container_override=container)
    with TestClient(app) as client:
        big_png = make_test_image_bytes("PNG", size=(600, 600))
        assert len(big_png) > 500
        resp = client.post(
            "/api/v1/items",
            data={
                "item_type": "found",
                "title": "Oversized Photo Item",
                "description": "Testing upload size enforcement.",
                "campus_zone": "main_library",
                "event_time": datetime.now(timezone.utc).isoformat(),
                "reporter_name": "Tester",
                "reporter_email": "tester@campus.edu",
            },
            files={"image": ("big.png", big_png, "image/png")},
        )
        assert resp.status_code == 400
        assert "maximum allowed size" in resp.json()["detail"]


def test_resizes_large_valid_image_on_upload(tmp_path: Path) -> None:
    settings = Settings(local_upload_dir=str(tmp_path / "uploads"), auto_seed_on_startup=False)
    container = build_container(settings=settings, repo_override=InMemoryRepository())
    app = create_app(settings=settings, container_override=container)
    with TestClient(app) as client:
        large_img = make_test_image_bytes("JPEG", size=(2048, 1536))
        resp = client.post(
            "/api/v1/items",
            data={
                "item_type": "found",
                "title": "Large Camera Photo",
                "description": "Found a silver Canon camera near Arts Hall.",
                "campus_zone": "arts_hall",
                "event_time": datetime.now(timezone.utc).isoformat(),
                "reporter_name": "Dana",
                "reporter_email": "dana@campus.edu",
            },
            files={"image": ("photo.jpg", large_img, "image/jpeg")},
        )
        assert resp.status_code == 201
        saved_files = list((tmp_path / "uploads").glob("*.jpg"))
        assert len(saved_files) == 1
        with Image.open(saved_files[0]) as resized:
            assert max(resized.size) <= 1024


def test_private_clues_never_exposed_to_claimants_across_all_surfaces(
    mocked_gemini_client: Tuple[TestClient, object],
) -> None:
    client, _ = mocked_gemini_client
    now = datetime.now(timezone.utc).isoformat()
    clue_1 = "BLUE_COMET_STICKER_77"
    clue_2 = "SERIAL_HINGE_9941"

    r_lost = client.post(
        "/api/v1/items",
        data={
            "item_type": "lost",
            "title": "Apple AirPods Pro",
            "description": "White Apple AirPods Pro case lost at Main Library.",
            "campus_zone": "main_library",
            "event_time": now,
            "reporter_name": "Owner",
            "reporter_email": "owner@campus.edu",
        },
    )
    assert r_lost.status_code == 201

    r_found = client.post(
        "/api/v1/items",
        data={
            "item_type": "found",
            "title": "Apple AirPods Pro",
            "description": "White Apple AirPods Pro case found at Main Library.",
            "private_verification_clues": f"{clue_1}\n{clue_2}",
            "campus_zone": "main_library",
            "event_time": now,
            "reporter_name": "Finder",
            "reporter_email": "finder@campus.edu",
        },
    )
    assert r_found.status_code == 201
    found_id = r_found.json()["item"]["id"]

    # Private clues are stored separately from the ordinary ItemInternal record
    repo = client.app.state.container.repo  # type: ignore[attr-defined]
    import asyncio

    stored_item = asyncio.run(repo.get_item(found_id))
    stored_clues = asyncio.run(repo.get_private_clues(found_id))
    assert stored_clues == [clue_1, clue_2]
    assert clue_1 not in stored_item.model_dump_json()
    assert clue_2 not in stored_item.model_dump_json()

    matches = client.get("/api/v1/matches").json()
    assert len(matches) == 1
    match_id = matches[0]["id"]

    # Check every JSON API endpoint
    api_surfaces = [
        r_found.text,
        client.get("/api/v1/items").text,
        client.get(f"/api/v1/items/{found_id}").text,
        client.get("/api/v1/matches").text,
        client.get(f"/api/v1/matches/{match_id}/verification").text,
        client.get("/api/v1/notifications").text,
        client.get("/api/v1/agent-logs").text,
    ]
    for payload_text in api_surfaces:
        assert clue_1 not in payload_text
        assert clue_2 not in payload_text
        assert "hidden_details" not in payload_text
        assert "expected_answer" not in payload_text

    # Check every HTML UI page seen by claimants or operators
    for page in (
        "/",
        "/my-items",
        "/matches",
        f"/matches/{match_id}/verify",
        "/notifications",
        "/agent-log",
    ):
        html = client.get(page).text
        assert clue_1 not in html
        assert clue_2 not in html
        assert "expected_answer" not in html


def test_security_headers_and_rate_limiter(tmp_path: Path) -> None:
    rl_settings = Settings(
        local_upload_dir=str(tmp_path / "uploads"),
        auto_seed_on_startup=False,
        rate_limit_requests=3,
        rate_limit_window_seconds=60,
    )
    container = build_container(settings=rl_settings, repo_override=InMemoryRepository())
    app = create_app(settings=rl_settings, container_override=container)
    with TestClient(app) as client:
        for _ in range(3):
            r = client.get("/api/v1/health")
            assert r.status_code == 200
            assert r.headers["X-Content-Type-Options"] == "nosniff"
            assert r.headers["X-Frame-Options"] == "DENY"
            assert "Content-Security-Policy" in r.headers

        blocked = client.get("/api/v1/health")
        assert blocked.status_code == 429


def test_firestore_flag_without_credentials_falls_back_to_in_memory(tmp_path: Path) -> None:
    fs_settings = Settings(
        use_firestore=True,
        google_cloud_project="nonexistent-test-project",
        local_upload_dir=str(tmp_path / "uploads"),
    )
    container = build_container(settings=fs_settings)
    assert container.repo.backend_name == "in-memory"


def test_demo_seed_generates_unpredictable_runtime_clues_kept_server_side_only(
    fallback_client: TestClient,
) -> None:
    import asyncio

    # Run 1
    assert fallback_client.post("/api/v1/demo/seed").status_code == 200
    repo = fallback_client.app.state.container.repo  # type: ignore[attr-defined]
    found_items = asyncio.run(repo.list_items())
    clues_run1 = {
        i.id: asyncio.run(repo.get_private_clues(i.id))
        for i in found_items
        if i.item_type.value == "found"
    }
    assert all(len(c) == 2 for c in clues_run1.values())

    # Verify none of the runtime-generated clues appear in any API or HTML response
    all_secret_tokens = [clue for clues in clues_run1.values() for clue in clues]
    matches = fallback_client.get("/api/v1/matches").json()
    public_surfaces = [
        fallback_client.get("/api/v1/items").text,
        fallback_client.get("/api/v1/matches").text,
        fallback_client.get("/api/v1/notifications").text,
        fallback_client.get("/api/v1/agent-logs").text,
        fallback_client.get("/").text,
        fallback_client.get("/my-items").text,
        fallback_client.get("/matches").text,
        fallback_client.get("/notifications").text,
        fallback_client.get("/agent-log").text,
    ]
    for m in matches:
        public_surfaces.append(fallback_client.get(f"/api/v1/matches/{m['id']}/verification").text)
        public_surfaces.append(fallback_client.get(f"/matches/{m['id']}/verify").text)

    for secret in all_secret_tokens:
        for surface in public_surfaces:
            assert secret not in surface

    # Run 2: clues must be regenerated unpredictably at runtime
    assert fallback_client.post("/api/v1/demo/seed").status_code == 200
    found_items_2 = asyncio.run(repo.list_items())
    clues_run2 = [
        tuple(asyncio.run(repo.get_private_clues(i.id)))
        for i in found_items_2
        if i.item_type.value == "found"
    ]
    assert set(tuple(v) for v in clues_run1.values()) != set(clues_run2)


def test_readonly_filesystem_startup_fallback(monkeypatch, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    import errno

    monkeypatch.setenv("VERCEL", "1")
    orig_mkdir = Path.mkdir

    def guarded_mkdir(self: Path, *args, **kwargs) -> None:  # type: ignore[no-untyped-def]
        if str(self) == "uploads":
            raise OSError(errno.EROFS, "Read-only file system")
        return orig_mkdir(self, *args, **kwargs)

    monkeypatch.setattr(Path, "mkdir", guarded_mkdir)
    settings = Settings(local_upload_dir="uploads", auto_seed_on_startup=True)
    app = create_app(settings=settings)
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        assert client.get("/").status_code == 200
        assert client.get("/static/css/styles.css").status_code == 200
        items = client.get("/api/v1/items").json()
        assert len(items) == 6
        assert any(str(i["image_url"]).startswith("data:image/png;base64,") for i in items)

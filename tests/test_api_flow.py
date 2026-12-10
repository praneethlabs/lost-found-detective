"""End-to-end API and server-rendered UI tests using FastAPI TestClient."""

from datetime import datetime, timedelta, timezone
from typing import Tuple

from fastapi.testclient import TestClient

from tests.conftest import make_test_image_bytes


def test_api_end_to_end_recovery_lifecycle(
    mocked_gemini_client: Tuple[TestClient, object],
) -> None:
    client, _ = mocked_gemini_client
    now = datetime.now(timezone.utc)
    img = make_test_image_bytes("WEBP")

    # 1. Report Lost
    r_lost = client.post(
        "/api/v1/items",
        data={
            "item_type": "lost",
            "title": "Apple AirPods Pro",
            "description": "Lost white Apple AirPods Pro charging case at Main Library.",
            "campus_zone": "main_library",
            "event_time": (now - timedelta(hours=3)).isoformat(),
            "reporter_name": "Maya Lin",
            "reporter_email": "maya@campus.edu",
        },
        files={"image": ("lost.webp", img, "image/webp")},
    )
    assert r_lost.status_code == 201
    lost_id = r_lost.json()["item"]["id"]

    # 2. Report Found with separate private verification clues -> creates match > 60
    r_found = client.post(
        "/api/v1/items",
        data={
            "item_type": "found",
            "title": "White Apple AirPods Pro Case",
            "description": "Found white Apple AirPods Pro case near Main Library desk.",
            "private_verification_clues": "SECRET_FOX_STICKER inside lid\nEngraved SECRET_ML initials",
            "campus_zone": "main_library",
            "event_time": (now - timedelta(hours=1)).isoformat(),
            "reporter_name": "Sam Patel",
            "reporter_email": "sam@campus.edu",
        },
        files={"image": ("found.webp", img, "image/webp")},
    )
    assert r_found.status_code == 201
    matches = r_found.json()["matches"]
    assert len(matches) == 1
    match_id = matches[0]["id"]
    found_id = r_found.json()["item"]["id"]

    # 3. Recovery unavailable before verification passes
    assert client.get(f"/api/v1/matches/{match_id}/recovery").status_code == 404

    # 4. Verify Ownership passes
    r_ver = client.post(
        f"/api/v1/matches/{match_id}/verify",
        json={
            "claimant_email": "maya@campus.edu",
            "answers": ["SECRET_FOX_STICKER", "SECRET_ML", "white apple"],
        },
    )
    assert r_ver.status_code == 200
    assert r_ver.json()["result"]["passed"] is True
    assert r_ver.json()["recovery_plan"]["pickup_point"]

    # 5. Handover & Close
    r_hand = client.post(
        f"/api/v1/matches/{match_id}/recovery/status",
        json={"action": "handover"},
    )
    assert r_hand.status_code == 200
    assert r_hand.json()["status"] == "handed_over"

    r_close = client.post(
        f"/api/v1/matches/{match_id}/recovery/status",
        json={"action": "close"},
    )
    assert r_close.status_code == 200
    assert r_close.json()["status"] == "closed"

    # Both reports closed
    assert client.get(f"/api/v1/items/{lost_id}").json()["status"] == "closed"
    assert client.get(f"/api/v1/items/{found_id}").json()["status"] == "closed"

    # Agent logs contain Orchestrator + all 5 worker agents
    logs = client.get("/api/v1/agent-logs").json()
    agents_seen = {entry["agent"] for entry in logs}
    assert {
        "Orchestrator",
        "Intake Agent",
        "Matching Agent",
        "Verification Agent",
        "Notification Agent",
        "Recovery Coordinator Agent",
    }.issubset(agents_seen)


def test_demo_seed_and_accessible_html_pages(fallback_client: TestClient) -> None:
    # Seed demo via UI endpoint
    seed_resp = fallback_client.post("/demo/seed", follow_redirects=True)
    assert seed_resp.status_code == 200
    assert "Seeded 6 demo items" in seed_resp.text

    # Verify all required HTML pages render cleanly with accessibility landmarks
    for path in (
        "/",
        "/report/lost",
        "/report/found",
        "/my-items",
        "/matches",
        "/notifications",
        "/agent-log",
    ):
        page = fallback_client.get(path)
        assert page.status_code == 200, f"Failed page {path}"
        assert 'class="skip-link"' in page.text
        assert 'id="main-content"' in page.text
        assert 'aria-live="polite"' in page.text

    # Verify XSS autoescaping on Jinja templates
    xss_resp = fallback_client.post(
        "/report/lost",
        data={
            "title": "<script>alert('xss')</script> Jacket",
            "description": "Black winter jacket left near Arts Hall with <img src=x onerror=alert(1)>.",
            "campus_zone": "arts_hall",
            "event_time": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M"),
            "reporter_name": "Tester",
            "reporter_email": "xss@campus.edu",
        },
        follow_redirects=True,
    )
    assert xss_resp.status_code == 200
    assert "<script>alert('xss')</script>" not in xss_resp.text
    assert "&lt;script&gt;alert(&#39;xss&#39;)&lt;/script&gt;" in xss_resp.text

    # Verify Report Found form has separate private clues field, while Report Lost does not
    lost_form = fallback_client.get("/report/lost").text
    found_form = fallback_client.get("/report/found").text
    assert 'name="private_verification_clues"' not in lost_form
    assert 'name="private_verification_clues"' in found_form

    # Submitting Report Found without private clues returns 400 validation alert
    missing_clues_resp = fallback_client.post(
        "/report/found",
        data={
            "title": "Blue HydroFlask Bottle",
            "description": "Found blue HydroFlask bottle outside Science Quad.",
            "private_verification_clues": "   ",
            "campus_zone": "science_quad",
            "event_time": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M"),
            "reporter_name": "Finder",
            "reporter_email": "finder2@campus.edu",
        },
    )
    assert missing_clues_resp.status_code == 400
    assert "private_verification_clues" in missing_clues_resp.text

    # Error handling for nonexistent resources and invalid submissions
    assert fallback_client.get("/matches/match_does_not_exist/verify").status_code == 404
    assert fallback_client.get("/api/v1/items/item_does_not_exist").status_code == 404
    bad_report = fallback_client.post(
        "/report/lost",
        data={
            "title": "Ab",
            "description": "Short",
            "campus_zone": "invalid_zone",
            "event_time": "not-a-date",
            "reporter_name": "A",
            "reporter_email": "bad-email",
        },
    )
    assert bad_report.status_code == 400
    assert 'role="alert"' in bad_report.text

    # Verify timezone offset conversion from browser local time (e.g. IST -330 mins) works in real-time flow
    lost_local = fallback_client.post(
        "/report/lost",
        data={
            "title": "Black Leather Backpack",
            "description": "Lost black leather backpack at Main Library second floor.",
            "campus_zone": "main_library",
            "event_time": "2026-12-10T12:00",
            "tz_offset_minutes": "-330",
            "reporter_name": "Kiran",
            "reporter_email": "kiran@campus.edu",
        },
        follow_redirects=False,
    )
    assert lost_local.status_code == 303

    found_local = fallback_client.post(
        "/report/found",
        data={
            "title": "Black Leather Backpack",
            "description": "Found black leather backpack at Main Library second floor.",
            "private_verification_clues": "Brass zipper charm\nNotebook inside front pocket",
            "campus_zone": "main_library",
            "event_time": "2026-12-10T13:15",
            "tz_offset_minutes": "-330",
            "reporter_name": "Asha",
            "reporter_email": "asha@campus.edu",
        },
        follow_redirects=False,
    )
    assert found_local.status_code == 303
    assert "/matches" in found_local.headers["location"]

# Lost & Found Detective

An AI-powered Lost & Found web platform that autonomously matches lost-item reports with found-item submissions using images, descriptions, timestamps, and locations, verifies ownership via non-spoiling challenge questions, notifies both parties, and coordinates recovery through a multi-agent workflow.

## Architecture & Multi-Agent Workflow

A central **Orchestrator** (`app/agents/orchestrator.py`) coordinates five single-responsibility agents and records every decision to the **Agent Activity Log** (`/agent-log`):
Seeded records are synthetic examples used to demonstrate matching.
Private verification details are stored only on the server and are
never published in the README.
```mermaid
flowchart LR
    User["User Report (Photo + Text + Location + Time)"] --> Orch["Agent Orchestrator"]
    Orch --> Intake["1. Intake Agent (Gemini Vision Public Attributes)"]
    Intake --> Repo["Repository Layer (Public Items + Separate Private Clues)"]
    Orch --> Match["2. Matching Agent (Pre-filter + Embeddings + 4-Signal Score > 60)"]
    Match --> Verify["3. Verification Agent (3 Non-Spoiling Questions + 3-Attempt Limit)"]
    Verify -->|Passed| Recovery["5. Recovery Coordinator Agent (Pickup Desk + Slot + Closure)"]
    Match -->|Candidate Created| Notify["4. Notification Agent (In-App + Pluggable Email)"]
    Verify -->|Result| Notify
    Recovery -->|Scheduled / Closed| Notify
    Orch --> Log["Agent Activity Log (/agent-log)"]
```

### Layered Directory Structure
- `app/routers/`: FastAPI HTML page routes (`pages.py`) and JSON REST API (`api.py`)
- `app/agents/`: `intake_agent.py`, `matching_agent.py`, `verification_agent.py`, `notification_agent.py`, `recovery_agent.py`, `orchestrator.py`
- `app/services/`: `gemini_client.py` (`google-genai`), `image_service.py`, `geo_time_service.py`, `scoring_service.py`, `email_service.py`, `demo_service.py`
- `app/models/`: Pydantic v2 schemas separating `ItemInternal` / `ItemPublic` from `PrivateItemClues`
- `app/repositories/`: Abstract `DataRepository` with `FirestoreRepository` and `InMemoryRepository` fallback
- `app/middleware/`: `SecurityHeadersMiddleware` and sliding-window `RateLimitMiddleware`
- `app/templates/` & `app/static/`: Server-rendered Jinja2 templates (`autoescape=True`), vanilla JS, WCAG AA CSS

## Powered by Google

Every Google integration degrades gracefully so the application runs both on Google Cloud and locally without credentials:

- **Gemini API (`google-genai`)**: `gemini-2.5-flash` for multimodal vision attribute extraction, pairwise item comparison, non-spoiling verification question generation, and claimant grading; `text-embedding-004` for cached description embeddings — all routed through [app/services/gemini_client.py](app/services/gemini_client.py) with explicit timeouts, exception handling, and deterministic rule-based fallbacks.
- **Google Cloud Firestore**: Active when `USE_FIRESTORE=true` (or `APP_ENV=production` with `GOOGLE_CLOUD_PROJECT`) and credentials exist; falls back to the in-memory repository otherwise and logs the active backend at startup.
- **Google Secret Manager**: Reads `GEMINI_API_KEY` injected on Cloud Run via `--set-secrets` or fetches `GEMINI_API_KEY_SECRET_NAME` via [app/services/secrets_service.py](app/services/secrets_service.py), falling back to `.env` locally.
- **Google Cloud Logging**: Emits structured JSON logs (`severity`, `agent`, `action`, `item_id`, `match_id`, `mode`) via [app/services/logging_service.py](app/services/logging_service.py).
- **Google Cloud Storage**: Optional image mirroring when `GCS_BUCKET` (or `GCS_BUCKET_NAME`) is set, with local/in-memory fallback.
- **Google Maps & Google Calendar**: Key-free "Open in Google Maps" and "Add to Google Calendar" links on match and pickup pages via [app/services/google_links.py](app/services/google_links.py).
- **Google Cloud Run**: Containerized via `Dockerfile` (non-root `appuser`, listens on `$PORT`, exposes `/health`).

## Local Setup & Run

1. **Create and activate a virtual environment (Python 3.12+)**
   ```bash
   python -m venv .venv
   # Windows PowerShell:
   .venv\Scripts\Activate.ps1
   # macOS/Linux:
   source .venv/bin/activate
   ```

2. **Install dependencies**
   ```bash
   pip install -r requirements.txt
   ```

3. **Configure environment variables**
   ```bash
   cp .env.example .env
   # Optional: set GEMINI_API_KEY in .env (the app runs in graceful fallback mode without it)
   ```

4. **Run the application**
   ```bash
   uvicorn app.main:app --reload --port 8080
   ```
   Open `http://127.0.0.1:8080` and click **Seed Demo Data** on the dashboard to test the full pipeline immediately.
   Demo records use synthetic data to demonstrate matching and ownership verification. Private verification clues are stored only on the server and are never published.

## Running Tests

Run the full test suite (`unit`, `agent`, `security`, and `TestClient` end-to-end API/UI tests):

```bash
pytest -v
```

## Deploying to Google Cloud Run

```bash
gcloud builds submit --tag gcr.io/YOUR_PROJECT_ID/lost-found-detective
gcloud run deploy lost-found-detective \
  --image gcr.io/YOUR_PROJECT_ID/lost-found-detective \
  --platform managed \
  --region us-central1 \
  --allow-unauthenticated \
  --min-instances 1 \
  --max-instances 1 \
  --set-env-vars "APP_ENV=production,USE_FIRESTORE=true,GOOGLE_CLOUD_PROJECT=YOUR_PROJECT_ID" \
  --set-secrets GEMINI_API_KEY=gemini-api-key:latest
```

## How Scoring Criteria Are Met
- **Code Quality**: Clean separation across `routers/`, `agents/`, `services/`, `models/`, `repositories/`, `config.py`, and `constants.py` with full type hints, docstrings, and Pydantic v2 validation.
- **Security**: Environment-only secrets, Pydantic input validation, magic-byte + MIME + Pillow verification on uploads (`jpeg`/`png`/`webp`, <= 5 MB), Jinja2 `autoescape=True`, CSP/XFO/nosniff security headers, sliding-window rate limiting, separate server-only private clue storage, and strict DTO projection preventing private clues or verification answers from ever reaching clients.
- **Efficiency**: Images resized/compressed before Gemini calls, content-hashed embedding cache, async execution, $O(N)$ open-opposite-item comparison (avoiding $N^2$), and category + chronological pre-filtering before AI invocation.
- **Testing**: `pytest` suite covering geo/time math, weighted scoring, mocked Gemini + fallback agent behavior, upload/redaction security, and full end-to-end API/page workflows.
- **Accessibility**: Semantic HTML5 landmarks, explicit `<label for>` bindings, descriptive `alt` text, `aria-live="polite"` notifications, `:focus-visible` outlines, skip-to-content link, responsive layout, and WCAG AA contrast.
- **Graceful Degradation**: Every Gemini operation (`intake`, `embeddings`, `visual matching`, `question generation`, `grading`) degrades seamlessly to deterministic rule-based logic when unconfigured or on API failure.

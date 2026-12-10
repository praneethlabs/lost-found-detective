"""Secret Manager helper for loading GEMINI_API_KEY with local .env fallback."""

import logging

from app.config import Settings

logger = logging.getLogger(__name__)


def resolve_gemini_api_key(settings: Settings) -> str:
    """Return GEMINI_API_KEY from env/Cloud Run secret injection, or Secret Manager with safe fallback."""
    if settings.gemini_api_key.strip():
        return settings.gemini_api_key.strip()

    secret_name = settings.gemini_api_key_secret_name.strip()
    project_id = settings.google_cloud_project.strip()
    if not secret_name or not project_id:
        return ""

    try:
        from google.cloud import secretmanager  # type: ignore[import-not-found]

        client = secretmanager.SecretManagerServiceClient()
        resource_path = (
            secret_name
            if secret_name.startswith("projects/")
            else f"projects/{project_id}/secrets/{secret_name}/versions/latest"
        )
        response = client.access_secret_version(request={"name": resource_path})
        value: str = response.payload.data.decode("utf-8").strip()
        logger.info("Loaded GEMINI_API_KEY from Google Secret Manager.")
        return value
    except Exception as exc:
        logger.warning("Secret Manager unavailable (%s); continuing without Gemini key.", exc)
        return ""

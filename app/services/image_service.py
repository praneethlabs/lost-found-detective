"""Image upload validation, resizing/compression, and storage (local/tmp or GCS)."""

import base64
import io
import logging
import os
import tempfile
from pathlib import Path
from typing import Optional, Tuple
from uuid import uuid4

from PIL import Image, ImageOps, UnidentifiedImageError

from app.constants import (
    ALLOWED_IMAGE_MIME_TYPES,
    IMAGE_COMPRESSION_QUALITY,
    MAX_IMAGE_DIMENSION_PX,
    MIME_TO_EXTENSION,
)

logger = logging.getLogger(__name__)


class ImageValidationError(ValueError):
    """Raised when an uploaded image fails security or format validation."""


def is_serverless_runtime() -> bool:
    """Detect read-only serverless runtimes such as Vercel or AWS Lambda."""
    return bool(os.getenv("VERCEL") or os.getenv("AWS_LAMBDA_FUNCTION_NAME"))


def resolve_writable_upload_dir(preferred_dir: str = "uploads") -> Path:
    """Resolve a writable directory for uploaded images, falling back to /tmp on read-only filesystems."""
    fallback_dir = Path(tempfile.gettempdir()) / "lfd_uploads"
    if is_serverless_runtime() and preferred_dir == "uploads":
        try:
            fallback_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        return fallback_dir

    candidate = Path(preferred_dir)
    try:
        candidate.mkdir(parents=True, exist_ok=True)
        probe = candidate / ".write_probe"
        probe.touch()
        probe.unlink(missing_ok=True)
        return candidate
    except OSError as exc:
        logger.warning(
            "Upload directory '%s' is not writable (%s); falling back to '%s'.",
            candidate,
            exc,
            fallback_dir,
        )
        try:
            fallback_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        return fallback_dir


def detect_mime_from_magic_bytes(data: bytes) -> Optional[str]:
    """Verify image type via magic byte signatures rather than trusting headers."""
    if len(data) < 12:
        return None
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


class ImageService:
    """Validates, sanitizes, resizes, and stores uploaded images."""

    def __init__(
        self,
        local_dir: str = "uploads",
        max_upload_bytes: int = 5 * 1024 * 1024,
        gcs_bucket_name: str = "",
    ) -> None:
        self._local_dir = resolve_writable_upload_dir(local_dir)
        self._max_upload_bytes = max_upload_bytes
        self._gcs_bucket_name = gcs_bucket_name.strip()

    def validate_and_process(
        self,
        raw_bytes: bytes,
        declared_content_type: Optional[str] = None,
    ) -> Tuple[bytes, str]:
        """Validate MIME + magic bytes + size, decode via Pillow, resize, and re-encode safely."""
        if not raw_bytes:
            raise ImageValidationError("Uploaded image file is empty.")
        if len(raw_bytes) > self._max_upload_bytes:
            max_mb = round(self._max_upload_bytes / (1024 * 1024), 2)
            raise ImageValidationError(f"Image exceeds maximum allowed size of {max_mb} MB.")

        detected_mime = detect_mime_from_magic_bytes(raw_bytes)
        if detected_mime not in ALLOWED_IMAGE_MIME_TYPES:
            raise ImageValidationError(
                "Unsupported or invalid image file. Only JPEG, PNG, and WEBP images are allowed."
            )

        if declared_content_type:
            normalized_declared = declared_content_type.split(";")[0].strip().lower()
            if normalized_declared and normalized_declared not in ALLOWED_IMAGE_MIME_TYPES:
                raise ImageValidationError(
                    f"Content-Type '{normalized_declared}' is not allowed. Use JPEG, PNG, or WEBP."
                )

        try:
            with Image.open(io.BytesIO(raw_bytes)) as img:
                img.verify()
            with Image.open(io.BytesIO(raw_bytes)) as img:
                oriented = ImageOps.exif_transpose(img)
                if oriented.mode not in ("RGB", "RGBA"):
                    oriented = oriented.convert("RGB")
                oriented.thumbnail((MAX_IMAGE_DIMENSION_PX, MAX_IMAGE_DIMENSION_PX))

                out_buffer = io.BytesIO()
                if detected_mime == "image/png":
                    oriented.save(out_buffer, format="PNG", optimize=True)
                elif detected_mime == "image/webp":
                    oriented.save(
                        out_buffer, format="WEBP", quality=IMAGE_COMPRESSION_QUALITY, method=4
                    )
                else:
                    if oriented.mode != "RGB":
                        oriented = oriented.convert("RGB")
                    oriented.save(
                        out_buffer,
                        format="JPEG",
                        quality=IMAGE_COMPRESSION_QUALITY,
                        optimize=True,
                    )
                return out_buffer.getvalue(), detected_mime
        except (UnidentifiedImageError, OSError, ValueError) as exc:
            raise ImageValidationError("Uploaded file could not be decoded as a valid image.") from exc

    def save_image(self, processed_bytes: bytes, mime_type: str) -> Tuple[Optional[str], str]:
        """Store sanitized image bytes safely. Returns (local_path_or_none, serve_url)."""
        ext = MIME_TO_EXTENSION.get(mime_type, ".jpg")
        filename = f"{uuid4().hex}{ext}"
        dest = self._local_dir / filename
        saved_path: Optional[str] = None

        try:
            self._local_dir.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(processed_bytes)
            saved_path = str(dest)
        except OSError as exc:
            logger.warning("Could not persist image locally (%s); using inline data URL.", exc)

        if self._gcs_bucket_name:
            try:
                from google.cloud import storage

                client = storage.Client()
                bucket = client.bucket(self._gcs_bucket_name)
                blob = bucket.blob(f"items/{filename}")
                blob.upload_from_string(processed_bytes, content_type=mime_type)
                logger.info("Uploaded image %s to GCS bucket %s", filename, self._gcs_bucket_name)
            except Exception as exc:  # pragma: no cover - optional cloud path
                logger.warning("GCS upload skipped, serving from local/inline storage: %s", exc)

        if is_serverless_runtime() or saved_path is None:
            b64 = base64.b64encode(processed_bytes).decode("ascii")
            return saved_path, f"data:{mime_type};base64,{b64}"

        return saved_path, f"/uploads/{filename}"

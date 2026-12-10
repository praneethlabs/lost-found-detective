"""Vercel Python serverless entrypoint routing all requests to the FastAPI app."""

import sys
import traceback
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

try:
    from app.main import app  # noqa: E402, F401
except Exception:
    traceback.print_exc(file=sys.stderr)
    raise

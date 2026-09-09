"""Vercel entrypoint.

Vercel's Python runtime looks for a module-level ASGI `app`.

The sys.path line is load-bearing. When a serverless runtime loads this file as
the handler, only this file's own directory (api/) lands on sys.path -- not the
project root -- so `from app.main import app` raises ModuleNotFoundError and
every route returns FUNCTION_INVOCATION_FAILED, including endpoints that touch
nothing. Adding the project root explicitly is what makes the `app` package
importable in that environment, and is a no-op when running
`uvicorn app.main:app` locally from the root.
"""

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.main import app  # noqa: E402,F401

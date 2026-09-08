"""Vercel entrypoint.

Vercel's Python runtime looks for a module-level ASGI `app`. Everything else
lives in the `app` package so the same object runs under
`uvicorn app.main:app` locally.
"""

from app.main import app  # noqa: F401

"""Vercel entrypoint.

Vercel's Python runtime looks for a module-level ASGI `app`.

The sys.path line is load-bearing. When a serverless runtime loads this file as
the handler, only this file's own directory (api/) lands on sys.path -- not the
project root -- so `from app.main import app` raises ModuleNotFoundError and
every route returns FUNCTION_INVOCATION_FAILED, including endpoints that touch
nothing. Adding the project root explicitly is what makes the `app` package
importable in that environment, and is a no-op when running
`uvicorn app.main:app` locally from the root.

If the import fails anyway, we serve a tiny ASGI app that reports the traceback
instead of letting the platform swallow it. An import error otherwise surfaces
only as an opaque FUNCTION_INVOCATION_FAILED with no way to tell a missing
module from a bad dependency from an incompatible Python version.
"""

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

try:
    from app.main import app  # noqa: F401
except Exception:  # pragma: no cover - only runs on a broken deployment
    import json
    import os
    import platform
    import traceback

    _DETAIL = {
        "error": "import of app.main failed",
        "traceback": traceback.format_exc().splitlines()[-40:],
        "python": sys.version,
        "platform": platform.platform(),
        "cwd": os.getcwd(),
        "entrypoint_dir": str(Path(__file__).resolve().parent),
        "project_root": str(PROJECT_ROOT),
        "project_root_on_path": str(PROJECT_ROOT) in sys.path,
        "project_root_contents": sorted(
            p.name for p in PROJECT_ROOT.iterdir()
        )
        if PROJECT_ROOT.is_dir()
        else "PROJECT ROOT DOES NOT EXIST",
        "sys_path": sys.path[:15],
        "installed": sorted(
            m
            for m in (
                "fastapi",
                "jinja2",
                "httpx",
                "sqlalchemy",
                "psycopg",
                "multipart",
                "tzdata",
            )
            if __import__("importlib.util", fromlist=["util"]).find_spec(m)
        ),
    }

    async def app(scope, receive, send):  # noqa: F811
        if scope["type"] != "http":
            return
        body = json.dumps(_DETAIL, indent=2, default=str).encode()
        await send(
            {
                "type": "http.response.start",
                "status": 500,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"cache-control", b"no-store"),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})

"""Minimal ASGI function with zero project imports.

A bisect probe: Vercel serves api/*.py as functions at the filesystem step,
before rewrites, so this is reachable at /api/ping independently of the
catch-all. If this works while /api/index fails, the platform and the Python
runtime are fine and the fault is in the application or its dependencies. If
this fails too, the problem is the build or the runtime itself.
"""

import json
import platform
import sys


async def app(scope, receive, send):
    if scope["type"] != "http":
        return
    payload = {
        "ok": True,
        "python": sys.version,
        "platform": platform.platform(),
        "deps": {},
    }
    from importlib.util import find_spec

    for name in ("fastapi", "jinja2", "httpx", "sqlalchemy", "psycopg", "multipart", "tzdata"):
        try:
            payload["deps"][name] = find_spec(name) is not None
        except Exception as exc:
            payload["deps"][name] = f"error: {exc}"

    body = json.dumps(payload, indent=2).encode()
    await send({
        "type": "http.response.start",
        "status": 200,
        "headers": [(b"content-type", b"application/json"), (b"cache-control", b"no-store")],
    })
    await send({"type": "http.response.body", "body": body})

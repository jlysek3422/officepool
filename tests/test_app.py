"""Tests for app wiring that only misbehaves in the deployed environment."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///:memory:")

from fastapi import FastAPI  # noqa: E402

from app.main import mount_static  # noqa: E402


def test_missing_static_directory_does_not_break_the_app(tmp_path):
    """The whole app must still import when public/ is absent.

    Vercel serves /static from its CDN and deliberately excludes public/ from
    the function bundle. StaticFiles raises at construction on a missing
    directory, which crashed the import and returned 500 for every route --
    including /api/health, giving no hint that static files were involved.
    """
    app = FastAPI()
    assert mount_static(app, tmp_path / "does-not-exist") is False
    assert not any(getattr(r, "path", "") == "/static" for r in app.routes)


def test_static_is_mounted_when_the_directory_exists(tmp_path):
    static = tmp_path / "static"
    static.mkdir()
    app = FastAPI()
    assert mount_static(app, static) is True
    assert any(getattr(r, "path", "") == "/static" for r in app.routes)


def test_templates_directory_is_bundled():
    """vercel.json must keep shipping templates/ into the function.

    Jinja2Templates does not complain about a missing directory until render
    time, so a bundling mistake here shows up as a 500 on every page while
    /api/health stays green.
    """
    import json

    config = json.loads(Path("vercel.json").read_text())
    include = config["functions"]["api/index.py"]["includeFiles"]
    assert "templates" in include

    templates = Path("templates")
    assert (templates / "base.html").is_file()
    for name in ("who", "picks", "board", "standings", "admin", "admin_locked"):
        assert (templates / f"{name}.html").is_file(), name


def test_every_page_template_is_reachable_from_a_route():
    """Guard against a route referencing a template that is not there."""
    import re

    rendered = set(re.findall(r'render\(\s*request,\s*"([^"]+)"', Path("app/main.py").read_text()))
    assert rendered, "no render() calls found; did the helper get renamed?"
    for name in rendered:
        assert (Path("templates") / name).is_file(), name


def test_entrypoint_imports_without_path_help():
    """api/index.py must import with only its own directory on sys.path.

    A serverless runtime loads the handler file directly, putting api/ on
    sys.path but not the project root. Without the explicit sys.path line in
    api/index.py, `from app.main import app` raises ModuleNotFoundError and
    every single route -- even ones touching nothing -- returns
    FUNCTION_INVOCATION_FAILED.

    Run in a subprocess from an unrelated working directory with PYTHONPATH
    stripped, so the ambient environment cannot mask the failure the way it
    masked it during development.
    """
    import subprocess
    import sys as _sys

    root = Path(__file__).resolve().parent.parent
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in {"PYTHONPATH", "DATABASE_URL"}
    }
    env["DATABASE_URL"] = "sqlite+pysqlite:///:memory:"

    result = subprocess.run(
        [_sys.executable, str(root / "api" / "index.py")],
        cwd=root.parent,
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, (
        f"entrypoint failed to import:\n{result.stderr[-2000:]}"
    )


def test_app_main_loads_as_a_standalone_entrypoint():
    """app/main.py must import even when the project root is not on sys.path.

    Vercel detects FastAPI and performs its own entrypoint discovery, and
    app/main.py sits in one of the conventional locations it checks. When the
    platform loads that file directly, api/index.py never runs, so its own
    sys.path fix and its self-reporting import fallback are bypassed -- which is
    why a broken import produced an opaque FUNCTION_INVOCATION_FAILED with no
    traceback anywhere.

    Verified to fail with ModuleNotFoundError when the guard is removed.
    """
    import subprocess
    import sys as _sys

    root = Path(__file__).resolve().parent.parent
    env = {
        k: v for k, v in os.environ.items()
        if k not in {"PYTHONPATH", "DATABASE_URL"}
    }
    env["DATABASE_URL"] = "sqlite+pysqlite:///:memory:"

    # Put only app/ on the path, mimicking a platform that loads the file
    # directly, and load it under a foreign module name so no package context
    # can rescue the imports.
    code = (
        "import sys, importlib.util;"
        f"sys.path.insert(0, {str(root / 'app')!r});"
        f"spec = importlib.util.spec_from_file_location('__entry__', {str(root / 'app' / 'main.py')!r});"
        "m = importlib.util.module_from_spec(spec);"
        "spec.loader.exec_module(m);"
        "assert m.app is not None"
    )
    result = subprocess.run(
        [_sys.executable, "-c", code], cwd=root.parent, env=env,
        capture_output=True, text=True,
    )
    assert result.returncode == 0, (
        f"app/main.py cannot load standalone:\n{result.stderr[-2000:]}"
    )


def test_a_malformed_setting_does_not_take_down_the_app():
    """A typo in one environment variable must not be a total outage.

    SEASON was pasted into production as '2-26'. Settings are read at import
    time, so the unguarded int() crashed the module before any route existed
    and every path returned an opaque 500 -- with the cause visible only in the
    platform's runtime log. Bad values now fall back and are reported.
    """
    import subprocess
    import sys as _sys

    root = Path(__file__).resolve().parent.parent
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env.update(
        {
            "SEASON": "2-26",
            "TIE_RULE": "nonsense",
            "DATABASE_URL": "sqlite+pysqlite:///:memory:",
        }
    )
    code = (
        f"import sys; sys.path.insert(0, {str(root)!r});"
        "from app.main import app;"
        "from app.config import get_settings, CONFIG_WARNINGS;"
        "s = get_settings();"
        "assert s.season == 2026, s.season;"
        "assert s.tie_rule == 'no_points', s.tie_rule;"
        "assert any('SEASON' in w for w in CONFIG_WARNINGS), CONFIG_WARNINGS;"
        "assert app is not None"
    )
    result = subprocess.run(
        [_sys.executable, "-c", code], cwd=root.parent, env=env,
        capture_output=True, text=True,
    )
    assert result.returncode == 0, (
        f"a bad SEASON still breaks startup:\n{result.stderr[-2000:]}"
    )

"""FastAPI application: routes, templates, and the admin gate.

Routes live in this one module deliberately. The app is small, and a single
well-sectioned file is easier to pick up after a long gap than a package of
thin router modules -- which matters for something that gets touched a few
times a season.
"""

from __future__ import annotations

import sys
from pathlib import Path as _Path

# Make the `app` package importable no matter which file the platform picks as
# the entrypoint. Vercel detects FastAPI and does its own entrypoint discovery,
# and app/main.py is one of the conventional locations it looks at -- in which
# case api/index.py (and its own sys.path fix) is never executed, and every
# `from app...` import below fails before any route can run.
_PROJECT_ROOT = _Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

import hmac
import logging
import os
from datetime import datetime, timezone, tzinfo
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import optimal, scoring, service, sync
from app.config import BASE_DIR, CONFIG_WARNINGS, get_settings
from app.db import get_session
from app.models import Game, Player
from app.optimal import InputError
from app.service import PickError

logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO"),
    format="%(levelname)s %(name)s %(message)s",
)
logger = logging.getLogger(__name__)

settings = get_settings()

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

# Paths must be derived from __file__: the working directory inside a Vercel
# function is not the project root.
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

def mount_static(application: FastAPI, directory: Path) -> bool:
    """Mount /static, but only if the directory is actually present.

    Vercel serves /static from its CDN at the filesystem step, before the
    request ever reaches this function, so `public/` is deliberately not in the
    function bundle. StaticFiles raises RuntimeError at construction when its
    directory is missing, which would crash the import and 500 every single
    route -- including /api/health -- with no obvious connection to static
    files. Guarding the mount keeps the identical URL working under
    `uvicorn app.main:app` locally without breaking production.

    Returns whether the mount happened.
    """
    if not directory.is_dir():
        logger.info("no static directory at %s; skipping /static mount", directory)
        return False
    application.mount("/static", StaticFiles(directory=str(directory)), name="static")
    return True


mount_static(app, BASE_DIR / "public" / "static")

PLAYER_COOKIE = "pool_player"
ADMIN_COOKIE = "pool_admin"
COOKIE_MAX_AGE = 60 * 60 * 24 * 365


# ---------------------------------------------------------------------------
# Template helpers
# ---------------------------------------------------------------------------


@lru_cache(maxsize=1)
def _display_zone() -> tzinfo:
    """The configured display timezone, falling back to UTC.

    A missing IANA database makes ZoneInfo raise, which would take down every
    page that prints a kickoff time while /api/health stayed green. Times an
    hour off are recoverable; a dead site an hour before kickoff is not.
    """
    try:
        return ZoneInfo(settings.timezone)
    except Exception:
        logger.warning("timezone %r unavailable; showing UTC", settings.timezone)
        return timezone.utc


def _local(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(_display_zone())


def kickoff_label(value: datetime | None) -> str:
    local = _local(value)
    if local is None:
        return ""
    return local.strftime("%a %-I:%M %p").replace("AM", "am").replace("PM", "pm")


def kickoff_day(value: datetime | None) -> str:
    local = _local(value)
    return local.strftime("%A, %B %-d") if local else ""


def percent(value) -> str:
    if value is None:
        return "--"
    try:
        return f"{float(value) * 100:.0f}%"
    except (TypeError, ValueError):
        return "--"


templates.env.filters["kickoff"] = kickoff_label
templates.env.filters["kickoff_day"] = kickoff_day
templates.env.filters["percent"] = percent
templates.env.globals["build_id"] = settings.build_id
templates.env.globals["TEAM"] = scoring.TEAM_ENTRANT
templates.env.globals["TIE"] = scoring.TIE


def render(request: Request, name: str, context: dict) -> HTMLResponse:
    return templates.TemplateResponse(request, name, context)


# ---------------------------------------------------------------------------
# Identity
# ---------------------------------------------------------------------------


def current_player(request: Request, session: Session) -> Player | None:
    slug = request.cookies.get(PLAYER_COOKIE)
    if not slug:
        return None
    return session.scalar(select(Player).where(Player.slug == slug))


def is_admin(request: Request) -> bool:
    if not settings.admin_key:
        return False
    token = request.cookies.get(ADMIN_COOKIE, "")
    return hmac.compare_digest(token, settings.admin_key)


def _set_player_cookie(response, slug: str) -> None:
    response.set_cookie(
        PLAYER_COOKIE, slug, max_age=COOKIE_MAX_AGE, samesite="lax", httponly=False
    )


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------


@app.get("/", response_class=HTMLResponse)
def home(request: Request, me: str | None = None, session: Session = Depends(get_session)):
    """Landing. `?me=dad` is the texted deep link -- one tap, straight to picks."""
    if me:
        known = {p.slug for p in service.get_players(session)}
        if me in known:
            response = RedirectResponse("/picks", status_code=303)
            _set_player_cookie(response, me)
            return response

    if current_player(request, session) is None:
        return RedirectResponse("/who", status_code=303)
    return RedirectResponse("/picks", status_code=303)


@app.get("/who", response_class=HTMLResponse)
def who(request: Request, session: Session = Depends(get_session)):
    return render(request, "who.html", {"players": service.get_players(session)})


@app.post("/who")
def choose_who(who: str = Form(...)):
    response = RedirectResponse("/picks", status_code=303)
    _set_player_cookie(response, who)
    return response


@app.get("/picks", response_class=HTMLResponse)
def picks_current(request: Request, session: Session = Depends(get_session)):
    week = sync.current_week(session, settings.season)
    return RedirectResponse(f"/w/{week}/picks", status_code=303)


@app.get("/w/{week}/picks", response_class=HTMLResponse)
def picks(request: Request, week: int, session: Session = Depends(get_session)):
    player = current_player(request, session)
    if player is None:
        return RedirectResponse("/who", status_code=303)

    view = service.build_week_view(session, settings.season, week)
    card = view.cards[player.slug]

    # Order the ranking list weakest-first. Anything already ranked keeps its
    # place; anything new is seeded by the betting odds so the list is never
    # presented unordered.
    ranked = sorted(
        (g for g in view.scoring_games if card.picks.get(g.espn_id, None) and card.picks[g.espn_id].confidence),
        key=lambda g: card.picks[g.espn_id].confidence,
    )
    unranked_ids = [
        i
        for i in service.vegas_order(view.scoring_games, card.picks)
        if card.picks.get(i) and card.picks[i].pick_abbr and card.picks[i].confidence is None
    ]
    games_by_id = {g.espn_id: g for g in view.scoring_games}
    ladder = [games_by_id[i] for i in unranked_ids] + ranked

    return render(
        request,
        "picks.html",
        {
            "view": view,
            "player": player,
            "card": card,
            "ladder": ladder,
            "current_week": week,
            "is_admin": is_admin(request),
        },
    )


@app.get("/board", response_class=HTMLResponse)
def board_current(request: Request, session: Session = Depends(get_session)):
    week = sync.current_week(session, settings.season)
    return RedirectResponse(f"/w/{week}/board", status_code=303)


@app.get("/w/{week}/board", response_class=HTMLResponse)
def board(request: Request, week: int, session: Session = Depends(get_session)):
    player = current_player(request, session)
    view = service.build_week_view(session, settings.season, week)
    return render(
        request,
        "board.html",
        {
            "view": view,
            "player": player,
            "current_week": week,
            "is_admin": is_admin(request),
            "max_points": scoring.max_possible(view.scoring_games),
        },
    )


@app.get("/standings", response_class=HTMLResponse)
def standings(request: Request, session: Session = Depends(get_session)):
    player = current_player(request, session)
    table = service.season_standings(session, settings.season)
    names = {p.slug: p.display_name for p in service.get_players(session)}
    names[scoring.TEAM_ENTRANT] = "Team"
    week = sync.current_week(session, settings.season)
    return render(
        request,
        "standings.html",
        {
            "table": table,
            "names": names,
            "player": player,
            "current_week": week,
            "is_admin": is_admin(request),
        },
    )


# ---------------------------------------------------------------------------
# The 73-person pool: optimal card and its inputs
# ---------------------------------------------------------------------------


def _optimal_page(request: Request, session: Session, week: int, template: str):
    if not 1 <= week <= optimal.LAST_WEEK:
        return RedirectResponse("/optimal", status_code=303)
    return render(
        request,
        template,
        {
            "data": optimal.build(session, settings.season, week),
            "player": current_player(request, session),
            "current_week": week,
            "last_week": optimal.LAST_WEEK,
            "entrant": optimal.ENTRANT,
        },
    )


@app.get("/optimal")
def optimal_current(session: Session = Depends(get_session)):
    week = sync.current_week(session, settings.season)
    return RedirectResponse(f"/w/{week}/optimal", status_code=303)


@app.get("/inputs")
def inputs_current(session: Session = Depends(get_session)):
    week = sync.current_week(session, settings.season)
    return RedirectResponse(f"/w/{week}/inputs", status_code=303)


@app.get("/w/{week}/optimal", response_class=HTMLResponse)
def optimal_page(request: Request, week: int, session: Session = Depends(get_session)):
    return _optimal_page(request, session, week, "optimal.html")


@app.get("/w/{week}/inputs", response_class=HTMLResponse)
def inputs_page(request: Request, week: int, session: Session = Depends(get_session)):
    return _optimal_page(request, session, week, "inputs.html")


async def _optimizer_write(request: Request, session: Session, action):
    if current_player(request, session) is None:
        return JSONResponse({"ok": False, "error": "Pick your name first."}, status_code=403)
    try:
        action(await request.json())
    except (InputError, ValueError) as exc:
        session.rollback()
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    return JSONResponse({"ok": True})


@app.post("/w/{week}/inputs")
async def save_inputs(request: Request, week: int, session: Session = Depends(get_session)):
    return await _optimizer_write(
        request, session,
        lambda body: optimal.save_inputs(session, settings.season, week, body),
    )


@app.post("/w/{week}/entry")
async def save_entry(request: Request, week: int, session: Session = Depends(get_session)):
    """Save the optimal card as the entrant's own picks. Theirs alone to change."""
    player = current_player(request, session)
    if player is None or player.slug != optimal.ENTRANT:
        return JSONResponse(
            {"ok": False, "error": "Only the person whose entry it is can save it."},
            status_code=403,
        )
    return await _optimizer_write(
        request, session,
        lambda body: optimal.save_entry(session, settings.season, week, body),
    )


# ---------------------------------------------------------------------------
# Card writes
# ---------------------------------------------------------------------------


@app.post("/w/{week}/save")
async def save(request: Request, week: int, session: Session = Depends(get_session)):
    """Debounced whole-card save. One request per edit burst, not per tap."""
    player = current_player(request, session)
    if player is None:
        return JSONResponse({"ok": False, "error": "Pick your name first."}, status_code=403)

    payload = await request.json()
    winners = {str(k): str(v) for k, v in (payload.get("winners") or {}).items()}
    order = [str(i) for i in (payload.get("order") or [])]

    try:
        result = service.save_card(session, player, settings.season, week, winners, order)
    except PickError as exc:
        session.rollback()
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=409)

    view = service.build_week_view(session, settings.season, week)
    card = view.cards[player.slug]
    return JSONResponse(
        {
            "ok": True,
            "picked": card.picked,
            "ranked": card.ranked,
            "total": view.game_count,
            "skipped": result["skipped"],
            "saved_at": sync.utcnow().isoformat(),
        }
    )


@app.post("/w/{week}/seed")
def seed(request: Request, week: int, session: Session = Depends(get_session)):
    player = current_player(request, session)
    if player is None:
        return RedirectResponse("/who", status_code=303)
    try:
        service.seed_from_vegas(session, player, settings.season, week)
    except PickError as exc:
        logger.warning("seed failed: %s", exc)
    return RedirectResponse(f"/w/{week}/picks", status_code=303)


# ---------------------------------------------------------------------------
# Admin
# ---------------------------------------------------------------------------


@app.get("/admin", response_class=HTMLResponse)
def admin(
    request: Request,
    k: str | None = None,
    week: int | None = None,
    session: Session = Depends(get_session),
):
    """Admin surface. `?k=` sets the cookie then redirects to a clean URL so the
    key does not linger in browser history or a screenshot."""
    if k and settings.admin_key and hmac.compare_digest(k, settings.admin_key):
        response = RedirectResponse("/admin", status_code=303)
        response.set_cookie(
            ADMIN_COOKIE, k, max_age=COOKIE_MAX_AGE, samesite="lax", httponly=True
        )
        return response

    if not is_admin(request):
        return render(
            request,
            "admin_locked.html",
            {"configured": bool(settings.admin_key), "failed": False},
        )

    week = week or sync.current_week(session, settings.season)
    view = service.build_week_view(session, settings.season, week)
    return render(
        request,
        "admin.html",
        {
            "view": view,
            "current_week": week,
            "player": current_player(request, session),
            "is_admin": True,
        },
    )


@app.post("/admin/login")
def admin_login(request: Request, key: str = Form(...)):
    """Unlock the admin pages from a form.

    A key in the query string ends up in browser history and is easy to mangle
    when copied out of a terminal, so a form post is the primary route in.
    """
    if settings.admin_key and hmac.compare_digest(key.strip(), settings.admin_key):
        response = RedirectResponse("/admin", status_code=303)
        response.set_cookie(
            ADMIN_COOKIE, settings.admin_key, max_age=COOKIE_MAX_AGE,
            samesite="lax", httponly=True,
        )
        return response
    return render(
        request,
        "admin_locked.html",
        {"configured": bool(settings.admin_key), "failed": True},
    )


@app.post("/admin/winner")
def admin_winner(
    request: Request,
    espn_id: str = Form(...),
    winner: str = Form(...),
    week: int = Form(...),
    session: Session = Depends(get_session),
):
    if not is_admin(request):
        return JSONResponse({"ok": False}, status_code=403)
    try:
        service.set_override(session, espn_id, None if winner == "clear" else winner)
    except PickError as exc:
        logger.warning("override failed: %s", exc)
    return RedirectResponse(f"/admin?week={week}", status_code=303)


@app.post("/admin/sync")
def admin_sync(
    request: Request, week: int = Form(...), session: Session = Depends(get_session)
):
    if not is_admin(request):
        return JSONResponse({"ok": False}, status_code=403)
    sync.sync_week(session, settings.season, week)
    return RedirectResponse(f"/admin?week={week}", status_code=303)


# ---------------------------------------------------------------------------
# Ops
# ---------------------------------------------------------------------------


@app.get("/api/cron/sync")
def cron_sync(request: Request, session: Session = Depends(get_session)):
    """Daily safety net. Vercel sends `Authorization: Bearer $CRON_SECRET`."""
    if settings.cron_secret:
        header = request.headers.get("authorization", "")
        expected = f"Bearer {settings.cron_secret}"
        if not hmac.compare_digest(header, expected):
            return JSONResponse({"ok": False}, status_code=401)
    else:
        # Left open so the cron works before anything is configured. Set
        # CRON_SECRET in production: without it this endpoint is public, and
        # anyone can drive ESPN fetches and database writes by hitting it.
        logger.warning("CRON_SECRET is not set; /api/cron/sync is unauthenticated")

    week = sync.current_week(session, settings.season)
    results = {
        str(w): sync.sync_week(session, settings.season, w)
        for w in {max(1, week - 1), week}
    }
    # Started games keep their last pre-kickoff numbers, so make sure some exist.
    try:
        with session.begin_nested():
            optimal.refresh_market(session, settings.season, week, force=True)
    except Exception:
        logger.exception("public pick refresh failed")
    return {"ok": True, "week": week, "results": results}


@app.get("/api/version")
def version():
    """Which commit is actually running, and did the module import.

    Deliberately touches nothing -- no database, no templates, no filesystem.
    A 200 here alongside a failure elsewhere isolates the problem to a
    dependency rather than to the app importing at all, and the commit lets you
    tell a stale deployment from a broken one, which is otherwise invisible
    from outside the dashboard.
    """
    return {
        "ok": True,
        "commit": os.environ.get("VERCEL_GIT_COMMIT_SHA", "local")[:12],
        "region": os.environ.get("VERCEL_REGION", "local"),
        "season": settings.season,
        "has_database_url": bool(os.environ.get("DATABASE_URL")),
        "config_warnings": CONFIG_WARNINGS,
    }


@app.get("/api/health")
def health(session: Session = Depends(get_session)):
    count = session.scalar(select(Game).limit(1).exists().select())
    return {"ok": True, "season": settings.season, "has_games": bool(count)}

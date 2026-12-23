"""Tests for the 73-person pool optimizer: parsing, storage rules, and the math."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///:memory:")

from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app import kalshi, optimal, public_picks  # noqa: E402
from app.models import Base, Game, Pick, Player  # noqa: E402

NOW = datetime.now(timezone.utc)
STATIC = Path(__file__).resolve().parent.parent / "public" / "static"
POOL = {
    "pool_size": 73, "our_score": 1243, "weekly_prize": 50,
    "season_prizes": [300, 200, 100, 50], "standings": [1282, 1272],
}

MATCHUP = """
<div class="ysf-matchup-dist yspmainmodule"><dl>
<dd class="team"><a href="https://sports.yahoo.com/nfl/teams/{a}/">x</a></dd><dd class="percent">{pa}%</dd></dl>
<dl><dd class="team">@ <a href="https://sports.yahoo.com/nfl/teams/{b}/">x</a></dd><dd class="percent">{pb}%</dd></dl>
<table><tr><td>{ca}</td>
<td class="label">Avg. Confidence</td>
<td>{cb}</td></tr></table></div>
"""


def test_yahoo_parser_reads_shares_and_confidence():
    page = MATCHUP.format(a="houston", b="philadelphia", pa=80, pb=20, ca=7.1, cb=3.9)
    page += MATCHUP.format(a="ny-jets", b="la-rams", pa=100, pb=0, ca=9, cb="&nbsp;")
    page += MATCHUP.format(a="london", b="miami", pa=50, pb=50, ca=1, cb=2)
    sides = public_picks.parse_yahoo(page)
    assert sides["HOU"] == public_picks.PublicSide(0.8, 7.1)
    assert sides["PHI"] == public_picks.PublicSide(0.2, 3.9)
    assert sides["LAR"].confidence is None
    assert "MIA" not in sides  # unknown opponent: skip the whole game


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr(kalshi, "fetch", lambda: [])


@pytest.fixture()
def session():
    engine = create_engine("sqlite+pysqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        for i, hours in enumerate((-2, 2, 3, 4)):
            s.add(
                Game(
                    espn_id=f"g{i}", season=2026, week=17, status="pre",
                    kickoff_at=NOW + timedelta(hours=hours),
                    away_abbr=f"A{i}", home_abbr=f"H{i}",
                    away_name="a", home_name="h", wp_away=0.6, wp_home=0.4,
                )
            )
        s.flush()
        yield s


def test_market_keeps_odds_after_kickoff(session, monkeypatch):
    sides = {f"{t}{i}": public_picks.PublicSide(s, 2.0)
             for i in range(4) for t, s in (("A", 0.8), ("H", 0.2))}
    monkeypatch.setattr(public_picks, "fetch", lambda *_: ("Yahoo", sides))
    market = optimal.refresh_market(session, 2026, 17)
    assert "g0" not in market["games"]  # already started, nothing to capture
    assert market["games"]["g1"]["q"] == 0.8

    game = session.get(Game, "g1")
    game.kickoff_at, game.wp_away = NOW - timedelta(minutes=1), None
    session.flush()
    assert optimal.refresh_market(session, 2026, 17, force=True)["games"]["g1"]["p"] == 0.6


def test_public_outage_keeps_the_last_numbers(session, monkeypatch):
    sides = {"A1": public_picks.PublicSide(0.8, 3.0), "H1": public_picks.PublicSide(0.2, 2.0)}
    monkeypatch.setattr(public_picks, "fetch", lambda *_: ("Yahoo", sides))
    optimal.refresh_market(session, 2026, 17)
    monkeypatch.setattr(public_picks, "fetch", lambda *_: (None, {}))
    market = optimal.refresh_market(session, 2026, 17, force=True)
    assert market["games"]["g1"]["q"] == 0.8 and market["source"] == "Yahoo"


def test_inputs_store_only_overrides(session):
    optimal.save_inputs(session, 2026, 17, {
        "pool": POOL,
        "games": {"g1": {"public": 0.7, "win": None, "pts_away": ""}, "g2": {}},
    })
    saved = optimal._load(session, "inputs", 2026, 17)
    assert saved["games"] == {"g1": {"public": 0.7}}
    assert optimal._standings(session, 2026, 17, saved["pool"])["as_of"] == 17


def test_untouched_old_standings_stay_marked_old(session):
    optimal.save_inputs(session, 2026, 17, {"pool": {**POOL, "standings": None}, "games": {}})
    pool = optimal._load(session, "inputs", 2026, 17)["pool"]
    found = optimal._standings(session, 2026, 17, pool)
    assert found["as_of"] == 16 and found["our_score"] == 1243


@pytest.mark.parametrize("games, pool", [
    ({"g1": {"side": "away", "pts": 3}, "g2": {"side": "home", "pts": 3}}, {}),
    ({"g1": {"pts": 5}}, {}),
    ({"g1": {"public": 1.2}}, {}),
    ({"g1": {"win": "nan"}}, {}),
    ({"nope": {}}, {}),
    ({}, {"standings": [1000] * 73}),
])
def test_bad_inputs_are_refused(session, games, pool):
    with pytest.raises(optimal.InputError):
        optimal.save_inputs(session, 2026, 17, {"pool": {**POOL, **pool}, "games": games})


def _picks(session):
    return {i: (p.pick_abbr, p.confidence) for i, p in optimal._entry(session, 2026, 17).items()}


def test_saving_the_card_writes_my_picks_but_not_started_games(session):
    me = Player(slug="jarrett", display_name="Jarrett")
    session.add(me)
    session.flush()
    session.add_all([
        Pick(player_id=me.id, espn_id="g0", season=2026, week=17, pick_abbr="A0", confidence=1),
        Pick(player_id=me.id, espn_id="g1", season=2026, week=17, pick_abbr="A1", confidence=2),
    ])
    session.flush()
    card = {"g0": {"side": "home", "pts": 4}, "g1": {"side": "home", "pts": 3},
            "g2": {"side": "away", "pts": 2}, "g3": {"side": "home", "pts": 1}}
    with pytest.raises(optimal.InputError):  # g0 is locked at 1 point
        optimal.save_entry(session, 2026, 17, {"card": card})
    card["g3"]["pts"] = 4
    optimal.save_entry(session, 2026, 17, {"card": card})
    assert _picks(session) == {
        "g0": ("A0", 1), "g1": ("H1", 3), "g2": ("A2", 2), "g3": ("H3", 4),
    }


def _market(event, team, bid, ask):
    return {"event_ticker": event, "ticker": f"{event}-{team}",
            "yes_bid_dollars": bid, "yes_ask_dollars": ask}


def test_kalshi_prices_are_midpoints_matched_by_team_and_date():
    games = kalshi.parse([
        _market("KXNFLGAME-26DEC26WASMIN", "WAS", "0.2400", "0.2500"),
        _market("KXNFLGAME-26DEC26WASMIN", "MIN", "0.7400", "0.7600"),
        _market("KXNFLGAME-26DEC27NENYJ", "NE", "0.0100", "0.9900"),  # no real market
        _market("KXNFLGAME-26DEC27NENYJ", "NYJ", "0.5400", "0.5500"),
    ])
    day = date(2026, 12, 26)
    assert kalshi.find(games, day, "WSH", "MIN") == pytest.approx(0.245 / 0.995)
    assert kalshi.find(games, day + timedelta(days=1), "WSH", "MIN") is not None
    assert kalshi.find(games, day - timedelta(days=60), "WSH", "MIN") is None
    assert kalshi.find(games, day, "NE", "NYJ") is None


def test_kalshi_beats_the_sportsbook_and_survives_an_outage(session, monkeypatch):
    monkeypatch.setattr(public_picks, "fetch", lambda *_: (None, {}))
    day = session.get(Game, "g1").kickoff.date()
    monkeypatch.setattr(kalshi, "fetch", lambda: [(day, {"A1": 0.7, "H1": 0.3})])
    games = optimal.refresh_market(session, 2026, 17)["games"]
    assert (games["g1"]["p"], games["g1"]["p_source"]) == (0.7, "Kalshi")
    assert (games["g2"]["p"], games["g2"]["p_source"]) == (0.6, "DraftKings")
    monkeypatch.setattr(kalshi, "fetch", lambda: [])
    assert optimal.refresh_market(session, 2026, 17, force=True)["games"]["g1"]["p"] == 0.7


# ---------------------------------------------------------------------------
# The optimizer itself, run under node
# ---------------------------------------------------------------------------

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node not available")


def node(script: str):
    code = f"const O=require({json.dumps(str(STATIC / 'optimizer.js'))});{script}"
    out = subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


SLATE = """
const P=[.75,.4,.6,.35,.72,.28,.42,.55], Q=[.85,.12,.85,.1,.97,.04,.8,.85];
const slate=P.map((p,i)=>({id:i,p,q:Q[i],ptsAway:Q[i]>.5?5.5:2.5,ptsHome:Q[i]>.5?2.5:5.5}));
const run=(over,games)=>O.optimize(Object.assign({games:games||slate,future:slate,weeksLeft:0,
  ourScore:500,standings:[],poolSize:40,seasonPrizes:[300,200,100,50],weeklyPrize:50},over),
  {search:4000,check:12000,bank:4000});
"""


@needs_node
def test_card_uses_each_value_once_and_beats_favourites():
    r = node(SLATE + """const r=run({standings:Array(39).fill(505)});
      console.log(JSON.stringify({pts:r.pts,a:r.report,b:r.chalkReport}))""")
    assert sorted(r["pts"]) == list(range(1, 9))
    assert r["a"]["total"] >= r["b"]["total"]


@needs_node
def test_strategy_follows_the_standings():
    """Safely ahead: give up almost no points. Behind: trade points for upside."""
    r = node(SLATE + """
      const a=run({ourScore:512,standings:Array(39).fill(500),weeklyPrize:0});
      const b=run({ourScore:492,standings:Array(39).fill(500),weeklyPrize:0});
      const lost=(r)=>r.chalkReport.points-r.report.points;
      console.log(JSON.stringify([lost(a),lost(b),b.report.total,b.chalkReport.total]))""")
    ahead, behind, bold, safe = r
    assert behind > ahead + 1
    assert bold > safe


@needs_node
def test_locked_and_finished_games_are_respected():
    r = node(SLATE + """
      const g=slate.map(x=>({...x}));
      Object.assign(g[0],{lockSide:0,lockPts:8,result:0});
      Object.assign(g[1],{dead:true,result:1});
      Object.assign(g[2],{lockSide:0});
      const r=run({standings:Array(39).fill(500)},g);
      console.log(JSON.stringify([r.side,r.pts]))""")
    side, pts = r
    assert (side[0], pts[0]) == (0, 8)
    assert pts[1] == 0
    assert side[2] == 0
    assert sorted(pts) == [0, 2, 3, 4, 5, 6, 7, 8]


@needs_node
def test_simulated_field_matches_the_averages_it_was_given():
    r = node(SLATE + """
      const b=O.buildBank(slate,20000,O.rng(1)), n=8;
      const out=slate.map((g,i)=>{let c=0,t=0;
        for(let k=0;k<b.size;k++) if(b.side[k*n+i]===1){c++;t+=b.pts[k*n+i];}
        return [c/b.size, t/c];});
      const sum=slate.reduce((s,g)=>s+g.q*g.ptsAway+(1-g.q)*g.ptsHome,0);
      console.log(JSON.stringify({out,scale:36/sum}))""")
    shares = [0.85, 0.12, 0.85, 0.1, 0.97, 0.04, 0.8, 0.85]
    for (share, points), q in zip(r["out"], shares):
        assert share == pytest.approx(q, abs=0.015)
        assert points == pytest.approx((5.5 if q > 0.5 else 2.5) * r["scale"], abs=0.35)


@needs_node
def test_tied_places_split_the_prizes():
    r = node("""const top=[900,880,880,850,0,0,0,0], P=[300,200,100,50];
      console.log(JSON.stringify([901,900,880,860,850,849].map(t=>O.seasonPrize(P,top,0,t))))""")
    assert r == pytest.approx([300, 250, 350 / 3, 50, 25, 0])


@needs_node
def test_standings_paste_keeps_only_scores():
    script = (STATIC / "inputs.js").read_text()
    paste = (
        "#\tHandle\tChange\tScore\n1\tVictory\t—\t1,282\n2\tPlayer1820\t—\t1,272\n"
        "16\tKFL\t—\t1,243\n18\nSplitRow\n—\n1,242\n990 985\n1,001, 1,002"
    )
    stub = f"""
      const els={{}}; const mk=(v)=>({{value:v||'',dataset:{{}},addEventListener(){{}},textContent:''}});
      const vals={{'opt-data':{{textContent:'{{"pool":{{}}}}'}},pool_size:mk('73')}};
      global.window={{__testInputs:{{}}}};
      global.document={{getElementById:(i)=>vals[i]||(vals[i]=mk())}};
      {script}
      console.log(JSON.stringify(window.__testInputs.parse({json.dumps(paste)})));"""
    out = subprocess.run(["node", "-e", stub], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == {"scores": [1282, 1272, 1242, 990, 985, 1001, 1002], "ours": 1243}

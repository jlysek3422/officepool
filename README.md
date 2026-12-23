# NFL Confidence Pool

**Live at https://officepool-ruby.vercel.app** — permanent URL, always on.

    https://officepool-ruby.vercel.app/?me=jarrett
    https://officepool-ruby.vercel.app/?me=connor
    https://officepool-ruby.vercel.app/?me=dad
    https://officepool-ruby.vercel.app/admin      (paste the admin key)

A three-person NFL confidence pool: Jarrett, Connor and Dad each pick a winner
for every game of the week and rank those picks 1..N. A correct pick scores its
rank. A fourth entrant, **Team**, is derived from the three by consensus and
scored alongside them.

Text everyone their link, they pick on their phone, everyone sees everyone's
card, and results grade themselves from ESPN.

## How it works

**Picking** is two steps. First you tap a winner for each game. Then you order
those picks strongest to weakest — position *is* the confidence value, so a
duplicate is not representable and there is nothing to validate. The list starts
pre-ordered by the betting odds, so it is a matter of nudging a few rows rather
than sorting sixteen games from scratch.

**Locking** happens at kickoff and is enforced on the server. A game that has
started keeps whatever confidence it already had; the rest re-rank around it.
The ladder is therefore *not* required to be a complete 1..N permutation — if
Thursday's game locks with no pick on it, that value is simply never available,
and demanding a complete set would lock you out of your own card for the week.

**Grading** is automatic. ESPN reports the final score, the winner is derived
from the scores (not from ESPN's `winner` flag, which nobody carries on a tie),
and points fall out. `/admin` can override any result; an override is stored
separately from what ESPN said, so it survives every later sync and can be
cleared to fall back to automatic.

**The Team pick**, per game: majority vote wins, an even split goes to whichever
side has the higher confidence sum, and the margin between the two sides is the
raw strength. All games are then re-ranked by that margin, weakest first, and
assigned 1..N. Equal margins break toward the later kickoff, which lands it
*lower* on the ladder.

## The 73-person pool: Optimal and Inputs tabs

We also follow one card (KFL, Dad's entry) in a larger pool that pays the top four of the
season ($300/$200/$100/$50) and $50 for each week. **Optimal** shows the card
worth the most prize money there; **Inputs** is where any number behind it can
be overridden.

*Objective.* Maximize expected payout, not expected points:
`E[weekly prize + season prize]`, with tied places splitting the money.

*Field.* Each opponent takes the away team with probability equal to the public
pick share, then ranks their picks by a per-side conviction plus unit normal
noise. The convictions are solved for so that simulated cards reproduce the
public's average confidence points. There is no other knob. Replaying weeks
1-15 of 2026 with real results, this put 22nd of 73 at about 1,238 and first at
about 1,302, against 1,231 and 1,282 in the actual standings.

*Season.* Remaining weeks reuse this week's slate as a stand-in. We are assumed
to play favorites while in the money and a bolder card while out of it, with the
degree of boldness itself chosen by simulation.

*Search.* Hill climbing over pick flips and point swaps from five starting
cards, on common random numbers. Reported figures come from separate
simulations. How far behind we are needs no special rule: it is in the
standings, so the card gets bolder or safer on its own.

Win probabilities are Kalshi's game-winner prices (bid/ask midpoint), with the
de-vigged moneylines only where Kalshi has no usable market. Public picks come from Yahoo's
confidence pick'em distribution, falling back to ESPN's (percentages only), then
to an estimate from the odds. Both freeze at kickoff.

**Each week:** paste the Overall Standings on Inputs, open Optimal shortly
before kickoff (public picks and prices move), enter the card in the pool, then tap
"Save as my picks". Picks lock game by game, so reopen it before each later
kickoff: played games stay fixed and the rest is re-solved around them.

The solver is `public/static/optimizer.js`. It runs in the browser, in a worker,
and takes 5-10 seconds on a laptop.

## Data

For the three-person pool, one source and no API keys: ESPN's public scoreboard endpoint supplies the
schedule, kickoff times, live status, final scores, **and** DraftKings
moneylines, which are de-vigged into the win probabilities shown next to each
team. The previous version used a paid Odds API on top of this; it is gone.

Calling the endpoint with no week parameter returns the current week, which is
how the app knows what week it is. It never computes the week from a hardcoded
season start date — that arithmetic is what left the old version reporting
week 105.

Syncing is lazy and idempotent: a page render refreshes the week only if it is
stale (90s while a game is live, 6h once everything is final), so concurrent
loads are harmless and nobody hammers ESPN. A daily Vercel cron is the safety
net, not the mechanism.

## Running it locally

```bash
pip install -r requirements.txt
python -m scripts.init_db        # SQLite at ./pool.db, seeds the three players
python -m scripts.sync_week      # pull the current week from ESPN
ADMIN_KEY=dev uvicorn app.main:app --reload
```

Or just `./run.sh`, which does the same and prints the links.

Then open http://127.0.0.1:8000 — or http://127.0.0.1:8000/?me=dad to skip the
name picker. Unlock the admin pages at `/admin` with the key.

`./run.sh --tunnel` opens a temporary public link through Cloudflare. It exists
only as a fallback if Vercel is down: quick tunnels get a random hostname every
run, so any link you send dies as soon as you restart, and Cloudflare throttles
them after a handful in an hour.

```bash
python -m pytest tests/          # no network; optimizer tests need node
python -m app.espn 2026 1        # print a week straight from ESPN
```

## Deploying

Vercel (free) plus Supabase Postgres (free).

1. Create a Supabase project. Copy the **transaction pooler** URI — port
   **6543**, not 5432. Serverless functions open a connection per invocation and
   the direct port will exhaust the free tier's connection limit.
2. Set `DATABASE_URL`, `ADMIN_KEY`, `CRON_SECRET` and `SEASON` in Vercel's
   project settings. See `.env.example`.
3. Run `DATABASE_URL=<the pooler URI> python -m scripts.init_db` once from your
   machine to create the schema and seed the players.
4. Push. `vercel.json` routes everything to `api/index.py`, serves `/static`
   from the CDN, and runs the sync cron daily.

Free-tier Supabase suspends a project after about a week of inactivity. The
daily cron keeps it awake in season; out of season the first request after a
suspension may fail once and succeed on a reload.

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `DATABASE_URL` | local SQLite | Supabase pooler URI in production |
| `ADMIN_KEY` | *(unset)* | Unlocks `/admin`. Unset means no admin surface. |
| `CRON_SECRET` | *(unset)* | Verifies Vercel's cron requests |
| `SEASON` | `2026` | Season year. A non-numeric value logs a warning in `/api/version` and falls back rather than taking the app down. |
| `TIE_RULE` | `no_points` | Or `push`, to pay out confidence on a tied game |
| `HIDE_UNTIL_KICKOFF` | `false` | Hide others' picks until each game starts |
| `APP_TIMEZONE` | `America/Chicago` | Display timezone |

## Layout

```
api/index.py     Vercel entrypoint
app/espn.py      ESPN client + de-vig math
app/scoring.py   pure scoring and team consensus -- no I/O
app/sync.py      staleness policy, ESPN reconcile
app/service.py   week assembly, pick writes, standings
app/optimal.py   inputs for the 73-person pool optimizer
app/kalshi.py    Kalshi win probabilities
app/public_picks.py  public pick % and average confidence
app/main.py      FastAPI routes
templates/       Jinja2
public/static/   stylesheet, page scripts, optimizer.js, vendored Alpine + Sortable
legacy/          the previous Flask version, kept for reference
```

`app/scoring.py` is covered by a differential test that runs the **original**
JavaScript from the old `interface.html` under node and compares it against the
Python port across 300 randomised scenarios, including partially-filled cards.
That is what guarantees the pool's rules survived the rewrite. If you change the
consensus algorithm, that test is the thing that will tell you.

# nfl.py
import sys
import json
import traceback
import pandas as pd
from curl_cffi import requests as cffi_requests

DRAFTKINGS_API = (
    "https://sportsbook-nash.draftkings.com/api/sportscontent/dkusoh/"
    "v1/leagues/88808/categories/451"  # 451 = Game Lines (spreads/totals/moneyline)
)

def log(msg, data=None):
    """Print debug logs immediately (Railway shows stdout)."""
    sys.stdout.write(f"[NFL DEBUG] {msg}\n")
    sys.stdout.flush()
    if data is not None:
        try:
            preview = json.dumps(data, indent=2)[:2000]
            sys.stdout.write(f"[NFL DEBUG DATA] {preview}\n")
            sys.stdout.flush()
        except Exception as e:
            sys.stdout.write(f"[NFL DEBUG ERROR] Could not print data: {e}\n")
            sys.stdout.flush()

def get_games():
    """Scrape NFL game odds from DraftKings with Chrome impersonation."""
    log("Starting DraftKings scrape with curl_cffi impersonation...")

    try:
        resp = cffi_requests.get(
            DRAFTKINGS_API,
            impersonate="chrome110",   # makes TLS fingerprint look like Chrome
            timeout=30,
        )
        log(f"Response status: {resp.status_code}")
        resp.raise_for_status()

        data = resp.json()
        log("Top-level JSON keys:", list(data.keys()))
        log("Raw JSON preview", data)

        # Extract markets and selections
        markets = data.get("markets", [])
        selections = data.get("selections", [])
        events = data.get("events", [])

        log(f"Found {len(markets)} markets, {len(selections)} selections, {len(events)} events")

        # Build a mapping of eventId -> event info (teams, start time, etc.)
        events_info = {e["id"]: e for e in events}

        games = []
        for sel in selections[:200]:  # limit for debug
            market_id = sel.get("marketId")
            event_id = sel.get("eventId")
            label = sel.get("label")
            odds = sel.get("displayOdds", {}).get("american")
            points = sel.get("points")

            if event_id not in events_info:
                continue
            event = events_info[event_id]
            teams = [p.get("name") for p in event.get("participants", [])]

            games.append({
                "eventId": event_id,
                "teams": teams,
                "marketId": market_id,
                "label": label,
                "points": points,
                "odds": odds,
            })

        log(f"Parsed {len(games)} selections into games list")
        return games

    except Exception as e:
        log(f"ERROR during DraftKings scrape: {e}")
        log(traceback.format_exc())
        return []

if __name__ == "__main__":
    log("Running nfl.py standalone")
    games = get_games()
    log("Final games dump:", games[:10])  # show first 10 for sanity check

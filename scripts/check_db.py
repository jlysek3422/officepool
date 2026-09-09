"""Validate DATABASE_URL and prove we can reach it.

Run this before init_db. It checks the things that actually go wrong with a
Supabase connection string, and prints nothing secret -- the password is masked
in all output, so the result is safe to paste anywhere.

    python -m scripts.check_db
"""

from __future__ import annotations

import sys
from urllib.parse import urlsplit

from app.config import get_settings

OK, BAD, WARN = "  [ok]  ", "  [FAIL]", "  [warn]"


def main() -> int:
    settings = get_settings()
    url = settings.database_url

    if not settings.is_postgres:
        print(BAD, "DATABASE_URL is not set (falling back to local SQLite).")
        print("       Put the Supabase pooler URI in .env as DATABASE_URL=...")
        return 1

    # These string checks run BEFORE parsing: urlsplit() raises on a URL
    # still containing [YOUR-PASSWORD], because Python reads the brackets as an
    # IPv6 literal. That is the most likely mistake, so it must not surface as
    # a traceback.
    if "YOUR-PASSWORD" in url or "[" in url or "]" in url:
        print(BAD, "the placeholder [YOUR-PASSWORD] is still in the URI.")
        print("       Replace it (brackets included) with your real database")
        print("       password from the Supabase project settings.")
        return 1

    try:
        parts = urlsplit(url)
        host, port, user = parts.hostname or "", parts.port, parts.username or ""
    except ValueError as exc:
        print(BAD, f"could not parse DATABASE_URL: {exc}")
        print("       If your password contains @ : / ? # or %, it must be")
        print("       percent-encoded. Easiest fix: reset the database password")
        print("       in Supabase and use their generated one.")
        return 1
    print(f"  host {host}")
    print(f"  port {port}")
    print(f"  user {user}")
    print(f"  db   {parts.path.lstrip('/')}")
    print()

    problems = 0

    if port == 6543:
        print(OK, "port 6543 -- transaction pooler, correct for serverless")
    elif port == 5432:
        print(BAD, "port 5432 is the DIRECT connection.")
        print("       Serverless opens a connection per request and this will")
        print("       exhaust the free tier. Use the transaction pooler (6543).")
        problems += 1
    else:
        print(WARN, f"unexpected port {port}; expected 6543")

    if "pooler.supabase.com" in host:
        print(OK, "pooler hostname")
    elif "supabase" in host:
        print(WARN, "host does not look like the pooler endpoint")

    if not parts.password:
        print(BAD, "no password in the URI")
        problems += 1
    else:
        print(OK, "password present")

    if "sslmode" not in url:
        print(WARN, "no sslmode=require (Supabase enforces TLS anyway)")

    if problems:
        print("\n  Fix the above, then re-run.")
        return 1

    print("\n  connecting...")
    try:
        from app.db import wait_for_database

        wait_for_database(retries=2)
    except Exception as exc:
        text = str(exc)
        if parts.password:
            text = text.replace(parts.password, "***")
        print(BAD, "could not connect:")
        print("      ", text[:400])
        print("\n       Common causes: the project is still provisioning (wait a")
        print("       minute), the password is wrong, or a special character in")
        print("       the password needs percent-encoding.")
        return 1

    print(OK, "connected and ran SELECT 1")
    print("\n  Ready. Next: python -m scripts.init_db")
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python
"""Did the prospect open the demo, and what did they look at?

Two sources, because neither alone answers it:

  * `login_events` — every successful login, not just the latest. The
    `users.last_login` column is overwritten each time, so it cannot tell you
    whether someone came back.
  * `public_activity` rows of type `app_*` — page arrivals and tab switches
    inside the venue app. Recorded for DEMO VENUES ONLY; the gate is in
    routes/analytics.py, on the server.

    python tools/demo_activity.py           # all demo venues
    python tools/demo_activity.py --days 30
"""
import argparse
import sys

sys.path.insert(0, "/opt/gigsfill")

from sqlalchemy import text  # noqa: E402

from backend.db import SessionLocal  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=14)
    args = ap.parse_args()
    since = f"-{args.days} day"

    db = SessionLocal()
    venues = db.execute(text(
        "SELECT v.id, v.venue_name, u.id AS user_id, u.email, u.last_login "
        "FROM venues v JOIN users u ON u.id = v.user_id "
        "WHERE COALESCE(v.is_test, 0) = 1 AND v.deleted_at IS NULL "
        "ORDER BY v.id")).mappings().all()

    for v in venues:
        print(f"\n  {v['venue_name']}  (venue #{v['id']}, {v['email']})")

        logins = db.execute(text(
            "SELECT created_at, user_agent FROM login_events "
            "WHERE user_id = :u AND created_at > datetime('now', :s) "
            "ORDER BY created_at DESC LIMIT 20"),
            {"u": v["user_id"], "s": since}).mappings().all()
        if logins:
            print(f"    {len(logins)} login(s) in the last {args.days} days:")
            for l in logins:
                ua = (l["user_agent"] or "")[:46]
                print(f"      {l['created_at']}   {ua}")
        else:
            print(f"    no logins in the last {args.days} days "
                  f"(last ever: {v['last_login'] or 'never'})")

        acts = db.execute(text(
            "SELECT event_type, event_data, created_at FROM public_activity "
            "WHERE venue_id = :v AND event_type LIKE 'app_%' "
            "AND created_at > datetime('now', :s) "
            "ORDER BY created_at DESC LIMIT 40"),
            {"v": v["id"], "s": since}).mappings().all()
        if acts:
            print(f"    {len(acts)} in-app event(s):")
            for a in acts:
                print(f"      {a['created_at']}  {a['event_type']:16} {a['event_data'] or ''}")
        else:
            print("    nothing opened inside the app yet")

    if not venues:
        print("  no demo venues")
    db.close()


if __name__ == "__main__":
    main()

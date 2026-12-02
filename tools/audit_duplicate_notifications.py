#!/usr/bin/env python3
"""Find Activity Center rows that really are duplicates — and test litter.

    source /opt/gigsfill/venv/bin/activate
    python -m tools.audit_duplicate_notifications            # whole table
    python -m tools.audit_duplicate_notifications --user 1   # one account

WHY THIS EXISTS. 2026-12-02 the owner: *"test artist new, check activity
center notices. I see 4 duplicate messages, is this because I am user of
multiple artists and venues? annoying really"*. Three of the four were
test litter written by a verification script, not a product bug, and
telling the two apart took a hand-written query plus a journal
cross-check. This is that query.

THE MULTI-ENTITY THEORY IS NOT THE CAUSE, and three separate mechanisms
have to hold for that to stay true, so they are asserted here rather
than remembered:

  * rows are stored per `user_id`, so owning several acts cannot
    multiply them;
  * `utils.get_all_entity_users` de-duplicates, so an owner who is also
    an `entity_users` row is notified once;
  * `activity-center.js` filters on `entity_type`/`entity_id`, so the
    one event that writes TWO rows (artist side + venue side, since
    2026-11-30) shows one on each page, never both on either.

WHAT COUNTS AS A DUPLICATE. Same user, same type, same gig, same artist,
**same title AND same message**. Not "same title": the pair found on
2026-11-23 shared a title and differed in the body, because the venue
moved the end time to midnight and then back, and each row correctly
names its own delta. Collapsing by (gig, artist) would have destroyed
that. Text-identical and unread is the only shape that is pure noise.

WHAT THIS CANNOT SEE, AND WHY IT DOES NOT TRY. Whether a row came from a
real request. A first draft also listed "one-sided" booking rows -- a row
stamped for one side with no sibling for the other -- on the theory that
a real in-app event writes both. Against real data it flagged eight rows
and every one was correct: plenty of senders legitimately write only the
act's side (an offer sent, an availability nudge, a withdrawal). An
advisory that is mostly false positives teaches you to skip it, so it is
gone. Cross-check the journal by hand instead:

    sudo journalctl -u gigsfill --since "<ts minus 2s>" \\
        --until "<ts plus 2s>" | grep -E "POST|PUT|DELETE"

A row with no write request behind it was written by a script against
`backend.db`. Two further tells: a real in-app edit also writes a row
for the OTHER side in the same second, so a lone artist-side row with no
venue sibling is a direct call; and most senders here (e.g.
`venue_lineup._tell_act_the_offer_moved`) dispatch the email and call
`create_notification` in the same function, so intercepting the mail
transport does not stop the row. See the `never-send-test-email-to-real-users`
note.

Read-only. It deletes nothing: back the rows up to /opt/gigsfill/backups/
as JSON first, then DELETE by id, and say which ids and why.
"""
import argparse
import os
import sqlite3
import sys

DB = os.environ.get("GIGSFILL_DB", "/opt/gigsfill/backend.db")

GROUPS = """
    SELECT user_id, notification_type,
           COALESCE(gig_id, -1)    AS gig,
           COALESCE(artist_id, -1) AS artist,
           COALESCE(venue_id, -1)  AS venue,
           title, COUNT(*) AS n, SUM(is_read) AS n_read,
           MIN(created_at) AS first_at, MAX(created_at) AS last_at,
           GROUP_CONCAT(id) AS ids
      FROM notifications
     WHERE (:uid IS NULL OR user_id = :uid)
     GROUP BY user_id, notification_type, COALESCE(gig_id, -1),
              COALESCE(artist_id, -1), COALESCE(venue_id, -1),
              title, message
    HAVING COUNT(*) > 1
     ORDER BY n DESC, last_at DESC
"""

def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--user", type=int, default=None,
                    help="one user_id; omit for the whole table")
    ap.add_argument("--db", default=DB)
    args = ap.parse_args()

    if not os.path.exists(args.db):
        sys.exit("no such database: %s" % args.db)
    conn = sqlite3.connect("file:%s?mode=ro" % args.db, uri=True)
    conn.row_factory = sqlite3.Row
    p = {"uid": args.user}

    groups = list(conn.execute(GROUPS, p))
    scope = "user %d" % args.user if args.user else "every user"
    print("== text-identical groups (%s) ==" % scope)
    if not groups:
        print("   none. Every row says something the others do not.")
    for g in groups:
        print("   user %s  x%s  %s  gig=%s artist=%s  read %s/%s"
              % (g["user_id"], g["n"], g["notification_type"], g["gig"],
                 g["artist"], g["n_read"], g["n"]))
        print("      %s .. %s" % (g["first_at"], g["last_at"]))
        print("      ids: %s" % g["ids"])
        print("      %s" % (g["title"] or "")[:90])

    conn.close()


if __name__ == "__main__":
    main()

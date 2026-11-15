"""Render every gig email through its REAL sender and check the rows.

2026-11-15. The owner: "alot of the emails i received, cancelled gigs
booked gigs, didnt have lineup and artist type listed. check them all
again." Three senders were missing the variables while the templates had
the rows, and three rounds of grepping had declared the job done -- a row
renders only when its sender supplies the variable, and nothing about the
template or the helper tells you whether it does.

So this drives the senders and reads what comes out. NOTHING is sent: both
transports are replaced before any sender is imported, so no address is
ever contacted. It needs a database with real gigs in it; run it against a
COPY, never the live file:

    sqlite3 backend.db "PRAGMA wal_checkpoint(TRUNCATE);"
    cp backend.db /tmp/mail.db
    python tests/email/capture_gig_emails.py /tmp/mail.db
"""
import os
import re
import sys

# run from anywhere: the repo root is two levels up from this file
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

DB = sys.argv[1] if len(sys.argv) > 1 else None
if not DB:
    print("usage: capture_gig_emails.py <path-to-a-copy-of-the-db>")
    raise SystemExit(2)

from sqlalchemy import create_engine, text          # noqa: E402
from sqlalchemy.orm import sessionmaker             # noqa: E402

db = sessionmaker(bind=create_engine("sqlite:///" + DB))()

import backend.email_service as ES                  # noqa: E402

CAPTURED = []
FAILED = []


def _fake_send(server, port, user, password, msg, *a, **kw):
    body = ""
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_type() == "text/html":
                body = part.get_payload(decode=True).decode("utf-8", "replace")
    else:
        body = str(msg.get_payload())
    CAPTURED.append({"to": msg.get("To"), "subject": msg.get("Subject") or "",
                     "body": body})
    return True


ES._smtp_send = _fake_send
ES.pooled_send = lambda pool, msg, **kw: _fake_send(None, None, None, None, msg)

# Belt and braces: the cancellation path opens its own SMTP session for the
# batch rather than going through `_smtp_send` per recipient, so patching
# the helpers alone still left it dialling out (it timed out -- nothing
# left the box -- but a test must not attempt a connection at all).
import smtplib                                       # noqa: E402


class _DeadSMTP:
    def __init__(self, *a, **kw):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def ehlo(self, *a, **kw):
        return (250, b"ok")

    def starttls(self, *a, **kw):
        return (220, b"ok")

    def login(self, *a, **kw):
        return (235, b"ok")

    def send_message(self, msg, *a, **kw):
        return _fake_send(None, None, None, None, msg)

    def sendmail(self, frm, to, body, *a, **kw):
        return {}

    def quit(self):
        return None

    def close(self):
        return None


smtplib.SMTP = _DeadSMTP
smtplib.SMTP_SSL = _DeadSMTP
_orig_init = ES.EmailService.__init__


def _init(self, d):
    _orig_init(self, d)
    # The live transport is the Zoho HTTPS API and needs no password; in a
    # bare shell `.env` is absent, so force-enable rather than skip.
    self.enabled = True
    self.smtp_username = self.smtp_username or "capture@example.invalid"


ES.EmailService.__init__ = _init


def rows(body):
    out = {}
    for label in ("Pay", "Type", "Lineup"):
        m = re.search(r">\s*" + label + r"\s*</td>\s*\n?\s*<td[^>]*>\s*([^<]*)",
                      body)
        if m:
            out[label] = m.group(1).strip()[:24]
    return out


def check(label):
    if not CAPTURED:
        print(f"  --   {label:30} nothing sent under these conditions")
    for c in CAPTURED:
        r = rows(c["body"])
        ok = r.get("Type") and r.get("Lineup")
        if not ok:
            FAILED.append(f"{label}: {c['subject'][:40]} -> {r}")
        print(f"  {'OK ' if ok else 'GAP'}  {label:30} {c['subject'][:34]:36} {r}")
    CAPTURED.clear()


def main():
    gid = db.execute(text(
        "SELECT id FROM gigs WHERE pay_full_band IS NOT NULL AND status='open' "
        "AND EXISTS (SELECT 1 FROM gig_slots s WHERE s.gig_id=gigs.id "
        "AND s.artist_id IS NULL) LIMIT 1")).scalar()
    if not gid:
        print("no laddered open gig in this database -- nothing to check")
        return 0
    sid = db.execute(text("SELECT id FROM gig_slots WHERE gig_id=:g "
                          "AND artist_id IS NULL LIMIT 1"),
                     {"g": gid}).scalar()
    aid = db.execute(text("SELECT id FROM artists WHERE user_id IS NOT NULL "
                          "LIMIT 1")).scalar()
    db.execute(text("UPDATE gig_slots SET artist_id=:a, status='booked', "
                    "booked_lineup='Full Band', pay=400 WHERE id=:s"),
               {"a": aid, "s": sid})
    db.execute(text("UPDATE gigs SET status='booked' WHERE id=:g"), {"g": gid})
    db.commit()
    print(f"gig {gid}, slot {sid}, booked by artist {aid} as a Full Band\n")

    from backend.services import email_dispatch as ED
    gd = dict(db.execute(text(
        "SELECT g.id, g.id as gig_id, g.date, g.start_time, g.end_time, "
        "g.venue_id, g.pay, v.venue_name, a.name as artist_name, "
        ":aid as artist_id FROM gigs g JOIN venues v ON v.id=g.venue_id "
        "LEFT JOIN artists a ON a.id=:aid WHERE g.id=:g"),
        {"g": gid, "aid": aid}).mappings().first())

    for label, fn in (
        ("booking", lambda: ED.send_booking_emails(db, gid, slot_id=sid)),
        ("cancellation", lambda: ED.send_cancellation_emails(
            db, gd, "capture", cancelled_by="artist")),
        ("gig edited", lambda: ED.send_gig_edited_emails(db, gid)),
        ("approval request", lambda: ED.send_approval_request_emails(db, gd, aid)),
        ("approval approved", lambda: ED.send_approval_decision_emails(
            db, gd, aid, True)),
        ("approval denied", lambda: ED.send_approval_decision_emails(
            db, gd, aid, False)),
    ):
        try:
            fn()
        except Exception as err:                     # noqa: BLE001
            FAILED.append(f"{label}: raised {type(err).__name__}: {err}")
            print(f"  GAP  {label:30} RAISED {type(err).__name__}")
            CAPTURED.clear()
            continue
        check(label)

    print()
    if FAILED:
        print(f"{len(FAILED)} gig email(s) with no act type / lineup:")
        for f in FAILED:
            print("   " + f)
        return 1
    print("every captured gig email names the act type and the lineup")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

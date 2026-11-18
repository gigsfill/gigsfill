#!/usr/bin/env python3
"""The email-verification lock, driven against the real app.

2026-11-18. `EmailVerificationMiddleware` exists because the frontend's
redirect for unverified users is, in its own comment, *"client-side only"* —
"anyone with a valid session cookie could hit backend endpoints directly and
mutate the platform before verifying."

It guarded `path.startswith('/api/')`, and nine session-authenticated entity
mutations do not live under that prefix. Verified by probe: a brand-new,
unverified signup was refused `POST /api/gigs` — a path that does not even
exist — and **allowed** `POST /venues/{id}/gigs`, which created the gig, and
`PUT /venues/{id}`, which renamed the venue. An account that had not proved
its email address could put gigs into the public feed and into the open-gig
blast.

Three prefixes now cover all nine. The token flows stay out of scope
deliberately: `/hold/`, `/series-hold/`, `/m/`, `/contact/`, `/demo/`, where
the token is the credential and the caller is usually not signed in at all.

Run directly:  venv/bin/python tests/http/verify_lock.py
Wrapped by:    tests/test_verify_lock.py
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

TMP = tempfile.mkdtemp(prefix="verify-lock-")
os.environ["GIGSFILL_DB_PATH"] = os.path.join(TMP, "lock.db")
os.environ["GIGSFILL_SECRET_KEY"] = "a" * 64
os.environ["GIGSFILL_ENV"] = "development"
os.environ["RATELIMIT_STORAGE_URI"] = "memory://"
os.environ.pop("DATABASE_URL", None)

import backend.email_service as es                              # noqa: E402


def _no_transport(*a, **k):
    raise AssertionError("tried to send mail")


for _n in ("_smtp_send", "_zoho_send", "_send_via_zoho"):
    if hasattr(es, _n):
        setattr(es, _n, _no_transport)

import backend.rate_limiter as rl                               # noqa: E402
rl.limiter.enabled = False
import backend.main as main                                     # noqa: E402
main.app.state.limiter.enabled = False
from sqlalchemy import text                                     # noqa: E402

from backend.db import SessionLocal                             # noqa: E402
from tests.asgi_client import AsgiClient                        # noqa: E402

failures = []


def check(name, cond, extra=""):
    if cond:
        print(f"  ok   {name}")
    else:
        failures.append(name)
        print(f"  FAIL {name}" + (f"  — {extra}" if extra else ""))


def signup(email, venue_name, city="San Luis Obispo"):
    c = AsgiClient(main.app)
    r = c.post("/api/signup", json=dict(
        email=email, password="Sup3rSecret!99", role="venue", first_name="V",
        last_name="N", phone="8055551234", venue_name=venue_name,
        address="1 Main St", city=city, state="CA", zip="93401",
        default_pay="200", capacity=120, performance_frequency=14))
    assert r.status_code == 200, r.text
    return c, r.json()["user_id"]


print("Email-verification lock")
# The founder absorbs the auto-admin flag; admins bypass the lock by design.
signup("founder@lock.test", "Founders Hall", city="Santa Maria")
c, uid = signup("unverified@lock.test", "Unverified Room")
db = SessionLocal()
vid = db.execute(text("SELECT id FROM venues WHERE user_id=:u"), {"u": uid}).scalar()
row = db.execute(text("SELECT email_verified, is_admin FROM users WHERE id=:u"),
                 {"u": uid}).mappings().first()
check("the account under test is not an admin",
      str(row["is_admin"]).lower() not in ("1", "true"), f"{row['is_admin']!r}")
check("and has not verified its email", not row["email_verified"])

GIG = {"date": "2099-06-01", "start_time": "19:00", "end_time": "22:00",
       "pay": 200, "title": "Lock Night",
       "slots": [{"slot_number": 1, "start_time": "19:00", "end_time": "22:00",
                  "pay": 200, "artist_type": "Live Band",
                  "band_formats": "Full Band"}]}

print("\n  while UNVERIFIED, every write is refused:")
CASES = [
    ("create a gig",        "POST",   f"/venues/{vid}/gigs", GIG),
    ("rename the venue",    "PUT",    f"/venues/{vid}", {"venue_name": "Renamed"}),
    ("edit a gig",          "PUT",    "/gigs/1", GIG),
    ("delete a gig",        "DELETE", "/gigs/1", None),
    ("edit an artist",      "PUT",    "/artists/1", {"name": "Renamed"}),
    ("delete recurring",    "DELETE", f"/venues/{vid}/gigs/recurring/none", None),
    ("resolve preferred",   "POST",   f"/venues/{vid}/preferred-requests/1",
     {"action": "approve"}),
    ("the /api path too",   "POST",   "/api/gigs", GIG),
]
for label, method, path, body in CASES:
    r = c.request(method, path, json=body)
    ok = r.status_code == 403 and "EMAIL_NOT_VERIFIED" in r.text
    check(f"{label}: {method} {path}", ok, f"{r.status_code} {r.text[:110]}")

n = db.execute(text("SELECT COUNT(*) FROM gigs WHERE venue_id=:v"), {"v": vid}).scalar()
check("and nothing was created", n == 0, f"{n} gig(s) exist")
name = db.execute(text("SELECT venue_name FROM venues WHERE id=:v"), {"v": vid}).scalar()
check("and nothing was renamed", name == "Unverified Room", repr(name))

print("\n  reads stay open while unverified (the lock is about WRITES):")
for label, path in (("own profile", "/api/me"),
                    ("the venue", f"/api/venues/{vid}"),
                    ("the public feed", "/api/gigs/public")):
    r = c.get(path)
    check(f"GET {label}", r.status_code < 300, f"{r.status_code}")

print("\n  and the endpoints an unverified user needs stay open:")
r = c.post("/api/resend-verification-email", json={})
check("resend the verification email", r.status_code < 500,
      f"{r.status_code} {r.text[:90]}")
check("  (not blocked by the lock)", "EMAIL_NOT_VERIFIED" not in r.text, r.text[:90])

print("\n  once VERIFIED, the same writes go through:")
db.execute(text("UPDATE users SET email_verified = 1 WHERE id = :u"), {"u": uid})
db.commit()
r = c.post(f"/venues/{vid}/gigs", json=GIG)
check("create a gig", r.status_code < 300, f"{r.status_code} {r.text[:140]}")
gid = db.execute(text("SELECT id FROM gigs WHERE venue_id=:v ORDER BY id DESC"),
                 {"v": vid}).scalar()
check("the gig is really there", bool(gid), f"gig={gid}")
r = c.put(f"/venues/{vid}", json={"venue_name": "Verified Room",
                                  "city": "San Luis Obispo", "state": "CA"})
check("rename the venue", r.status_code < 300, f"{r.status_code} {r.text[:110]}")

print("\n  the token flows are NOT in scope — the token is the credential:")
for path in ("/hold/accept/not-a-real-token", "/m/not-a-real-token",
             "/contact/reply/not-a-real-token", "/demo/cancel/not-a-real-token"):
    anon = AsgiClient(main.app)
    r = anon.post(path, json={"body": "x"})
    check(f"POST {path}", "EMAIL_NOT_VERIFIED" not in r.text,
          f"{r.status_code} {r.text[:90]}")

print("\n" + (f"{len(failures)} FAILED" if failures else "all ok"))
sys.exit(1 if failures else 0)

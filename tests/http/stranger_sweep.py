#!/usr/bin/env python3
"""Fire every mutating route at the real app as somebody with no business
calling it, and report anything that answers 2xx.

2026-11-18, the owner: *"i want it hardened... need this system bullet
proof!"* The GET half of the API had been swept this way already and two
holes came out of it. The mutating half had only a static scan — a regex over
the source asking whether each route *reaches* an authorization check, which
cannot tell whether the check is the right one for that path.

This is the empirical version. It runs in a subprocess against a database
built from scratch, so a route that really does delete something deletes it
there and nowhere else.

Run directly:  venv/bin/python tests/http/stranger_sweep.py
Wrapped by:    tests/test_stranger_sweep.py

**Five traps**, each of which would make this pass while testing nothing.
Four were anticipated; the fifth was found by running it.

  1. **The first account on a fresh database becomes an admin**
     (`user_count == 1` in signup), and admins bypass the verification lock
     and pass most gates. A throwaway founder absorbs that, and the accounts
     under test are asserted non-admin.
  2. **`EmailVerificationMiddleware` 403s every state-changing call from an
     unverified session** — a 403 indistinguishable from an authorization
     refusal. Every account here is verified first.
  3. **`SecurityHeadersMiddleware` blocks a cross-origin write** with 403.
     The client sends no Origin header, which is the same-origin case.
  4. **A refusal proves nothing if nothing reached the handler.** So the
     stranger's refusal is classified by its REASON, not just its status:
     an authorization message counts; `EMAIL_NOT_VERIFIED` or a CSRF
     refusal is a broken harness and fails the run.
  5. **Firing each route as the owner, to compare, is destructive.** The
     first route alphabetically is `DELETE /api/artists/{id}`, so the
     "owner control" tombstoned the act under test and every later
     artist route then refused the owner too — which read exactly like a
     hole-free API and was really a poisoned fixture. The owner is now
     exercised only through a short list of explicit positive controls,
     each on an object made for it.
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

TMP = tempfile.mkdtemp(prefix="stranger-sweep-")
os.environ["GIGSFILL_DB_PATH"] = os.path.join(TMP, "sweep.db")
os.environ["GIGSFILL_SECRET_KEY"] = "a" * 64
os.environ["GIGSFILL_ENV"] = "development"       # plain-http session cookie
os.environ["RATELIMIT_STORAGE_URI"] = "memory://"
os.environ.pop("DATABASE_URL", None)

# ── nothing may reach a transport ────────────────────────────────────────
import backend.email_service as es                              # noqa: E402


def _no_transport(*a, **k):
    raise AssertionError("the sweep tried to send mail")


for _n in ("_smtp_send", "_zoho_send", "_send_via_zoho"):
    if hasattr(es, _n):
        setattr(es, _n, _no_transport)
import backend.services.zoho_mail as zm                         # noqa: E402
for _n in [n for n in dir(zm) if n.startswith("send")]:
    setattr(zm, _n, _no_transport)

import backend.rate_limiter as rl                               # noqa: E402
rl.limiter.enabled = False     # 3 signups/minute is correct; five is the test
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


def _venue_payload(email, name, city):
    return dict(email=email, password="Sup3rSecret!99", role="venue",
                first_name="V", last_name="N", phone="8055551234",
                venue_name=name, address="1 Main St", city=city, state="CA",
                zip="93401", default_pay="200", capacity=120,
                performance_frequency=14)


def _artist_payload(email, name, city):
    return dict(email=email, password="Sup3rSecret!99", role="artist",
                first_name="A", last_name="S", phone="8055554321",
                artist_name=name, artist_type="Live Band",
                band_formats="Solo,Full Band", styles="Rock",
                city=city, state="CA", bio="we play")


def signup(payload):
    c = AsgiClient(main.app)
    r = c.post("/api/signup", json=payload)
    assert r.status_code == 200, (payload["email"], r.status_code, r.text[:200])
    return c, r.json()["user_id"]


print("Stranger sweep")
print("  building accounts")
signup(_venue_payload("founder@sweep.test", "Founders Hall", "Santa Maria"))
vc, vuid = signup(_venue_payload("venue@sweep.test", "Sweep Room", "San Luis Obispo"))
ac, auid = signup(_artist_payload("artist@sweep.test", "Sweep Act", "San Luis Obispo"))
sac, sauid = signup(_artist_payload("stranger-a@sweep.test", "Stranger Act", "Fresno"))
svc, svuid = signup(_venue_payload("stranger-v@sweep.test", "Stranger Room", "Atascadero"))

db = SessionLocal()
vid = db.execute(text("SELECT id FROM venues WHERE user_id=:u"), {"u": vuid}).scalar()
aid = db.execute(text("SELECT id FROM artists WHERE user_id=:u"), {"u": auid}).scalar()

for label, uid in (("venue owner", vuid), ("artist owner", auid),
                   ("stranger artist", sauid), ("stranger venue", svuid)):
    flag = db.execute(text("SELECT is_admin FROM users WHERE id=:u"),
                      {"u": uid}).scalar()
    check(f"{label} is not an admin", str(flag).lower() not in ("1", "true"),
          f"is_admin={flag!r}")

db.execute(text("UPDATE users SET email_verified = 1"))
db.commit()
check("every account is verified (or every 403 would be the verify lock)",
      all(db.execute(text("SELECT email_verified FROM users WHERE id=:u"),
                     {"u": u}).scalar() for u in (vuid, auid, sauid, svuid)))

# ── positive controls: the owner really can act, so a stranger's refusal
#    is about who they are and not about the harness ────────────────────
GIG = {"date": "2099-06-01", "start_time": "19:00", "end_time": "22:00",
       "pay": 200, "title": "Sweep Night",
       "slots": [{"slot_number": 1, "start_time": "19:00", "end_time": "22:00",
                  "pay": 200, "artist_type": "Live Band",
                  "band_formats": "Full Band"}]}
r = vc.post(f"/venues/{vid}/gigs", json=GIG)
check("owner creates a gig", r.status_code < 300, f"{r.status_code} {r.text[:160]}")
gig_id = db.execute(text("SELECT id FROM gigs WHERE venue_id=:v ORDER BY id DESC"),
                    {"v": vid}).scalar()
slot_id = db.execute(text("SELECT id FROM gig_slots WHERE gig_id=:g ORDER BY id"),
                     {"g": gig_id}).scalar() if gig_id else None
check("the gig and its slot exist", bool(gig_id and slot_id),
      f"gig={gig_id} slot={slot_id}")

r = vc.put(f"/gigs/{gig_id}", json={"title": "Renamed", "start_time": "19:00",
                                    "end_time": "22:00", "pay": 200,
                                    "slots": GIG["slots"]})
check("owner edits that gig", r.status_code < 300, f"{r.status_code} {r.text[:160]}")
r = vc.put(f"/venues/{vid}", json={"venue_name": "Sweep Room", "city": "San Luis Obispo",
                                   "state": "CA"})
check("owner edits the venue", r.status_code < 300, f"{r.status_code} {r.text[:120]}")
# The convert-to-recurring shape: date AND start AND end together, which is
# what `venue.create-gigs.js` sends as `{...gigData, date}`. That branch read
# `gig[0]` on a RowMapping and returned 500 until 2026-11-18, so this edit
# is here as a regression control rather than for coverage.
r = vc.put(f"/gigs/{gig_id}", json=dict(GIG, title="Converted",
                                        date="2099-06-08"))
check("owner edits a gig WITH a date (the convert-to-recurring shape)",
      r.status_code < 300, f"{r.status_code} {r.text[:200]}")
r = ac.post(f"/api/artists/{aid}/calendar-feed/reset", json={})
check("artist owner acts on their own act", r.status_code < 300,
      f"{r.status_code} {r.text[:120]}")
# Gated 2026-11-18 after this sweep found it answering 200 to a stranger —
# so the positive control matters as much as the refusal.
for _label, _cl, _url in (("venue", vc, f"/api/entity-users/venue/{vid}/invite-multiple"),
                          ("artist", ac, f"/api/entity-users/artist/{aid}/invite-multiple")):
    r = _cl.post(_url, json={"emails": f"invitee-{_label}@sweep.test"})
    check(f"{_label} owner can still batch-invite",
          r.status_code < 300 and r.json().get("sent_count") == 1,
          f"{r.status_code} {r.text[:140]}")

# ── enumerate the routes ─────────────────────────────────────────────────
# Both /api and not: nine session-authenticated entity mutations live
# outside the /api prefix, which is how the verification lock came to have
# a hole in it. A sweep filtered on /api would miss the same nine.
PARAM = {
    "venue_id": vid, "artist_id": aid, "gig_id": gig_id, "slot_id": slot_id,
    "target_user_id": vuid, "recurring_group_id": "none",
    "invitation_id": 1, "record_id": 1, "flyer_id": 1, "template_id": 1,
    "contract_id": 1, "ext_id": 1, "member_id": 1, "message_id": 1,
    "notification_id": 1, "showcase_id": 1, "id": 1, "song_id": 1,
    "review_id": 1, "email_id": 1, "entity_id": vid, "prospect_id": 1,
    "request_id": 1, "offer_id": 1, "txn_id": 1, "payment_id": 1,
}
ENTITY_KEYS = ("venue_id", "artist_id", "gig_id", "slot_id")

# Routes that write only the CALLER's own row, keyed on `user.id`. Another
# entity's id in the path buys the caller nothing but a row in their own
# inbox, so a 2xx here is correct and not a leak. Each is verified below to
# really be keyed that way.
OWN_ROW_ONLY = {
    "/api/me/messages/threads/{gig_id}/{artist_id}",
    "/api/me/messages/threads/{gig_id}/{artist_id}/restore",
}

routes, skipped = [], []
for r_ in main.app.routes:
    methods = (getattr(r_, "methods", set()) or set()) & {
        "POST", "PUT", "DELETE", "PATCH"}
    if not methods:
        continue
    path = str(r_.path)
    if "{token}" in path:
        continue           # the token IS the credential; no entity to be a stranger to
    if not any(f"{{{k}}}" in path for k in ENTITY_KEYS):
        continue
    if path.startswith("/api/admin") or path.startswith("/api/analytics/admin"):
        continue
    unknown = [seg.strip("{}") for seg in path.split("/")
               if seg.startswith("{") and seg.strip("{}") not in PARAM]
    if unknown:
        skipped.append(f"{path} (unfilled param {unknown})")
        continue
    filled = path
    for k, v in PARAM.items():
        filled = filled.replace("{" + k + "}", str(v))
    for m in sorted(methods):
        routes.append((m, path, filled))

routes.sort(key=lambda t: (t[1], t[0]))
print(f"\n  {len(routes)} mutating routes with an entity id "
      f"({sum(1 for _, p, _ in routes if not p.startswith('/api'))} of them "
      f"outside /api)\n")

# Generous enough to get past most validators, meaning nothing.
# Authorization has to refuse before any of it matters.
BODY = {
    "reason": "sweep", "rating": 5, "review_text": "sweep", "body": "sweep",
    "message": "sweep", "email": "stranger-a@sweep.test", "name": "sweep",
    "title": "sweep", "notes": "sweep", "status": "pending",
    "date": "2099-07-01", "start_time": "19:00", "end_time": "22:00",
    "pay": 100, "amount": 100, "amount_cents": 10000, "enabled": True,
    "template_id": None, "artist_id": aid, "venue_id": vid,
    "gig_id": gig_id, "slot_id": slot_id, "slots": [], "members": [],
    "payment_method_id": "pm_sweep", "new_owner_user_id": sauid,
    "tips_cents": 0, "percent": 100, "paid": False, "carrier": "att",
    "venue_name": "sweep", "artist_name": "sweep", "city": "Fresno",
    "state": "CA",
    # `emails` (plural) is the batch-invite field. Without it that endpoint
    # answers 400 "Enter at least one email address" BEFORE its gate, which
    # is how removing the gate survived mutation N3 — a sweep is only as
    # strong as the body it sends, and a route that validates before it
    # authorizes is invisible to one that cannot get past the validator.
    "emails": "sneak@sweep.test",
    "personal_message": "sweep",
}

# Several handlers read their key parameter from the QUERY STRING rather than
# the body — `approve-booking`, `deny-booking`, `contract` and the waitlist
# all want `artist_id` there, and answered 400/422 for a missing parameter
# instead of 403 for a stranger. Appended to every URL: a route that does not
# read them ignores them, and a route that does now reaches its gate.
QUERY = f"?artist_id={aid}&slot_id={slot_id}&artist_type=Live+Band"

# A refusal that is about the harness rather than about authorization.
BROKEN_HARNESS = ("EMAIL_NOT_VERIFIED", "Cross-origin request blocked")

LEAK, AUTHZ, AMBIGUOUS, HARNESS = [], [], [], []
for method, path, url in routes:
    # Be a stranger of the opposite kind to whatever the path names.
    artist_only = "{artist_id}" in path and "{venue_id}" not in path
    client = sac if artist_only else svc
    resp = client.request(method, url + QUERY, json=BODY)
    code, body = resp.status_code, resp.text[:300]

    if any(flag in body for flag in BROKEN_HARNESS):
        HARNESS.append((method, url, code, body))
    elif code < 300:
        (AMBIGUOUS if path in OWN_ROW_ONLY else LEAK).append((method, url, code, body))
    elif code in (401, 403):
        AUTHZ.append((method, url, code))
    else:
        AMBIGUOUS.append((method, url, code, body))

print(f"  refused as unauthorized (401/403) : {len(AUTHZ)}")
print(f"  other non-2xx, or own-row-only     : {len(AMBIGUOUS)}")
print(f"  STRANGER GOT 2xx                   : {len(LEAK)}")
print(f"  refusals that were the harness     : {len(HARNESS)}")

check("no route let a stranger through", not LEAK,
      "; ".join(f"{m} {u} -> {c}" for m, u, c, _ in LEAK[:6]))
check("no refusal came from the verify lock or the CSRF layer", not HARNESS,
      "; ".join(f"{m} {u}" for m, u, _, _ in HARNESS[:4]))
check("most routes refused with an authorization status, so the sweep is "
      "reaching handlers", len(AUTHZ) >= len(routes) * 0.5,
      f"only {len(AUTHZ)} of {len(routes)}")

print("\n  non-2xx for a reason other than 401/403 (a validation error or a")
print("  404 — safe, but not a proof of authorization):")
for m, u, c, b in AMBIGUOUS[:30]:
    print(f"    {m:6} {c} {u:56} {b[:60]}")
if len(AMBIGUOUS) > 30:
    print(f"    ... and {len(AMBIGUOUS) - 30} more")

if skipped:
    print(f"\n  skipped {len(skipped)} route(s) whose path params this harness "
          f"cannot fill:")
    for s in skipped[:12]:
        print("    " + s)

# The two exempted routes have to really be own-row-only, or the exemption
# is a hole with a comment on it. A stranger hiding a thread may create a
# row for THEMSELVES and must not touch anybody else's.
_hidden = db.execute(text(
    "SELECT user_id, gig_id, artist_id FROM gig_message_hides")).mappings().all()
check("the own-row exemption only ever wrote the caller's own row",
      all(r["user_id"] in (sauid, svuid) for r in _hidden),
      f"rows: {[dict(r) for r in _hidden]}")
check("and it wrote no row for the owners",
      not any(r["user_id"] in (vuid, auid) for r in _hidden),
      f"rows: {[dict(r) for r in _hidden]}")

print("\n" + (f"{len(failures)} FAILED" if failures else "all ok"))
sys.exit(1 if failures else 0)

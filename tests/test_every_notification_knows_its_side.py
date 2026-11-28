"""An Activity Center row says whose side it is written for.

2026-11-28, the owner, reading the ACT's revoked-offer line in the
VENUE's Activity Center:

    The Aztec Shawnee Theater has withdrawn the offer for Tuesday,
    December 1, 2026. The date is no longer held for you. The Aztec
    Shawnee Theater are still on their list as available for it...

    "make sure all activity center messages are appropriate for venue or
    artist pages"

The stored sentence was correct -- *"**You** are still on their list as
available for it"* -- and it was the artist's. Read by the venue that
withdrew the offer, "you" and "their" swap places and it becomes a
statement about the wrong party. Notifications are keyed on `user_id`,
and one account can own a venue AND an act (every demo does), so both
pages showed both sides' rows.

Not a wording bug, then: in-app copy is written in the second person, so
every such row only reads correctly to ONE audience, and the row has to
say which. `activity-center.js` has filtered on `entity_type`/`entity_id`
since 2026-11-17 -- when this exact bug was found and fixed for ONE
feature, `preferred_artists`, through its own raw INSERTs. The shared
`create_notification` took no such argument, so all 39 other rows were
unstamped, and an unstamped row is deliberately not filtered.

What is pinned here is the thing that cannot be re-checked by hand: that
EVERY call site declares an audience. The copy itself is reviewed by a
person; the declaration is reviewed by this file.
"""
import ast
import io
import pathlib
import re

import pytest
from sqlalchemy import text

from backend.services.notification_service import (create_notification,
                                                   notify_artist_team,
                                                   notify_venue_team)

ROOT = pathlib.Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"

#: 'artist' and 'venue' are filtered to their own page. 'both' and
#: 'admin' are never filtered -- see `_wrongSide` in activity-center.js.
VALID = {"artist", "venue", "both", "admin"}


def _calls():
    """Every `create_notification(...)` call in the backend, with text."""
    out = []
    for p in sorted(BACKEND.rglob("*.py")):
        src = io.open(p, encoding="utf-8").read()
        for m in re.finditer(r"\bcreate_notification\(", src):
            if src[:m.start()].rstrip().endswith("def"):
                continue
            i = src.index("(", m.start())
            d = 0
            for j in range(i, len(src)):
                if src[j] == "(":
                    d += 1
                elif src[j] == ")":
                    d -= 1
                    if d == 0:
                        break
            out.append((str(p.relative_to(ROOT)),
                        src[:m.start()].count("\n") + 1,
                        src[m.start():j + 1]))
    return out


def test_there_are_call_sites_to_check():
    """The guard below passes trivially against an empty list, which is
    the shape of a check that silently stopped looking."""
    calls = _calls()
    assert len(calls) >= 30, len(calls)


def test_every_call_site_declares_its_audience():
    """A row with no `entity_type` is shown on BOTH pages, so an omission
    here is not a missing nicety -- it is the bug, restored."""
    missing = [f"{f}:{l}" for f, l, t in _calls() if "entity_type" not in t]
    assert not missing, (
        "these write an Activity Center row without saying whose side it "
        "is for; pass entity_type=, or call notify_artist_team / "
        "notify_venue_team: " + ", ".join(missing))


def test_no_call_site_invents_an_audience():
    """Only four values mean anything to the renderer. A typo would read
    as 'neither page', which is worse than unstamped: the row would be
    filtered off both."""
    bad = []
    for f, l, t in _calls():
        for m in re.finditer(r"""entity_type\s*=\s*["']([a-z]+)["']""", t):
            if m.group(1) not in VALID:
                bad.append(f"{f}:{l} -> {m.group(1)!r}")
    assert not bad, bad


def test_the_two_team_helpers_stamp_their_own_side():
    """Fourteen venue call sites and twenty artist ones go through these,
    which is why they stamp here rather than at each caller."""
    src = io.open(BACKEND / "services/notification_service.py",
                  encoding="utf-8").read()
    for fn, want in (("notify_venue_team", '"venue"'),
                     ("notify_artist_team", '"artist"')):
        i = src.index(f"def {fn}(")
        nxt = src.find("\ndef ", i + 1)
        body = src[i:nxt if nxt > 0 else len(src)]
        assert f"entity_type={want}" in body, fn


# ── it actually lands on the row ─────────────────────────────────────────

@pytest.fixture
def pair(db):
    """One user owning a venue AND an act -- the only configuration in
    which this bug is visible, and the one every demo account is in."""
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password_hash)
        VALUES (900, 'Owns', 'Both', 'both900@t.test', 'h')"""))
    db.execute(text("""
        INSERT INTO venues (id, user_id, venue_name, city, state, timezone)
        VALUES (900, 900, 'Both Room', 'Shawnee', 'OK', 'America/Chicago')"""))
    db.execute(text("""
        INSERT INTO artists (id, user_id, name, city, state, artist_type)
        VALUES (910, 900, 'Both Act', 'Shawnee', 'OK', 'Live Band')"""))
    db.commit()
    return {"user": 900, "venue": 900, "artist": 910}


def _rows(db, user_id=900):
    return db.execute(
        text("""SELECT notification_type, entity_type, entity_id, message
                  FROM notifications WHERE user_id = :u ORDER BY id"""),
        {"u": user_id}).mappings().all()


def test_the_artist_helper_writes_an_artist_row(db, pair):
    notify_artist_team(db, pair["artist"], "offer_revoked", "T",
                       "The date is no longer held for you.",
                       venue_id=pair["venue"])
    db.commit()
    r = _rows(db)[0]
    assert r["entity_type"] == "artist", dict(r)
    assert r["entity_id"] == pair["artist"], dict(r)


def test_the_context_venue_survives_the_stamp(db, pair):
    """The venue is still attached as CONTEXT -- the Activity Center
    hyperlinks its name off `venue_id` -- which is precisely why the
    context ids could never double as the audience. This row carries
    both, and only `entity_type` says who it is for."""
    notify_artist_team(db, pair["artist"], "offer_revoked", "T", "body",
                       venue_id=pair["venue"])
    db.commit()
    r = db.execute(text("""SELECT venue_id, artist_id, entity_type
                             FROM notifications WHERE user_id = 900"""),
                   ).mappings().first()
    assert r["venue_id"] == pair["venue"] and r["artist_id"] == pair["artist"]
    assert r["entity_type"] == "artist"


def test_the_venue_helper_writes_a_venue_row(db, pair):
    notify_venue_team(db, pair["venue"], "hold_update", "T",
                      "They are still on your list for that date.")
    db.commit()
    r = _rows(db)[0]
    assert r["entity_type"] == "venue", dict(r)
    assert r["entity_id"] == pair["venue"], dict(r)


def test_the_two_sides_of_one_event_are_told_apart(db, pair):
    """The revoke writes to both sides, and before this the owner of both
    saw each page render the other's sentence."""
    notify_artist_team(db, pair["artist"], "offer_revoked", "T",
                       "The date is no longer held for you.",
                       venue_id=pair["venue"])
    notify_venue_team(db, pair["venue"], "offer_revoked", "T",
                      "They are still on your list for that date.",
                      artist_id=pair["artist"])
    db.commit()
    sides = {r["entity_type"]: r["message"] for r in _rows(db)}
    assert set(sides) == {"artist", "venue"}, sides
    assert "held for you" in sides["artist"]
    assert "your list" in sides["venue"]


def test_an_admin_alert_carries_no_entity_id(db, pair):
    """`_wrongSide` lets a row with no `entity_id` through, so an operator
    alert reaches the admin on whichever page they are on. Pinned because
    stamping one with an id would hide it from the other page."""
    create_notification(db, pair["user"], "admin_zero_pay_booking",
                        "T", "body", entity_type="admin")
    db.commit()
    r = _rows(db)[0]
    assert r["entity_type"] == "admin" and r["entity_id"] is None, dict(r)


# ── the renderer's half of the contract ─────────────────────────────────

def test_the_side_filter_never_drops_both_or_admin():
    """'both' is `notify_gig_booked`'s merged row for someone who owns
    both sides -- it genuinely serves both pages, and filtering it would
    delete a booking from one of them. 'admin' is an operator alert.
    Neither may be filtered, and an unstamped row still passes."""
    js = io.open(ROOT / "app/static/js/activity-center.js",
                 encoding="utf-8").read()
    i = js.index("const _wrongSide")
    block = js[i:js.index("};", i)]
    assert "'both'" in block, "a merged booking row would be filtered off a page"
    assert "'admin'" in block, "an operator alert would be filtered off both pages"
    assert "if (!n.entity_type) return false" in block, (
        "rows written before any of this existed must still pass")


def test_the_cache_buster_moved_with_the_filter():
    """The fix is inert until every page's `?v=` moves, and this script
    loads on two of them."""
    seen = set()
    for page in ("app/artist-book-gigs.html", "app/venue-create-gigs.html"):
        html = io.open(ROOT / page, encoding="utf-8").read()
        m = re.search(r"activity-center\.js\?v=(\d+)", html)
        assert m, page
        seen.add(m.group(1))
    assert len(seen) == 1, f"the two pages disagree on the version: {seen}"
    assert int(seen.pop()) >= 112


# ── and every file still parses, since the stamps were applied in bulk ──

def test_every_touched_module_still_parses():
    """The stamping pass edited twelve files by offset. A syntax error in
    one would be caught at import, but only for the modules a test happens
    to import -- so check them all."""
    for p in sorted(BACKEND.rglob("*.py")):
        ast.parse(io.open(p, encoding="utf-8").read(), filename=str(p))

"""No artist ever sees a venue user's personal name.

2026-11-24. A real venue manager had set her ACCOUNT's first name to
"Wolfe Canyon" and last name to "Taphouse" to stay anonymous. The owner:
*"i want to tell her she can use her real name, nobody will every be able
to find it or see it on the site. but, i want to make sure this is
completely true."*

It was true everywhere except one surface. An audit of every read of
`users.first_name` / `last_name` joined to a venue found:

  * `contracts.py` PARTIES block -- printed the account holder's name as
    "Contact:" to the artist, on screen and in the signed PDF. THE ONE
    LEAK. It reads `venues.booking_contact` now, falling back to the
    account name.
  * `preview_auto_contract` -- the venue's own preview of the above; it
    showed the account name while the real document would show something
    else, so a venue checking before committing got the wrong answer.
  * `/api/check-duplicate` -- SELECTs `owner_name` and does not return
    it. Vestigial.
  * `/api/request-access` -- mails the venue's OWN owner. Internal.
  * `affiliate.py` and `analytics.py` -- admin-only.

This file is the guard on the promise. It fails if a new artist-facing
read appears, so the sentence the owner is about to say to a real person
cannot quietly stop being true.
"""
import io
import os
import re

import pytest
from sqlalchemy import text

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# ── the promise, as a scan ───────────────────────────────────────────────

NAME = re.compile(r"first_name|last_name")
# A VENUE relationship specifically. `WHERE id = :uid` is deliberately
# NOT here: that is a user reading or writing their OWN name (the profile
# editor, the W-9 form), which is not an exposure and matched eleven
# unrelated sites when it was.
VENUE_JOIN = re.compile(
    r"venues\s+v\b[\s\S]{0,300}?users\s+u|users\s+u\b[\s\S]{0,300}?venues\s+v|"
    r"v\.user_id\s*=\s*u\.id|u\.id\s*=\s*v\.user_id|"
    r"FROM\s+venues[\s\S]{0,200}?user_id", re.I)

# Every known read, with WHO can see the result. A new one not on this
# list fails the test -- the point is that adding one is a decision, not
# an accident.
# Every read the scan finds, and WHO can see the result. A read that is
# not on this list fails the test: adding one has to be a decision about
# who sees a person's name, not an accident.
#
# Verified individually on 2026-11-24. Only ONE reached an artist.
KNOWN = [
    # ── the one that reached an artist, now behind venues.booking_contact
    ("backend/routes/contracts.py", "owner_name",
     "the contract's Contact: line -- reads venues.booking_contact first"),

    # ── selected and never returned
    ("backend/main.py", "owner_name",
     "/api/check-duplicate SELECTs it; the response has no owner_name"),

    # ── mailed to the venue's OWN people
    ("backend/main.py", "u.email, u.first_name",
     "/api/request-access greets the venue's own owner in their own email"),

    # ── the signed-in user reading themselves
    ("backend/routes/me.py", "SELECT id, email, first_name",
     "/api/me returns the caller their own name"),

    # ── admin only
    ("backend/routes/admin.py", "u.first_name",
     "admin user lists"),
    ("backend/routes/admin.py", "u.last_name",
     "admin user lists"),
    ("backend/routes/admin.py", "u.id, u.first_name",
     "admin user detail"),
    ("backend/routes/affiliate.py", "u.first_name, u.last_name",
     "admin affiliate dashboards"),
    ("backend/routes/analytics.py", "COALESCE(first_name,'')",
     "admin analytics"),
]



def _venue_name_reads():
    out = []
    for dirpath, _d, files in os.walk(os.path.join(ROOT_DIR, "backend")):
        if "__pycache__" in dirpath:
            continue
        for fn in sorted(files):
            if not fn.endswith(".py"):
                continue
            path = os.path.join(dirpath, fn)
            src = io.open(path, encoding="utf-8").read()
            lines = src.split("\n")
            for i, line in enumerate(lines):
                if not NAME.search(line):
                    continue
                window = "\n".join(lines[max(0, i - 8):i + 9])
                if not VENUE_JOIN.search(window):
                    continue
                out.append((os.path.relpath(path, ROOT_DIR), i + 1, line.strip()))
    return out


def test_no_new_place_reads_a_venue_persons_name():
    reads = _venue_name_reads()
    # Positive control: the scan must be finding the known ones, or an
    # empty result reads as "all clear".
    assert len(reads) >= 4, (
        "the scan found almost nothing, so it is not scanning: %r" % reads)

    unknown = []
    for rel, ln, txt in reads:
        if not any(rel == k[0] and k[1] in txt for k in KNOWN):
            unknown.append("%s:%s  %s" % (rel, ln, txt[:100]))
    assert not unknown, (
        "a new read of a venue user's personal name. Decide who can see "
        "it before adding it to KNOWN:\n  " + "\n  ".join(unknown))


# ── the contract, which is the one that reaches an artist ────────────────

def _venue(db, booking_contact=None):
    import uuid
    db.execute(text("""INSERT INTO users (first_name, last_name, email, password_hash)
                       VALUES ('Brittney', 'Realname', :e, 'x')"""),
               {"e": "b-%s@x.example" % uuid.uuid4().hex[:6]})
    uid = db.execute(text("SELECT id FROM users ORDER BY id DESC LIMIT 1")).scalar()
    db.execute(text("""INSERT INTO venues (user_id, venue_name, city, state,
                                           booking_contact)
                       VALUES (:u, 'Wolfe Canyon Taphouse', 'Shawnee', 'KS', :bc)"""),
               {"u": uid, "bc": booking_contact})
    vid = db.execute(text("SELECT id FROM venues ORDER BY id DESC LIMIT 1")).scalar()
    db.commit()
    return vid, uid


def _contact_line(db, vid, uid):
    """The "Contact:" name a venue's own contract preview prints.

    This goes through the REAL endpoint. The first version of these tests
    reimplemented the resolution here, and a mutation pass caught that:
    making whitespace a valid contact in production left the test green,
    because the test was checking its own copy. `preview_auto_contract`
    needs no gig, so it is the one real builder reachable from a unit
    test -- and it shares the resolution with the artist-facing contract,
    which `test_the_contract_builder_reads_the_field_not_the_account`
    pins.
    """
    from backend.routes import contracts as c

    class _U:
        def __init__(self, i):
            self.id = i
            self.is_admin = "false"

    out = c.preview_auto_contract(venue_id=vid, user=_U(uid), db=db)
    html = out["contract_text"]
    m = re.search(r"Contact:\s*([^<\n]*)", html)
    assert m, html[:400]
    return m.group(1).strip()


def test_a_booking_contact_replaces_the_account_name(db):
    """The whole point: she names a contact and her account stays hers."""
    vid, uid = _venue(db, booking_contact="Booking")
    assert _contact_line(db, vid, uid) == "Booking"


def test_with_no_booking_contact_it_falls_back(db):
    """Every venue that exists today has NULL here and must keep showing
    exactly what it shows now."""
    vid, uid = _venue(db, booking_contact=None)
    assert _contact_line(db, vid, uid) == "Brittney Realname"


def test_whitespace_is_not_a_contact(db):
    """A field somebody cleared is whitespace, and "Contact:    " on a
    signed agreement is worse than the account name.

    This one is why `_contact_line` goes through the real endpoint: a
    mutation that made whitespace valid survived the version of this test
    that checked a reimplementation of the rule.
    """
    vid, uid = _venue(db, booking_contact="   ")
    assert _contact_line(db, vid, uid) == "Brittney Realname"


def test_her_real_name_can_be_the_contact_too(db):
    """The field is about CHOICE, not concealment. She can put anything."""
    vid, uid = _venue(db, booking_contact="Brittney")
    assert _contact_line(db, vid, uid) == "Brittney"


def test_the_contract_builder_reads_the_field_not_the_account(db):
    """Source-level, because the resolution above is a copy of it: if the
    builder stops consulting `booking_contact`, the copy still passes."""
    src = io.open(os.path.join(ROOT_DIR, "backend", "routes", "contracts.py"),
                  encoding="utf-8").read()
    # Both the real contract and the venue's own preview of it.
    assert src.count('booking_contact') >= 2, (
        "the contract builder and its preview must both read "
        "venues.booking_contact, or the preview lies about what the "
        "artist will see")
    i = src.index('venue_owner_name  = ')
    stanza = src[i:i + 300]
    assert "booking_contact" in stanza, stanza[:200]


# ── and the surfaces that were already private ──────────────────────────

def test_a_message_shows_the_venue_not_the_person(db):
    """`COALESCE(v.venue_name, a.name, m.sender_name)` -- pinned, because
    dropping the venue_name term would start showing a person."""
    src = io.open(os.path.join(ROOT_DIR, "backend", "routes", "messages.py"),
                  encoding="utf-8").read()
    assert "COALESCE(v.venue_name, a.name, m.sender_name) AS sender_name" in src, (
        "the message sender name no longer resolves to the venue's name")


def test_the_venue_editor_offers_the_field(db):
    page = io.open(os.path.join(ROOT_DIR, "app", "venue-edit.html"),
                   encoding="utf-8").read()
    assert 'id="booking_contact"' in page
    js = io.open(os.path.join(ROOT_DIR, "app", "static", "js", "venue.edit.js"),
                 encoding="utf-8").read()
    # BOTH lists: one populates the form, the other binds the autosave.
    assert '{ id: "booking_contact", field: "booking_contact" }' in js, (
        "the field never loads from the venue")
    assert '"booking_contact",' in js, "the field never saves"

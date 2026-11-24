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
    # ── the one that reaches an artist, now behind the four
    #    contract_contact_* fields
    ("backend/routes/contracts.py", "owner_name",
     "the contract's Contact: line -- the venue's own Contract Settings "
     "values win, and this is only the fallback"),
    # ── the gate, which only asks WHETHER a value exists
    ("backend/routes/contracts.py", "u.first_name) AS first_name",
     "_require_contract_contact: COALESCEs the account value to decide if "
     "a contract would print a blank Contact: line. Nothing is returned"),
    ("backend/routes/contracts.py", "u.last_name) AS last_name",
     "same gate, same row"),
    # Not reads at all -- the gate's column/label pairs, which the scan
    # cannot tell from SQL and which carry no value.
    ("backend/routes/contracts.py", '("first_name", "First Name")',
     "a label map in the gate, not a read"),
    ("backend/routes/contracts.py", '("last_name", "Last Name")',
     "a label map in the gate, not a read"),
    # ── the prefill screen, shown to the VENUE's own people
    ("backend/routes/contracts.py", "u.first_name, u.last_name, u.email, u.phone",
     "GET /contract-contact: check_venue_access-gated, and it exists so a "
     "venue SEES what its contracts would print and can change it"),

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

def _venue(db, bare_account=False, **cc):
    """A venue whose ACCOUNT holder has a distinctive real name.

    `bare_account=True` gives the account NO name or phone, which is the
    only state the server gate still refuses: the contract would print a
    blank Contact: line because neither the venue nor the account has a
    value to fall back on.
    """
    import uuid
    if bare_account:
        db.execute(text("""INSERT INTO users (first_name, last_name, email,
                                              phone, password_hash)
                           VALUES ('', '', :e, '', 'x')"""),
                   {"e": "bare-%s@x.example" % uuid.uuid4().hex[:6]})
    else:
        db.execute(text("""INSERT INTO users (first_name, last_name, email, phone,
                                              password_hash)
                           VALUES ('Brittney', 'Realname', :e, '555-0101', 'x')"""),
                   {"e": "b-%s@x.example" % uuid.uuid4().hex[:6]})
    uid = db.execute(text("SELECT id FROM users ORDER BY id DESC LIMIT 1")).scalar()
    db.execute(text("""INSERT INTO venues (user_id, venue_name, city, state,
                           contract_contact_first, contract_contact_last,
                           contract_contact_email, contract_contact_phone)
                       VALUES (:u, 'Wolfe Canyon Taphouse', 'Shawnee', 'KS',
                               :f, :l, :e, :p)"""),
               {"u": uid, "f": cc.get("first"), "l": cc.get("last"),
                "e": cc.get("email"), "p": cc.get("phone")})
    vid = db.execute(text("SELECT id FROM venues ORDER BY id DESC LIMIT 1")).scalar()
    db.commit()
    return vid, uid


class _U:
    def __init__(self, i):
        self.id = i
        self.is_admin = "false"


def _printed(db, vid, uid):
    """What the contract's PARTIES block would actually say.

    Through the REAL `preview_auto_contract`, which shares its resolution
    with the artist-facing builder and needs no gig. An earlier version of
    these tests reimplemented the rule here and a mutation pass caught it:
    making whitespace valid in production left the test green, because the
    test was checking its own copy.
    """
    from backend.routes import contracts as c
    html = c.preview_auto_contract(venue_id=vid, user=_U(uid), db=db)["contract_text"]
    out = {}
    for key, label in (("name", "Contact:"), ("email", "Email:"),
                       ("phone", "Phone:")):
        m = re.search(re.escape(label) + r"\s*([^<\n]*)", html)
        out[key] = m.group(1).strip() if m else None
    return out


# ── the contract is the only artist-facing surface, so it owns the four ──

def test_by_default_a_contract_still_shows_the_account(db):
    """Unchanged behavior for every venue that has never opened the tab:
    a contract has to name a reachable human, and silently blanking it
    would be worse than showing the account holder."""
    vid, uid = _venue(db)
    got = _printed(db, vid, uid)
    assert got["name"] == "Brittney Realname", got
    assert got["phone"] == "555-0101", got


def test_a_saved_contact_replaces_all_of_it(db):
    """2026-11-24, the owner: *"if contracts use the master user's name,
    then this field we just created is meaningless."* The point of the
    four-field version: name, email AND phone move together."""
    vid, uid = _venue(db, first="Venue", last="Booking",
                      email="booking@wolfecanyon.com", phone="555-9999")
    got = _printed(db, vid, uid)
    assert got["name"] == "Venue Booking", got
    assert got["email"] == "booking@wolfecanyon.com", got
    assert got["phone"] == "555-9999", got
    assert "Realname" not in str(got), got
    assert "Brittney" not in str(got), got


def test_each_value_falls_back_on_its_own(db):
    """A venue that sets only the name must not lose its email: the four
    are independent, so one saved field cannot blank the others."""
    vid, uid = _venue(db, first="Venue", last="Booking")
    got = _printed(db, vid, uid)
    assert got["name"] == "Venue Booking", got
    assert got["phone"] == "555-0101", ("the account phone was dropped", got)


def test_a_first_name_alone_is_enough(db):
    """Somebody who wants only "Booking" on the line should get exactly
    that, not "Booking " with a dangling space."""
    vid, uid = _venue(db, first="Booking")
    assert _printed(db, vid, uid)["name"] == "Booking"


def test_whitespace_is_not_a_contact(db):
    """A field somebody cleared is whitespace, and "Contact:    " on a
    signed agreement is worse than the account name."""
    vid, uid = _venue(db, first="   ", last="  ", email=" ", phone="  ")
    got = _printed(db, vid, uid)
    assert got["name"] == "Brittney Realname", got
    assert got["phone"] == "555-0101", got


def test_the_endpoint_says_which_values_are_still_the_accounts(db):
    """The whole point of the screen: a venue manager who has never
    touched this sees her own name sitting there and knows to change it."""
    from backend.routes import contracts as c
    vid, uid = _venue(db)
    r = c.get_contract_contact(venue_id=vid, user=_U(uid), db=db)
    assert r["first"] == "Brittney" and r["last"] == "Realname"
    assert r["from_account"] == {"first": True, "last": True,
                                 "email": True, "phone": True}, r

    vid2, uid2 = _venue(db, first="Venue", last="Booking")
    r2 = c.get_contract_contact(venue_id=vid2, user=_U(uid2), db=db)
    assert r2["from_account"]["first"] is False
    assert r2["from_account"]["phone"] is True, (
        "phone is still the account's and the screen must say so")


def test_the_builder_and_the_preview_resolve_identically(db):
    """A preview that names somebody the signed document will not is its
    own bug -- it is the screen a venue checks before deciding."""
    src = io.open(os.path.join(ROOT_DIR, "backend", "routes", "contracts.py"),
                  encoding="utf-8").read()
    # Both sites must read all four, or one of them lies.
    assert src.count("contract_contact_first") >= 2, src.count("contract_contact_first")
    assert src.count("contract_contact_email") >= 2
    assert src.count("contract_contact_phone") >= 2
    # ...and nothing reads the superseded single field any more.
    assert "booking_contact" not in src, (
        "the superseded single-name field is back in the contract builder")


# ── and the surfaces that were already private ──────────────────────────

def test_a_message_shows_the_venue_not_the_person(db):
    """`COALESCE(v.venue_name, a.name, m.sender_name)` -- pinned, because
    dropping the venue_name term would start showing a person."""
    src = io.open(os.path.join(ROOT_DIR, "backend", "routes", "messages.py"),
                  encoding="utf-8").read()
    assert "COALESCE(v.venue_name, a.name, m.sender_name) AS sender_name" in src


def test_the_fields_live_under_the_require_toggle():
    """*"If they click 'Require artist to sign contract...' option in
    Contract Settings tab, right below this, add these fields."*"""
    page = io.open(os.path.join(ROOT_DIR, "app", "venue-create-gigs.html"),
                   encoding="utf-8").read()
    i = page.index('id="contractRequireForBooking"')
    j = page.index('id="contractContactBlock"')
    assert j > i, "the contact block is not below the Require toggle"
    assert j - i < 2500, (
        "the contact block drifted far from the toggle it belongs under")
    for fid in ("ccFirst", "ccLast", "ccEmail", "ccPhone", "ccSave"):
        assert 'id="%s"' % fid in page, fid


def test_the_block_is_revealed_by_the_one_funnel():
    """Wired in `toggleContractOptions`, not at its six call sites: a
    reveal wired per call site is a reveal one of them forgets."""
    js = io.open(os.path.join(ROOT_DIR, "app", "static", "js",
                              "venue.contracts.js"), encoding="utf-8").read()
    i = js.index("function toggleContractOptions(")
    # To the end of the function, not a fixed window: the body grew when
    # it learned to clear the type-specific sections, and a 900-char
    # window stopped reaching the lines this is about.
    stanza = js[i:js.index("\n  }", i)]
    assert "contractContactBlock" in stanza, stanza[:500]
    assert "loadContractContact" in stanza, stanza[:500]
    assert "saveContractContact" in js
    # And it re-reads after saving, because the server falls blanks back
    # to the account and the venue has to see that.
    k = js.index("async function saveContractContact(")
    assert "loadContractContact(true)" in js[k:k + 1600]


def test_the_profile_no_longer_offers_a_second_place(db):
    """The single-field version is superseded; two places to set one thing
    is how they drift apart."""
    page = io.open(os.path.join(ROOT_DIR, "app", "venue-edit.html"),
                   encoding="utf-8").read()
    assert "booking_contact" not in page
    js = io.open(os.path.join(ROOT_DIR, "app", "static", "js", "venue.edit.js"),
                 encoding="utf-8").read()
    assert "booking_contact" not in js


# ── the four are REQUIRED once contracts are chosen ─────────────────────
#
# 2026-11-24, the owner: *"make these 4 fields required if contracts are
# chosen. this way, we can't have a mistake and we revert to user name
# and they didn't want that used, etc...don't let the page go anywhere
# unless these 4 fields are filled out."*
#
# The fallback to the account holder stays -- a signed agreement with
# "Contact:" blank is worse than one naming the account -- so the rule
# makes it UNREACHABLE rather than removing the safety net.

def test_the_prefill_is_enough_to_choose_a_contract_type(db):
    """Reported minutes after the gate shipped: *"i click require
    contracts, brings up contact...then i choose a contract type, and
    contact area goes away and the require artist checkbox is
    unchecked."*

    Choosing a type POSTs a contract. The gate refused it because the four
    fields were only PREFILLED in the browser and never saved, and the
    refusal left no contract -- so the UI re-rendered as "none". The
    prefill IS the contact; the gate asks what the contract would print.
    """
    from backend.routes import contracts as c
    vid, uid = _venue(db)          # nothing saved; the account has all four
    out = c.create_venue_contract(
        venue_id=vid,
        data={"contract_type": "auto_generated", "require_for_booking": True},
        user=_U(uid), db=db)
    assert out["ok"] is True, out


def test_a_contract_is_refused_when_nothing_would_print(db):
    """What the gate is actually for: neither the venue nor the account
    has a value, so the contract's Contact: line would be blank."""
    from backend.routes import contracts as c
    from fastapi import HTTPException as HE
    vid, uid = _venue(db, bare_account=True)
    with pytest.raises(HE) as e:
        c.create_venue_contract(venue_id=vid,
                                data={"contract_type": "auto_generated",
                                      "require_for_booking": True},
                                user=_U(uid), db=db)
    assert e.value.status_code == 400
    # The bare account has an email (a login needs one) and nothing else,
    # so those three are what it cannot print.
    for label in ("First Name", "Last Name", "Phone"):
        assert label in e.value.detail, e.value.detail
    assert "Email" not in e.value.detail, (
        "it demanded an email the account already has: %s" % e.value.detail)


def test_it_names_only_the_fields_still_missing(db):
    """A complaint listing fields the venue already filled in is a
    complaint they cannot act on."""
    from backend.routes import contracts as c
    from fastapi import HTTPException as HE
    vid, uid = _venue(db, bare_account=True, first="Venue", last="Booking")
    with pytest.raises(HE) as e:
        c.create_venue_contract(venue_id=vid,
                                data={"contract_type": "auto_generated",
                                      "require_for_booking": True},
                                user=_U(uid), db=db)
    # First/Last were saved on the venue, Email comes from the account,
    # so Phone is the only one with nothing behind it.
    assert "Phone" in e.value.detail, e.value.detail
    for already in ("First Name", "Last Name", "Email"):
        assert already not in e.value.detail, (already, e.value.detail)


def test_with_all_four_saved_the_contract_is_allowed(db):
    """The positive control: the gate must not refuse a venue that did
    what it asked."""
    from backend.routes import contracts as c
    vid, uid = _venue(db, first="Venue", last="Booking",
                      email="booking@wolfecanyon.com", phone="555-9999")
    out = c.create_venue_contract(
        venue_id=vid,
        data={"contract_type": "auto_generated", "require_for_booking": True},
        user=_U(uid), db=db)
    assert out["ok"] is True, out


def test_whitespace_does_not_satisfy_the_requirement(db):
    """Otherwise a space in each box buys a contract whose Contact: line
    falls straight back to the account holder -- the exact mistake the
    requirement exists to prevent."""
    from backend.routes import contracts as c
    from fastapi import HTTPException as HE
    vid, uid = _venue(db, bare_account=True,
                      first=" ", last=" ", email=" ", phone=" ")
    with pytest.raises(HE) as e:
        c.create_venue_contract(venue_id=vid,
                                data={"contract_type": "auto_generated",
                                      "require_for_booking": True},
                                user=_U(uid), db=db)
    assert e.value.status_code == 400


def test_turning_the_requirement_on_is_gated_too(db):
    """The UI blocks the tab, but a tab guard is a convenience and not a
    constraint: the endpoint is reachable without it."""
    from backend.routes import contracts as c
    from fastapi import HTTPException as HE
    vid, uid = _venue(db, first="Venue", last="Booking",
                      email="b@x.com", phone="555-1")
    made = c.create_venue_contract(
        venue_id=vid,
        data={"contract_type": "auto_generated", "require_for_booking": False},
        user=_U(uid), db=db)
    # Now blank BOTH the venue's values and the account's, so there is
    # genuinely nothing to print, and try to switch the requirement on.
    db.execute(text("""UPDATE venues SET contract_contact_email = '',
                              contract_contact_phone = '' WHERE id = :v"""),
               {"v": vid})
    db.execute(text("""UPDATE users SET email = '', phone = ''
                        WHERE id = :u"""), {"u": uid})
    db.commit()
    with pytest.raises(HE) as e:
        c.update_venue_contract(venue_id=vid, contract_id=made["contract_id"],
                                data={"require_for_booking": True},
                                user=_U(uid), db=db)
    assert e.value.status_code == 400
    assert "Email" in e.value.detail and "Phone" in e.value.detail


def test_editing_a_contract_body_is_not_refused(db):
    """Only switching the requirement ON is gated. Refusing an edit to the
    BODY of a contract that already requires signing would hold a venue
    hostage over a field it filled in months ago."""
    from backend.routes import contracts as c
    vid, uid = _venue(db, first="Venue", last="Booking",
                      email="b@x.com", phone="555-1")
    made = c.create_venue_contract(
        venue_id=vid,
        data={"contract_type": "auto_generated", "require_for_booking": True},
        user=_U(uid), db=db)
    db.execute(text("UPDATE venues SET contract_contact_phone = '' "
                    "WHERE id = :v"), {"v": vid})
    db.commit()
    out = c.update_venue_contract(
        venue_id=vid, contract_id=made["contract_id"],
        data={"contract_body": "New text."}, user=_U(uid), db=db)
    assert out.get("ok") is True, out


def test_the_browser_blocks_the_tab_on_a_missing_field():
    """The guards consult ONE predicate, `isContractEnforcementNeeded`, so
    extending that covers the main tabs and the legal sub-tabs together.
    Pinned because wiring a second check per guard is how one of them
    comes to disagree."""
    js = io.open(os.path.join(ROOT_DIR, "app", "static", "js",
                              "venue.contracts.js"), encoding="utf-8").read()
    i = js.index("function isContractEnforcementNeeded()")
    stanza = js[i:i + 700]
    assert "missingContactFields()" in stanza, stanza[:400]
    # both guards flag the empty fields, not just block
    assert js.count("flagMissingContactFields()") >= 2, (
        "a guard blocks without saying which field is missing")
    # and the demand only applies while the block is on screen
    k = js.index("function missingContactFields()")
    assert "display === 'none'" in js[k:k + 600], (
        "a hidden block would hold the page for a reason nobody can see")


# ── the SIGNED document, not just the preview ───────────────────────────
#
# 2026-11-24, from a mutation pass: making `generate_auto_contract` ignore
# `contract_contact_first`, and then making it print the account email
# whatever the venue had saved, left every test above green. They all go
# through `preview_auto_contract`, which resolves the four values with its
# own lines -- so the two builders were pinned *against each other* only
# by a source-text count, and the one that reaches the artist had no test
# of its own. The thing the owner was promised is about the signed
# document: *"i want to tell her she can use her real name, nobody will
# ever be able to find it or see it on the site."*

def _signed(db, vid, uid):
    """The PARTIES block of the contract an artist actually receives."""
    from backend.routes import contracts as c
    db.execute(text("""INSERT INTO users (id, first_name, last_name, email,
                                          phone, password_hash)
                       VALUES (7701, 'Art', 'Ist', 'artist7701@x.example',
                               '555-7701', 'x')"""))
    db.execute(text("""INSERT INTO artists (id, user_id, name, city, state,
                                            artist_type)
                       VALUES (7701, 7701, 'Test Artist New', 'Shawnee', 'KS',
                               'Live Band')"""))
    db.execute(text("""INSERT INTO gigs (id, venue_id, date, start_time,
                                         end_time, pay, status, artist_type)
                       VALUES (7701, :v, '2099-07-04', '20:00', '23:00', 300,
                               'open', 'Live Band')"""), {"v": vid})
    db.commit()
    html = c.generate_auto_contract(db, gig_id=7701, venue_id=vid,
                                    artist_id=7701)
    out = {}
    for key, label in (("name", "Contact:"), ("email", "Email:"),
                       ("phone", "Phone:")):
        m = re.search(re.escape(label) + r"\s*([^<\n]*)", html)
        out[key] = m.group(1).strip() if m else None
    return out


def test_the_signed_contract_prints_the_name_the_venue_chose(db):
    vid, uid = _venue(db, first="Venue", last="Booking",
                      email="booking@wolfecanyon.com", phone="555-9999")
    got = _signed(db, vid, uid)
    assert got["name"] == "Venue Booking", got
    assert got["email"] == "booking@wolfecanyon.com", got
    assert got["phone"] == "555-9999", got
    assert "Brittney" not in str(got) and "Realname" not in str(got), got


def test_the_signed_contract_falls_back_to_the_account_like_the_preview(db):
    """The two builders must agree in BOTH directions -- a venue that has
    never opened the tab still gets a reachable human on the line."""
    vid, uid = _venue(db)
    got = _signed(db, vid, uid)
    assert got["name"] == "Brittney Realname", got
    assert got["phone"] == "555-0101", got


def test_the_signed_contract_and_the_preview_say_the_same_thing(db):
    """Not a source count: both builders run, and their PARTIES blocks are
    compared value by value."""
    vid, uid = _venue(db, first="Venue", last="Booking",
                      email="booking@wolfecanyon.com")
    assert _signed(db, vid, uid) == _printed(db, vid, uid)

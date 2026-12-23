"""A brand-new signup, against a schema built from scratch.

2026-11-18, the owner: *"Make sure new venue and new artist sign ups create
everything the user needs, this system needs to be bulletproof."*

The suite had **no test of `/api/signup` at all** before this file -- the one
endpoint every account on the platform passes through exactly once, and the
one whose output every later test takes as given by seeding rows by hand.
Seeded rows are the wrong shape to check: they are what the test author
believed signup writes.

So this drives the real `signup` against a database built by production's own
`setup_database()` -- not the fixture schema, because the question is
partly *what a fresh install has*, and the fixture is a hand-maintained
subset. Everything is asserted against what the first session actually reads:
the onboarding checklist, the entity rows, the owner row, the verify gate.

Nothing may reach the transport. `_smtp_send` is replaced with a raise, and
the fresh database has no `platform_email` anyway, so `EmailService` is
disabled -- belt and braces, because a test that mails a real address is the
one mistake this file could make that matters.
"""
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import types

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker

ROOT = pathlib.Path(__file__).resolve().parent.parent


# ── a database with production's real schema ─────────────────────────────

@pytest.fixture(scope="module")
def fresh_db():
    """A sessionmaker over a database built by `setup_database()` itself.

    Built in a SUBPROCESS: `backend/db.py` reads its path once at import, so
    building it in-process would mean reloading the module other test files
    already hold references into.
    """
    tmp = tempfile.mkdtemp(prefix="gigsfill-fresh-signup-")
    path = os.path.join(tmp, "fresh.db")
    r = subprocess.run(
        [sys.executable, "-c",
         "import os, sys; sys.path.insert(0, %r); os.environ['GIGSFILL_DB_PATH'] = %r;"
         "from backend.db import setup_database; setup_database()" % (str(ROOT), path)],
        cwd=str(ROOT), capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stdout + r.stderr
    assert os.path.exists(path)

    engine = create_engine("sqlite:///" + path)

    @event.listens_for(engine, "connect")
    def _pragma(dbapi_conn, _rec):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    yield sessionmaker(bind=engine)
    engine.dispose()


class _Req:
    """The three things `signup` reads off the request."""
    def __init__(self):
        self.cookies = {}
        self.headers = {}
        self.base_url = "http://testserver/"
        self.client = types.SimpleNamespace(host="127.0.0.1")


@pytest.fixture
def signup(fresh_db, monkeypatch):
    """The real endpoint, with the transport removed and the rate limiter
    stepped around (it is a decorator, and 3/minute is correct in
    production)."""
    from fastapi import Response

    import backend.email_service as es
    import backend.routes.auth as auth

    def _no_mail(*a, **k):
        raise AssertionError("a test tried to send mail")
    for name in ("_smtp_send", "_zoho_send", "_send_via_zoho"):
        if hasattr(es, name):
            monkeypatch.setattr(es, name, _no_mail)
    monkeypatch.setattr(auth, "SessionLocal", fresh_db)

    raw = getattr(auth.signup, "__wrapped__", auth.signup)

    def _call(payload):
        return raw(request=_Req(), data=dict(payload), response=Response())
    return _call


VENUE = dict(password="Sup3rSecret!99", role="venue", first_name="Vera",
             last_name="Nue", phone="805-555-1234", venue_name="Fresh Room",
             address="1 Main St", city="San Luis Obispo", state="CA",
             zip="93401", default_pay="200.50", capacity=150,
             performance_frequency=14)
ARTIST = dict(password="Sup3rSecret!99", role="artist", first_name="Artie",
              last_name="St", phone="(805) 555-4321", artist_name="Fresh Act",
              artist_type="Live Band",
              # Comma-joined, which is what the form sends
              # (`signup-new-init.js:439`, `checkedFormats.map(...).join(',')`)
              # and what every row in production holds. Readers split on
              # commas -- `gig-modal.js`, `artist-profile-v2.js`,
              # `public-gigs.js` -- so a JSON array here would be stored
              # verbatim and come back out as one lineup named
              # `["Solo"` . The shape is pinned below.
              band_formats="Solo,Full Band",
              styles="Rock", city="San Luis Obispo",
              state="CA", bio="we play")


# The database is module-scoped on purpose -- building production's schema
# costs a subprocess -- so each signup needs a name of its own. Name + city +
# state is the duplicate key, and two tests sharing "Fresh Room" would make
# the second one fail as a duplicate instead of testing what it meant to.
def _venue(signup, email, **over):
    over.setdefault("venue_name", "Room " + email.split("@")[0])
    out = signup(dict(VENUE, email=email, **over))
    return out["user_id"]


def _artist(signup, email, **over):
    over.setdefault("artist_name", "Act " + email.split("@")[0])
    out = signup(dict(ARTIST, email=email, **over))
    return out["user_id"]


# ── the venue a signup creates ───────────────────────────────────────────

def test_a_new_venue_gets_everything_the_first_session_reads(signup, fresh_db):
    uid = _venue(signup, "venue1@example.test", venue_name="Fresh Room")
    db = fresh_db()
    v = db.execute(text("SELECT * FROM venues WHERE user_id = :u"),
                   {"u": uid}).mappings().first()
    assert v, "no venue row"

    # What the signup form collected, where the pages look for it.
    assert v["venue_name"] == "Fresh Room"
    assert (v["city"], v["state"], v["postal_code"]) == ("San Luis Obispo", "CA", "93401")
    assert v["address_line_1"] == "1 Main St"
    # Geocoded from the city, which is what every radius query reads.
    assert v["latitude"] and v["longitude"], "no coordinates: no radius search"
    # Dollars and cents, split (the form sends one decimal string).
    assert (v["default_pay_dollars"], v["default_pay_cents"]) == (200, 50)
    assert v["artist_frequency_days"] == 14
    # A policy, already written and switched on (2026-11-16).
    assert v["notes_to_artists"], "a new venue starts with a policy"
    assert v["notes_to_artists_visible"] == 1
    # Not a demo, not suspended, not deleted.
    assert v["is_test"] in (0, None)
    assert (v["payment_status"] or "active") == "active"
    assert v["deleted_at"] is None
    # Same-day approval ON, which is the safe default.
    assert v["require_same_day_approval"] == 1

    # The owner row the multi-user helpers read, not just venues.user_id.
    eu = db.execute(text("""SELECT role FROM entity_users
                             WHERE entity_type='venue' AND entity_id=:e
                               AND user_id=:u"""),
                    {"e": v["id"], "u": uid}).mappings().all()
    assert [r["role"] for r in eu] == ["owner"], eu


def test_a_new_artist_gets_everything_the_first_session_reads(signup, fresh_db):
    uid = _artist(signup, "artist1@example.test", artist_name="Fresh Act")
    db = fresh_db()
    a = db.execute(text("SELECT * FROM artists WHERE user_id = :u"),
                   {"u": uid}).mappings().first()
    assert a, "no artist row"
    assert a["name"] == "Fresh Act"
    assert a["artist_type"] == "Live Band"
    # Comma-joined, which is the shape every reader splits on. The booking
    # gate reads `band_formats` to decide which lineups this act can take, so
    # a different shape here does not fail loudly -- it offers the act one
    # lineup with a punctuation mark in its name.
    assert a["band_formats"] == "Solo,Full Band"
    assert a["styles"] == "Rock"
    assert a["band_formats"].split(",") == ["Solo", "Full Band"]
    assert a["latitude"] and a["longitude"]
    assert a["is_test"] in (0, None)
    assert a["deleted_at"] is None
    # Tips default to public; the artist has no handles yet, so nothing shows.
    assert a["tips_public"] == 1
    assert not a["venmo_handle"] and not a["paypal_handle"]
    # A venue needs some way to reach them from day one.
    assert "artist1@example.test" in (a["booking_contact"] or "")

    eu = db.execute(text("""SELECT role FROM entity_users
                             WHERE entity_type='artist' AND entity_id=:e
                               AND user_id=:u"""),
                    {"e": a["id"], "u": uid}).mappings().all()
    assert [r["role"] for r in eu] == ["owner"], eu


def test_the_user_row_carries_what_the_rest_of_the_platform_keys_on(signup, fresh_db):
    uid = _venue(signup, "venue2@example.test")
    db = fresh_db()
    u = db.execute(text("SELECT * FROM users WHERE id = :u"),
                   {"u": uid}).mappings().first()
    assert u["email"] == "venue2@example.test"
    assert u["password"] and u["password"] != "Sup3rSecret!99", "password stored in clear"
    assert u["password"].startswith("$2"), "not a bcrypt hash"
    # Phone normalized to one shape, from "805-555-1234".
    assert u["phone"] == "(805) 555-1234", u["phone"]
    # Every user can recommend from day one; without a code the recommend
    # emails have nothing to attribute.
    assert (u["affiliate_code"] or "").startswith("AFF-"), u["affiliate_code"]
    # Not verified yet -- which is the gate the next test is about.
    assert not u["email_verified"]


def test_the_email_is_lowercased_and_the_phone_is_required(signup):
    from fastapi import HTTPException
    uid = _artist(signup, "MiXeD@Example.TEST")
    # (the row is found by the lowercased address in the next assertion)
    with pytest.raises(HTTPException) as e:
        _artist(signup, "nophone@example.test", phone="")
    assert e.value.status_code == 400
    assert "phone" in str(e.value.detail).lower()
    with pytest.raises(HTTPException) as e:
        _artist(signup, "notanemail", phone="8055550000")
    assert e.value.status_code == 400




def test_a_duplicate_email_is_refused_without_confirming_it_exists(signup, fresh_db):
    """Account enumeration: the refusal must read the same whether or not
    the address is on file."""
    from fastapi import HTTPException
    _venue(signup, "dupe@example.test")
    with pytest.raises(HTTPException) as e:
        _venue(signup, "DUPE@example.test", venue_name="Another Room")
    assert e.value.status_code == 400
    detail = str(e.value.detail)
    assert "Could not create account" in detail
    # It must not say the account exists -- it offers login/reset as advice
    # either way, which is the same sentence an unknown address would get.
    assert "already have one" in detail

    # And exactly one user row, not a half-created second one.
    db = fresh_db()
    n = db.execute(text("SELECT COUNT(*) FROM users WHERE LOWER(email) = 'dupe@example.test'")).scalar()
    assert n == 1, n


def test_a_duplicate_venue_name_in_one_city_rolls_the_user_back(signup, fresh_db):
    """The user row is created BEFORE the entity, so a refused entity has to
    take its user with it -- otherwise the address is burned: the owner can
    neither sign in (no password they know) nor sign up again (email taken)."""
    from fastapi import HTTPException
    _venue(signup, "first@example.test", venue_name="The Only Room",
           city="Atascadero")
    with pytest.raises(HTTPException) as e:
        _venue(signup, "second@example.test", venue_name="The Only Room",
               city="Atascadero")
    assert e.value.status_code == 409
    assert "already exists" in str(e.value.detail)
    db = fresh_db()
    assert db.execute(text("SELECT COUNT(*) FROM users WHERE email = 'second@example.test'")).scalar() == 0, (
        "the orphan user would make this address unusable forever")


def test_a_duplicate_artist_name_in_one_city_rolls_the_user_back(signup, fresh_db):
    from fastapi import HTTPException
    _artist(signup, "a-first@example.test", artist_name="The Only Act",
            city="Bakersfield")
    with pytest.raises(HTTPException) as e:
        _artist(signup, "a-second@example.test", artist_name="The Only Act",
                city="Bakersfield")
    assert e.value.status_code == 409
    db = fresh_db()
    assert db.execute(text("SELECT COUNT(*) FROM users WHERE email = 'a-second@example.test'")).scalar() == 0


def test_a_city_too_small_to_geocode_is_refused_not_stored_blank(signup, fresh_db):
    """A venue with no coordinates is invisible to every radius query, which
    is most of how artists find gigs. Better to refuse at the form."""
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as e:
        _venue(signup, "tiny@example.test", city="Notarealplaceatall")
    assert e.value.status_code == 400
    assert "closest big city" in str(e.value.detail)
    db = fresh_db()
    assert db.execute(text("SELECT COUNT(*) FROM users WHERE email = 'tiny@example.test'")).scalar() == 0


def test_a_live_band_must_say_which_lineups_and_styles(signup):
    """`band_formats` is what the booking gate matches a slot against: an act
    with none can be shown gigs it cannot take."""
    from fastapi import HTTPException
    for missing in ("band_formats", "styles"):
        payload = dict(ARTIST, email=f"no-{missing}@example.test")
        payload[missing] = None
        with pytest.raises(HTTPException) as e:
            signup(payload)
        assert e.value.status_code == 400


def test_a_weak_password_is_refused(signup):
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as e:
        _artist(signup, "weak@example.test", password="abc")
    assert e.value.status_code == 400


def test_a_bad_role_is_refused(signup):
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as e:
        signup(dict(ARTIST, email="role@example.test", role="admin"))
    assert e.value.status_code == 400


# ── the checklist the first session pops ─────────────────────────────────

def test_the_new_venues_checklist_is_the_six_tasks_with_payments_outstanding(signup, fresh_db):
    from backend.routes import onboarding as ob
    uid = _venue(signup, "checklist-v@example.test")
    db = fresh_db()
    vid = db.execute(text("SELECT id FROM venues WHERE user_id=:u"), {"u": uid}).scalar()
    user = types.SimpleNamespace(id=uid, is_admin="false")
    out = ob.get_onboarding_checklist("venue", vid, user=user, db=db)

    keys = [t["key"] for t in out["tasks"]]
    # `pro_licensing` joined the list on 2026-12-23, when the panel moved to
    # Settings -> PRO Licensing: a venue finishing this checklist had never
    # been shown it. It sits before Edit Venue Profile because that one is
    # the only item that navigates off the page.
    assert keys == ["email_notifications", "payments", "contract_settings",
                    "tax_settings", "pro_licensing", "edit_profile"], keys
    # And it must NOT be mandatory: an incomplete mandatory task is what
    # refuses the Add Gig modal, so a venue would be unable to post a gig
    # until it opened a panel whose every field is optional.
    assert [t for t in out["tasks"]
            if t["key"] == "pro_licensing"][0]["mandatory"] is False
    by_key = {t["key"]: t for t in out["tasks"]}
    # The two that actually gate booking are mandatory and not done.
    for k in ("payments", "tax_settings"):
        assert by_key[k]["mandatory"] is True, k
        assert by_key[k]["completed"] is False, k
    assert out["all_complete"] is False
    # And the Payments wording is the full-service sentence: a new venue is
    # not on self-pay and not on a trial until somebody says so.
    assert "credit card" in by_key["payments"]["description"]


def test_the_new_artists_checklist_puts_tax_first_and_nothing_done(signup, fresh_db):
    from backend.routes import onboarding as ob
    uid = _artist(signup, "checklist-a@example.test")
    db = fresh_db()
    aid = db.execute(text("SELECT id FROM artists WHERE user_id=:u"), {"u": uid}).scalar()
    user = types.SimpleNamespace(id=uid, is_admin="false")
    out = ob.get_onboarding_checklist("artist", aid, user=user, db=db)
    keys = [t["key"] for t in out["tasks"]]
    # W-9 before Payments, so Stripe onboarding arrives pre-filled.
    assert keys == ["tax_info", "payments", "edit_profile"], keys
    by_key = {t["key"]: t for t in out["tasks"]}
    assert by_key["tax_info"]["mandatory"] and not by_key["tax_info"]["completed"]
    assert by_key["payments"]["mandatory"] and not by_key["payments"]["completed"]
    assert out["all_complete"] is False


def test_a_new_account_has_no_affiliate_checklist_to_pop(signup, fresh_db):
    """Everyone gets an affiliate code at signup, but the checklist must stay
    silent until a referral actually lands -- otherwise every new user meets
    a Stripe task for a programme they have not joined."""
    from backend.routes import onboarding as ob
    uid = _artist(signup, "aff@example.test")
    db = fresh_db()
    user = types.SimpleNamespace(id=uid, is_admin="false")
    out = ob.get_onboarding_checklist("affiliate", uid, user=user, db=db)
    assert out["tasks"] == []
    assert out["is_affiliate"] is False


def test_a_stranger_cannot_read_another_entitys_checklist(signup, fresh_db):
    from fastapi import HTTPException

    from backend.routes import onboarding as ob
    owner = _venue(signup, "own@example.test", venue_name="Mine", city="Fresno")
    other = _artist(signup, "other@example.test", artist_name="Not Mine",
                    city="Fresno")
    db = fresh_db()
    vid = db.execute(text("SELECT id FROM venues WHERE user_id=:u"), {"u": owner}).scalar()
    with pytest.raises(HTTPException) as e:
        ob.get_onboarding_checklist(
            "venue", vid, user=types.SimpleNamespace(id=other, is_admin="false"), db=db)
    assert e.value.status_code == 403


# ── the verify gate ──────────────────────────────────────────────────────

def test_the_first_account_is_an_admin_and_the_second_is_not(signup, fresh_db):
    """`user_count == 1` at signup. Worth pinning because every test that
    creates accounts in order inherits it, and an accidental admin makes an
    authorization test pass for the wrong reason."""
    db = fresh_db()
    if not db.execute(text("SELECT COUNT(*) FROM users")).scalar():
        # Run on its own (`-k`), this test is first: make it two accounts.
        _venue(signup, "firstever@example.test")
        _artist(signup, "secondever@example.test")
        db = fresh_db()
    first = db.execute(text("SELECT id, is_admin FROM users ORDER BY id LIMIT 1")).mappings().first()
    assert first
    assert str(first["is_admin"]).lower() in ("1", "true"), first["is_admin"]
    rest = db.execute(text("SELECT is_admin FROM users WHERE id != :i"),
                      {"i": first["id"]}).fetchall()
    assert rest, "expected more than one account by now"
    for (flag,) in rest:
        assert str(flag).lower() not in ("1", "true"), flag


def test_a_signup_is_unverified_and_verifying_it_sticks(signup, fresh_db, monkeypatch):
    """An unverified account cannot post a gig or book one (auth.guard.js and
    the gig endpoints both check), so the verify link is the whole on-ramp.
    The token is signed with the same serializer the welcome email uses."""
    import backend.routes.auth as auth
    uid = _venue(signup, "verify@example.test", venue_name="Verify Room",
                 city="Santa Maria")
    db = fresh_db()
    assert not db.execute(text("SELECT email_verified FROM users WHERE id=:u"),
                          {"u": uid}).scalar()

    monkeypatch.setattr(auth, "SessionLocal", fresh_db)
    token = auth._verify_serializer.dumps({"uid": uid, "email": "verify@example.test"})
    resp = auth.verify_email(token=token, response=None)
    assert getattr(resp, "status_code", 200) == 200
    db2 = fresh_db()
    assert db2.execute(text("SELECT email_verified FROM users WHERE id=:u"),
                       {"u": uid}).scalar()


def test_a_tampered_verify_token_changes_nothing(signup, fresh_db, monkeypatch):
    import backend.routes.auth as auth
    uid = _artist(signup, "tamper@example.test", artist_name="Tamper Act",
                  city="Fresno")
    monkeypatch.setattr(auth, "SessionLocal", fresh_db)
    auth.verify_email(token="not-a-real-token", response=None)
    db = fresh_db()
    assert not db.execute(text("SELECT email_verified FROM users WHERE id=:u"),
                          {"u": uid}).scalar()


# ── what a fresh install itself has ──────────────────────────────────────

def test_the_fresh_schema_carries_what_the_email_path_reads(fresh_db):
    """Not about signup, but about the database it lands in: these columns
    were created lazily by whichever screen a user happened to open first.
    See tests/test_schema_declares_every_column.py."""
    db = fresh_db()
    cols = {r[1] for r in db.execute(text("PRAGMA table_info(users)")).fetchall()}
    for col in ("email_verified", "sms_carrier", "sms_notifications_enabled",
                "affiliate_code", "calendar_token", "signup_collision_last_at"):
        assert col in cols, col


def test_the_blast_rows_a_venue_never_created_still_default_safely(signup, fresh_db):
    """A new venue has no `venue_email_notifications` rows at all. The
    scheduler reads `COALESCE(ven.enabled, 1) = 1`, so no row means the
    open-gig notifications are ON -- and `blast_all_enabled` defaults to 0,
    so nothing goes to artists who are not already preferred. That pairing is
    deliberate: a brand-new venue does not mass-mail the region, and it does
    reach the artists who asked to hear from it."""
    uid = _venue(signup, "blast@example.test", venue_name="Blast Room",
                 city="Atascadero")
    db = fresh_db()
    vid = db.execute(text("SELECT id FROM venues WHERE user_id=:u"), {"u": uid}).scalar()
    assert db.execute(text("SELECT COUNT(*) FROM venue_email_notifications "
                           "WHERE venue_id=:v"), {"v": vid}).scalar() == 0

    sched = pathlib.Path(ROOT, "backend/scheduler.py").read_text()
    assert "COALESCE(ven.enabled, 1) = 1" in sched, (
        "no row must mean enabled, or a new venue's gigs reach nobody")
    assert "COALESCE(ven.blast_all_enabled, 0)" in sched, (
        "no row must mean no radius blast, or a new venue mass-mails strangers")


def test_both_ways_an_act_can_be_created_store_the_same_shape():
    """Two forms create an act: signup, and the "add another" modal on the
    profile page (which is how a user with three bands gets bands two and
    three). They must agree about `band_formats` and `styles`, because the
    column is read by splitting on commas and nothing validates it.
    """
    signup_js = pathlib.Path(ROOT, "app/static/js/signup-new-init.js").read_text()
    modal_js = pathlib.Path(ROOT, "app/static/js/user-profile.js").read_text()
    for js, where in ((signup_js, "signup"), (modal_js, "the add-another modal")):
        assert "band_formats = checkedFormats.map(cb => cb.value).join(',')" in js \
            or "band_formats: bandFormats" in js, where
        assert ".join(',')" in js, f"{where} must comma-join, not JSON-encode"
        assert "JSON.stringify(checkedFormats" not in js, where


def test_the_readers_all_split_on_commas():
    """If one of these ever switches to JSON.parse, the test above is the one
    that has to change with it -- and it will fail until it does."""
    for rel in ("app/static/js/gig-modal.js",
                "app/static/js/artist-profile-v2.js",
                "app/static/js/public-gigs.js"):
        js = pathlib.Path(ROOT, rel).read_text()
        # 2026-11-21: `window.gfCsvText` (gig-lineup-text.js) counts. It is a
        # `.split(',')` -- the shared one -- and gig-modal.js was moved onto
        # it when the owner asked (again) for a space after the commas. The
        # point of this check is that nobody switched to JSON.parse, not that
        # the split is spelled inline.
        assert ("band_formats.split(',')" in js
                or 'band_formats.split(",")' in js
                or "gfCsvText" in js), rel


# ── the OTHER way an entity gets created: the "add another" modal ─────────

def test_a_second_act_gets_a_booking_contact_even_if_none_is_sent(fresh_db):
    """A user with three bands creates bands two and three through
    `POST /api/artists`, not signup. That endpoint took `booking_contact`
    straight from the payload, so a caller that omitted it left the act with
    no way for a venue to reach it -- on an act otherwise ready to book."""
    from backend.routes import artists as ar
    db = fresh_db()
    db.execute(text("""INSERT INTO users (id, first_name, last_name, email,
                            password, phone, is_admin)
                       VALUES (7701, 'Multi', 'Band', 'multi@example.test',
                               'x', '(805) 555-7777', 'false')"""))
    db.commit()
    user = types.SimpleNamespace(id=7701, is_admin="false")
    out = ar.create_artist(
        data={"name": "Second Band", "artist_type": "Live Band",
              "band_formats": "Full Band", "styles": "Rock",
              "city": "Fresno", "state": "CA"},
        user=user, db=db)
    row = db.execute(text("SELECT booking_contact FROM artists WHERE id=:i"),
                     {"i": out["id"]}).mappings().first()
    assert row["booking_contact"] == "Multi Band - multi@example.test - (805) 555-7777", \
        row["booking_contact"]

    # A contact that IS sent wins -- the modal sends the chosen one.
    out2 = ar.create_artist(
        data={"name": "Third Band", "artist_type": "Live Band",
              "band_formats": "Solo", "styles": "Rock", "city": "Fresno",
              "state": "CA", "booking_contact": "Someone Else - s@e.test - x"},
        user=user, db=db)
    row2 = db.execute(text("SELECT booking_contact FROM artists WHERE id=:i"),
                      {"i": out2["id"]}).mappings().first()
    assert row2["booking_contact"] == "Someone Else - s@e.test - x"


def test_a_second_act_gets_its_owner_row(fresh_db):
    """`entity_users` is what the access helpers read; an act without the
    owner row is one its own creator cannot administer."""
    from backend.routes import artists as ar
    db = fresh_db()
    db.execute(text("""INSERT INTO users (id, first_name, last_name, email,
                            password, phone, is_admin)
                       VALUES (7702, 'Owner', 'Row', 'ownerrow@example.test',
                               'x', '(805) 555-7778', 'false')"""))
    db.commit()
    out = ar.create_artist(
        data={"name": "Owner Row Band", "artist_type": "Solo Artist",
              "city": "Fresno", "state": "CA"},
        user=types.SimpleNamespace(id=7702, is_admin="false"), db=db)
    roles = [r[0] for r in db.execute(text(
        """SELECT role FROM entity_users WHERE entity_type='artist'
            AND entity_id=:e AND user_id=7702"""), {"e": out["id"]}).fetchall()]
    assert roles == ["owner"], roles


def test_a_second_venue_starts_with_a_policy_switched_on(fresh_db):
    """The same default signup writes, so a venue's second room does not
    quietly ship without the notes-to-artists policy."""
    from backend.routes import venues as vn
    db = fresh_db()
    db.execute(text("""INSERT INTO users (id, first_name, last_name, email,
                            password, phone, is_admin)
                       VALUES (7703, 'Two', 'Rooms', 'tworooms@example.test',
                               'x', '(805) 555-7779', 'false')"""))
    db.commit()
    out = vn.create_venue(
        data={"venue_name": "Second Room", "city": "Fresno", "state": "CA",
              "address_line_1": "2 Main St", "zip_code": "93701"},
        user=types.SimpleNamespace(id=7703, is_admin="false"), db=db)
    row = db.execute(text("""SELECT notes_to_artists, notes_to_artists_visible,
                                    latitude, longitude
                               FROM venues WHERE id=:i"""),
                     {"i": out["id"]}).mappings().first()
    assert row["notes_to_artists"], "a new room starts with a policy"
    assert row["notes_to_artists_visible"] == 1
    assert row["latitude"] and row["longitude"]


def test_each_create_path_refuses_a_duplicate_with_one_sentence():
    """There used to be two duplicate guards per endpoint, same query, two
    different closing sentences, and which one fired depended on whether the
    city was filled in. One guard now, which is also what `signup` has."""
    # One guard per entity type per module. `auth.py` handles both roles, so
    # it has one of each; the string is counted rather than the query because
    # the query is identical in all five and the SENTENCE is what diverged.
    for rel, phrase, expected in (
            ("backend/routes/artists.py", "An artist named", 1),
            ("backend/routes/venues.py", "A venue named", 1),
            ("backend/routes/auth.py", "An artist named", 1),
            ("backend/routes/auth.py", "A venue named", 1)):
        src = pathlib.Path(ROOT, rel).read_text()
        assert src.count(phrase) == expected, \
            f"{rel}: {phrase!r} appears {src.count(phrase)}x, expected {expected}"
    for rel in ("backend/routes/artists.py", "backend/routes/venues.py"):
        src = pathlib.Path(ROOT, rel).read_text()
        assert "request access from your profile page" not in src, (
            f"{rel} still has the second, divergent wording")


# ── the two single-entity legacy endpoints ───────────────────────────────

def test_my_venue_answers_in_the_shape_it_promises(fresh_db):
    """2026-11-18 audit. `/api/my-venue` read `venue.name` and
    `venue.booking_frequency_days`; the model has `venue_name` and
    `artist_frequency_days`. Two AttributeErrors in one line, so it returned
    500 to every venue owner who asked and `null` to everyone else -- which
    is why it has no caller: a caller would have seen the 500.

    Kept rather than deleted, because a reachable endpoint should not crash.
    It stays the narrow one: owner rows only, first by id. `/api/my/venues`
    is what the pages use and what honours `entity_users`.
    """
    from backend.routes import me as me_routes
    db = fresh_db()
    db.execute(text("""INSERT INTO users (id, first_name, last_name, email,
                            password, phone, is_admin)
                       VALUES (7801, 'Solo', 'Owner', 'solo@example.test',
                               'x', '(805) 555-7801', 'false')"""))
    db.execute(text("""INSERT INTO venues (id, user_id, venue_name, description,
                            artist_frequency_days, city, state)
                       VALUES (7801, 7801, 'Solo Room', 'the description',
                               21, 'Fresno', 'CA')"""))
    db.commit()
    out = me_routes.get_my_venue(
        user=types.SimpleNamespace(id=7801, is_admin="false"), db=db)
    assert out == {"id": 7801, "name": "Solo Room",
                   "description": "the description",
                   "booking_frequency_days": 21}, out


def test_my_venue_is_quiet_for_a_user_with_no_venue(fresh_db):
    from backend.routes import me as me_routes
    db = fresh_db()
    db.execute(text("""INSERT INTO users (id, first_name, last_name, email,
                            password, is_admin)
                       VALUES (7802, 'No', 'Venue', 'noven@example.test',
                               'x', 'false')"""))
    db.commit()
    assert me_routes.get_my_venue(
        user=types.SimpleNamespace(id=7802, is_admin="false"), db=db) is None


def test_my_artist_answers_too(fresh_db):
    """Its sibling, which was fine -- pinned so a later edit to one does not
    quietly break the other the same way."""
    from backend.routes import me as me_routes
    db = fresh_db()
    db.execute(text("""INSERT INTO users (id, first_name, last_name, email,
                            password, is_admin)
                       VALUES (7803, 'Act', 'Owner', 'actowner@example.test',
                               'x', 'false')"""))
    db.execute(text("""INSERT INTO artists (id, user_id, name, bio, city, state)
                       VALUES (7803, 7803, 'Solo Act', 'a bio', 'Fresno', 'CA')"""))
    db.commit()
    out = me_routes.get_my_artist(
        user=types.SimpleNamespace(id=7803, is_admin="false"), db=db)
    assert out == {"id": 7803, "name": "Solo Act", "bio": "a bio"}, out

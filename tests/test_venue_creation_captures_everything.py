"""Venue creation stores what a venue actually has.

2026-11-20, the owner, after creating The Aztec Shawnee Theater: *"the
new pay fields did not come through. i think alot of the previous changes
we made didnt make it into the template for new venues"*, then *"I
thought on creation we capture all that, including the new pay fields for
solo, duo, etc… id rather not change the creation process."*

Measured at the time: the modal sent **26** fields where the venue PUT
accepts **43**. Several of the difference were aliases (`stage_width` ->
`stage_width_ft`), so the real omissions were the nine link fields and
the rate card -- and the rate card is not a `venues` column at all, so it
could not have appeared in that diff.

The cause is in the modal's own comment: *"Build payload EXACTLY like
signup completeSignup()"*. Cloned once in May, never tracked a field
added since. `test_creation_does_not_silently_fall_behind` below is the
part meant to stop that recurring.
"""
import pathlib
import re
import types

import pytest
from sqlalchemy import text

ROOT = pathlib.Path(__file__).resolve().parent.parent
JS = ROOT / "app/static/js/user-profile.js"
VENUES_PY = ROOT / "backend/routes/venues.py"


@pytest.fixture(scope="module")
def real_db():
    """Production's own schema -- `create_venue` writes ~35 columns."""
    import os
    import subprocess
    import sys
    import tempfile

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    tmp = tempfile.mkdtemp(prefix="gigsfill-vcreate-")
    path = os.path.join(tmp, "vc.db")
    r = subprocess.run(
        [sys.executable, "-c",
         "import os, sys; sys.path.insert(0, %r); "
         "os.environ['GIGSFILL_DB_PATH'] = %r; "
         "from backend.db import setup_database; setup_database()"
         % (str(ROOT), path)],
        cwd=str(ROOT), capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stdout + r.stderr
    engine = create_engine("sqlite:///" + path)
    db = sessionmaker(bind=engine)()
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password)
        VALUES (7700, 'Create', 'Owner', 'c@vc.test', 'h')"""))
    db.commit()
    yield db
    db.close()
    engine.dispose()


def _create(db, extra=None):
    from backend.routes.venues import create_venue
    payload = {
        "venue_name": "Rate Card Room",
        "address_line_1": "1 Main St", "city": "Nashville", "state": "TN",
        "zip_code": "37201", "description": "A room",
        "default_pay": "200", "performance_frequency_days": 30,
        "capacity": 150,
    }
    payload.update(extra or {})
    return create_venue(payload, user=types.SimpleNamespace(id=7700), db=db)


def test_creation_stores_the_rate_card(real_db):
    """The reported symptom. Through `gig_pay.set_rate_card`, the same
    function the edit page's PUT uses, so the two surfaces cannot price a
    venue differently."""
    from backend.services import gig_pay as gp

    out = _create(real_db, {
        "venue_name": "Ladder Room",
        "rate_card": {
            "live_band": {"Solo": "200", "Duo": "250",
                          "Trio": "300", "Full Band": "400"},
            "single": {"DJ": "150"},
        },
    })
    vid = out["venue"]["id"] if isinstance(out, dict) and "venue" in out \
        else (out.get("id") if isinstance(out, dict) else out)
    assert vid, f"no venue id returned: {out}"

    card = gp.rate_card(real_db, vid)
    assert card.get("Live Band") == {
        "Solo": 20000, "Duo": 25000, "Trio": 30000, "Full Band": 40000}, card
    assert card.get("DJ") == {None: 15000}, card
    # And it reaches the thing that uses it.
    assert gp.ladder_for_new_gig(real_db, vid, "Live Band") == {
        "pay_solo": 20000, "pay_duo": 25000,
        "pay_trio": 30000, "pay_full_band": 40000}


def test_a_blank_rate_card_stores_nothing(real_db):
    """Blank MEANS "use Default Pay".

    `get_rate_card`'s own comment: prefilling every cell with the flat
    figure "would say nothing while looking like a decision". So an
    untouched block must leave the venue on the fallback, not write nine
    identical fees -- which is also why Aztec having an empty card is a
    legitimate state and not the bug it looked like.
    """
    from backend.services import gig_pay as gp

    out = _create(real_db, {
        "venue_name": "Fallback Room",
        "rate_card": {"live_band": {"Solo": "", "Duo": None},
                      "single": {"DJ": "  "}},
    })
    vid = out.get("id") or out["venue"]["id"]
    assert gp.rate_card(real_db, vid) == {}, "a blank card wrote fees"
    assert gp.default_pay_cents(real_db, vid) == 20000, (
        "the flat Default Pay did not store, so the fallback has nothing "
        "to fall back to — this is what left Aztec's gigs at $0")


def test_creation_stores_the_links(real_db):
    """Nine fields a venue previously had to re-enter on the edit page
    after creating — which is what happened with Aztec, two of them
    (YouTube, TikTok) added the day before."""
    out = _create(real_db, {
        "venue_name": "Linked Room",
        "website_url": "https://example.com",
        "facebook_url": "https://facebook.com/x",
        "instagram_url": "https://instagram.com/x",
        "youtube_url": "https://youtube.com/@x",
        "tiktok_url": "https://tiktok.com/@x",
        "address_line_2": "Suite 2",
    })
    vid = out.get("id") or out["venue"]["id"]
    row = real_db.execute(text("""
        SELECT website_url, facebook_url, instagram_url, youtube_url,
               tiktok_url, address_line_2 FROM venues WHERE id = :v"""),
        {"v": vid}).mappings().first()
    for k, v in dict(row).items():
        assert v, f"{k} was dropped at creation"
    assert row["youtube_url"] == "https://youtube.com/@x"


def test_an_empty_link_is_stored_as_nothing_not_as_an_empty_string(real_db):
    """An untouched input must become NULL, not `""`.

    This replaces a test that asserted the UPDATE uses COALESCE. That
    assertion was **vacuous** and a mutant proved it: at creation the row
    was inserted moments earlier with no links, so `COALESCE(NULL, NULL)`
    and `= NULL` are indistinguishable. The COALESCE is still there as
    belt, but it is not load-bearing on this path and a test implying
    otherwise is worse than no test.

    What IS violable: the payload does
    `(data.get(k) or "").strip() or None`, so a blank input stores NULL.
    Drop the `or None` and every untouched field becomes an empty string
    — which then reads as "set" to anything doing `if venue.website_url`.
    """
    out = _create(real_db, {"venue_name": "Empty Link Room",
                            "website_url": "   ",
                            "facebook_url": "",
                            "instagram_url": "https://instagram.com/real"})
    vid = out.get("id") or out["venue"]["id"]
    row = real_db.execute(text("""
        SELECT website_url, facebook_url, instagram_url
          FROM venues WHERE id = :v"""), {"v": vid}).mappings().first()
    assert row["website_url"] is None, (
        f"whitespace was stored as {row['website_url']!r}; anything doing "
        f"`if venue.website_url` would treat that as a real link")
    assert row["facebook_url"] is None, repr(row["facebook_url"])
    assert row["instagram_url"] == "https://instagram.com/real", (
        "a real link was lost while blanks were being cleaned")


def test_a_broken_rate_card_does_not_fail_the_creation(real_db):
    """The venue row exists by the time the card is written, and the card
    is settable on the edit page. Losing the whole venue over a malformed
    fee would be the worse outcome."""
    out = _create(real_db, {"venue_name": "Resilient Room",
                            "rate_card": {"live_band": {"Solo": "not a number"},
                                          "single": "nonsense"}})
    vid = out.get("id") or out["venue"]["id"]
    assert vid, "creation failed because of the rate card"
    name = real_db.execute(text("SELECT venue_name FROM venues WHERE id = :v"),
                           {"v": vid}).scalar()
    assert name == "Resilient Room"


# ── the drift guard ───────────────────────────────────────────────────

#: Venue fields the EDIT page can set that creation deliberately cannot,
#: each with the reason. Adding a field to the venue PUT without adding
#: it here or to the modal fails the test below -- which is the whole
#: point: the modal fell 17 fields behind precisely because nothing ever
#: said so.
NOT_AT_CREATION = {
    "absorbs_artist_fee": "costs the venue money; must be an explicit "
                          "later choice, never inherited at signup",
    "auto_flyers": "a preference about generated art, meaningless before "
                   "the venue has a gig",
    "default_flyer_template_id": "same, and there is no template picker "
                                 "in the creation modal",
    "require_same_day_approval": "schema default is 1 (on), which is the "
                                 "intended starting policy",
    "pro_certified_at": "stamped by the server when pro_certified is set",
    "social_order": "ordering of links the venue has not entered yet",
    "default_pay_cents": "derived by the server from the single "
                         "`default_pay` the modal sends",
    "default_pay_dollars": "same",
    "notes_to_artists": "creation writes a default policy already "
                        "(COALESCE with _DEFAULT_NOTES)",
    "booking_mode": "defaults to artist_books; switching it is a decision "
                    "a venue makes once it is running",
    # 2026-11-24. These four are the contact a CONTRACT prints, and they
    # live in Contract Settings beside the thing that uses them. There is
    # nothing to ask at signup: until a venue chooses to use contracts the
    # fields have no effect, and each one falls back to the account
    # holder's own value, so a blank is the correct and complete state.
    # Asking a venue for a contract contact before it has a contract is
    # the kind of signup question that loses signups.
    "contract_contact_first": "the contact a contract prints; set in "
                              "Contract Settings, falls back to the "
                              "account holder until then",
    "contract_contact_last": "same",
    "contract_contact_email": "same",
    "contract_contact_phone": "same",
    "booking_contact": "superseded by the four contract_contact_* fields; "
                       "nothing reads it",
}

#: Names the modal sends under a different key than the column.
ALIASES = {
    "stage_width_ft": "stage_width",
    "stage_depth_ft": "stage_depth",
    "setup_location_description": "setup_location",
    "sound_equipment_description": "sound_equipment_desc",
    "lighting_description": "lighting_desc",
    "load_in_out_details": "load_in_out",
    "artist_frequency_days": "performance_frequency_days",
    "venue_size": "capacity",
    "postal_code": "zip_code",
    "arrival_time_type": "arrival_type",
    "arrival_no_earlier_than_hour": "arrival_hour",
    "arrival_no_earlier_than_period": "arrival_period",
}


def test_creation_does_not_silently_fall_behind():
    """Every venue field the edit page can set is either settable at
    creation, aliased, or listed above with a reason.

    This is the test that should have existed. The modal was cloned from
    signup in May and never tracked a field added since, so by November it
    was 17 behind and the only way to find out was for the owner to create
    a venue and notice.
    """
    js = JS.read_text()
    i = js.index("  const payload = {")
    j = js.index("\n  };", i)
    body = js[i:j]
    sent = set(re.findall(r"^\s{4}([a-z_0-9]+):", body, re.M))
    # The links go in through a spread, so collect those names too.
    sent |= set(re.findall(r"\['([a-z_0-9]+)',\s*'modal_", body))

    v = VENUES_PY.read_text()
    k = v.index("def update_venue(")
    accepted = set(re.findall(r'"([a-z_0-9]+)":\s*data\.get\(',
                              v[k:k + 20000]))

    missing = []
    for field in sorted(accepted):
        if field in sent or field in NOT_AT_CREATION:
            continue
        if ALIASES.get(field) in sent:
            continue
        missing.append(field)
    assert not missing, (
        "these venue fields can be edited but not set at creation:\n  "
        + "\n  ".join(missing)
        + "\n\nAdd each to the creation modal's payload, or to "
          "NOT_AT_CREATION with the reason it is deliberately omitted.")


def test_the_rate_card_lists_come_from_the_server():
    """CLAUDE.md: the lineups and act types live in `services/gig_pay.py`
    and `gf-taxonomy.js` and nowhere else — and `user-profile.html` does
    not even load the latter, so a hand-written copy in the creation
    modal would be a third home for them."""
    js = JS.read_text()
    assert "/api/rate-card/options" in js, (
        "the modal does not fetch the lists, so it must be hardcoding them")
    i = js.index("function _loadModalRateCardCells")
    fn = js[i:js.index("\n}", i)]
    for hardcoded in ("'Solo'", '"Solo"', "'Full Band'", "'Karaoke MC'"):
        assert hardcoded not in fn, (
            f"{hardcoded} is written into the modal; it must come from "
            f"/api/rate-card/options")

    from backend.routes.lineup_fees import get_rate_card_options
    from backend.services import gig_pay as gp
    opts = get_rate_card_options(user=None)
    assert opts["lineups"] == list(gp.LINEUPS)
    assert opts["single_types"] == [a for a in gp.ARTIST_TYPES
                                    if a != gp.MULTI_LINEUP_TYPE]

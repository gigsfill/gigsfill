"""A gig that differs from the venue's usual setup, in what gets sent out.

2026-11-19, the owner: *"make sure email templates, like artist booked a
gig, venue notice that artist booked gig, etc...that we are using the venue
details from the gig modal if Venue user clicked the option 'This gig
differs from my usual venue setup'. i don't think we are currently. this
should override what is sent out for this gig."*

They were right, and there were **two** faults, not one.

**1. `_fetch_venue_detail_vars` read `FROM venues` and took only a
`venue_id`**, so it could not see a per-gig override even in principle. A
venue providing a PA for one big night emailed the artist "No — bring your
own"; a venue NOT providing one on a night it usually does emailed
"Provided", which is the worse direction because the artist turns up with
nothing.

**2. `gig_spec.apply_to_venue` never applied anything.** Its SELECT listed
the sixteen `ovr_*` field columns and left out `ovr_enabled` — the column
`resolve()` keys the whole all-or-nothing decision off. A row without it
reads None, which is "off", so the function returned the venue's defaults
for every gig, always. That is the exact bug `gig_spec`'s own module
docstring warns about, inside `gig_spec` itself. The SQL twin
(`select_sql`) was correct throughout, which is why artist search — the
thing the module was built for — never misbehaved and nobody noticed.

The path that broke is worse than email: `apply_to_venue`'s only caller is
**contract generation**, where the rendered terms say either "Sound
equipment provided" or "Performer shall provide their own sound
equipment". A venue providing a PA for one night signed a contract saying
it did not.
"""
import pathlib
import subprocess
import sys
import tempfile
import os

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

ROOT = pathlib.Path(__file__).resolve().parent.parent

VENUE = 7301
GIG_OVR = 7401        # overrides the venue: PA provided, stage, bar tab
GIG_PLAIN = 7402      # inherits the venue: no PA, no stage


@pytest.fixture(scope="module")
def db():
    """Production's own schema — these are sixteen nullable columns added by
    `_add_columns`, and an in-memory stub would not have them."""
    tmp = tempfile.mkdtemp(prefix="gigsfill-ovr-")
    path = os.path.join(tmp, "o.db")
    r = subprocess.run(
        [sys.executable, "-c",
         "import os, sys; sys.path.insert(0, %r); os.environ['GIGSFILL_DB_PATH'] = %r;"
         "from backend.db import setup_database; setup_database()" % (str(ROOT), path)],
        cwd=str(ROOT), capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stdout + r.stderr
    engine = create_engine("sqlite:///" + path)
    s = sessionmaker(bind=engine)()
    s.execute(text("""INSERT INTO users (id, first_name, last_name, email, password)
                      VALUES (7201, 'Vee', 'Owner', 'v@ovr.test', 'h')"""))
    # The venue's standing answers: no stage, no PA, no engineer, flexible.
    s.execute(text("""INSERT INTO venues
            (id, user_id, venue_name, city, state, address_line_1, venue_size,
             has_stage, has_sound_equipment, sound_equipment_description,
             has_sound_engineer, has_lighting, arrival_time_type,
             bar_tab_details, food_tab_details)
            VALUES (:v, 7201, 'The Usual Room', 'Austin', 'TX', '1 Main St',
                    '150', 0, 0, 'Bring your own PA', 0, 0, 'flexible',
                    'No bar tab', 'No food')"""), {"v": VENUE})
    # The big night: everything laid on.
    s.execute(text("""INSERT INTO gigs
            (id, venue_id, date, start_time, end_time, pay, status,
             ovr_enabled, ovr_has_stage, ovr_stage_width_ft, ovr_stage_depth_ft,
             ovr_setup_location_description,
             ovr_has_sound_equipment, ovr_sound_equipment_description,
             ovr_has_sound_engineer, ovr_sound_engineer_details,
             ovr_has_lighting, ovr_lighting_description,
             ovr_arrival_time_type, ovr_arrival_no_earlier_than_hour,
             ovr_arrival_no_earlier_than_period,
             ovr_bar_tab_details, ovr_food_tab_details)
            VALUES (:g, :v, '2026-12-20', '20:00', '23:00', 500, 'booked',
                    1, 1, 20, 16, 'Front of the room',
                    1, 'Full PA + 4 monitors', 1, 'Dave, from 6pm',
                    1, 'Four-can wash',
                    'no_earlier_than', 5, 'PM',
                    'Two drinks each', 'Staff meal')"""),
              {"g": GIG_OVR, "v": VENUE})
    s.execute(text("""INSERT INTO gigs (id, venue_id, date, start_time,
                                        end_time, pay, status)
                      VALUES (:g, :v, '2026-12-21', '20:00', '23:00', 300,
                              'booked')"""),
              {"g": GIG_PLAIN, "v": VENUE})
    s.commit()
    yield s
    s.close()
    engine.dispose()


def _vars(db, gig_id=None):
    from backend.services.email_dispatch import _fetch_venue_detail_vars
    return _fetch_venue_detail_vars(db, VENUE, gig_id=gig_id)


# ══ the email vars ════════════════════════════════════════════════════════

def test_the_overridden_gig_sends_the_gigs_own_answers(db):
    v = _vars(db, GIG_OVR)
    assert v["sound_info"] == "Provided — Full PA + 4 monitors"
    assert v["engineer_info"] == "Provided — Dave, from 6pm"
    assert v["lighting_info"] == "Provided — Four-can wash"
    assert v["stage_info"] == "Yes — 20ft x 16ft — Front of the room"
    assert v["arrival_info"] == "No earlier than 5:00 PM"
    assert v["bar_tab"] == "Two drinks each"
    assert v["food_tab"] == "Staff meal"


def test_the_plain_gig_still_sends_the_venue_defaults(db):
    v = _vars(db, GIG_PLAIN)
    assert v["sound_info"] == "No — bring your own"
    assert v["engineer_info"] == "No"
    assert v["stage_info"] == "No"
    assert v["arrival_info"] == "Flexible"
    assert v["bar_tab"] == "No bar tab"


def test_no_gig_means_the_venues_standing_answers(db):
    """A venue-level email — a radius blast advertising the room — has no
    one gig to describe, and the defaults are the right answer there."""
    v = _vars(db, None)
    assert v["sound_info"] == "No — bring your own"
    assert v["stage_info"] == "No"


def test_the_address_and_capacity_are_the_building_not_the_night(db):
    """Not overridable, so they must come through untouched either way."""
    for gid in (GIG_OVR, GIG_PLAIN, None):
        v = _vars(db, gid)
        assert "1 Main St" in v["venue_address"]
        assert v["venue_capacity"] == "150"


def test_the_worse_direction_is_covered_too(db):
    """A venue that USUALLY has a PA and is not providing one tonight. The
    artist turning up with no PA is the failure that matters, so it gets
    its own test rather than relying on the symmetry."""
    db.execute(text("""UPDATE venues SET has_sound_equipment = 1,
                          sound_equipment_description = 'House PA'
                        WHERE id = :v"""), {"v": VENUE})
    db.execute(text("""UPDATE gigs SET ovr_enabled = 1,
                          ovr_has_sound_equipment = 0,
                          ovr_sound_equipment_description = NULL
                        WHERE id = :g"""), {"g": GIG_PLAIN})
    db.commit()
    try:
        assert _vars(db, GIG_PLAIN)["sound_info"] == "No — bring your own"
        # ...while the venue's own standing answer is unchanged.
        assert _vars(db, None)["sound_info"] == "Provided — House PA"
    finally:
        db.execute(text("""UPDATE venues SET has_sound_equipment = 0,
                              sound_equipment_description = 'Bring your own PA'
                            WHERE id = :v"""), {"v": VENUE})
        db.execute(text("""UPDATE gigs SET ovr_enabled = NULL,
                              ovr_has_sound_equipment = NULL
                            WHERE id = :g"""), {"g": GIG_PLAIN})
        db.commit()


# ══ apply_to_venue, the broken twin ══════════════════════════════════════

def test_apply_to_venue_actually_applies(db):
    """It selected every `ovr_*` field and not `ovr_enabled`, which is the
    one column `resolve()` reads to decide whether to apply them at all.
    So it returned the venue's defaults for every gig, forever."""
    from backend.services.gig_spec import apply_to_venue
    venue = dict(db.execute(text("SELECT * FROM venues WHERE id = :v"),
                            {"v": VENUE}).mappings().first())
    out = apply_to_venue(db, GIG_OVR, venue)
    assert out["has_sound_equipment"] == 1
    assert out["sound_equipment_description"] == "Full PA + 4 monitors"
    assert out["has_stage"] == 1
    assert out["bar_tab_details"] == "Two drinks each"


def test_apply_to_venue_agrees_with_the_sql_resolver(db):
    """Two implementations of one rule, and only the SQL one was right.
    Pin them together so a fix to either cannot drift again."""
    from backend.services import gig_spec as gs
    venue = dict(db.execute(text("SELECT * FROM venues WHERE id = :v"),
                            {"v": VENUE}).mappings().first())
    for gid in (GIG_OVR, GIG_PLAIN):
        py = gs.apply_to_venue(db, gid, venue)
        sql = db.execute(text(f"""SELECT {gs.select_sql('g', 'v')}
                                    FROM gigs g JOIN venues v ON v.id = g.venue_id
                                   WHERE g.id = :g"""),
                         {"g": gid}).mappings().first()
        for f in gs.FIELDS:
            assert py[f] == sql[f], f"{f} disagrees on gig {gid}"


def test_apply_to_venue_leaves_a_plain_gig_alone(db):
    from backend.services.gig_spec import apply_to_venue
    venue = dict(db.execute(text("SELECT * FROM venues WHERE id = :v"),
                            {"v": VENUE}).mappings().first())
    out = apply_to_venue(db, GIG_PLAIN, venue)
    assert out["has_sound_equipment"] == 0
    assert out["sound_equipment_description"] == "Bring your own PA"


def test_the_contract_path_uses_the_resolver(db):
    """`apply_to_venue`'s reason for existing. The rendered terms say
    either "Sound equipment provided" or "Performer shall provide their
    own", and a wrong value puts the wrong obligation in a signed
    document."""
    src = (ROOT / "backend" / "routes" / "contracts.py").read_text()
    assert "from backend.services.gig_spec import apply_to_venue" in src
    assert "venue = apply_to_venue(db, gig_id, venue)" in src


# ══ per-gig means per-gig: the venue profile is never written ═════════════

def test_saving_a_gig_override_does_not_touch_the_venue(db):
    """2026-11-19, the owner: *"also make sure this option in the create gig
    modal doesn't overwrite the users venue edit page. this option is only
    per gig, not global."*

    `save_overrides` issues `UPDATE gigs` and nothing else, and the frontend
    module emits only `{ovr_enabled, ovr_*}`. Asserted against the venue row
    before and after, field by field, because this is the one mistake that
    would silently rewrite a venue's standing setup from a one-night form.
    """
    from backend.services import gig_spec as gs
    before = dict(db.execute(text("SELECT * FROM venues WHERE id = :v"),
                             {"v": VENUE}).mappings().first())
    gs.save_overrides(db, [GIG_PLAIN], {
        "ovr_enabled": 1,
        "ovr_has_stage": 1, "ovr_stage_width_ft": 99,
        "ovr_has_sound_equipment": 1,
        "ovr_sound_equipment_description": "A completely different rig",
        "ovr_bar_tab_details": "Open bar",
    })
    db.commit()
    after = dict(db.execute(text("SELECT * FROM venues WHERE id = :v"),
                            {"v": VENUE}).mappings().first())
    assert before == after, "the gig form wrote into the venue profile"
    # And the gig really did take the override, so this is not passing
    # because nothing happened.
    assert _vars(db, GIG_PLAIN)["bar_tab"] == "Open bar"
    # Clean up for any later test.
    gs.save_overrides(db, [GIG_PLAIN], {"ovr_enabled": 0})
    db.commit()


def test_unticking_the_box_releases_the_gig_back_to_the_venue(db):
    """A venue that ticks the box and then unticks it must actually inherit
    again, not keep a stale copy that no longer shows in the form."""
    from backend.services import gig_spec as gs
    gs.save_overrides(db, [GIG_PLAIN], {
        "ovr_enabled": 1, "ovr_has_sound_equipment": 1,
        "ovr_sound_equipment_description": "Temporary rig"})
    db.commit()
    assert _vars(db, GIG_PLAIN)["sound_info"] == "Provided — Temporary rig"
    gs.save_overrides(db, [GIG_PLAIN], {"ovr_enabled": 0})
    db.commit()
    assert _vars(db, GIG_PLAIN)["sound_info"] == "No — bring your own"


def test_the_frontend_only_ever_sends_gig_columns():
    """The other half of "per gig, not global": the module that builds the
    payload must not name a bare venue column."""
    js = (ROOT / "app" / "static" / "js" / "gig-spec-overrides.js").read_text()
    i = js.index("payload: function ()")
    block = js[i:i + 500]
    assert 'out["ovr_" + el.dataset.k]' in block
    # No PUT/POST to the venue anywhere in the module.
    assert "/api/venues/" not in js, (
        "the per-gig form must never write to the venue profile")


# ══ every per-gig email path passes the gig ══════════════════════════════

def test_every_per_gig_caller_passes_gig_id():
    """The helper cannot resolve an override it is not told about, so the
    guarantee lives at the call sites. A new per-gig email that forgets
    `gig_id=` silently describes the venue's usual setup instead."""
    import ast

    want = {
        "backend/services/email_dispatch.py": 3,   # booking, contract-sign, approval
        "backend/services/gig_hold.py": 2,         # single + series offer
        "backend/routes/gigs.py": 2,               # cancelled-blast + single-gig blast
    }
    for rel, n in want.items():
        src = (ROOT / rel).read_text()
        calls = [c for c in ast.walk(ast.parse(src))
                 if isinstance(c, ast.Call)
                 and getattr(c.func, "id", None) == "_fetch_venue_detail_vars"]
        with_gig = [c for c in calls
                    if any(k.arg == "gig_id" for k in c.keywords)]
        assert len(with_gig) >= n, (
            f"{rel}: {len(with_gig)} of {len(calls)} calls pass gig_id, "
            f"expected at least {n}")


def test_the_venue_level_blast_still_has_a_venue_level_answer():
    """One blast email lists several dates under one venue-detail block, so
    there is no single gig to resolve against. It stays on the venue's
    standing answers — and resolves per gig only when the subset is one,
    which is the "blast this new gig" case."""
    src = (ROOT / "backend" / "routes" / "gigs.py").read_text()
    i = src.index("def _venue_vars_for(")
    block = src[i:i + 700]
    assert "len(gig_subset) != 1" in block
    assert "return venue_vars" in block
    assert "_spec_cache" in block, (
        "a blast fans out to every artist in the radius; the spec lookup "
        "must be memoised, not repeated per recipient")


# ══ the dimension that read two ways ═════════════════════════════════════

def test_an_overridden_stage_reads_like_the_venues_own(db):
    """`venues.stage_width_ft` is INTEGER and `gigs.ovr_stage_width_ft` is
    REAL, so the moment an override actually reached a renderer the same
    stage read "20ft x 16ft" from the venue and "20.0ft x 16.0ft" from the
    gig. Found by this suite's first run, which is the point of asserting
    the rendered string rather than the column."""
    assert "20.0" not in _vars(db, GIG_OVR)["stage_info"]
    assert _vars(db, GIG_OVR)["stage_info"].startswith("Yes — 20ft x 16ft")


def test_a_genuine_half_foot_survives(db):
    """REAL is the right type -- a 16.5ft stage is a real stage -- so the
    formatter must not round it away."""
    db.execute(text("UPDATE gigs SET ovr_stage_depth_ft = 16.5 WHERE id = :g"),
               {"g": GIG_OVR})
    db.commit()
    try:
        assert "16.5ft" in _vars(db, GIG_OVR)["stage_info"]
    finally:
        db.execute(text("UPDATE gigs SET ovr_stage_depth_ft = 16 WHERE id = :g"),
                   {"g": GIG_OVR})
        db.commit()


def test_every_renderer_of_a_dimension_uses_the_formatter():
    """Three call sites render these dimensions -- the email detail bag and
    two contract builders -- and a raw f-string in any of them brings the
    trailing .0 back for overridden gigs only."""
    import re
    for rel in ("backend/services/email_dispatch.py", "backend/routes/contracts.py"):
        src = (ROOT / rel).read_text()
        for m in re.finditer(r"\{[^{}]*stage_(?:width|depth)_ft[^{}]*\}", src):
            frag = m.group(0)
            assert "_feet(" in frag, f"{rel}: raw dimension in {frag}"


def test_the_formatter_handles_what_the_columns_can_hold():
    from backend.services.gig_spec import feet
    assert feet(20) == "20"
    assert feet(20.0) == "20"
    assert feet(16.5) == "16.5"
    assert feet("12") == "12"
    assert feet(None) == ""
    assert feet("") == ""
    # Garbage passes through rather than raising: this renders an email.
    assert feet("abc") == "abc"


# ══ the artist-facing modal ══════════════════════════════════════════════
#
# Flagged on 2026-11-19a and fixed on the owner's instruction the same day:
# *"fix anything else you found."* The shared "Venue Gig Details" modal is
# reached from the gig modal on both calendars and from the public gig list,
# and it read `/api/venues/{id}/public` with no gig context at all. So the
# fix that got the overrides into the booking emails stopped exactly at the
# surface an artist looks at BEFORE booking.
#
# The endpoint selects the sixteen spec fields `FROM venues`, which is the
# pattern `gig_spec`'s own docstring exists to forbid.


def _public(db, user, gig_id=None):
    from types import SimpleNamespace

    from backend.routes.venues import get_venue_public
    fn = getattr(get_venue_public, "__wrapped__", get_venue_public)
    return fn(VENUE, SimpleNamespace(client=None, headers={}),
              gig_id=gig_id, user=user, db=db)


@pytest.fixture
def artist_user(db):
    """An artist viewer, because the spec fields are stripped for anybody
    else — that gate predates this and must keep working."""
    from types import SimpleNamespace
    db.execute(text("""INSERT OR IGNORE INTO users
                       (id, first_name, last_name, email, password)
                       VALUES (7301, 'Ari', 'Player', 'a@ovr.test', 'h')"""))
    db.execute(text("""INSERT OR IGNORE INTO artists (id, user_id, name, city, state)
                       VALUES (7302, 7301, 'The Openers', 'Austin', 'TX')"""))
    db.commit()
    return SimpleNamespace(id=7301)


def test_the_modal_payload_describes_the_night_when_given_a_gig(db, artist_user):
    out = _public(db, artist_user, gig_id=GIG_OVR)
    assert out["viewer_is_artist"] is True
    assert out["gig_spec_applied"] is True
    # The venue says no PA; this night has one. The old behaviour told the
    # artist to bring their own.
    assert out["has_sound_equipment"] in (1, True)
    assert out["sound_equipment_description"] == "Full PA + 4 monitors"
    assert out["has_stage"] in (1, True)
    assert out["arrival_time_type"] == "no_earlier_than"
    assert str(out["arrival_no_earlier_than_hour"]) == "5"


def test_the_worse_direction_is_covered_here_too(db, artist_user):
    """A venue that normally provides a PA and is NOT providing one for a
    particular night. This is the direction that strands the artist: they
    read "provided", turn up with nothing, and there is nothing."""
    db.execute(text("""UPDATE venues SET has_sound_equipment = 1,
                         sound_equipment_description = 'House PA provided'
                       WHERE id = :v"""), {"v": VENUE})
    db.execute(text("""INSERT OR IGNORE INTO gigs
            (id, venue_id, date, start_time, end_time, pay, status,
             ovr_enabled, ovr_has_sound_equipment,
             ovr_sound_equipment_description)
            VALUES (7399, :v, '2026-12-22', '20:00', '23:00', 300, 'booked',
                    1, 0, 'Bring your own — house PA is out for repair')"""),
              {"v": VENUE})
    db.commit()
    try:
        out = _public(db, artist_user, gig_id=7399)
        assert out["has_sound_equipment"] in (0, False)
        assert "repair" in (out["sound_equipment_description"] or "")
        assert out["gig_spec_applied"] is True
    finally:
        db.execute(text("""UPDATE venues SET has_sound_equipment = 0,
                             sound_equipment_description = 'Bring your own PA'
                           WHERE id = :v"""), {"v": VENUE})
        db.commit()


def test_without_a_gig_it_is_still_the_venues_standing_answers(db, artist_user):
    """The venue profile's own Gig Details tab has no gig and must not
    acquire one. Its answers describe the room."""
    out = _public(db, artist_user)
    assert out["gig_spec_applied"] is False
    assert out["has_sound_equipment"] in (0, False)
    assert out["sound_equipment_description"] == "Bring your own PA"


def test_a_plain_gig_reports_no_override_so_the_caption_stays_off(db, artist_user):
    out = _public(db, artist_user, gig_id=GIG_PLAIN)
    assert out["gig_spec_applied"] is False
    assert out["has_sound_equipment"] in (0, False)


def test_another_venues_gig_cannot_repaint_this_venue(db, artist_user):
    """Without the ownership check a crafted `gig_id` would paint any gig's
    overrides onto any venue's public profile."""
    db.execute(text("""INSERT OR IGNORE INTO users
                       (id, first_name, last_name, email, password)
                       VALUES (7401, 'Other', 'Owner', 'o@ovr.test', 'h')"""))
    db.execute(text("""INSERT OR IGNORE INTO venues (id, user_id, venue_name, city, state)
                       VALUES (7402, 7401, 'Elsewhere', 'Austin', 'TX')"""))
    db.execute(text("""INSERT OR IGNORE INTO gigs
            (id, venue_id, date, start_time, end_time, pay, status,
             ovr_enabled, ovr_has_sound_equipment,
             ovr_sound_equipment_description)
            VALUES (7403, 7402, '2026-12-23', '20:00', '23:00', 300, 'booked',
                    1, 1, 'Somebody else PA')"""))
    db.commit()
    out = _public(db, artist_user, gig_id=7403)
    assert out["gig_spec_applied"] is False, "a foreign gig must be ignored"
    assert out["sound_equipment_description"] == "Bring your own PA"


def test_a_non_artist_gets_nothing_extra_from_passing_a_gig(db):
    """The spec fields are stripped for non-artists, and threading a gig
    through must not become a way around that gate."""
    out = _public(db, None, gig_id=GIG_OVR)
    assert out["viewer_is_artist"] is False
    assert out["gig_spec_applied"] is False
    for f in ("has_stage", "has_sound_equipment", "sound_equipment_description",
              "arrival_time_type", "bar_tab_details"):
        assert f not in out, f"{f} leaked to a non-artist"


def test_the_modal_asks_about_the_gig_and_caches_per_gig():
    """Source-level, because the cache is the subtle half: a per-VENUE key
    would serve one gig's overridden spec as the venue's own answers the
    next time the modal opened from anywhere else — spreading the exact bug
    the gig id was added to fix."""
    js = (ROOT / "app" / "static" / "js" / "venue-gig-details-modal.js").read_text()
    code = "\n".join(l.split("//")[0] for l in js.splitlines())
    assert "gig_id=${gid}" in code, "the request must carry the gig"
    assert "const ckey = vid + ':' + gid" in code, "cache must be keyed per gig"
    assert "CACHE.venue[ckey]" in code
    assert "CACHE.venue[vid]" not in code, "the per-venue key must be gone"
    assert "v.gig_spec_applied" in code, "the caption must be driven by the server"


def test_both_link_emitters_pass_the_gig_they_are_sitting_on():
    """A slot without `data-vgd-gid` silently falls back to the venue's
    standing answers, which looks exactly like working software."""
    for rel, idfield in (("app/static/js/gig-modal.js", "data.id"),
                         ("app/static/js/public-gigs.js", "gig.id")):
        src = (ROOT / rel).read_text()
        i = src.index("vgd-link-slot")
        slot = src[i:i + 400]
        assert "data-vgd-gid=" in slot, f"{rel} does not pass a gig id"
        assert idfield in slot, f"{rel} should pass its own gig id ({idfield})"


def test_every_page_gets_the_new_modal():
    """Three pages load this modal and all three must be cache-busted, or
    the artist keeps reading the venue's standing answers from cache."""
    import re as _re
    for page in ("app/artist-book-gigs.html", "app/venue-create-gigs.html",
                 "app/public-gigs.html"):
        html = (ROOT / page).read_text()
        m = _re.search(r"venue-gig-details-modal\.js\?v=(\d+)", html)
        assert m, f"{page} has no cache-buster on the modal"
        assert int(m.group(1)) >= 7, f"{page} still serves v={m.group(1)}"

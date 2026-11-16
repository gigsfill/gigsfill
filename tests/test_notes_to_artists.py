"""The venue's house policies, said once and said up front.

2026-11-16. The owner: *"I think I want to add one more section called
'Notes to Artists'. with a text box the user can explain what their policies
are. for instance 'We book artists that are able to bring people to their
performances. If you are unable to, we will have no choice but to revoke your
preferred status.' ... sometimes, a venue books an artist, they don't bring in
anyone and they want to keep playing, nope, venues don't like this. and i want
to give them a way to hide behind it but be honest up front."*

So it is a one-field feature with one hard requirement: **a registered artist
reads it and nobody else does.** `venues.notes_to_artists` sits with the rest
of the room spec behind the same `viewer_is_artist` gate, and the gate is
enforced where it has to be -- in the endpoint. The 2026-08-08 audit found
these fields being sent to every caller with only the UI hiding them, which
is not hiding them at all.

Two things it deliberately is NOT:

  * **not a contract term.** The venue states a policy; the artist does not
    sign it. Putting house rules into a signed document is a different
    feature with different consequences.
  * **not a `gig_spec` override.** There is no `ovr_notes_to_artists`, so the
    field stays out of `venue-spec-drift.js`'s key list -- otherwise editing
    it would prompt "update your gigs?" about something no gig can carry.
"""
import itertools
import json
import os
import re
import shutil
import subprocess
import types

import pytest
from sqlalchemy import text

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

POLICY = ("We book artists who can bring people out.\n\n"
          'If a few dates go by with no draw we\'ll talk about it before '
          'changing your "preferred" status.')


def _user(uid):
    return types.SimpleNamespace(id=uid)


_calls = itertools.count(1)


def _req(path="/api/venues/20/public", method="GET"):
    """A real starlette Request: `@limiter.limit` type-checks it, so a stub
    makes both endpoints raise before reaching their own code.

    A fresh client IP each time. These endpoints are rate-limited at
    60/minute per IP (the editor autosaves on every keystroke), the
    limiter's state is global, and a test that drives them a dozen times
    would otherwise fail on whichever test happened to run last in the
    minute -- a false red that says nothing about the code."""
    n = next(_calls)
    host = f"10.{n // 65536 % 256}.{n // 256 % 256}.{n % 256}"
    from starlette.requests import Request
    return Request({"type": "http", "http_version": "1.1", "method": method,
                    "path": path, "raw_path": path.encode(),
                    "query_string": b"", "root_path": "", "scheme": "http",
                    "headers": [(b"host", b"testserver")],
                    "client": (host, 1234),
                    "server": ("testserver", 80), "app": None})


# ── it saves, and it clears ───────────────────────────────────────────────

def test_the_venue_can_write_a_policy_and_then_delete_it(db, seed_entities):
    """Clearing matters as much as saving: the editor autosaves an emptied
    box as `""`, and the column uses the CASE/_set pattern that
    `load_in_out_details` uses rather than COALESCE -- under COALESCE an
    explicit blank reads as "leave it alone" and the old text would stay on
    every artist's screen."""
    from backend.routes.venues import update_venue
    stored = lambda: db.execute(
        text("SELECT notes_to_artists FROM venues WHERE id = 20")).scalar()

    update_venue(20, {"notes_to_artists": POLICY}, _req(),
                 user=_user(2), db=db)
    assert stored() == POLICY

    update_venue(20, {"notes_to_artists": ""}, _req(), user=_user(2), db=db)
    assert stored() == "", "an emptied box must really empty the column"


def test_saving_something_else_leaves_the_policy_alone(db, seed_entities):
    """The editor autosaves ONE field per keystroke, so every other save
    must not disturb this one."""
    from backend.routes.venues import update_venue
    update_venue(20, {"notes_to_artists": POLICY}, _req(), user=_user(2), db=db)
    update_venue(20, {"bar_tab_details": "Two drinks"}, _req(),
                 user=_user(2), db=db)
    assert db.execute(
        text("SELECT notes_to_artists FROM venues WHERE id = 20")
    ).scalar() == POLICY


# ── who can read it ───────────────────────────────────────────────────────

def test_only_a_registered_artist_is_given_it(db, seed_entities):
    """The whole point. Stripped in the ENDPOINT, not by the UI: this is a
    public route, so a field the page hides is a field a scraper reads."""
    from backend.routes.venues import get_venue_public, update_venue
    update_venue(20, {"notes_to_artists": POLICY}, _req(), user=_user(2), db=db)

    # 1 owns artist 10.
    artist_view = get_venue_public(20, _req(), user=_user(1), db=db)
    assert artist_view["viewer_is_artist"] is True
    assert artist_view["notes_to_artists"] == POLICY

    # 2 owns venue 20 and no artist.
    venue_view = get_venue_public(20, _req(), user=_user(2), db=db)
    assert venue_view["viewer_is_artist"] is False
    assert "notes_to_artists" not in venue_view

    # Nobody at all.
    public_view = get_venue_public(20, _req(), user=None, db=db)
    assert "notes_to_artists" not in public_view
    # ...and the payload really is the lean one, so this is the same gate
    # the rest of the room spec is behind rather than a new one.
    for gated in ("load_in_out_details", "bar_tab_details", "has_stage"):
        assert gated not in public_view


def test_an_artist_added_as_a_second_user_counts_too(db, seed_entities):
    """`viewer_is_artist` accepts an entity_user of an artist, not only its
    owner -- a band's second member must read the same policy."""
    from backend.routes.venues import get_venue_public, update_venue
    update_venue(20, {"notes_to_artists": POLICY}, _req(), user=_user(2), db=db)
    db.execute(text("""INSERT INTO users (id, first_name, last_name, email,
                                          password_hash)
                       VALUES (90, 'Side', 'Player', 'side@x.com', 'h')"""))
    db.execute(text("""INSERT INTO entity_users (entity_type, entity_id,
                                                 user_id, role)
                       VALUES ('artist', 10, 90, 'member')"""))
    db.commit()
    assert get_venue_public(20, _req(), user=_user(90),
                            db=db)["notes_to_artists"] == POLICY


# ── where it shows ────────────────────────────────────────────────────────

def test_the_editor_has_the_section_under_load_in_out():
    """The owner asked for it there specifically, and the display surfaces
    put it in the same place so a venue writing it knows where it lands."""
    html = open(os.path.join(ROOT, "app", "venue-edit.html")).read()
    box = html.index('id="notes_to_artists"')
    assert html.index('id="load_in_out_details"') < box
    assert box < html.index("PUBLIC PERFORMANCE LICENSING")
    # A policy is a paragraph, so the box is not the one-line kind every
    # other spec field uses.
    field = html[html.rindex("<textarea", 0, box):html.index(">", box)]
    assert "single-line" not in field, "a policy needs more than one line"


def test_both_artist_facing_renderers_show_it():
    """`venue-gig-details-modal.js` renders the modal an artist opens from a
    gig; `venue-profile-v2.js` renders the venue profile's Gig Details
    section. Drive both, because a field that saves and never appears is
    the same as no field."""
    if not shutil.which("node"):
        pytest.skip("node not available")
    typed = 'Bring a crowd.\nOr we\'ll talk. <b>Please</b> & "thanks"'
    src = os.path.join(ROOT, "app", "static", "js",
                       "venue-gig-details-modal.js")
    script = f"""
      global.window = {{}};
      global.document = {{ getElementById: function () {{ return null; }},
                           addEventListener: function () {{}} }};
      eval(require('fs').readFileSync({json.dumps(src)}, 'utf8'));
      var v = {{venue_size: 120, notes_to_artists: {json.dumps(typed)}}};
      console.log(JSON.stringify({{
        withNote: window.venueGigDetails.buildRowsHTML(v),
        without: window.venueGigDetails.buildRowsHTML({{venue_size: 120}})
      }}));
    """
    res = subprocess.run(["node", "-e", script], capture_output=True,
                         text=True, timeout=60, cwd=ROOT)
    assert res.returncode == 0, res.stderr
    got = json.loads(res.stdout)
    assert "Notes to Artists" in got["withNote"]
    # The venue's own line breaks survive (the row is pre-wrap) and what
    # they typed is escaped rather than rendered.
    assert "Bring a crowd.\nOr we" in got["withNote"]
    assert "&lt;b&gt;" in got["withNote"] and "<b>" not in got["withNote"]
    # Nothing to say when there is no policy -- not an empty labelled row.
    assert "Notes to Artists" not in got["without"]


def test_the_profile_section_shows_it_only_to_an_artist():
    """`renderSpecs` returns early for a non-artist, which drops the whole
    section AND its nav link. The policy must be inside that gate."""
    if not shutil.which("node"):
        pytest.skip("node not available")
    src = os.path.join(ROOT, "app", "static", "js", "venue-profile-v2.js")
    body = open(src).read()
    fn = body[body.index("function renderSpecs("):]
    fn = fn[:fn.index("\n  function ", 10)]
    assert "viewer_is_artist" in fn
    assert fn.index("viewer_is_artist") < fn.index("notes_to_artists"), (
        "the policy row must sit after the artist gate, not before it")
    assert "esc(r[2])" in body, "the detail column must be escaped"


# ── what it is deliberately not ───────────────────────────────────────────

def test_it_is_not_a_contract_term():
    """A venue stating a policy is not an artist signing one. Keep this
    field out of the contract generator."""
    for f in ("backend/routes/contracts.py",
              "backend/services/contract_render.py"):
        path = os.path.join(ROOT, f)
        if os.path.exists(path):
            assert "notes_to_artists" not in open(path).read(), f


def test_it_is_not_a_per_gig_spec_override():
    """`gig_spec` fields all have an `ovr_` twin on `gigs`, and
    `venue-spec-drift.js` offers to push a changed spec onto open gigs.
    There is no `ovr_notes_to_artists`, so a field listed in either place
    would prompt the venue about something no gig can carry."""
    spec = open(os.path.join(ROOT, "backend", "services", "gig_spec.py")).read()
    assert "notes_to_artists" not in spec
    drift = open(os.path.join(ROOT, "app", "static", "js",
                              "venue-spec-drift.js")).read()
    keys = drift[drift.index("var SPEC_KEYS"):drift.index("var LABELS")]
    assert "notes_to_artists" not in keys
    # The premise: every key that IS listed has an ovr_ twin in the schema.
    schema = open(os.path.join(ROOT, "backend", "db.py")).read()
    for key in re.findall(r'"([a-z_]+)"', keys):
        assert f'"ovr_{key} ' in schema, f"{key} has no ovr_ twin"


# ── Show / Hide ───────────────────────────────────────────────────────────

def test_hiding_the_note_takes_it_out_of_the_payload(db, seed_entities):
    """Hidden means the artist's browser is not handed it, not merely that
    the page declines to draw it. Same argument as the `viewer_is_artist`
    strip above -- a payload is readable whatever the UI does with it."""
    from backend.routes.venues import get_venue_public, update_venue
    update_venue(20, {"notes_to_artists": POLICY}, _req(), user=_user(2), db=db)

    shown = get_venue_public(20, _req(), user=_user(1), db=db)
    assert shown["notes_to_artists"] == POLICY

    update_venue(20, {"notes_to_artists_visible": 0}, _req(),
                 user=_user(2), db=db)
    hidden = get_venue_public(20, _req(), user=_user(1), db=db)
    assert "notes_to_artists" not in hidden, "hidden, but still shipped"
    # The rest of the room spec is untouched by this switch.
    assert hidden["viewer_is_artist"] is True
    assert "load_in_out_details" in hidden

    update_venue(20, {"notes_to_artists_visible": 1}, _req(),
                 user=_user(2), db=db)
    assert get_venue_public(20, _req(), user=_user(1),
                            db=db)["notes_to_artists"] == POLICY


def test_hiding_does_not_delete_what_the_venue_wrote(db, seed_entities):
    """The reason Show/Hide exists rather than just "clear the box": the
    wording survives being switched off."""
    from backend.routes.venues import update_venue
    update_venue(20, {"notes_to_artists": POLICY}, _req(), user=_user(2), db=db)
    update_venue(20, {"notes_to_artists_visible": 0}, _req(),
                 user=_user(2), db=db)
    assert db.execute(
        text("SELECT notes_to_artists FROM venues WHERE id = 20")
    ).scalar() == POLICY


def test_a_venue_from_before_the_switch_is_treated_as_shown(db, seed_entities):
    """NULL is every venue that predates the column. Reading it as "hidden"
    would silently take an existing note off every artist's screen."""
    from backend.routes.venues import get_venue_public
    db.execute(text("""UPDATE venues SET notes_to_artists = :n,
                              notes_to_artists_visible = NULL
                        WHERE id = 20"""), {"n": POLICY})
    db.commit()
    assert get_venue_public(20, _req(), user=_user(1),
                            db=db)["notes_to_artists"] == POLICY


def test_saving_the_text_does_not_flip_the_switch(db, seed_entities):
    """Each autosave sends one field. Editing the words while hidden must
    not quietly publish them."""
    from backend.routes.venues import update_venue
    update_venue(20, {"notes_to_artists_visible": 0}, _req(),
                 user=_user(2), db=db)
    update_venue(20, {"notes_to_artists": "Rewritten"}, _req(),
                 user=_user(2), db=db)
    assert db.execute(
        text("SELECT notes_to_artists_visible FROM venues WHERE id = 20")
    ).scalar() == 0


# ── a new venue starts with one ───────────────────────────────────────────

def test_a_new_venue_is_created_with_the_default_switched_on(db, seed_users):
    """The owner: *"make sure this is all added to a new venue sign up, that
    it is defaulted active."* Driven through the real endpoint."""
    from backend.routes.venues import create_venue
    from backend.utils import DEFAULT_NOTES_TO_ARTISTS
    out = create_venue({"venue_name": "The New Room", "city": "Nashville",
                         "state": "TN", "address_line_1": "1 Main"},
                        user=_user(2), db=db)
    vid = out.get("venue_id") or out.get("id")
    row = db.execute(text("""SELECT notes_to_artists, notes_to_artists_visible
                               FROM venues WHERE id = :v"""),
                     {"v": vid}).mappings().first()
    assert row["notes_to_artists"] == DEFAULT_NOTES_TO_ARTISTS
    assert row["notes_to_artists_visible"] == 1


def test_a_signup_that_writes_its_own_policy_keeps_it(db, seed_users):
    """COALESCE, not an unconditional overwrite: the default fills a silent
    payload and never replaces what was sent."""
    from backend.routes.venues import create_venue
    out = create_venue({"venue_name": "Opinionated Bar", "city": "Austin",
                         "state": "TX", "address_line_1": "2 Main",
                         "notes_to_artists": "Ours, not yours."},
                        user=_user(2), db=db)
    vid = out.get("venue_id") or out.get("id")
    assert db.execute(text("SELECT notes_to_artists FROM venues WHERE id = :v"),
                      {"v": vid}).scalar() == "Ours, not yours."


def test_signup_and_the_editor_quote_the_same_default():
    """Three places need the same words and the wording changed twice on the
    day it was written, so none of them may carry a copy: both venue-create
    paths read `utils.DEFAULT_NOTES_TO_ARTISTS`, and the editor is handed it
    as `notes_to_artists_default`."""
    for f in ("backend/routes/venues.py", "backend/routes/auth.py"):
        src = open(os.path.join(ROOT, f)).read()
        assert "DEFAULT_NOTES_TO_ARTISTS" in src, f
        assert "notes_to_artists_visible = 1" in src, f
    js = open(os.path.join(ROOT, "app", "static", "js", "venue.edit.js")).read()
    assert "venueData.notes_to_artists_default" in js
    # The page must not hold the wording itself.
    assert "revoke preferred status" not in js, (
        "the browser is carrying its own copy of the default again")
    assert "revoke preferred status" not in open(
        os.path.join(ROOT, "app", "venue-edit.html")).read()


def test_the_editor_prefills_only_a_note_that_was_never_set():
    """The distinction the prefill rests on: NULL means never set, `''`
    means the venue deleted it. Get that backwards and every page load
    reinstates a policy the venue removed."""
    js = open(os.path.join(ROOT, "app", "static", "js", "venue.edit.js")).read()
    i = js.index("NOTES_DEFAULT &&")
    guard = js[i:js.index("}", i)]
    assert "=== null" in guard and "=== undefined" in guard
    assert '=== ""' not in guard and "!== ''" not in guard, (
        "an empty string is a deliberate deletion, not an unset note")


def test_the_show_hide_button_is_a_site_button_and_reverts_on_failure():
    """Two things a venue notices: the button has to be readable (bare
    `.btn` is transparent with inherited colour, so it rendered as dark
    letters on a dark card), and it must not claim a switch that never
    reached the server."""
    html = open(os.path.join(ROOT, "app", "venue-edit.html")).read()
    btn = html[html.index('id="notesVisibleBtn"') - 200:
               html.index('id="notesVisibleBtn"') + 200]
    assert "ghost-outline" in btn, "use the site's standalone secondary button"
    css = open(os.path.join(ROOT, "app", "static", "css", "gigsfill.css")).read()
    assert ".btn.ghost-outline" in css and "color: var(--text)" in css[
        css.index(".btn.ghost-outline"):css.index(".btn.ghost-outline") + 400]

    js = open(os.path.join(ROOT, "app", "static", "js", "venue.edit.js")).read()
    handler = js[js.index('_notesBtn.addEventListener'):]
    handler = handler[:handler.index("\n    });")]
    assert "if (!ok)" in handler and "_notesVisible = !_notesVisible" in handler
    assert handler.count("_paintNotesVisibility()") == 2, (
        "a failed save must repaint the button back to the truth")


def test_a_null_note_clears_it_too(db, seed_entities):
    """The editor autosaves an emptied box as `""`, which COALESCE would
    happen to store -- so `""` alone does not prove the column is
    clearable. An API client sending `null` means the same thing, and under
    COALESCE that reads as "leave it alone" and the old policy stays up.
    This is the case the CASE/_set pattern is actually for."""
    from backend.routes.venues import update_venue
    update_venue(20, {"notes_to_artists": POLICY}, _req(), user=_user(2), db=db)
    update_venue(20, {"notes_to_artists": None}, _req(), user=_user(2), db=db)
    assert db.execute(
        text("SELECT notes_to_artists FROM venues WHERE id = 20")).scalar() is None


def test_the_editor_is_handed_the_default_wording(db, seed_entities):
    """The page reads `notes_to_artists_default` rather than holding the
    words, so the endpoint has to send them -- otherwise the prefill is an
    empty string and a new venue silently gets no policy at all."""
    from backend.routes.venues import get_venue_api
    from backend.utils import DEFAULT_NOTES_TO_ARTISTS
    out = get_venue_api(20, user=_user(2), db=db)
    assert out["notes_to_artists_default"] == DEFAULT_NOTES_TO_ARTISTS


def test_the_profile_gives_the_note_its_own_full_width_line():
    """The owner: *"put it on it's own line under 'Bar Tab', and extend it
    from left to right of page, so it encompasses the 3 columns above it."*

    The specs grid is `auto-fit, minmax(300px, 1fr)` -- three columns on a
    wide page -- and a paragraph in one of those columns wraps to six short
    lines beside two one-line cards. Driving `renderSpecs` so the class
    really reaches the markup; a card that carries the flag and never gets
    the class looks identical in the source and wrong on the page."""
    if not shutil.which("node"):
        pytest.skip("node not available")
    src = os.path.join(ROOT, "app", "static", "js", "venue-profile-v2.js")
    script = f"""
      var html = null;
      var nodes = {{ v2Specs: {{ set innerHTML(v) {{ html = v; }} }} }};
      global.window = {{ addEventListener: function () {{}},
                         location: {{search: "", hash: ""}},
                         scrollTo: function () {{}} }};
      global.document = {{
        getElementById: function (id) {{ return nodes[id] || null; }},
        querySelectorAll: function () {{ return []; }},
        addEventListener: function () {{}},
        readyState: "complete"
      }};
      global.fetch = function () {{ return new Promise(function () {{}}); }};
      var src = require('fs').readFileSync({json.dumps(src)}, 'utf8');
      // The module is an IIFE with no exports; take renderSpecs out of it.
      var i = src.indexOf("function renderSpecs(");
      var depth = 0, j = src.indexOf("{{", i), k = j;
      for (; k < src.length; k++) {{
        if (src[k] === "{{") depth++;
        else if (src[k] === "}}") {{ depth--; if (!depth) break; }}
      }}
      var fn = src.slice(i, k + 1);
      var esc = function (s) {{ return String(s == null ? "" : s)
        .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;"); }};
      var present = {{}};
      var $ = function (id) {{ return nodes[id] || null; }};
      var formatArrival = function () {{ return ""; }};
      var payLine = function () {{ return ""; }};
      eval(fn);
      renderSpecs({{
        viewer_is_artist: true,
        has_stage: 1, stage_width_ft: 12, stage_depth_ft: 10,
        has_sound_equipment: 1, has_lighting: 1,
        bar_tab_details: "Two drinks",
        notes_to_artists: "A paragraph of policy.\\nOn two lines."
      }});
      console.log(JSON.stringify({{html: html, present: present}}));
    """
    res = subprocess.run(["node", "-e", script], capture_output=True,
                         text=True, timeout=60, cwd=ROOT)
    assert res.returncode == 0, res.stderr
    html = json.loads(res.stdout)["html"]

    cards = re.findall(r'<div class="(v2-spec[^"]*)">\s*<div class='
                       r'"v2-spec-label">([^<]*)<', html)
    wide = [label for cls, label in cards if "v2-spec-wide" in cls]
    assert wide == ["Notes to artists"], (
        f"exactly the policy card spans the grid; got {cards}")
    # ...and it is the last line, under Bar tab.
    assert [l for _, l in cards][-1] == "Notes to artists"
    assert "Bar tab" in [l for _, l in cards]
    # The CSS that makes the class mean something.
    css = open(os.path.join(ROOT, "app", "venue-profile.html")).read()
    assert ".v2-spec.v2-spec-wide { grid-column: 1 / -1; }" in css

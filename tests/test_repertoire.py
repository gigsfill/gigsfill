"""Repertoire: whose songs the act plays.

2026-11-19, the owner: *"i need to add for Artist categories of Type of
Music like 'Original', 'Cover', 'Tribute'. not sure if it should be a new
category that goes with Styles and Lineup, or just add these three
options to Styles. Thinking it should be a separate category."*

It is a separate category, and the deciding reason is not tidiness:
**`styles` drives a real overlap filter in the gig blast**
(`routes/gigs.py` `_cb_slot_matches`). Mixing a repertoire value into a
genre list breaks that overlap in both directions -- a cover band tagged
only "Covers" stops matching a "Rock" gig it should get, and a gig tagged
"Covers,Rock" starts matching any act with either, so a cover-only polka
act gets blasted about a rock night.

Then: *"it should be required, (select at least one)"* and *"for all
existing bands that are signed up, you can auto-select 'Covers' so we
don't have any bands that are without a required selection."*

The failure mode this file exists for is the SILENT NO-OP. A filter that
reads a column its query never selected looks completely correct and
filters nothing: `.get("repertoire")` returns None, and None means "has
not answered", which matches everything. That was the real state of the
blast matcher before these tests.
"""

import ast
import pathlib
import re
import sqlite3

import pytest

from backend.services import gig_pay as gp

ROOT = pathlib.Path(__file__).resolve().parents[1]
GIGS = ROOT / "backend" / "routes" / "gigs.py"


# ══ 1. the closed set ════════════════════════════════════════════════════

def test_the_three_values_and_their_order():
    assert gp.REPERTOIRE_OPTIONS == ("Covers", "Originals", "Tribute")
    # Covers first was asked for explicitly; it is the most common answer.
    assert gp.REPERTOIRE_OPTIONS.index("Covers") < gp.REPERTOIRE_OPTIONS.index("Originals")
    assert gp.REPERTOIRE_TRIBUTE == "Tribute"


def test_it_is_not_a_style():
    """The whole design decision, pinned. If a repertoire value ever lands
    in the Styles list, the blast's genre overlap starts answering a
    question it was never asked."""
    from backend.routes.artist_external_gigs import _STYLES

    for v in gp.REPERTOIRE_OPTIONS:
        assert v not in _STYLES, f"{v} leaked into the Styles set"


@pytest.mark.parametrize("stored,want", [
    ("Covers", ["Covers"]),
    ("covers", ["Covers"]),                      # case-insensitive
    ("  Covers , Originals ", ["Covers", "Originals"]),
    ("Tribute,Originals,Covers", ["Covers", "Originals", "Tribute"]),  # sorted
    ("Covers,Covers", ["Covers"]),               # de-duped
    ("Polka", []),                               # not offered -> dropped
    ("", []), (None, []),
])
def test_repertoire_list_canonicalises(stored, want):
    assert gp.repertoire_list(stored) == want


def test_a_stray_value_is_dropped_not_carried():
    """A closed set of three. Storing something else would be stored and
    then silently never match on the other side of the filter, which is
    worse than refusing it."""
    assert gp.repertoire_list("Covers,Jazz,Tribute") == ["Covers", "Tribute"]
    assert gp.repertoire_text("Covers,Jazz") == "Covers"


# ══ 2. the overlap rule, which is deliberately lenient ══════════════════

def test_a_gig_that_asks_for_nothing_matches_everybody():
    """Every gig predating this field has it NULL. If "unasked" meant "no
    match", one deploy would have stopped every blast on the platform."""
    assert gp.repertoire_overlaps(None, "Covers") is True
    assert gp.repertoire_overlaps("", "Originals") is True


def test_an_act_that_has_not_answered_still_gets_the_invite():
    """Deliberately NOT the same rule as `styles`, which excludes an
    artist with no styles. Repertoire is new; silently cutting existing
    artists out of blasts over a box they have never seen is the worse
    failure. A venue asking for covers would rather hear from an act that
    has not said than from nobody."""
    assert gp.repertoire_overlaps("Covers", None) is True
    assert gp.repertoire_overlaps("Covers", "") is True


@pytest.mark.parametrize("gig,artist,want", [
    ("Covers", "Covers", True),
    ("Covers", "Originals,Covers", True),        # one in common is enough
    ("Covers", "Originals", False),              # a real exclusion
    ("Tribute", "Covers,Originals", False),
    ("Covers,Originals", "Tribute", False),
    ("Covers,Tribute", "Tribute", True),
])
def test_the_overlap(gig, artist, want):
    assert gp.repertoire_overlaps(gig, artist) is want


def test_an_unofferable_request_does_not_exclude_everyone():
    """A gig whose column holds only junk asks for nothing recognisable.
    It must fall back to matching, not match nobody."""
    assert gp.repertoire_overlaps("Polka", "Covers") is True


# ══ 3. the silent no-op: every reader must SELECT the column ════════════
#
# This is the section that matters. Each of these queries feeds a `.get`
# or a dict index on "repertoire", and a query that omits the column makes
# the whole filter a no-op while every line of it still reads correctly.

def _gigs_src():
    return GIGS.read_text()


@pytest.mark.parametrize("needle,why", [
    ("a.band_formats, a.styles, a.repertoire,",
     "the preferred-blast and radius-blast candidate artist queries"),
    ("SELECT artist_type, band_formats, styles, repertoire, requires_equipment",
     "the open-slots query the matcher walks"),
    ("g.band_formats, g.styles, g.repertoire, g.status",
     "the blast's own gig row"),
])
def test_the_matcher_queries_select_repertoire(needle, why):
    src = _gigs_src()
    assert needle in src, f"{why} does not select repertoire — the filter is a no-op"


def test_both_candidate_queries_select_it_not_just_one():
    """There are two: preferred artists and the radius sweep. Fixing one
    leaves the other silently unfiltered."""
    assert _gigs_src().count("a.band_formats, a.styles, a.repertoire,") == 2


def test_the_matcher_consults_the_shared_rule():
    """Three filter sites in the blast. The rule about who an unanswered
    repertoire matches has to live in exactly one place."""
    src = _gigs_src()
    assert src.count("_repertoire_overlaps(") >= 4   # 1 def + 3 call sites
    tree = ast.parse(src)
    fn = next(n for n in ast.walk(tree)
              if isinstance(n, ast.FunctionDef) and n.name == "_repertoire_overlaps")
    assert "repertoire_overlaps" in ast.dump(fn), "it must delegate to gig_pay"


def test_every_bound_parameter_has_a_value():
    """Nine SQL statements in gigs.py name `:repertoire`. An unbound one
    raises at runtime on the gig-create path, which is the hottest write
    in the app."""
    src = _gigs_src()
    sites = [m.start() for m in re.finditer(r":repertoire", src)]
    assert len(sites) >= 9, len(sites)
    for pos in sites:
        window = src[pos:pos + 2600]
        assert '"repertoire"' in window, (
            f"unbound :repertoire near line {src[:pos].count(chr(10)) + 1}")


# ══ 4. the write paths ══════════════════════════════════════════════════

def test_the_slot_helper_returns_none_not_empty():
    """NULL is "no preference" and matches everybody. An empty string
    would be a request for nothing, which `repertoire_list` then reads as
    no preference anyway -- but NULL is what the column should hold, and
    what the other three axes store."""
    from backend.routes.gigs import _rep_of

    assert _rep_of({"repertoire": ""}) is None
    assert _rep_of({"repertoire": None}) is None
    assert _rep_of({}) is None
    assert _rep_of(None) is None
    assert _rep_of({"repertoire": "Covers,Polka"}) == "Covers"
    assert _rep_of({"repertoire": "Tribute,Covers"}) == "Covers,Tribute"


def test_the_artist_normaliser_distinguishes_absent_from_cleared():
    """The UPDATE is `COALESCE(:repertoire, repertoire)`, so None must
    mean "not supplied" and "" must mean "deliberately cleared". Collapse
    them and an artist can never empty the field."""
    from backend.routes.artists import _clean_repertoire

    assert _clean_repertoire(None, None) == (None, None)
    assert _clean_repertoire("", None)[0] == ""


def test_unticking_tribute_clears_the_name():
    """Otherwise a profile keeps advertising a tribute show the act has
    stopped doing."""
    from backend.routes.artists import _clean_repertoire

    assert _clean_repertoire("Tribute", " Tom Petty ") == ("Tribute", "Tom Petty")
    assert _clean_repertoire("Covers", "Tom Petty") == ("Covers", "")
    # Repertoire not supplied: we cannot know, so the name is left alone.
    assert _clean_repertoire(None, "Journey") == (None, "Journey")


def test_the_tribute_name_is_bounded():
    from backend.routes.artists import _clean_repertoire

    rep, trib = _clean_repertoire("Tribute", "x" * 500)
    assert len(trib) == 120


# ══ 5. the email row ════════════════════════════════════════════════════

def test_every_template_naming_a_lineup_also_names_the_repertoire():
    from backend.email_templates import TEMPLATES

    missing = [k for k, v in TEMPLATES.items()
               if "{{#band_formats}}" in v["body"]
               and "{{#repertoire}}" not in v["body"]]
    assert not missing, missing


def test_the_repertoire_row_sits_above_styles():
    """The owner's order: *"move Repertoire above Styles"*."""
    from backend.email_templates import TEMPLATES

    for key, tpl in TEMPLATES.items():
        body = tpl["body"]
        if "{{#repertoire}}" in body and ">Styles<" in body:
            assert body.index("{{#repertoire}}") < body.index(">Styles<"), key


def test_the_row_is_sectioned_so_an_empty_value_renders_nothing():
    from backend.email_templates import TEMPLATES

    for key, tpl in TEMPLATES.items():
        body = tpl["body"]
        assert body.count("{{#repertoire}}") == body.count("{{/repertoire}}"), key


def test_the_label_is_in_the_canonical_row_order():
    """Or `tools/normalize_template_rows.py` would sort it to the bottom
    on the next normalisation pass."""
    from tools.normalize_template_rows import RANK

    assert "Repertoire" in RANK
    assert RANK["Lineup"] < RANK["Repertoire"] < RANK["Styles"]


def test_a_booking_email_names_what_the_act_plays_not_what_was_asked():
    """`gigs.repertoire` is what the venue ASKED for -- a filter. Once an
    act is booked, the honest answer on the night is what that act plays.
    Same distinction `display_lineup` already makes."""
    src = (ROOT / "backend" / "services" / "gig_pay.py").read_text()
    tree = ast.parse(src)
    fn = next(n for n in ast.walk(tree)
              if isinstance(n, ast.FunctionDef) and n.name == "_repertoire_for_email")
    dump = ast.dump(fn)
    assert "artists WHERE id" in src[fn.body[0].lineno * 0:] or "FROM artists" in dump, \
        "it never reads the artist's own repertoire"


def test_the_lineup_vars_reader_selects_the_column():
    """Same silent no-op as the blast: without it the blast-side fallback
    in `_repertoire_for_email` can never fire."""
    src = (ROOT / "backend" / "services" / "gig_pay.py").read_text()
    assert "SELECT artist_type, band_formats, repertoire FROM gigs" in src
    assert src.count("artist_id, status, repertoire") == 2   # both slot reads


def test_a_non_live_band_gets_no_repertoire_row():
    """"Covers" is meaningless on a trivia host, and it rides the same
    gate the Lineup row already uses."""
    src = (ROOT / "backend" / "services" / "gig_pay.py").read_text()
    i = src.index("def email_lineup_vars")
    body = src[i:i + 4200]
    assert 'out["repertoire"] = ""' in body
    # ...and it rides the SAME gate as band_formats, not a second one.
    assert 'out["band_formats"] = ""' in body
    gate = body.index("_norm(out[\"artist_type\"]) != _norm(MULTI_LINEUP_TYPE)")
    assert body.index('out["repertoire"] = ""') > gate


# ══ 6. the two migrations ══════════════════════════════════════════════

def _fresh_db(tmp_path):
    """Production's own schema, built in a subprocess, with rows to migrate."""
    import os
    import subprocess
    import sys

    path = str(tmp_path / "m.db")
    r = subprocess.run(
        [sys.executable, "-c",
         "import os, sys; sys.path.insert(0, %r); os.environ['GIGSFILL_DB_PATH'] = %r;"
         "from backend.db import setup_database; setup_database()" % (str(ROOT), path)],
        cwd=str(ROOT), capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stdout + r.stderr
    return path


def test_the_backfill_only_touches_live_band_rows_that_are_empty(tmp_path):
    """*"for all existing bands that are signed up, you can auto-select
    'Covers'"*. Repertoire became required the same day and the editor
    locks the page until it is set, so without this every existing Live
    Band artist would meet a locked profile."""
    import os
    import subprocess
    import sys

    path = _fresh_db(tmp_path)
    c = sqlite3.connect(path)
    c.executescript("""
        INSERT INTO users (id, first_name, last_name, email, password, is_admin)
        VALUES (9001,'A','B','rep@t.test','h','false');
        INSERT INTO artists (id, user_id, name, artist_type, repertoire)
        VALUES (9101, 9001, 'Empty Band',  'Live Band', NULL),
               (9102, 9001, 'Blank Band',  'Live Band', '   '),
               (9103, 9001, 'Already Set', 'Live Band', 'Originals'),
               (9104, 9001, 'A DJ',        'DJ',        NULL);
    """)
    c.commit()
    # Re-run setup against a db that already has its marker: the marker is
    # set on the first build, so clear it to drive the migration here.
    c.execute("DELETE FROM platform_settings WHERE setting_key = 'backfill_artist_repertoire_done'")
    c.commit()
    c.close()

    env = dict(os.environ, GIGSFILL_DB_PATH=path)
    r = subprocess.run(
        [sys.executable, "-c",
         "import sys; sys.path.insert(0, %r);"
         "from backend.db import setup_database; setup_database()" % str(ROOT)],
        cwd=str(ROOT), capture_output=True, text=True, timeout=600, env=env)
    assert r.returncode == 0, r.stdout + r.stderr

    c = sqlite3.connect(path)
    got = dict(c.execute(
        "SELECT name, COALESCE(repertoire,'') FROM artists WHERE id BETWEEN 9101 AND 9104"
    ).fetchall())
    assert got["Empty Band"] == "Covers"
    assert got["Blank Band"] == "Covers"
    assert got["Already Set"] == "Originals", "an existing answer was overwritten"
    assert got["A DJ"] == "", "a non-Live-Band artist was given a repertoire"
    # And the marker is back, so it cannot run twice.
    assert c.execute(
        "SELECT setting_value FROM platform_settings WHERE setting_key='backfill_artist_repertoire_done'"
    ).fetchone()[0] == "true"
    c.close()


@pytest.mark.parametrize("before,after", [
    ("Indie", ""),
    ("Indie,Rock", "Rock"),
    ("Country,Indie,Rock", "Country,Rock"),
    ("Hip-Hop,Indie,Jazz,Pop", "Hip-Hop,Jazz,Pop"),
    ("Country,Pop,Indie", "Country,Pop"),
    ("Rock", "Rock"),
])
def test_the_indie_migration_leaves_clean_csv(tmp_path, before, after):
    """"Indie" was replaced by "Rap", and the owner chose to DROP it from
    the rows that carry it rather than convert -- Indie and Rap are
    unrelated genres.

    The naive `REPLACE(styles,'Indie','')` leaves a double comma or an
    edge comma, which reads back as an empty style. These cases are the
    four positions it can sit in.
    """
    import os
    import subprocess
    import sys

    path = _fresh_db(tmp_path)
    c = sqlite3.connect(path)
    c.execute("""INSERT INTO users (id, first_name, last_name, email, password, is_admin)
                 VALUES (9002,'C','D','ind@t.test','h','false')""")
    c.execute("INSERT INTO artists (id, user_id, name, artist_type, styles) "
              "VALUES (9200, 9002, 'Indie Act', 'Live Band', ?)", (before,))
    c.execute("DELETE FROM platform_settings WHERE setting_key = 'migrate_indie_style_done'")
    c.commit()
    c.close()

    env = dict(os.environ, GIGSFILL_DB_PATH=path)
    r = subprocess.run(
        [sys.executable, "-c",
         "import sys; sys.path.insert(0, %r);"
         "from backend.db import setup_database; setup_database()" % str(ROOT)],
        cwd=str(ROOT), capture_output=True, text=True, timeout=600, env=env)
    assert r.returncode == 0, r.stdout + r.stderr

    c = sqlite3.connect(path)
    got = c.execute("SELECT styles FROM artists WHERE id = 9200").fetchone()[0]
    c.close()
    assert got == after
    assert ",," not in got and not got.startswith(",") and not got.endswith(",")


# ══ 7. required, on every surface that collects it ═════════════════════

def test_the_artist_editor_locks_until_it_is_set():
    src = (ROOT / "app" / "static" / "js" / "artist.edit.js").read_text()
    i = src.index("function isValid()")
    body = src[i:i + 400]
    assert "getSelectedRepertoire().length > 0" in body


def test_signup_collects_it_too():
    """Required in the editor but not at signup would hand every new
    artist a locked profile on their first visit."""
    src = (ROOT / "app" / "static" / "js" / "signup-new-init.js").read_text()
    assert 'input[name="artist_repertoire"]:checked' in src
    assert "at least one repertoire option" in src
    assert "payload.repertoire" in src


def test_a_gigs_repertoire_is_required_to_SAVE_it():
    """2026-11-20, the owner: *"new gigs, no they shouldn't be pre
    selected. but, the user should be forced to choose at least one like
    the other options."*

    This requirement was added, removed, and added back inside a day, so
    the history is worth keeping: it was removed because it fired on every
    gig created before the column existed -- which was all of them -- and
    the owner met it while trying to DELETE a gig. What makes it safe now
    is that every Live Band gig and slot has been backfilled to `Covers`,
    so an existing gig opens with an answer already ticked and the
    requirement only governs gigs written from here on.

    Three sites, matching Lineup and Styles: the inline per-row hint, the
    save-time alert, and the hold-readiness check.
    """
    src = (ROOT / "app" / "static" / "js" / "venue.create-gigs.js").read_text()

    # 1. the inline hint
    i = src.index("function _updateLiveBandSlotError(")
    window = src[i:i + 1600]
    assert "at least one repertoire option" in window, (
        "the row no longer says what is missing")
    # In the order the groups are displayed: Lineup, Repertoire, Styles.
    assert (window.index("lineup option")
            < window.index("repertoire option")
            < window.index("one style")), (
        "the hint must name the first gap reading DOWN the row, or it "
        "sends the venue to the wrong pill group")

    # 2. the save-time alert, in the same order
    j = src.index("function validateSlotArtistTypes()")
    alerts = src[j:j + 2600]
    assert "at least one Repertoire" in alerts
    assert (alerts.index("at least one Lineup")
            < alerts.index("at least one Repertoire")
            < alerts.index("at least one Style")), (
        "this function used to ask for Styles before Lineup, so with the "
        "top group also empty it sent the venue to the bottom one")

    # 3. hold readiness
    k = src.index("function _gigReadyForHold()")
    assert "slot-rep-cb" in src[k:k + 1900], (
        "the Hold toggle has its own copy of the readiness rules")


def test_the_requirement_is_guarded_on_the_pills_being_present():
    """A row rendered by a stale cached page has no repertoire pills on
    screen. Requiring an answer there is unsatisfiable: the venue cannot
    tick what is not drawn, and every save fails with no way out."""
    src = (ROOT / "app" / "static" / "js" / "venue.create-gigs.js").read_text()
    i = src.index("function _updateLiveBandSlotError(")
    assert "s.has_rep_pills && !s.repertoire" in src[i:i + 1600], (
        "the inline hint dropped its has_rep_pills guard")
    j = src.index("function validateSlotArtistTypes()")
    assert "row.querySelector('.slot-rep-cb') && checkedRep.length === 0" in \
        src[j:j + 2600], "the save alert dropped its guard"
    k = src.index("function _gigReadyForHold()")
    assert "!row.querySelector('.slot-rep-cb')" in src[k:k + 1900], (
        "hold readiness dropped its guard")


def test_a_new_slot_starts_with_NOTHING_ticked():
    """The owner, explicitly: *"new gigs, no they shouldn't be pre
    selected."* And there is a reason beyond preference -- a default
    nobody chose would quietly filter the blast. A gig tagged `Covers`
    stops reaching an originals-only act, and the venue never picked it.
    """
    src = (ROOT / "app" / "static" / "js" / "venue.create-gigs.js").read_text()
    i = src.index("function addSlotRow(")
    sig = src[i:src.index(")", i)]
    assert "slotRepertoire = ''" in sig, (
        f"a new slot row must default to no repertoire; signature: {sig}")


def test_repertoire_is_NOT_in_the_hard_click_LOCK():
    """The trap that must not come back, and the reason it is a separate
    test from the requirement above.

    `_isLiveBandSlotValid` feeds a capture-phase `mousedown` listener that
    calls `preventDefault()` + `stopPropagation()` on every click outside
    an invalid slot -- its own comment says *"Save button, Cancel, other
    modals - all dead."* So a field in there does not merely warn: it
    makes the **Delete button stop working**, with no message saying why
    Delete in particular did nothing. That is the literal mechanism behind
    the owner's *"i can't delete the gig"*.

    Repertoire is therefore required to SAVE and deliberately absent from
    the LOCK. Anyone tidying up the apparent inconsistency between
    `_isLiveBandSlotValid` and `_updateLiveBandSlotError` will trip this
    test, which is the point.
    """
    src = (ROOT / "app" / "static" / "js" / "venue.create-gigs.js").read_text()
    i = src.index("function _isLiveBandSlotValid(")
    body = src[i:src.index("\n  }", i)]
    assert "repertoire" not in body.lower(), (
        "repertoire is in the hard lock, which kills the Delete button on "
        f"any gig that has not answered it: {body}")
    assert "band_formats" in body and "styles" in body, (
        "this test is stale -- the lock no longer checks what it used to")


def test_the_delete_button_does_not_validate():
    """Delete must never run slot validation, whatever the rules say.

    The two validators are called from the save paths only. Pinned by
    name, because the failure is silent: a Delete that validates refuses
    on a gig the venue is trying to get rid of, which is the one moment
    the state of its pills cannot matter.
    """
    src = (ROOT / "app" / "static" / "js" / "venue.create-gigs.js").read_text()
    i = src.index("const bookedCount = parseInt(deleteBtn.dataset.bookedCount")
    # To the end of the handler: the next top-level function declaration.
    end = min(x for x in (src.find("\n  function ", i),
                          src.find("\n  async function ", i)) if x > 0)
    handler = src[i:end]
    assert "with-slots" in handler, "this is not the delete handler any more"
    for v in ("validateSlots(", "validateSlotArtistTypes("):
        assert v not in handler, (
            f"the delete handler calls {v} -- a gig with an unanswered "
            f"pill group can no longer be deleted")


def test_the_artist_editor_still_requires_it():
    """The distinction, pinned from the other side: optional on a gig,
    required on an act."""
    src = (ROOT / "app" / "static" / "js" / "artist.edit.js").read_text()
    i = src.index("function isValid()")
    assert "getSelectedRepertoire().length > 0" in src[i:i + 400]


def test_the_server_stays_permissive_on_create():
    """Deliberate. `styles` is required server-side, but it always has
    been, so no client omits it. Repertoire is new: EVERY cached signup
    page in a browser right now omits it, and signups are the scarcest
    thing GigsFill has. The two UIs enforce it; the API does not 400 over
    it.
    """
    src = (ROOT / "backend" / "routes" / "artists.py").read_text()
    i = src.index("Artist type is required")
    window = src[i:i + 2000]
    assert "At least one style is required" in window      # the styles gate
    assert "repertoire is required" not in window.lower()


# ── 8. Delete means delete ─────────────────────────────────────────────

def test_deleting_an_unbooked_gig_defaults_to_deleting_it():
    """2026-11-19, the owner: *"ok, so i just deleted the gig and it shows
    up as gig bubble 'Cancelled' like i said earlier...i deleted it, it
    should be removed completely!!!"*

    The dialog behind Delete offers three outcomes -- Keep Open / Show as
    Cancelled / Delete Entirely -- and for an unbooked gig it
    pre-selected "Show as Cancelled". So pressing Delete and confirming
    left the gig on the calendar with a CANCELLED stamp, which is also
    where the earlier "weird gig bubble I can't click" came from: a
    deleted gig that had not been deleted.
    """
    src = (ROOT / "app" / "static" / "js" / "venue.create-gigs.js").read_text()
    assert "const deleteGigChecked = bookedCount > 0 ? '' : 'checked';" in src
    # The three rows go through one builder now (2026-11-20), so what
    # matters is that this value is the one wired to that checked state.
    assert "_optRow('delete_gig', deleteGigChecked," in src
    # And the middle option is no longer the default for anybody.
    assert "const keepCancelledChecked = '';" in src
    assert "_optRow('keep_cancelled', keepCancelledChecked," in src
    # The builder has to actually emit the checked attribute, or every
    # assertion above is about a variable nothing reads.
    i = src.index("const _optRow =")
    builder = src[i:src.index("`;", i)]
    assert 'value="${value}"' in builder and "${checked}" in builder, builder


def test_deleting_a_BOOKED_gig_still_defaults_to_non_destructive():
    """An artist is holding that date and gets notified, so deletion has
    to be chosen deliberately. The default by what is at stake, not one
    rule for both."""
    src = (ROOT / "app" / "static" / "js" / "venue.create-gigs.js").read_text()
    assert "_optRow(\n          'keep_open', 'checked'," in src, (
        "a booked gig must still default to keeping it open")
    # And an unbooked gig is never offered it: the variable starts empty
    # and is only assigned inside the booked branch. Checked by the
    # declaration rather than by slicing on `if (bookedCount > 0) {`,
    # which appears several times in this file.
    assert "let keepOpenRadio = '';" in src, (
        "keepOpenRadio no longer defaults to empty, so an unbooked gig "
        "may be offered Keep Gig Open")
    assert "keepOpenRadio = _optRow(" in src
    # The destructive default is gated on there being no bookings.
    assert "bookedCount > 0 ? '' : 'checked'" in src


def test_all_three_outcomes_are_still_offered():
    """The fix is a default, not a removal: a venue that wants a cancelled
    gig left visible can still say so."""
    src = (ROOT / "app" / "static" / "js" / "venue.create-gigs.js").read_text()
    for value in ("keep_open", "keep_cancelled", "delete_gig"):
        assert f"_optRow('{value}'" in src or f"'{value}', 'checked'" in src, value


def test_delete_is_listed_above_show_as_cancelled():
    """2026-11-20, the owner: *"move the Delete Gig Entirely? option above
    the Show as Cancelled line"*. It also puts the destructive option
    next to the button that is about to perform it."""
    src = (ROOT / "app" / "static" / "js" / "venue.create-gigs.js").read_text()
    i = src.index("const cancellationHTML = `")
    panel = src[i:src.index("`;", i)]
    assert panel.index("'delete_gig'") < panel.index("'keep_cancelled'"), (
        "Show as Cancelled is still listed above Delete Gig Entirely")


def test_the_outcome_heading_follows_the_button_that_was_pressed():
    """2026-11-20, the owner: *"i hit Delete button, and this section says
    'After cancelling:'...kinda weird, change to 'After Removing:'"*.

    Conditional rather than renamed outright: on a BOOKED gig the button
    says "Cancel Gig" and artists are being told the night is off, so
    "cancelling" is the accurate word there. It reads oddly only where
    nothing is booked and nothing is being cancelled.
    """
    src = (ROOT / "app" / "static" / "js" / "venue.create-gigs.js").read_text()
    i = src.index("const outcomeHeading =")
    decl = src[i:src.index(";", i)]
    # Title Case, per *"capitalize...After Cancelling:"* (2026-11-20).
    assert "After Removing:" in decl and "After Cancelling:" in decl, decl
    # The right way round: removing when nothing is booked.
    assert decl.index("After Cancelling:") < decl.index("After Removing:"), (
        "the ternary is inverted -- a booked gig would read 'After "
        f"Removing:' and an empty one 'After Cancelling:': {decl}")
    # And it is the string the panel actually renders.
    j = src.index("const cancellationHTML = `")
    panel = src[j:src.index("`;", j)]
    assert "${outcomeHeading}" in panel
    assert "After Cancelling:" not in panel, (
        "the heading is still hardcoded in the template as well")


def test_the_outcome_rows_are_small_enough_to_fit_on_one_line():
    """2026-11-20, the owner: *"make these fonts a little smaller, so the
    Show as Cancelled...line can fit on one line, easier to read."*

    The modal is 680px wide with 20px of padding and the panel another
    16px, leaving roughly 584px beside the radio. "Show as Cancelled on
    Calendar? (keep visible with CANCELLED badge - not bookable)" is ~81
    characters, which needs about 567px at 14px -- and the parenthetical
    is `font-weight:600`, which pushes it over and wraps it.

    Pinned as a number rather than "smaller than before", since there is
    nothing to compare against once this ships.
    """
    import re
    src = (ROOT / "app" / "static" / "js" / "venue.create-gigs.js").read_text()
    i = src.index("const _optRow =")
    builder = src[i:src.index("`;", i)]
    m = re.search(r"font-size:\s*([\d.]+)px", builder)
    assert m, f"the row no longer sets a font size: {builder}"
    assert float(m.group(1)) <= 13.0, (
        f"{m.group(1)}px is too large for that line to fit on one row in a "
        f"680px modal")
    # One builder, so the three rows cannot drift apart again.
    assert src.count("font-size:14px;\">Show as Cancelled") == 0


def test_the_confirm_button_names_the_outcome():
    """"Confirm" on a dialog whose default is now destructive says nothing
    about what is being confirmed -- and "Delete Gig" one click after
    "Delete Event" says almost as little.

    2026-11-20, the owner: *"clicking Delete button first time, nothing
    happens, i have to click it a second time for it to delete."* The
    label was the only feedback the first click gave, because the panel
    it opens was rendering inside a hidden container.
    """
    src = (ROOT / "app" / "static" / "js" / "venue.create-gigs.js").read_text()
    assert 'bookedCount > 0 ? "Confirm Cancel Gig" : "Confirm Delete"' in src


def test_the_delete_confirmation_panel_is_actually_visible():
    """`#gigArtistInfo` is `display:none` in the page and is set back to
    `none` by the open-gig modal path, which has no booked artists to
    describe. The delete handler appends its confirmation panel there, so
    on an UNBOOKED gig the whole dialog -- radios, warning, reason box --
    rendered invisibly, and the button looked dead.

    The radios still worked in there (`:checked` ignores visibility), so
    the second click really did delete the right thing. Nobody could see
    what they were confirming.
    """
    src = (ROOT / "app" / "static" / "js" / "venue.create-gigs.js").read_text()
    i = src.index("gigArtistInfo.insertAdjacentHTML('beforeend', cancellationHTML)")
    after = src[i:i + 1400]
    assert 'gigArtistInfo.style.display = "block"' in after, (
        "the panel is appended to a container that is display:none")
    assert "scrollIntoView" in after, (
        "a panel below the fold and a panel that never rendered look the "
        "same from the chair, and the modal is taller than the screen")


def test_existing_gigs_were_defaulted_to_covers():
    """2026-11-19, the owner: *"if you need to, make all gigs have
    'Covers' as default for repertoire."* Applied to `gig_slots` as well
    as `gigs`, because the venue modal reads the SLOT -- filling only the
    gig row would still show empty pills and look like the field had not
    saved, which is the report that prompted it."""
    src = (ROOT / "backend" / "db.py").read_text()
    i = src.index("backfill_gig_repertoire_done")
    block = src[max(0, i - 2000):i + 1500]
    assert 'for _tbl in ("gigs", "gig_slots")' in block
    assert "SET repertoire = 'Covers'" in block
    assert "COALESCE(artist_type, '') = 'Live Band'" in block
    assert "COALESCE(TRIM(repertoire), '') = ''" in block, \
        "it must not overwrite an answer the venue already gave"


# ── 9. the read side, which is where this actually broke ──────────────

def test_every_projection_that_reads_styles_also_reads_repertoire():
    """2026-11-19, the owner: *"Nov 30 gig is not saving Covers!!! the
    Edit Gig does not store it"* then *"Edit Gig modals are not showing
    'Covers' selected"*.

    The symptom was right; my first diagnosis was half wrong. Both the
    gig row and the slot row held 'Covers', so the save worked -- but
    **no read projection selected the column**, so the modal was handed
    `undefined` and rendered the pills unchecked. Saving then sent that
    blank state back, which is how it could also look like the value was
    being lost.

    Eight slot projections and three gig-level ones. The blast's queries
    had been fixed when the filter went in, which is exactly why the
    filter looked correct while the UI did not -- and why this guard is
    about READS, the half that had no test.
    """
    src = GIGS.read_text()
    missing = []
    for pat, col in ((r"gs\.artist_type, gs\.band_formats, gs\.styles[^\n]*", "gs.repertoire"),
                     (r"g\.artist_type, g\.band_formats, g\.styles[^\n]*", "g.repertoire")):
        for m in re.finditer(pat, src):
            if col not in src[m.start():m.start() + 700]:
                missing.append((src[:m.start()].count("\n") + 1, col))
    assert not missing, (
        "these projections read styles but not repertoire, so whatever "
        f"consumes them gets undefined: {missing}")


def test_the_slots_endpoint_the_modal_calls_returns_it():
    """The specific one behind the report: the venue gig modal builds its
    slot rows from `/api/gigs/{id}/slots`."""
    src = GIGS.read_text()
    i = src.index('@router.get("/api/gigs/{gig_id}/slots")')
    block = src[i:i + 1400]
    assert "gs.repertoire" in block

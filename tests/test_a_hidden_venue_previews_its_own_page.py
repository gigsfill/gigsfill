"""A venue that has not gone live can still look at its own page.

2026-11-24, the owner:

    *"when venue has make my venue live on GigsFill off, we need to add
    a catch popup for 'Venue Profile', this is the public probile page
    that throws an error now. just bring up a popup that looks like the
    rest of the site that tells the user why this page isn't
    viewable...But, actually, wrong, the user is building their page,
    they need to see this page, so can we create a fake link that only
    they can see?"*

and then, on a first attempt that captioned the page with a PREVIEW
banner:

    *"just show the page exactly as they will see it"*

So: no banner, no badge, no preview chrome. The venue opens its own
public page and sees precisely what an artist will see once it is live,
which is the only version of it worth checking while building.

WHY it threw, and the comment beside it was the bug. `resolve_vanity`
gained the hidden-venue check on 11-23 with this note:

    # No owner exemption: this route reads no session, and the venue
    # previews its own page from inside the app.

The second clause is false. `applyVanityToLinks` upgrades the "Venue
Profile" button's href to the venue's vanity URL, so the venue's own
preview went through that exact route -- the one path with no exemption
-- and got a bare `HTTPException(404)`. An assumption the code leaned on
and nothing enforced, which is the shape CLAUDE.md keeps warning about.

The "fake link" is their real vanity URL: it answers the venue's own
team while the venue is hidden and nobody else, so there is no second
URL to mint and nothing that changes when they do go live.
"""
import pathlib
import re
import types

import pytest
from sqlalchemy import text

from backend.services.gig_visibility import block_if_venue_hidden, venue_is_live

ROOT = pathlib.Path(__file__).resolve().parent.parent
VANITY_PY = (ROOT / "backend/routes/vanity.py").read_text()
PROFILE_JS = (ROOT / "app/static/js/venue-profile-v2.js").read_text()
PROFILE_HTML = (ROOT / "app/venue-profile.html").read_text()


@pytest.fixture
def hidden(db):
    """A venue with `is_live = 0`, its owner, a team member, and a
    stranger -- plus a live venue as the control.
    """
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password_hash)
        VALUES (400, 'Vee', 'Owner',   'vee@t.test',   'h'),
               (401, 'Team', 'Member', 'team@t.test',  'h'),
               (402, 'Some', 'Body',   'some@t.test',  'h')"""))
    db.execute(text("""
        INSERT INTO venues (id, user_id, venue_name, city, state, is_live)
        VALUES (400, 400, 'Still Building', 'Shawnee', 'OK', 0),
               (401, 400, 'Already Live',   'Shawnee', 'OK', 1)"""))
    db.execute(text("""
        INSERT INTO entity_users (entity_type, entity_id, user_id, role)
        VALUES ('venue', 400, 401, 'manager')"""))
    db.commit()
    return {"hidden": 400, "live": 401,
            "owner": 400, "team": 401, "stranger": 402}


# ── the rule itself ──────────────────────────────────────────────────────

def test_the_hidden_venue_is_not_live(db, hidden):
    """The positive control. Without it every assertion below could pass
    against a venue that was live all along.
    """
    assert venue_is_live(db, hidden["live"]) is True
    assert venue_is_live(db, hidden["hidden"]) is False


@pytest.mark.parametrize("who,allowed", [
    ("owner", True),
    ("team", True),
    ("stranger", False),
    (None, False),
])
def test_only_the_venues_own_team_may_see_a_hidden_venue(db, hidden, who,
                                                         allowed):
    from fastapi import HTTPException
    uid = hidden[who] if who else None
    if allowed:
        block_if_venue_hidden(db, hidden["hidden"], user_id=uid)
    else:
        with pytest.raises(HTTPException) as e:
            block_if_venue_hidden(db, hidden["hidden"], user_id=uid)
        assert e.value.status_code == 404, e.value.detail


# ── the vanity URL: the "fake link that only they can see" ──────────────

def _resolve(db, slug, uid):
    from backend.routes import vanity as v
    return v.resolve_vanity(
        slug, request=types.SimpleNamespace(),
        user=(types.SimpleNamespace(id=uid) if uid else None), db=db)


@pytest.fixture
def slugged(db, hidden):
    db.execute(text("""
        INSERT INTO vanity_urls (slug, entity_type, entity_id)
        VALUES ('stillbuilding', 'venue', 400),
               ('alreadylive', 'venue', 401)"""))
    db.commit()
    return hidden


def test_the_venue_can_open_its_own_hidden_vanity_url(db, slugged):
    """The owner's *"fake link that only they can see"*, and it is their
    REAL public URL -- so nothing changes when they go live.
    """
    res = _resolve(db, 'stillbuilding', slugged["owner"])
    assert res.status_code == 200, res.status_code
    body = res.body.decode("utf-8", "replace")
    assert "Still Building" in body, body[:400]


def test_a_team_member_can_open_it_too(db, slugged):
    """`entity_users`, not just `venues.user_id`: a multi-user venue has
    people who are not the owner row, and `block_if_venue_hidden` owns
    that list rather than this route restating it.
    """
    res = _resolve(db, 'stillbuilding', slugged["team"])
    assert res.status_code == 200, res.status_code


@pytest.mark.parametrize("who", ["stranger", None])
def test_nobody_else_learns_the_hidden_venue_exists(db, slugged, who):
    """And the refusal is the BRANDED page, not a bare 404 -- the owner's
    first instinct (*"a popup that looks like the rest of the site"*) in
    the form a whole navigation takes. That half of the request stands;
    it is only the venue's OWN view that keeps no extra chrome.
    """
    uid = slugged[who] if who else None
    res = _resolve(db, 'stillbuilding', uid)
    assert res.status_code == 404, res.status_code
    body = res.body.decode("utf-8", "replace")
    # The branded page carries the searched-for label; a bare
    # HTTPException would never reach here as a response at all.
    assert "stillbuilding" in body, body[:300]
    # And it must not leak the venue's name to someone who may not know
    # the venue exists.
    assert "Still Building" not in body, body[:600]


def test_a_live_venue_is_unaffected(db, slugged):
    """The control for the whole change: adding an exemption must not
    have made the ordinary public case depend on being signed in.
    """
    for uid in (None, slugged["stranger"], slugged["owner"]):
        res = _resolve(db, 'alreadylive', uid)
        assert res.status_code == 200, (uid, res.status_code)


def test_the_resolver_reads_the_session_at_all():
    """The clause that broke this was *"this route reads no session"*.

    Pinned on the signature, because a refactor that drops the
    dependency restores the old behavior silently: every caller still
    works, the venue just cannot see its page again.
    """
    m = re.search(r"def resolve_vanity\((.*?)\):", VANITY_PY, re.S)
    assert m, "resolve_vanity not found -- this test is stale"
    assert "get_optional_user" in m.group(1), m.group(1)


def _resolver_body():
    body = VANITY_PY[VANITY_PY.index("def resolve_vanity"):]
    return body[:body.index("# ─── Management endpoints")]


def test_the_resolver_does_not_restate_the_rule():
    """It must call `block_if_venue_hidden`, not re-derive who counts as
    the venue's own team. A local copy of a gate is correct exactly
    until the real one is tightened -- the `flyers.py` lesson.
    """
    body = _resolver_body()
    assert "block_if_venue_hidden" in body
    assert "entity_users" not in body, (
        "the resolver is deriving the team itself again")


def test_the_refusal_is_the_branded_page_not_a_bare_404():
    """Asserted in the source as well as through the response, because
    the two live one line apart and a `raise HTTPException(404)` here
    would pass every behavioral test above that only checks the status.
    """
    body = _resolver_body()
    m = re.search(r"block_if_venue_hidden\([\s\S]{0,400}?except HTTPException:"
                  r"([\s\S]{0,400}?)\n", body)
    assert m, "the hidden-venue branch could not be read"
    tail = body[body.index("except HTTPException:"):][:400]
    assert "_render_not_found" in tail, tail[:240]


# ── the 404 must not name what it just withheld ─────────────────────────
#
# Found by the test above: a stranger was correctly refused the page and
# then offered it BY NAME, because `_suggest_for_unknown_slug` read every
# row of `vanity_urls` with no filter. It was live in production --
# `wolfecanyontaphouse` is hidden, and a near-miss slug printed "Wolfe
# Canyon Taphouse" with a working link.


def test_a_near_miss_slug_does_not_suggest_a_hidden_venue(db, slugged):
    """The leak, end to end: a slug one character off a hidden venue's.

    Chosen to be well inside difflib's 0.72 cutoff, so a missing filter
    really would surface it -- a test whose input did not match closely
    enough would pass for the wrong reason.
    """
    from backend.routes import vanity as v
    assert v._suggest_for_unknown_slug(db, 'stillbuildin') is None, (
        "the suggester named a venue that is not live")
    res = _resolve(db, 'stillbuildin', None)
    assert res.status_code == 404
    body = res.body.decode("utf-8", "replace")
    assert "Still Building" not in body, body[:400]
    assert "stillbuilding" not in body.replace("stillbuildin", ""), body[:400]


def test_a_near_miss_slug_still_suggests_a_LIVE_venue(db, slugged):
    """The positive control, and the thing the filter must not cost: the
    suggestion exists so a visitor who mistypes still lands somewhere.
    """
    from backend.routes import vanity as v
    got = v._suggest_for_unknown_slug(db, 'alreadyliv')
    assert got is not None, "a live venue is no longer suggestable"
    kind, label, href = got
    assert label == 'Already Live', got
    assert href == '/alreadylive', got


def test_a_tombstoned_entity_is_never_suggested(db, slugged):
    """`resolve_vanity` already refuses to SERVE a deleted profile, but
    nothing stopped the 404 naming "[Deleted] X" first.
    """
    from backend.routes import vanity as v
    db.execute(text("""UPDATE venues SET deleted_at = CURRENT_TIMESTAMP,
                              venue_name = '[Deleted] Already Live'
                        WHERE id = 401"""))
    db.commit()
    assert v._suggest_for_unknown_slug(db, 'alreadyliv') is None, (
        "a tombstoned venue is still suggestable")


def test_the_suggester_filters_in_sql_not_in_python(db):
    """A row that must not be named should never become a candidate.

    Pinned on the query because the Python loop below it is a plain
    `for` over whatever came back -- a filter added there instead would
    be one `continue` away from being dropped in a refactor.
    """
    # Sliced to the FUNCTION first. The first version searched the whole
    # file and matched `_all_city_slug_pairs`' query instead -- a check
    # reading the wrong code, which is the failure mode this file keeps
    # finding elsewhere.
    start = VANITY_PY.index("def _suggest_for_unknown_slug")
    fn = VANITY_PY[start:VANITY_PY.index("def _render_not_found")]
    m = re.search(r'db\.execute\(text\("""(.*?)"""\)\)', fn, re.S)
    assert m, "the suggester's query could not be read"
    q = m.group(1)
    assert "vanity_urls" in q, q
    assert "is_live" in q, q
    assert "deleted_at IS NULL" in q, q


# ── no preview chrome: the page is the page ─────────────────────────────

def test_the_page_carries_no_preview_banner():
    """2026-11-24, the owner, on the first attempt: *"just show the page
    exactly as they will see it."*

    A banner, a badge or a ribbon would mean the venue is checking a
    page that is not the one artists get -- which is the opposite of
    what a preview is for. Pinned so it does not creep back.
    """
    for marker in ("v2-preview", "renderPreviewBanner", "preview_only",
                   "Only you can see this"):
        assert marker not in PROFILE_JS, (
            f"{marker!r} is back in venue-profile-v2.js")
        assert marker not in PROFILE_HTML, (
            f"{marker!r} is back in venue-profile.html")


def test_the_public_payload_carries_no_preview_flag():
    """The flag the banner read is gone too. A field nothing consumes is
    a field that rots -- and re-adding it is twenty lines if the owner
    ever wants the badge.
    """
    venues_py = (ROOT / "backend/routes/venues.py").read_text()
    assert "preview_only" not in venues_py


def test_the_venue_sees_the_same_template_a_visitor_would(db, slugged):
    """Same document, not a variant: the venue's view and the public
    view come off one template, so there is nothing that can drift
    between what they check and what an artist gets.
    """
    owner_body = _resolve(db, 'alreadylive',
                          slugged["owner"]).body.decode("utf-8", "replace")
    public_body = _resolve(db, 'alreadylive',
                           None).body.decode("utf-8", "replace")
    assert owner_body == public_body, (
        "the venue's own view of a LIVE venue differs from the public's")

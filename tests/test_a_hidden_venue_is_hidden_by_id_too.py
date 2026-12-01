"""A DEMO venue's profile is not served to strangers by id.

2026-12-01, found on the full sweep -- and the finding was half wrong,
which is worth recording. `GET /api/venues/{id}/public` has no `is_live`
predicate in its own SQL, so it looked unguarded. It is not:
`block_if_venue_hidden` runs at the top of the handler and has since
2026-11-23, added for exactly this reason -- *"a direct link or a walked
id would otherwise show the page the venue list has just stopped
listing."* Grepping inside the query and missing the guard above it is
how a non-existent hole gets reported.

What WAS real: that gate read `is_live` only. A venue with `is_live = 1`
and `is_test = 1` served its whole profile -- address, the sixteen
room-spec fields, hero media -- to anyone who walked the id. Every
discovery surface already hides demos, and the owner's rule is *"they
should not be found anywhere except for me"*; venue 20 is a mockup built
to pitch a business that never signed up, so its profile is a claim about
a real room nobody there agreed to publish.

Fixed in `block_if_venue_hidden` itself, not in the endpoint's SQL. The
first attempt added a duplicate predicate to the query, which was both
redundant with this gate and -- running after it -- unreachable. CLAUDE.md
on the access helpers: a local copy of a gate is correct exactly until the
real one is tightened.

The exemption is the venue's OWN TEAM, which is what the gate already
did. An admin exemption and a "booked artist" exemption were both in the
first draft of this file; neither exists in the gate, and inventing them
here would have been a product decision dressed as a bug fix.
"""
import pytest
from fastapi import HTTPException
from sqlalchemy import text

from backend.routes.venues import get_venue_public
from backend.services.gig_visibility import block_if_venue_hidden

OWNER, OTHER_U = 81, 83
HIDDEN, DEMO, LIVE = 91, 92, 93


@pytest.fixture(scope="module", autouse=True)
def no_rate_limit():
    from backend.rate_limiter import limiter
    was, limiter.enabled = limiter.enabled, False
    yield
    limiter.enabled = was


def _u(uid):
    return type("U", (), {"id": uid, "is_admin": "false", "email": "x@y.z"})()


@pytest.fixture
def world(db):
    db.execute(text("""INSERT INTO users (id, first_name, last_name, email,
                                          password_hash, is_admin)
                       VALUES (81,'V','O','v@x.test','h','false'),
                              (83,'S','T','s@x.test','h','false')"""))
    db.execute(text("""INSERT INTO venues (id,user_id,venue_name,city,state,
                                           is_live,is_test)
                       VALUES (:h,81,'Hidden Room','Ventura','CA',0,0),
                              (:d,81,'Demo Room','Ventura','CA',1,1),
                              (:l,81,'Live Room','Ventura','CA',1,0)"""),
               {"h": HIDDEN, "d": DEMO, "l": LIVE})
    db.commit()
    return db


def _get(db, vid, user):
    return get_venue_public(venue_id=vid, request=None, gig_id=None,
                            user=user, db=db)


def _refused(db, vid, user):
    with pytest.raises(HTTPException) as e:
        _get(db, vid, user)
    return e.value.status_code


# ── the half that is new ────────────────────────────────────────────────

def test_a_stranger_cannot_read_a_demo_venue(world):
    assert _refused(world, DEMO, None) == 404


def test_a_signed_in_stranger_cannot_either(world):
    assert _refused(world, DEMO, _u(OTHER_U)) == 404


def test_its_own_owner_still_can(world):
    assert _get(world, DEMO, _u(OWNER))["venue_name"] == "Demo Room"


def test_a_team_member_still_can(world):
    """Every user on a venue sees everything -- the rule
    `notify_venue_team` exists for."""
    world.execute(text("""INSERT INTO entity_users
                             (entity_type, entity_id, user_id, role)
                          VALUES ('venue', :d, :u, 'member')"""),
                  {"d": DEMO, "u": OTHER_U})
    world.commit()
    assert _get(world, DEMO, _u(OTHER_U))["venue_name"] == "Demo Room"


# ── the halves that must not move ───────────────────────────────────────

def test_a_hidden_venue_is_still_refused(world):
    """Pre-existing, since 2026-11-23. Asserted so the demo change cannot
    be made by loosening this."""
    assert _refused(world, HIDDEN, None) == 404
    assert _get(world, HIDDEN, _u(OWNER))["venue_name"] == "Hidden Room"


def test_a_live_real_venue_is_still_public(world):
    """The half a careless fix breaks: this endpoint feeds real public
    profile pages, and an anonymous visitor must still get them."""
    assert _get(world, LIVE, None)["venue_name"] == "Live Room"


# ── the gate itself ─────────────────────────────────────────────────────

def test_the_check_lives_in_the_gate_not_the_query():
    """One speller. A duplicate predicate in the endpoint's SQL would run
    after this gate and could never be reached, while drifting from it."""
    import inspect
    import re
    from backend.routes import venues as V
    src = inspect.getsource(V.get_venue_public)
    body = "\n".join(l for l in src.splitlines()
                     if not l.strip().startswith(("#", "--")))
    assert "block_if_venue_hidden" in body
    assert not re.search(r"COALESCE\(is_test", body), (
        "the endpoint checks is_test itself again; the gate already does")
    gate = inspect.getsource(block_if_venue_hidden)
    assert "_venue_is_demo" in gate


def test_an_unreadable_row_falls_open():
    """Every gate in this file fails OPEN, deliberately: a lookup failure
    must not 404 a real venue's public page. Asserted on the real helper
    with a database that raises -- no monkeypatching, which in the first
    draft replaced the module attribute and then re-imported the patched
    version to "test" it."""
    from backend.services.gig_visibility import _venue_is_demo

    class Boom:
        def execute(self, *a, **k):
            raise RuntimeError("no such column: is_test")

    assert _venue_is_demo(Boom(), LIVE) is False, (
        "an unreadable row reads as a DEMO, so a database hiccup 404s "
        "every real venue's public profile")


def test_a_real_venue_is_not_a_demo(world):
    """The other direction, so the helper is not just always False."""
    from backend.services.gig_visibility import _venue_is_demo
    assert _venue_is_demo(world, DEMO) is True
    assert _venue_is_demo(world, LIVE) is False

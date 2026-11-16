"""Who opened the invitation, for the Users tab's "Email Clicked" column.

2026-11-16, the owner, setting up the first real venue's team: *"on the
Users tab, we have Last Login, can we add another column to the right of
this that shows if they've clicked on the email, so user can see who is
poking around if they haven't officially logged in and created an
account?"*

**What this can honestly say.** Not that the email was opened — there is no
tracking pixel and adding one to transactional mail is not worth the
deliverability cost. What it records is that a browser loaded the
invitation page, which is written by `GET /api/invitations/{token}`.

**Why that endpoint and not the page.** The accept URL points at a static
file, `invited_user_create_user.html`, which calls the endpoint from
JavaScript. A mail client prefetching the link, or a corporate link
scanner following it before delivery, fetches the HTML and never runs the
script — so it never arrives here and never counts as a person. The
bot-shaped user agent check is the second line, not the first.
"""
import types

import pytest
from sqlalchemy import text

from backend.routes.entity_users import get_invitation_details


def _req(user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Safari/605.1.15"):
    return types.SimpleNamespace(headers={"user-agent": user_agent})


@pytest.fixture
def invited(db):
    db.execute(text("""
        CREATE TABLE entity_invitations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            entity_type TEXT, entity_id INTEGER, entity_name TEXT,
            invited_email TEXT, invited_by_user_id INTEGER,
            inviter_first_name TEXT, inviter_last_name TEXT,
            token TEXT, status TEXT DEFAULT 'pending',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            responded_at DATETIME,
            first_opened_at DATETIME, last_opened_at DATETIME,
            open_count INTEGER DEFAULT 0)
    """))
    db.execute(text("""
        INSERT INTO entity_invitations
            (entity_type, entity_id, entity_name, invited_email,
             inviter_first_name, inviter_last_name, token)
        VALUES ('venue', 19, 'Wolfe Canyon Taphouse', 'her@example.com',
                'John', 'Carta', 'tok_abc')
    """))
    db.commit()
    return db


def _row(db):
    return db.execute(text(
        "SELECT first_opened_at, last_opened_at, COALESCE(open_count,0) AS n "
        "  FROM entity_invitations WHERE token = 'tok_abc'")).mappings().first()


def test_nothing_is_recorded_before_anyone_looks(invited):
    row = _row(invited)
    assert row["first_opened_at"] is None
    assert row["n"] == 0


def test_opening_the_page_records_it(invited):
    out = get_invitation_details("tok_abc", request=_req(), db=invited)
    assert out["entity_name"] == "Wolfe Canyon Taphouse"
    row = _row(invited)
    assert row["first_opened_at"] is not None
    assert row["last_opened_at"] is not None
    assert row["n"] == 1


def test_coming_back_counts_again_but_keeps_the_first_time(invited):
    """Repeat visits are the signal the column exists for: someone who
    opens it twice a day apart is deciding."""
    get_invitation_details("tok_abc", request=_req(), db=invited)
    first = _row(invited)["first_opened_at"]
    for _ in range(3):
        get_invitation_details("tok_abc", request=_req(), db=invited)
    row = _row(invited)
    assert row["n"] == 4
    assert row["first_opened_at"] == first, "the first open must not move"


@pytest.mark.parametrize("ua", [
    "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)",
    "python-requests/2.31.0",
    "curl/8.4.0",
    "Mozilla/5.0 (X11; Linux x86_64) HeadlessChrome/120.0.0.0",
    "facebookexternalhit/1.1",
])
def test_a_crawler_is_not_a_person(invited, ua):
    """Belt and braces behind the JavaScript requirement: if something
    bot-shaped does reach the endpoint, it must not show up in the column
    as the invited person having a look."""
    get_invitation_details("tok_abc", request=_req(ua), db=invited)
    row = _row(invited)
    assert row["first_opened_at"] is None, ua
    assert row["n"] == 0, ua


def test_a_missing_user_agent_is_not_treated_as_a_bot(invited):
    """A browser with a stripped UA is still a browser, and an invitation
    that reads "Not yet" forever is the failure mode that matters here."""
    get_invitation_details("tok_abc", request=_req(""), db=invited)
    assert _row(invited)["n"] == 1


def test_it_still_answers_when_tracking_cannot_be_written(invited):
    """The page this endpoint serves is the invitation itself. Counting a
    view must never be the reason someone cannot accept."""
    invited.execute(text("DROP TABLE entity_invitations"))
    invited.execute(text("""
        CREATE TABLE entity_invitations (
            id INTEGER PRIMARY KEY AUTOINCREMENT, entity_type TEXT,
            entity_id INTEGER, entity_name TEXT, invited_email TEXT,
            inviter_first_name TEXT, inviter_last_name TEXT, token TEXT,
            status TEXT, created_at DATETIME)
    """))
    invited.execute(text("""
        INSERT INTO entity_invitations
            (entity_type, entity_id, entity_name, invited_email,
             inviter_first_name, inviter_last_name, token, status)
        VALUES ('venue', 19, 'Wolfe Canyon Taphouse', 'her@example.com',
                'John', 'Carta', 'tok_abc', 'pending')
    """))
    invited.commit()
    out = get_invitation_details("tok_abc", request=_req(), db=invited)
    assert out["entity_name"] == "Wolfe Canyon Taphouse"


def test_an_unknown_token_is_still_a_404(invited):
    with pytest.raises(Exception) as err:
        get_invitation_details("nope", request=_req(), db=invited)
    assert getattr(err.value, "status_code", None) == 404


def test_the_column_is_fed_by_the_users_endpoint():
    """The list endpoints are what the Users tab reads; the three fields
    have to travel all the way through, for venues AND artists."""
    import inspect
    from backend.routes import entity_users as eu
    for fn in (eu.get_venue_users, eu.get_artist_users):
        src = inspect.getsource(fn)
        assert "ei.first_opened_at" in src, fn.__name__
        assert '"open_count": inv[' in src, fn.__name__
        assert '"first_opened_at": inv[' in src, fn.__name__


def test_the_schema_and_the_orm_agree():
    """models.py mirrors db.py by hand (CLAUDE.md), so this is the only
    thing stopping them drifting."""
    from backend.models import EntityInvitation
    cols = EntityInvitation.__table__.columns.keys()
    for c in ("first_opened_at", "last_opened_at", "open_count"):
        assert c in cols, c
    db_src = open("backend/db.py").read()
    block = db_src[db_src.index('_add_columns(cursor, "entity_invitations"'):][:400]
    for c in ("first_opened_at", "last_opened_at", "open_count"):
        assert c in block, f"{c} missing from the db.py migration"


def test_the_column_renders_correctly_in_the_browser():
    """Runs tests/js/users_email_clicked_column.js against the shipped
    entity-users.js. A seventh column means a seventh grid track; get that
    wrong and every column after it shifts one to the left, which no source
    assertion would notice."""
    import os
    import shutil
    import subprocess
    if not shutil.which("node"):
        pytest.skip("node not available")
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    script = os.path.join(root, "tests", "js", "users_email_clicked_column.js")
    res = subprocess.run(["node", script], capture_output=True, text=True,
                         timeout=60, cwd=root)
    assert res.returncode == 0, res.stdout + res.stderr
    for needed in ("the row has one cell per track",
                   "immediately to the right of Last Login",
                   "an untouched invitation reads \"Not yet\"",
                   "the MOST RECENT open, not the first"):
        assert needed in res.stdout, needed

"""The Users tab's Last Login column: who is actually using this account.

2026-11-11, asked for by the owner: "Users tab, add column, Last login, so
everyone can see activity from people." That tab is the team list on the
artist and venue calendars (entity_users), not the admin Directory — the
admin one already had the column.

`users.last_login` is stamped on every successful login by routes/auth.py.
It is naive UTC, so the browser has to be told that before it reads it as
local time; that part is asserted against the JS.

Rules worth a test:
  1. Every row shape the endpoint can emit carries last_login — a member,
     the legacy owner who has no entity_users row, and an invitation whose
     address already belongs to a user.
  2. Never-logged-in is NULL, not a crash and not a zero date.
  3. An invitation to an address with no GigsFill account reports nothing,
     because there is nothing to report.
"""
import importlib
import os
import tempfile
import uuid
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

ROOT = Path(__file__).resolve().parent.parent
JS = ROOT / "app/static/js/entity-users.js"


@pytest.fixture(scope="module")
def Session():
    """The real schema in a throwaway file, as tests/test_showcases.py does.
    GIGSFILL_DB_PATH is restored and backend.db reloaded before any test
    runs, so nothing here can write to the project database."""
    import backend.db as bdb

    path = Path(tempfile.gettempdir()) / f"gigsfill-eu-{uuid.uuid4().hex[:8]}.db"
    previous = os.environ.get("GIGSFILL_DB_PATH")
    try:
        os.environ["GIGSFILL_DB_PATH"] = str(path)
        importlib.reload(bdb)
        bdb.setup_database()
    finally:
        if previous is None:
            os.environ.pop("GIGSFILL_DB_PATH", None)
        else:
            os.environ["GIGSFILL_DB_PATH"] = previous
        importlib.reload(bdb)

    yield sessionmaker(bind=create_engine(f"sqlite:///{path}"))
    try:
        path.unlink()
    except OSError:
        pass


@pytest.fixture
def db(Session):
    s = Session()
    yield s
    s.close()


class FakeUser:
    def __init__(self, uid):
        self.id = uid
        self.is_admin = "false"


def mkuser(db, name, last_login=None):
    suffix = uuid.uuid4().hex[:8]
    db.execute(
        text("INSERT INTO users (first_name, last_name, email, password, "
             "last_login) VALUES (:n, 'Tester', :e, 'x', :ll)"),
        {"n": name, "e": f"{name.lower()}-{suffix}@example.com",
         "ll": last_login})
    uid = db.execute(text("SELECT id FROM users ORDER BY id DESC LIMIT 1")).scalar()
    db.commit()
    return uid


@pytest.fixture
def band(db):
    """An artist whose owner has never logged in and whose one bandmate
    logged in this morning. The owner has no entity_users row, which is the
    legacy shape the route back-fills."""
    owner = mkuser(db, "Owner")
    member = mkuser(db, "Member", last_login="2026-11-11 15:04:00")
    db.execute(text("INSERT INTO artists (user_id, name, city, state) "
                    "VALUES (:u, 'Fridays Past', 'Ventura', 'CA')"),
               {"u": owner})
    aid = db.execute(text("SELECT id FROM artists ORDER BY id DESC LIMIT 1")).scalar()
    db.execute(text("INSERT INTO entity_users (entity_type, entity_id, user_id, role) "
                    "VALUES ('artist', :a, :u, 'member')"),
               {"a": aid, "u": member})
    db.commit()
    return {"artist_id": aid, "owner": owner, "member": member}


def rows(db, band):
    from backend.routes import entity_users as eu
    return eu.get_artist_users(artist_id=band["artist_id"],
                               user=FakeUser(band["owner"]), db=db)


def test_a_member_reports_their_last_login(db, band):
    got = {r["user_id"]: r for r in rows(db, band)}
    assert "last_login" in got[band["member"]]
    assert str(got[band["member"]]["last_login"]).startswith("2026-11-11 15:04")


def test_the_back_filled_owner_row_has_the_column_too(db, band):
    """The owner is inserted by hand when they have no entity_users row.
    That branch builds its dict literally, so it is the one that silently
    omits a new field."""
    got = {r["user_id"]: r for r in rows(db, band)}
    owner = got[band["owner"]]
    assert owner["role"] == "owner"
    assert "last_login" in owner, (
        "the owner back-fill dropped last_login; the Users tab would show a "
        "dash for the one person who certainly has logged in")


def test_never_logged_in_is_null_not_a_date(db, band):
    got = {r["user_id"]: r for r in rows(db, band)}
    assert got[band["owner"]]["last_login"] is None


def test_an_invitation_to_an_existing_user_shows_their_login(db, band):
    invitee = mkuser(db, "Invitee", last_login="2026-11-09 02:00:00")
    email = db.execute(text("SELECT email FROM users WHERE id = :u"),
                       {"u": invitee}).scalar()
    db.execute(text("""
        INSERT INTO entity_invitations
            (entity_type, entity_id, entity_name, invited_email,
             invited_by_user_id, token, status)
        VALUES ('artist', :a, 'Fridays Past', :e, :u, :t, 'pending')"""),
               {"a": band["artist_id"], "e": email, "u": band["owner"],
                "t": uuid.uuid4().hex})
    db.commit()
    pending = [r for r in rows(db, band) if r["role"] == "pending"]
    assert len(pending) == 1
    assert str(pending[0]["last_login"]).startswith("2026-11-09 02:00")


def test_an_invitation_to_a_stranger_reports_nothing(db, band):
    db.execute(text("""
        INSERT INTO entity_invitations
            (entity_type, entity_id, entity_name, invited_email,
             invited_by_user_id, token, status)
        VALUES ('artist', :a, 'Fridays Past', 'nobody@example.com', :u, :t,
                'pending')"""),
               {"a": band["artist_id"], "u": band["owner"],
                "t": uuid.uuid4().hex})
    db.commit()
    stranger = [r for r in rows(db, band)
                if r.get("email") == "nobody@example.com"]
    assert len(stranger) == 1
    assert stranger[0]["last_login"] is None


@pytest.fixture
def room(db):
    """The venue half. Same shape, separate handler -- a column added to
    one and not the other is the drift this exists to catch."""
    owner = mkuser(db, "Publican")
    member = mkuser(db, "Barkeep", last_login="2026-11-10 23:30:00")
    db.execute(text("INSERT INTO venues (user_id, venue_name, city, state) "
                    "VALUES (:u, 'The Canyon', 'Agoura Hills', 'CA')"),
               {"u": owner})
    vid = db.execute(text("SELECT id FROM venues ORDER BY id DESC LIMIT 1")).scalar()
    db.execute(text("INSERT INTO entity_users (entity_type, entity_id, user_id, role) "
                    "VALUES ('venue', :v, :u, 'member')"), {"v": vid, "u": member})
    db.commit()
    return {"venue_id": vid, "owner": owner, "member": member}


def test_the_venue_tab_reports_it_too(db, room):
    from backend.routes import entity_users as eu
    got = {r["user_id"]: r for r in eu.get_venue_users(
        venue_id=room["venue_id"], user=FakeUser(room["owner"]), db=db)}
    assert str(got[room["member"]]["last_login"]).startswith("2026-11-10 23:30")
    assert got[room["owner"]]["last_login"] is None


def test_the_venue_handler_matches_the_artist_one(db):
    """Two near-identical handlers, and a column added to one and not the
    other is exactly the kind of drift this file exists to catch."""
    src = (ROOT / "backend/routes/entity_users.py").read_text()
    for handler in ("def get_artist_users", "def get_venue_users"):
        i = src.index(handler)
        body = src[i:src.index("\n@router", i)]
        assert "u.last_login" in body, handler
        assert '"last_login"' in body, f"{handler}: owner/invite rows omit it"


# ── the column itself ─────────────────────────────────────────────────────

def test_the_table_has_a_last_login_column(db):
    src = JS.read_text()
    assert ">Last Login</span>" in src
    # Header and rows are two separate grids with the same template. A
    # column added to one and not the other shears every row.
    import re
    grids = set(re.findall(r"grid-template-columns: ([^;]+);", src))
    assert len(grids) == 1, f"header and row templates disagree: {grids}"
    # 2026-11-16: was `== 6`, which failed the day a seventh column (Email
    # Clicked) was added for a rule it still obeyed. The count is derived
    # now: what matters is that the tracks match the header cells, not what
    # today's number happens to be.
    tracks = len(grids.pop().split())
    header = src[src.index("entity-users-header"):]
    header = header[:header.index("`;")]
    header_cells = header.count("<span")
    assert tracks == header_cells, \
        f"{tracks} grid tracks but {header_cells} header cells"
    assert tracks >= 6, tracks


def test_the_timestamp_is_read_as_utc(db):
    """The server sends a naive UTC stamp. Without the Z a 9am login in
    California reads as 1am, and the column lies about the day."""
    src = JS.read_text()
    fn = src[src.index("const lastLoginHtml"):]
    fn = fn[:fn.index("\n    };")]
    assert "+ 'Z'" in fn, "the stamp is parsed as local time, not UTC"
    assert "Never" in fn            # ...and distinguishes no-login from no-account

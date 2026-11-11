"""Who a showcase email goes to: picking them, and remembering the pick.

2026-11-11, the owner: "adding showcase gig, clicking 'Choose Who' and it
says your list is empty. this needs to bring up a popup or show the entire
mailing list so user can select them... if they go back and edit the gig
and choose this option again, the emails chosen should already be
selected... the Add New People is always there, so i guess the user can
add new emails here and at the same time add people from mailing list".

Three separate faults behind that:

  1. `_scTruncated` and `_scMailable` were READ by _setScCount and declared
     nowhere, so every render of the picker threw a ReferenceError after
     writing the rows and before the "N selected" line. Reproduced in
     Chromium: "ReferenceError: _scTruncated is not defined", twice per
     open.
  2. The picker fetched /api/artist/contacts with no limit, so it got one
     PAGE of the list and called that the list -- and while the fetch was
     in flight it said "Your list is empty", which is what the owner saw
     with two people saved.
  3. Addresses typed into "Add New People" were saved to the list and then
     left OUT of the send whenever "Choose Who" was on, because they did
     not exist when the picker was drawn. Typing someone in IS choosing
     them.

And the ask itself: the second send offers last time's people back.
"""
import importlib
import json
import os
import tempfile
import uuid
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

ROOT = Path(__file__).resolve().parents[1]
EXTJS = ROOT / "app/static/js/artist-external-gigs.js"
SHARED = ROOT / "app/static/js/showcase-actions.js"
MODALS = ROOT / "app/static/js/gf-modals.js"


# ── the picker in the gig modal ───────────────────────────────────────────

def test_the_counters_the_picker_reads_are_declared():
    """The whole bug in one assertion. `let _scTruncated` has to exist, or
    every render throws where the count line should be."""
    # Comment lines stripped: a declaration that has been commented out
    # is exactly the bug, and would otherwise still match.
    src = "\n".join(ln for ln in EXTJS.read_text().splitlines()
                    if not ln.strip().startswith("//"))
    for name in ("_scTruncated", "_scMailable", "_scLoading"):
        assert f"let {name}" in src, f"{name} is read but never declared"


def test_the_picker_asks_for_the_whole_list():
    """No limit meant one page. An artist with 300 contacts would tick 50
    boxes and believe they had chosen everyone."""
    src = EXTJS.read_text()
    fn = src[src.index("async function _refreshShowcaseListCount"):]
    fn = fn[:fn.index("\n  function _renderScPicker")]
    assert "/api/artist/contacts?limit=500" in fn


def test_an_empty_picker_says_which_kind_of_empty_it_is():
    """"Your list is empty" while the request is still in flight is a
    plain lie, and it is the one the owner hit."""
    src = EXTJS.read_text()
    fn = src[src.index("function _renderScPicker"):src.index("function _setScCount")]
    assert "_scLoading" in fn
    assert "Loading your list" in fn
    # ...and when it really is empty, it says what to do about it.
    assert "Add New People" in fn


def test_the_list_is_rendered_before_the_fetch_resolves():
    """Otherwise the first thing a quick clicker sees is the empty state,
    and nothing redraws it until the fetch lands."""
    src = EXTJS.read_text()
    fn = src[src.index("async function _refreshShowcaseListCount"):]
    fn = fn[:fn.index("\n  function _renderScPicker")]
    assert fn.index("_scLoading = true") < fn.index("await fetch")
    assert fn.index("_renderScPicker()") < fn.index("await fetch")


def test_pasted_addresses_count_as_chosen():
    """They were saved to the list and left out of the send."""
    src = EXTJS.read_text()
    fn = src[src.index("function _showShowcaseLink"):]
    fn = fn[:fn.index("fetch(`/api/showcases/${sc.id}/blast-preview`")]
    assert "imported.ids" in fn
    assert "new Set" in fn


def test_the_count_line_reports_a_capped_list():
    """500 is the server's cap. Ticking every box in a capped list looks
    complete and is not."""
    src = EXTJS.read_text()
    fn = src[src.index("function _setScCount"):src.index("function _scMode")]
    assert "_scTruncated" in fn and "_scMailable" in fn


# ── the picker in Email My List ───────────────────────────────────────────

def test_the_dialog_offers_everyone_or_a_choice():
    js = SHARED.read_text()
    fn = js[js.index("function pickerHtml("):js.index("function pickedIds(")]
    assert 'name="gfsc-who"' in js
    assert "Everyone (" in fn and "Choose Who" in fn


def test_everyone_sends_no_id_list():
    """null and "every box happens to be ticked" are different answers:
    null means the server mails whoever is mailable AT SEND TIME. Sending
    an id list for "everyone" freezes the list as it looked when the
    dialog opened."""
    js = SHARED.read_text()
    fn = js[js.index("function pickedIds("):js.index("function wirePicker(")]
    # The guard itself, not just the word null: without the mode check
    # "everyone" quietly becomes a list of whoever was ticked.
    assert 'if (!mode || mode.value === "all") return null;' in fn
    body = js[js.index("async function emailList("):]
    assert "if (ids) body.contact_ids = ids;" in body


def test_an_empty_choice_is_refused_rather_than_sent_to_everyone():
    """Ticking nothing and pressing send must not quietly mean "all"."""
    js = SHARED.read_text()
    assert "Tick at least one person" in js


def test_the_send_button_says_how_many():
    js = SHARED.read_text()
    assert 'id: "gfsc-sendbtn"' in js
    assert '"Send To " + (ids ? ids.length : _allCount)' in js


def test_a_modal_button_can_carry_an_id():
    """The send button's label changes as boxes are ticked, and the body's
    own script has no other way to reach it."""
    js = MODALS.read_text()
    assert "if (b.id) btn.id = b.id;" in js


def test_the_gig_modal_has_a_way_back_to_the_send():
    """"Go back and edit the gig and choose this option again" had
    nowhere to happen: the showcase view modal offered Email A Venue, We
    Got A Venue, Copy Link, Open Page and the Showcases page, but no way
    to email the list a second time."""
    src = EXTJS.read_text()
    assert "window.emailShowcaseList" in src
    assert "GfShowcase.emailList" in src
    body = src[src.index("'<div style=\"display:flex;gap:7px;flex-wrap:wrap;\">'"):]
    body = body[:body.index("box.style.display")]
    assert "Email My List" in body


# ── remembering the pick ──────────────────────────────────────────────────

@pytest.fixture(scope="module")
def Session():
    import backend.db as bdb

    path = Path(tempfile.gettempdir()) / f"gigsfill-rcp-{uuid.uuid4().hex[:8]}.db"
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


@pytest.fixture(scope="module", autouse=True)
def no_rate_limit():
    from backend.rate_limiter import limiter
    was, limiter.enabled = limiter.enabled, False
    yield
    limiter.enabled = was


@pytest.fixture
def db(Session):
    s = Session()
    yield s
    s.close()


class FakeUser:
    def __init__(self, uid):
        self.id = uid
        self.is_admin = "false"


@pytest.fixture
def band(db):
    name = "Cannons-" + uuid.uuid4().hex[:6]
    db.execute(text("INSERT INTO users (first_name, email, password) "
                    "VALUES (:n, :e, 'x')"),
               {"n": name, "e": f"{uuid.uuid4().hex[:8]}@example.com"})
    uid = db.execute(text("SELECT id FROM users ORDER BY id DESC LIMIT 1")).scalar()
    db.execute(text("INSERT INTO artists (user_id, name, city, state) "
                    "VALUES (:u, :n, 'Ventura', 'CA')"), {"u": uid, "n": name})
    aid = db.execute(text("SELECT id FROM artists ORDER BY id DESC LIMIT 1")).scalar()
    from backend.routes import showcases as sc
    row = sc.create_showcase(
        payload={"title": "Spring run", "city": "Ventura", "state": "CA",
                 "target_date": "2027-02-22", "pitch": "Two sets."},
        user=FakeUser(uid), db=db)
    from backend.services import artist_contacts as contacts
    out = contacts.import_contacts(
        db, aid, "jo@example.com\nsam@example.com\npat@example.com")
    return {"user": FakeUser(uid), "artist_id": aid, "showcase_id": row["id"],
            "ids": out["ids"]}


def send(db, band, ids=None):
    from backend.services import artist_blast
    sent = []
    return artist_blast.send_blast(
        db, band["artist_id"], band["showcase_id"], "Come on out.",
        sender=lambda to, subj, html: (sent.append(to), True)[1],
        contact_ids=ids)


def preview(db, band):
    from backend.routes import showcases as sc
    return sc.blast_preview(showcase_id=band["showcase_id"],
                            user=band["user"], db=db)


def test_the_import_hands_back_the_ids_it_touched(db, band):
    """The create form pastes addresses and picks people in the same
    breath; without ids there is no way to say "and these too"."""
    assert len(band["ids"]) == 3
    assert all(isinstance(i, int) for i in band["ids"])


def test_a_re_paste_returns_the_same_ids(db, band):
    """Pasting a list twice is normal. The second paste adds nobody and
    must still name everybody it covered."""
    from backend.services import artist_contacts as contacts
    again = contacts.import_contacts(db, band["artist_id"], "jo@example.com")
    assert again["added"] == 0
    assert again["ids"] == [band["ids"][0]]


def test_an_unsubscribed_address_is_not_handed_back(db, band):
    """Pasting someone back does not undo their opt-out, so it must not
    return them as a ticked recipient either."""
    from backend.services import artist_contacts as contacts
    db.execute(text("UPDATE artist_contacts SET unsubscribed_at = CURRENT_TIMESTAMP "
                    "WHERE artist_id = :a AND email = 'sam@example.com'"),
               {"a": band["artist_id"]})
    db.commit()
    out = contacts.import_contacts(db, band["artist_id"], "sam@example.com")
    assert out["ids"] == []


def test_everyone_is_remembered_as_everyone(db, band):
    """A send to the whole list stores NULL, not an array naming today's
    list -- or the next send would offer yesterday's everyone and quietly
    leave out whoever joined since."""
    send(db, band)
    stored = db.execute(text("SELECT recipient_ids FROM artist_blasts "
                             "WHERE showcase_id = :s ORDER BY id DESC LIMIT 1"),
                        {"s": band["showcase_id"]}).scalar()
    assert stored is None
    assert preview(db, band)["last_recipient_ids"] is None


def test_a_choice_comes_back_next_time(db, band):
    picked = band["ids"][:2]
    send(db, band, ids=picked)
    stored = db.execute(text("SELECT recipient_ids FROM artist_blasts "
                             "WHERE showcase_id = :s ORDER BY id DESC LIMIT 1"),
                        {"s": band["showcase_id"]}).scalar()
    assert sorted(json.loads(stored)) == sorted(picked)
    assert sorted(preview(db, band)["last_recipient_ids"]) == sorted(picked)


def test_someone_who_unsubscribed_since_does_not_come_back_ticked(db, band):
    send(db, band, ids=band["ids"][:2])
    db.execute(text("UPDATE artist_contacts SET unsubscribed_at = CURRENT_TIMESTAMP "
                    "WHERE id = :i"), {"i": band["ids"][0]})
    db.commit()
    assert preview(db, band)["last_recipient_ids"] == [band["ids"][1]]


def test_a_pick_that_has_entirely_gone_falls_back_to_everyone(db, band):
    send(db, band, ids=[band["ids"][0]])
    db.execute(text("UPDATE artist_contacts SET unsubscribed_at = CURRENT_TIMESTAMP "
                    "WHERE id = :i"), {"i": band["ids"][0]})
    db.commit()
    # An empty picker is a dialog with nothing to send to.
    assert preview(db, band)["last_recipient_ids"] is None


def test_the_preview_carries_the_list_it_counted(db, band):
    """One request, and the picker cannot show a different set from the
    number printed above it."""
    pre = preview(db, band)
    assert len(pre["contacts"]) == pre["recipients"]
    assert all(set(c) == {"id", "email", "name"} for c in pre["contacts"])


def test_the_preview_does_not_leak_another_artists_contacts(db, band):
    from backend.services import artist_contacts as contacts
    other = mk_other_artist(db)
    contacts.import_contacts(db, other, "stranger@example.com")
    emails = {c["email"] for c in preview(db, band)["contacts"]}
    assert "stranger@example.com" not in emails


def mk_other_artist(db):
    db.execute(text("INSERT INTO users (first_name, email, password) "
                    "VALUES ('Other', :e, 'x')"),
               {"e": f"{uuid.uuid4().hex[:8]}@example.com"})
    uid = db.execute(text("SELECT id FROM users ORDER BY id DESC LIMIT 1")).scalar()
    db.execute(text("INSERT INTO artists (user_id, name, city, state) "
                    "VALUES (:u, 'Driftwood', 'Ventura', 'CA')"), {"u": uid})
    db.commit()
    return db.execute(text("SELECT id FROM artists ORDER BY id DESC LIMIT 1")).scalar()

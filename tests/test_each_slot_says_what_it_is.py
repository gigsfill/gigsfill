"""The artist feed says a slot has an offer out, and never whose.

2026-12-02, the owner, on the venue calendar: *"hovering on gig bubble
that has an offer out to artist, at the top says 'Open - 2 slots'. Let's
show each slot as it's own line on hover at the top. Slot 1: Open, then
below have 'Slot 2: Pending Offer - Test Artist New'"*, then *"do the
same for Artist Calendar also, make it consistent"*.

The hover card is ONE shared file on three pages, so the rendering half
is consistent for free (`tests/js/each_slot_says_what_it_is.js`). The
DATA is not: a slot with an offer out is `status='open'` with a
`source='hold'` waitlist row pointing at it, the venue's own
`/venues/{id}/gigs` has selected `offered_artist_name` since 2026-11-24,
and the artist-facing `/gigs` had nothing at all -- so the card could
only read that slot as Open.

**Consistent in shape, not in disclosure.** `/gigs` answers `offer_out`
and `offer_is_mine` and never the name: a venue's private invitation to
one act is not every artist in radius's business, and naming it would
also tell them who they are competing with. The card renders whatever it
is handed, so the boundary has to hold HERE -- which is what this file
pins.

The four liveness conditions are copied from the venue feed's subquery
deliberately, and the test below exercises each one, because two feeds
disagreeing about whether an offer is live is the drift that would show
one calendar a locked slot and the other an open one.
"""
import datetime as _dtm

import pytest
from sqlalchemy import text

GIG_DATE = (_dtm.date.today() + _dtm.timedelta(days=25)).isoformat()


@pytest.fixture
def night(db):
    """One venue, two acts, a two-slot night with an offer out on slot 2."""
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password_hash)
        VALUES (1000,'V','O','v1000@t.test','h'),
               (1001,'A','O','a1000@t.test','h'),
               (1002,'B','O','b1000@t.test','h')"""))
    db.execute(text("""
        INSERT INTO venues (id, user_id, venue_name, city, state, timezone,
                            is_live)
        VALUES (1000,1000,'The Aztec','Shawnee','KS','America/Chicago',1)"""))
    db.execute(text("""
        INSERT INTO artists (id, user_id, name, city, state, artist_type,
                             band_formats, styles)
        VALUES (1010,1001,'Offered Act','Shawnee','KS','Live Band',
                'Full Band','Rock'),
               (1011,1002,'Other Act','Shawnee','KS','Live Band',
                'Full Band','Rock')"""))
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, artist_type, is_multi_slot, is_draft,
                          title, hold_status)
        VALUES (1000,1000,:d,'19:00','23:00',300,'open','Live Band',
                1,0,'Night','active')"""), {"d": GIG_DATE})
    db.execute(text("""
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               pay, status, artist_type, band_formats, styles)
        VALUES (1001,1000,1,'19:00','21:00',150,'open','Live Band',
                'Full Band','Rock'),
               (1002,1000,2,'21:00','23:00',300,'open','Live Band',
                'Full Band','Rock')"""))
    db.execute(text("""
        INSERT INTO gig_waitlist (id, gig_id, artist_id, source, position,
                                  offer_sent, offer_declined, offer_token,
                                  offer_expires_at, picked_slot_id)
        VALUES (1050,1000,1010,'hold',0,1,0,'tok1000',:exp,1002)"""),
        {"exp": (_dtm.datetime.utcnow()
                 + _dtm.timedelta(hours=20)).strftime("%Y-%m-%d %H:%M:%S")})
    db.commit()
    return {"venue": 1000, "gig": 1000, "offered": 1010, "other": 1011,
            "slot_open": 1001, "slot_offered": 1002}


def _slots(db, artist_id):
    """The artist feed's slot rows, as `/gigs` builds them."""
    import pathlib
    import re
    src = pathlib.Path(__file__).resolve().parents[1].joinpath(
        "backend/routes/gigs.py").read_text(encoding="utf-8")
    i = src.index("SELECT gs.id as slot_id, gs.slot_number, gs.start_time")
    j = src.index("ORDER BY gs.slot_number ASC", i)
    q = src[i:j] + "ORDER BY gs.slot_number ASC"
    rows = db.execute(text(q), {"gid": 1000, "aid": artist_id}).mappings().all()
    return {r["slot_number"]: dict(r) for r in rows}


# ── the shape ───────────────────────────────────────────────────────────

def test_the_offered_slot_is_flagged(db, night):
    s = _slots(db, night["offered"])
    assert s[1]["offer_out"] == 0, "the untouched slot is not flagged"
    assert s[2]["offer_out"] == 1, (
        "the slot with a live offer on it reads as plain open, which is "
        "what made the hover card say 'Open' about a slot nobody can book")


def test_the_offer_is_mine_only_for_the_act_it_went_to(db, night):
    mine = _slots(db, night["offered"])
    theirs = _slots(db, night["other"])
    assert mine[2]["offer_is_mine"] == 1
    assert theirs[2]["offer_is_mine"] == 0
    # Both still see THAT there is an offer: a locked slot reads as
    # locked to everyone, which is honest and stops an act trying to
    # book something the server would refuse.
    assert theirs[2]["offer_out"] == 1


def test_the_feed_never_names_the_offered_act(db, night):
    """The boundary. The venue's feed selects `offered_artist_name`; this
    one must not, or every artist in radius learns who the venue is
    courting -- and who they are competing with."""
    s = _slots(db, night["other"])
    for row in s.values():
        assert "offered_artist_name" not in row, sorted(row)
        assert "offered_artist_id" not in row, sorted(row)
        assert "picked_artist_name" not in row, sorted(row)
        assert "Offered Act" not in str(row.values()), row


def test_a_signed_out_viewer_sees_no_offer_as_theirs(db, night):
    """`artist_id` is optional on `/gigs`. A None viewer must not match
    the `ow2.artist_id = :aid` arm -- in SQL a NULL comparison is UNKNOWN,
    never true, but a future rewrite with COALESCE would quietly make
    every offer 'mine'."""
    s = _slots(db, None)
    assert s[2]["offer_out"] == 1
    assert s[2]["offer_is_mine"] == 0


# ── the four liveness conditions, each one exercised ────────────────────

def _kill(db, **sets):
    cols = ", ".join(f"{k} = :{k}" for k in sets)
    db.execute(text(f"UPDATE gig_waitlist SET {cols} WHERE id = 1050"), sets)
    db.commit()


def test_an_unsent_offer_is_not_an_offer(db, night):
    """A pick that `finalize` has not sent yet. The venue sees it as
    Picked from its own feed; the artist side must see the slot as open,
    because it IS -- anyone may still book it."""
    _kill(db, offer_sent=0)
    assert _slots(db, night["offered"])[2]["offer_out"] == 0


def test_a_declined_offer_releases_the_slot(db, night):
    _kill(db, offer_declined=1)
    assert _slots(db, night["offered"])[2]["offer_out"] == 0


def test_an_expired_offer_releases_the_slot(db, night):
    """`offer_expires_at` is naive UTC written from `utcnow()`, so
    `datetime('now')` is the RIGHT clock here -- an offer's deadline is a
    duration, not a date on the venue's calendar (CLAUDE.md)."""
    _kill(db, offer_expires_at="2020-01-01 00:00:00")
    assert _slots(db, night["offered"])[2]["offer_out"] == 0


def test_an_offer_with_no_deadline_still_counts(db, night):
    """NULL means no expiry, not expired. `ow.offer_expires_at IS NULL OR
    ... > now` -- dropping the IS NULL arm would silently release every
    open-ended offer."""
    _kill(db, offer_expires_at=None)
    assert _slots(db, night["offered"])[2]["offer_out"] == 1


def test_a_tombstoned_act_holds_nothing(db, night):
    db.execute(text("UPDATE artists SET deleted_at = '2020-01-01' "
                    "WHERE id = :a"), {"a": night["offered"]})
    db.commit()
    assert _slots(db, night["offered"])[2]["offer_out"] == 0


def test_the_offer_is_scoped_to_its_own_slot(db, night):
    """`picked_slot_id` is the join. Without it a single offer would flag
    every slot on the night, and the card would lock a slot that is
    genuinely open."""
    s = _slots(db, night["offered"])
    assert s[1]["offer_out"] == 0 and s[2]["offer_out"] == 1
    db.execute(text("UPDATE gig_waitlist SET picked_slot_id = 1001 "
                    "WHERE id = 1050"))
    db.commit()
    s = _slots(db, night["offered"])
    assert s[1]["offer_out"] == 1 and s[2]["offer_out"] == 0


def test_a_rotation_hold_flags_nothing(db, night):
    """`picked_slot_id IS NULL` on a `source='hold'` row is the OTHER kind
    of row -- a rotation hold, 'you are next, choose a slot'. It points at
    no slot, so it must flag none (CLAUDE.md)."""
    _kill(db, picked_slot_id=None)
    s = _slots(db, night["offered"])
    assert s[1]["offer_out"] == 0 and s[2]["offer_out"] == 0


# ── and the two feeds agree about liveness ──────────────────────────────

def test_both_feeds_agree_an_offer_is_live(db, night):
    """The venue's `offered_artist_name` subquery and this one carry the
    same four conditions. If they drift, one calendar shows a locked slot
    and the other an open one for the same night."""
    import pathlib
    import re
    src = pathlib.Path(__file__).resolve().parents[1].joinpath(
        "backend/routes/gigs.py").read_text(encoding="utf-8")
    # Strip SQL comments: both subqueries are heavily annotated and the
    # prose quotes the conditions (CLAUDE.md -- this has bitten twice).
    bare = re.sub(r"--[^\n]*", "", src)
    for cond in ("ow.source = 'hold'", "ow.offer_sent = 1",
                 "ow.offer_declined = 0", "ow.offer_expires_at IS NULL"):
        assert bare.count(cond) >= 2, (
            "%r appears %d times; the artist feed's copy and the venue "
            "feed's must both carry it" % (cond, bare.count(cond)))


def test_the_js_half_runs():
    """Drives `tests/js/each_slot_says_what_it_is.js`, which renders the
    REAL shared hover card for every state and asserts the artist side
    cannot print a name it was never given."""
    import pathlib
    import subprocess
    root = pathlib.Path(__file__).resolve().parents[1]
    res = subprocess.run(
        ["node", "tests/js/each_slot_says_what_it_is.js"],
        cwd=root, capture_output=True, text=True, timeout=120)
    assert "ALL PASS" in res.stdout, res.stdout + res.stderr
    assert res.returncode == 0, res.stdout + res.stderr

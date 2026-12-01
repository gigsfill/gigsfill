"""An answered prompt comes off the Activity Center.

2026-12-01, the owner, on a hold offer the act had already booked: *"we
should auto remove the activity center notification as it's confusing and
clutters up the actual messages that are important. artist user addressed
this, no need to keep this notice as it is now irrelevant. what other
activity center notifications behave the same way? we should clean this
up."*

`hold_offer` was the gap. Its row carries a *"Respond to this offer"*
link, and it was written in FOUR places and deleted in none -- so after
booking it pointed at a night the act had already taken, and after
declining at an offer that no longer existed.

The answer to the second question, from a sweep of every notification
type that draws a control:

  preferred_request  cleared, scoped to the artist+venue pair
  waitlist_offer     cleared, scoped to gig+artist
  contract_*         cleared, scoped to the gig and the types
  showcase_ask       cleared by token (added earlier the same day)
  entity_invite      cleared per PERSON, which is right: an invitation is
                     addressed to one human, not to a side
  hold_offer         NOTHING cleared it  <- this file

So the rule already existed in four shapes and one speller was missing.
`notification_service.clear_actioned` is now that speller, and the scope
is the part worth guarding: a DELETE narrowed to `user_id` clears the row
for whoever pressed the button and leaves teammates holding a live
control for a settled question -- which is what `preferred_artists` did
until it was scoped to the pair.
"""
import ast
import pathlib

import pytest
from sqlalchemy import text

from backend.services.notification_service import clear_actioned

ROOT = pathlib.Path(__file__).resolve().parents[1]
A, A2, V, G, G2 = 71, 72, 73, 7710, 7711


@pytest.fixture
def world(db):
    db.execute(text("""INSERT INTO users (id, first_name, last_name, email,
                                          password_hash)
                       VALUES (71,'A','O','a@x.test','h'),
                              (72,'B','O','b@x.test','h')"""))
    db.execute(text("INSERT INTO artists (id,user_id,name) "
                    "VALUES (:a,71,'The Act'), (:b,72,'The Other')"),
               {"a": A, "b": A2})
    db.execute(text("""INSERT INTO venues (id,user_id,venue_name,city,state)
                       VALUES (:v,71,'The Room','Ventura','CA')"""), {"v": V})
    db.commit()
    return db


def _note(db, ntype, artist_id=None, venue_id=None, gig_id=None, user_id=71):
    db.execute(text("""INSERT INTO notifications
                          (user_id, notification_type, title, message,
                           artist_id, venue_id, gig_id)
                       VALUES (:u,:t,'t','m',:a,:v,:g)"""),
               {"u": user_id, "t": ntype, "a": artist_id, "v": venue_id,
                "g": gig_id})
    db.commit()


def _count(db, ntype=None):
    q = "SELECT COUNT(*) FROM notifications"
    if ntype:
        q += " WHERE notification_type = :t"
        return db.execute(text(q), {"t": ntype}).scalar()
    return db.execute(text(q)).scalar()


# ── the helper's scope, which is where this goes wrong ──────────────────

def test_it_clears_the_offer_for_this_act_on_this_night(world):
    _note(world, "hold_offer", artist_id=A, gig_id=G)
    assert clear_actioned(world, "hold_offer", artist_id=A, gig_id=G) == 1
    assert _count(world, "hold_offer") == 0


def test_it_leaves_another_acts_offer_alone(world):
    _note(world, "hold_offer", artist_id=A, gig_id=G)
    _note(world, "hold_offer", artist_id=A2, gig_id=G, user_id=72)
    clear_actioned(world, "hold_offer", artist_id=A, gig_id=G)
    rows = world.execute(text(
        "SELECT artist_id FROM notifications")).fetchall()
    assert [r[0] for r in rows] == [A2]


def test_it_leaves_the_same_acts_other_night_alone(world):
    _note(world, "hold_offer", artist_id=A, gig_id=G)
    _note(world, "hold_offer", artist_id=A, gig_id=G2)
    clear_actioned(world, "hold_offer", artist_id=A, gig_id=G)
    rows = world.execute(text("SELECT gig_id FROM notifications")).fetchall()
    assert [r[0] for r in rows] == [G2]


def test_it_leaves_other_types_alone(world):
    _note(world, "hold_offer", artist_id=A, gig_id=G)
    _note(world, "gig_booked", artist_id=A, gig_id=G)
    clear_actioned(world, "hold_offer", artist_id=A, gig_id=G)
    assert _count(world, "gig_booked") == 1


def test_a_series_offer_is_scoped_by_having_no_gig(world):
    """One token spans every night in a recurring group, so those rows
    carry NO gig_id -- naming one night would offer a date the act was
    never offered alone. There is nothing else on the row to scope by."""
    _note(world, "hold_offer", artist_id=A, gig_id=None)
    _note(world, "hold_offer", artist_id=A, gig_id=G)
    assert clear_actioned(world, "hold_offer", artist_id=A,
                          gig_is_null=True) == 1
    rows = world.execute(text("SELECT gig_id FROM notifications")).fetchall()
    assert [r[0] for r in rows] == [G], "the per-night offer went too"


def test_an_unscoped_call_refuses_rather_than_wiping_the_platform(world):
    """A bare notification_type would clear that prompt for everybody."""
    _note(world, "hold_offer", artist_id=A, gig_id=G)
    assert clear_actioned(world, "hold_offer") == 0
    assert _count(world, "hold_offer") == 1


def test_it_never_raises(world, monkeypatch):
    """The answer is recorded by the time this runs and the row is
    cosmetic."""
    def boom(*a, **k):
        raise RuntimeError("no such table")
    monkeypatch.setattr(world, "execute", boom)
    assert clear_actioned(world, "hold_offer", artist_id=A, gig_id=G) == 0


# ── the doors that must call it ─────────────────────────────────────────

def _fn(name, rel="backend/services/gig_hold.py"):
    src = (ROOT / rel).read_text()
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return ast.get_source_segment(src, node) or ""
    raise AssertionError(f"{name} is gone from {rel}")


def test_declining_clears_it():
    fn = _fn("respond_to_hold_offer")
    assert "_clear_hold_offer_notification" in fn, (
        "a declined offer keeps its Respond link")


def test_accepting_clears_it_for_every_accept_door():
    """Hooked in the pipeline rather than the token handler, because the
    token link, the one-click fast-book and `invite_to_slot`'s acceptance
    all run it -- so no accept door can answer an offer and leave the
    link standing."""
    fn = _fn("_run_hold_post_book_pipeline")
    assert "clear_actioned" in fn
    assert '"hold_offer"' in fn


def test_both_offer_shapes_are_cleared_on_acceptance():
    """A series offer has no gig_id, so clearing only by gig leaves it."""
    fn = _fn("_run_hold_post_book_pipeline")
    assert "gig_is_null=True" in fn, (
        "a series offer's row survives the booking")


def test_the_venues_copy_is_deliberately_left(world):
    """`venue_lineup` writes `hold_offer` rows to the venue team too, and
    theirs is a RECORD of what was sent, not a prompt -- the Respond link
    is gated on `!this.isVenue`. Clearing them would erase the venue's
    only trace that it ever made the offer."""
    fn = _fn("_clear_hold_offer_notification")
    assert "artist_id=row" in fn
    assert "venue_id" not in fn, (
        "the venue's record of the offer is being cleared too")


def test_the_row_is_read_with_brackets_not_get():
    """A raw row is a `sqlite3.Row`; `.get` belongs to dicts."""
    fn = _fn("_clear_hold_offer_notification")
    body = "\n".join(l for l in fn.splitlines()
                     if not l.strip().startswith("#"))
    assert ".get(" not in body, body


# ── the sweep answer, pinned so the four that work keep working ─────────

@pytest.mark.parametrize("rel,ntype,scope", [
    ("backend/routes/waitlist.py", "waitlist_offer", ("gig_id", "artist_id")),
    ("backend/routes/preferred_artists.py", "preferred_request",
     ("artist_id", "venue_id")),
])
def test_the_other_prompts_still_clear_themselves(rel, ntype, scope):
    """These already did it right. If one regresses to a `user_id` scope,
    its teammates keep a live control for a settled decision -- the exact
    fault `preferred_artists` was fixed for.

    Anchored on the DELETE STATEMENTS, not on the first mention of the
    type: `waitlist_offer` appears dozens of times in its own module and
    `index()` finds the earliest, which is nowhere near the cleanup. The
    first draft of this test did that and failed on correct code.
    """
    src = (ROOT / rel).read_text()
    stmts = []
    at = src.find("DELETE FROM notifications")
    while at != -1:
        # To the end of the statement: these are all inside a text("""...""")
        end = src.find('"""', at)
        if end == -1:
            end = at + 400
        stmts.append(src[at:end])
        at = src.find("DELETE FROM notifications", at + 1)
    assert stmts, f"{rel} no longer deletes any notification"
    mine = [st for st in stmts if ntype in st]
    assert mine, (
        f"{ntype} is no longer cleared when answered -- {len(stmts)} other "
        f"notification DELETEs in this file, none naming it")
    for st in mine:
        for col in scope:
            assert col in st, (
                f"{ntype}'s cleanup lost its {col} scope: {st!r}")
        assert "user_id" not in st, (
            f"{ntype}'s cleanup is scoped to ONE PERSON, so a teammate "
            f"keeps a live control for a settled decision: {st!r}")


# ── every door that settles an offer, not just the two answers ──────────
#
# The audit after the first fix: accept and decline were covered and three
# more doors were not. An offer is also settled when the CLOCK runs out,
# when the VENUE takes it back, and when a whole series is marked spent --
# and each left the act a live "Respond to this offer" link.


def _calls(fn_src):
    """The names actually CALLED in a function.

    Not a substring search: `from ... import clear_actioned` keeps the
    name in the text after every call to it has been deleted, and a
    mutation doing exactly that survived the first draft of these tests.
    """
    import ast as _ast
    out = set()
    for n in _ast.walk(_ast.parse(fn_src.strip())):
        if isinstance(n, _ast.Call):
            f = n.func
            out.add(getattr(f, "id", None) or getattr(f, "attr", None))
    return out


def _vl_fn(name):
    return _fn(name, "backend/services/venue_lineup.py")


def test_the_expiry_sweep_clears_the_prompt():
    """An expired offer is answered by the clock. The act was left a
    Respond link for a window that had shut."""
    fn = _fn("process_hold_offers")
    assert "clear_actioned" in _calls(fn), (
        "an expired offer keeps its Respond link")
    assert "gig_is_null=is_series" in fn, (
        "a SERIES offer carries no gig_id, so clearing by gig leaves it")


def test_revoking_an_offer_clears_the_prompt():
    """`notify_offer_revoked` tells the act it was withdrawn. Leaving the
    original row beside that notice gives them a live link to an offer the
    server now refuses -- a dead button with a contradiction next to it."""
    fn = _vl_fn("revoke_offer")
    assert "clear_actioned" in _calls(fn), (
        "a revoked offer keeps its Respond link")
    assert 'artist_id=int(artist_id)' in fn, "it is not scoped to the act"
    assert "venue_id" not in fn.split("clear_actioned")[1][:200], (
        "it clears the venue's record of the offer too")


def test_series_exhaustion_clears_the_prompts():
    """Nobody is being asked any more. Usually a no-op, because each
    decline and expiry clears its own row -- it is here for any path that
    marks a series spent without going through one of those."""
    fn = _fn("_mark_series_exhausted_and_notify")
    assert "clear_actioned" in _calls(fn), (
        "series exhaustion leaves every act's Respond link standing")
    assert "recurring_group_id" in fn


@pytest.mark.parametrize("door,rel", [
    ("respond_to_hold_offer", "backend/services/gig_hold.py"),
    ("_run_hold_post_book_pipeline", "backend/services/gig_hold.py"),
    ("process_hold_offers", "backend/services/gig_hold.py"),
    ("_mark_series_exhausted_and_notify", "backend/services/gig_hold.py"),
    ("revoke_offer", "backend/services/venue_lineup.py"),
])
def test_every_door_that_settles_an_offer_clears_its_prompt(door, rel):
    """The list itself, so a sixth door added later is a visible omission
    rather than a silent one."""
    fn = _fn(door, rel)
    called = _calls(fn)
    assert ("clear_actioned" in called
            or "_clear_hold_offer_notification" in called), (
        f"{door} settles an offer and leaves its Respond link standing; "
        f"it calls {sorted(c for c in called if c)}")


# ── the rows that were already stale ────────────────────────────────────

def test_the_backfill_is_guarded_and_scoped():
    """A fix that only stops NEW stale rows leaves the ones on screen. The
    one-shot cleanup follows this repo's own migration shape: a
    `platform_settings` marker so it runs once."""
    src = (ROOT / "backend/db.py").read_text()
    i = src.index("backfill_settled_hold_offers_done")
    block = src[i - 600:i + 2600]
    assert "notification_type = 'hold_offer'" in block
    assert "gig_id IS NOT NULL" in block, (
        "a series row has nothing to test it by, so it must be excluded")
    assert "artist_id IS NOT NULL" in block
    for settled in ("gs.status = 'booked'", "w.offer_declined = 1",
                    "NOT EXISTS (SELECT 1 FROM gigs g", "g.status = 'cancelled'"):
        assert settled in block, f"the cleanup does not cover: {settled}"
    assert "INSERT INTO platform_settings" in block, "it would run every boot"


def test_the_backfill_cannot_touch_an_unsettled_offer(world):
    """Run the real statement against a live offer and a settled one."""
    src = (ROOT / "backend/db.py").read_text()
    i = src.index("DELETE FROM notifications\n                 WHERE notification_type = 'hold_offer'")
    stmt = src[i:src.index('"""', i)]

    from tests.conftest import create_real_table
    create_real_table(world, "gig_waitlist", constraints=True)
    world.execute(text("""INSERT INTO gigs (id, venue_id, date, start_time,
                                            end_time, pay, status)
                          VALUES (:g,:v,'2027-03-01','19:00','22:00',300,'open'),
                                 (:g2,:v,'2027-03-02','19:00','22:00',300,'open')"""),
                  {"g": G, "g2": G2, "v": V})
    world.execute(text("""INSERT INTO gig_slots (id, gig_id, slot_number,
                                 start_time, end_time, pay, status, artist_id)
                          VALUES (901,:g,1,'19:00','22:00',300,'booked',:a),
                                 (902,:g2,1,'19:00','22:00',300,'open',NULL)"""),
                  {"g": G, "g2": G2, "a": A})
    world.commit()
    _note(world, "hold_offer", artist_id=A, gig_id=G)    # settled: booked
    _note(world, "hold_offer", artist_id=A, gig_id=G2)   # still out
    _note(world, "hold_offer", artist_id=A, gig_id=None)  # a series offer

    world.execute(text(stmt))
    world.commit()
    left = sorted(r[0] for r in world.execute(text(
        "SELECT COALESCE(gig_id, -1) FROM notifications "
        "WHERE notification_type = 'hold_offer'")).fetchall())
    assert left == [-1, G2], (
        f"expected the live offer and the series row to survive, got {left}")


def test_the_second_pass_reaches_the_rows_the_first_could_not():
    """The first cleanup was scoped to `artist_id IS NOT NULL`, and the
    oldest rows predate this notification carrying one -- six from late
    June survived it, two of them still reading *"You've got 24 hours to
    accept or decline"* on a gig that COMPLETED in July.

    Two bounds, neither a guess: a completed, cancelled or deleted gig
    cannot have an offer outstanding, and a prompt cannot legitimately be
    older than the longest window the platform allows
    (`MAX_OFFER_WINDOW_HOURS` is 720 -- thirty days -- so sixty is double
    the maximum).
    """
    src = (ROOT / "backend/db.py").read_text()
    i = src.index("backfill_old_hold_offers_done")
    block = src[i - 1400:i + 2200]
    assert "date(created_at) < date('now', '-60 days')" in block
    assert "g.status IN ('completed','cancelled')" in block
    assert "NOT EXISTS (SELECT 1 FROM gigs g" in block
    assert "INSERT INTO platform_settings" in block, "it would run every boot"
    # the bound has to stay above the real maximum
    from backend.services.venue_lineup import MAX_OFFER_WINDOW_HOURS
    assert MAX_OFFER_WINDOW_HOURS <= 60 * 24, (
        f"the longest offer window is now {MAX_OFFER_WINDOW_HOURS}h, which "
        f"is beyond the 60-day cleanup bound -- a live offer would be swept")


def test_the_second_pass_spares_a_live_offer(world):
    """Run the real statement with a fresh offer on an open gig."""
    src = (ROOT / "backend/db.py").read_text()
    i = src.index("DELETE FROM notifications\n                 WHERE notification_type = 'hold_offer'\n                   AND (\n                        date(created_at)")
    stmt = src[i:src.index('"""', i)]
    world.execute(text("""INSERT INTO gigs (id, venue_id, date, start_time,
                                            end_time, pay, status)
                          VALUES (:g,:v,'2027-04-01','19:00','22:00',300,'open'),
                                 (:g2,:v,'2026-07-01','19:00','22:00',300,'completed')"""),
                  {"g": G, "g2": G2, "v": V})
    world.commit()
    _note(world, "hold_offer", artist_id=A, gig_id=G)     # live, open gig
    _note(world, "hold_offer", artist_id=A, gig_id=G2)    # completed gig
    world.execute(text("UPDATE notifications SET created_at = '2026-06-29 21:31:50' "
                       "WHERE gig_id = :g2"), {"g2": G2})
    world.commit()
    world.execute(text(stmt))
    world.commit()
    left = [r[0] for r in world.execute(text(
        "SELECT gig_id FROM notifications "
        "WHERE notification_type = 'hold_offer'")).fetchall()]
    assert left == [G], f"expected only the live offer to survive, got {left}"

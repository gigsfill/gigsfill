"""Asking a venue for preferred status: the wait, and the two activity rows.

2026-11-17, from the owner in one message:

  *"Test Artist New, asking for Preferred artists staus for Venue Demo...
  stuck on 'Sending Request' for about 15 seconds before it completed"*

  *"Venue page, in Activity Center, I'm showing two events for same
  action?"* — with both rows offering Approve/Deny.

The journal showed why the first one happened: the two notification emails
were sent **inside the request**, and their log rows landed 21 seconds apart
(17:11:28 and 17:11:49). The artist was watching a spinner for the
platform's SMTP latency, and a venue with several users would have waited a
multiple of it.

The two rows are the venue's notification and the artist's own. They share a
`notification_type` *and* a `venue_id`, and the venue center's filter
excluded artist-side rows by TYPE — so the artist's "Preferred Status
Requested" passed it and was rendered with Approve/Deny. Whoever owns both
sides (the demo venue and a test artist) saw one action as two events, both
offering to approve it.
"""
import os
import pathlib

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from backend.routes import preferred_artists as pa

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class _Tasks:
    """Stands in for FastAPI's BackgroundTasks: records instead of running,
    which is also the point — nothing it holds may be needed by the
    response."""

    def __init__(self):
        self.tasks = []

    def add_task(self, fn, *a, **kw):
        self.tasks.append((fn, a, kw))


class _Req:
    def __init__(self, artist_id):
        self.query_params = {"artist_id": str(artist_id)}


ARTIST_USER = type("U", (), {"id": 820, "is_admin": "false",
                             "email": "pref-ui@example.com"})()


@pytest.fixture
def seeded(db):
    db.execute(text("INSERT OR IGNORE INTO users (id, first_name, last_name, "
                    "email, password_hash, is_admin) VALUES "
                    "(820, 'A', 'Owner', 'pref-ui@example.com', 'x', 'false')"))
    db.execute(text("INSERT OR IGNORE INTO users (id, first_name, last_name, "
                    "email, password_hash, is_admin) VALUES "
                    "(821, 'V', 'Owner', 'pref-venue@example.com', 'x', 'false')"))
    db.execute(text("INSERT OR IGNORE INTO venues (id, user_id, venue_name, "
                    "city, state) VALUES (97, 821, 'Venue Demo', "
                    "'Thousand Oaks', 'CA')"))
    db.execute(text("INSERT OR IGNORE INTO artists (id, user_id, name, city, "
                    "state) VALUES (97, 820, 'Test Artist New', "
                    "'Thousand Oaks', 'CA')"))
    db.commit()
    return db


def _ask(db, note=None):
    bg = _Tasks()
    out = pa.request_preferred_artist(
        venue_id=97, request=_Req(97), background_tasks=bg,
        data={"request_note": note} if note else None,
        user=ARTIST_USER, db=db)
    return out, bg


# ── the wait ──────────────────────────────────────────────────────────────

def test_the_request_does_not_wait_for_any_email(seeded):
    """The fix for "stuck on Sending Request for about 15 seconds". The
    response must be ready with the sends still queued."""
    out, bg = _ask(seeded)
    assert out["success"] is True
    assert out["queued_emails"] is True
    assert len(bg.tasks) == 1, "the sends have to be behind the response"


def test_the_row_is_committed_before_the_emails_are_queued(seeded):
    """The task opens its own session, so it can only see committed rows —
    and it describes a request that must already be durable."""
    src = pathlib.Path(ROOT, "backend/routes/preferred_artists.py").read_text()
    fn = src[src.index("def request_preferred_artist"):]
    fn = fn[:fn.index("# ARTIST → CHECK PREFERRED STATUS")]
    assert fn.index("db.commit()") < fn.index("background_tasks.add_task"), \
        "a backgrounded email must not race the commit of the row it is about"
    assert "SessionLocal as _SL" in fn, "the task needs a fresh session"


def test_the_queued_task_sends_both_sides_and_swallows_failures(seeded,
                                                                monkeypatch):
    """Run the task the endpoint queued, with the mailer intercepted. A
    background task that raises has nobody to tell, so it must log and
    return rather than bubble into the event loop."""
    sent = []

    class _Svc:
        def __init__(self, db):
            pass

        def send_notification_email(self, user_email, user_id,
                                    notification_type, variables, **kw):
            sent.append((user_email, notification_type))
            return True

    import backend.email_service as es
    monkeypatch.setattr(es, "EmailService", _Svc)
    # The task opens its own session (it has to -- the request's is closed by
    # then), and under pytest that is the throwaway database, not the one
    # these fixtures seeded. Recipient resolution has its own coverage; what
    # is being pinned here is that BOTH sides get a send and that a failure
    # cannot escape the task.
    monkeypatch.setattr(pa, "get_all_entity_users", lambda db, kind, eid: (
        [{"user_id": 820, "email": "pref-ui@example.com"}] if kind == "artist"
        else [{"user_id": 821, "email": "pref-venue@example.com"}]))
    out, bg = _ask(seeded)
    fn, a, kw = bg.tasks[0]
    fn(*a, **kw)
    kinds = sorted(k for _, k in sent)
    assert kinds == ["artist_preferred_request", "venue_preferred_request"], sent
    assert {"pref-ui@example.com", "pref-venue@example.com"} == {e for e, _ in sent}

    # And a mailer that explodes must not escape the task.
    class _Boom(_Svc):
        def send_notification_email(self, **kw):
            raise RuntimeError("smtp down")

    monkeypatch.setattr(es, "EmailService", _Boom)
    seeded.execute(text("DELETE FROM preferred_artists WHERE venue_id = 97"))
    seeded.commit()
    out2, bg2 = _ask(seeded)
    fn2, a2, kw2 = bg2.tasks[0]
    fn2(*a2, **kw2)          # must not raise


# ── the two activity rows ─────────────────────────────────────────────────

def test_each_notification_says_which_side_it_belongs_to(seeded):
    """The venue's row and the artist's own share a notification_type AND a
    venue_id, so the only thing that can tell them apart in a filter is the
    entity they belong to."""
    _ask(seeded)
    rows = seeded.execute(
        text("""SELECT user_id, title, entity_type, entity_id, venue_id,
                       artist_id
                  FROM notifications
                 WHERE notification_type = 'preferred_request'
                 ORDER BY id""")
    ).mappings().all()
    assert len(rows) == 2, "one for the venue, one for the artist"
    by_side = {r["entity_type"]: dict(r) for r in rows}
    assert set(by_side) == {"venue", "artist"}, [dict(r) for r in rows]

    assert by_side["venue"]["entity_id"] == 97
    assert by_side["venue"]["user_id"] == 821, "the venue's owner"
    assert by_side["venue"]["title"] == "New Preferred Artist Request"

    assert by_side["artist"]["entity_id"] == 97
    assert by_side["artist"]["user_id"] == 820, "the asking user"
    assert by_side["artist"]["title"] == "Preferred Status Requested"


def test_the_note_the_artist_wrote_reaches_the_venue_row_only(seeded):
    _ask(seeded, note="Hey, I'd love to play there!!!")
    rows = {r["entity_type"]: r["message"] for r in seeded.execute(
        text("""SELECT entity_type, message FROM notifications
                 WHERE notification_type = 'preferred_request'""")
    ).mappings().all()}
    assert "love to play there" in rows["venue"], (
        "a venue deciding on a cold request needs the artist's case")
    assert "love to play there" not in rows["artist"]


def test_a_second_request_is_still_refused(seeded):
    _ask(seeded)
    with pytest.raises(HTTPException) as e:
        _ask(seeded)
    assert e.value.status_code == 400
    assert "already exists" in str(e.value.detail)


def test_the_request_row_lands_pending(seeded):
    _ask(seeded)
    assert seeded.execute(
        text("SELECT status FROM preferred_artists WHERE venue_id = 97 "
             "AND artist_id = 97")).scalar() == "pending"


# ── the two surfaces it shows up on ───────────────────────────────────────

def test_the_activity_filters_use_the_entity_and_keep_the_fallback():
    """The fallback this guards is real: a row written before `entity_type`
    existed carries neither column and must still be shown.

    It used to be pinned as the one literal line
    `if (!n.entity_type || !n.entity_id) return false;`, which broke on
    2026-11-28 when the guard was split in two so that `both` and `admin`
    could be let through between the halves. The behavior was intact; only
    the spelling moved. So assert the two conditions, not the sentence --
    a literal pin on an implementation detail reports a fix as a
    regression, and the same thing happened to `test_review_gate.py` the
    same day.
    """
    js = pathlib.Path(ROOT, "app/static/js/activity-center.js").read_text()
    assert "const _wrongSide = (n) => {" in js
    block = js[js.index("const _wrongSide"):]
    block = block[:block.index("};")]
    assert "if (!n.entity_type) return false" in block, (
        "rows written before entity_type must keep working")
    assert "if (!n.entity_id) return false" in block, (
        "a row with a side but no id -- an admin alert -- must keep working")
    # Both sides apply it, and neither applies it to user-level rows.
    assert js.count("(isUserLevelNotification || !_wrongSide(n))") == 2


def test_a_pending_venue_is_listed_on_the_artists_venues_tab():
    js = pathlib.Path(ROOT, "app/static/js/my-venues-redesign.js").read_text()
    # The SET, not the literal -- the twin of the repoint made to the
    # `my-artists.js` check the same day. `invited` joined this default
    # on 2026-12-02 and the exact string stopped matching, so the test
    # failed against correct code. What matters is that `pending` is on.
    import re as _re2
    _m2 = _re2.search(r"activeFilters\s*=\s*new Set\(\[([^\]]*)\]\)", js)
    assert _m2, "the default filter set is gone"
    _d2 = {t.strip().strip("'\"") for t in _m2.group(1).split(",") if t.strip()}
    assert {"preferred", "pending"} <= _d2, _d2
    assert True, (
        "a venue you have asked is a venue you are waiting on")
    assert "stats.pending > 0 ?" in js, "and there is a bubble to filter by"
    assert ">Preferred Pending<" in js
    assert ">Pending<" not in js, '"Pending" alone reads as a pending gig'


def test_the_venues_my_artists_tab_lists_pending_requests():
    """2026-11-17, the owner: "My Artists tab, we should add another option to
    the left of 'preferred Status Denied' button, add 'Preferred Status
    Pending', and list all artists that the venue hasn't approved or denied
    yet." The count and the filter both already existed; no bubble turned it
    on, so the artists waiting on a decision were reachable from nowhere."""
    js = pathlib.Path(ROOT, "app/static/js/my-artists.js").read_text()
    # The SET, not the exact literal: `invited` joined the default on
    # 2026-12-02 and this assertion pinned the old string, so it failed
    # against correct code -- the same shape as the checks that pinned
    # `date('now')` and the fixed sub-tab offsets. What matters is that
    # `pending` is ON by default, which is what the owner asked for.
    import re as _re
    _m = _re.search(r"activeFilters\s*=\s*new Set\(\[([^\]]*)\]\)", js)
    assert _m, "the default filter set is gone"
    _defaults = {t.strip().strip("'\"") for t in _m.group(1).split(",") if t.strip()}
    assert "pending" in _defaults, _defaults
    assert "preferred" in _defaults, _defaults
    assert "Preferred Status Pending" in js
    assert "stats.pending > 0 ?" in js
    # To the LEFT of Denied, as asked -- compared on the CODE, with
    # comments stripped. On 2026-12-02 a comment explaining why the
    # Denied bubble was gated quoted the owner's own words, "0 Preferred
    # Status Denied", and this `index()` found the COMMENT first and
    # reported a reordering that had not happened. Comments are not code
    # (CLAUDE.md), and an ordering assertion is the one shape where a
    # comment quoting the thing it explains is guaranteed to lie.
    import re as _re3
    _bare = _re3.sub(r"<!--[\s\S]*?-->", "", js)
    _bare = _re3.sub(r"/\*[\s\S]*?\*/", "", _bare)
    _bare = _re3.sub(r"(^|[^:])//[^\n]*", r"\1", _bare)
    assert _bare.index("Preferred Status Pending") < _bare.index("Preferred Status Denied")
    assert "this.activeFilters.has('pending') && artist.preferred_status === 'pending'" in js


def test_the_backend_already_returns_a_pending_venue_with_no_gigs():
    """The row was never missing — `get_artist_venues` adds a venue that has
    a preferred row and no gigs. Only the UI dropped it."""
    src = pathlib.Path(ROOT, "backend/routes/artists.py").read_text()
    fn = src[src.index("def get_artist_venues"):]
    fn = fn[:fn.index("# Fetch avg_rating")]
    assert "# Venue with preferred status but no gigs yet" in fn
    assert "venue_dict[vid]['preferred_status'] = pref['status']" in fn


# ── the doubled event, reported twice ─────────────────────────────────────

def test_old_notifications_get_a_side_too():
    """Stamping `entity_type` on new rows fixed only new rows.

    2026-11-17, the owner, after the stamping was already live: *"why does
    venue demo have two preferred requested?"* — the two rows being looked at
    were written minutes before it and carried NULL, so they fell through to
    the legacy heuristics, where the venue filter checked the TYPE while its
    own comment said TITLE. Both rows share the type.

    So: a one-time backfill in `setup_database`, keyed on the title (the only
    thing that separates them in old data) and idempotent on
    `entity_type IS NULL`.
    """
    src = pathlib.Path(ROOT, "backend/db.py").read_text()
    assert "preferred_request side backfill skipped" in src, (
        "the backfill must be in setup_database, not a one-off script")
    block = src[src.index("One-time backfill: which SIDE"):]
    block = block[:block.index("# Pre-booking messages")]
    assert "entity_type = 'venue', entity_id = venue_id" in block
    assert "entity_type = 'artist', entity_id = artist_id" in block
    assert block.count("AND entity_type IS NULL") == 2, "must be idempotent"
    assert "title = 'New Preferred Artist Request'" in block
    assert "title = 'Preferred Status Requested'" in block
    # The titles are literals in the endpoint; if either is ever reworded the
    # backfill silently stops matching, so pin them together.
    pa = pathlib.Path(ROOT, "backend/routes/preferred_artists.py").read_text()
    assert '"title": "New Preferred Artist Request"' in pa
    assert '"title": "Preferred Status Requested"' in pa


def test_the_venue_filter_now_checks_the_title_as_its_comment_promised():
    js = pathlib.Path(ROOT, "app/static/js/activity-center.js").read_text()
    venue = js[js.index("} else if (this.entityType === 'venue') {"):]
    venue = venue[:venue.index("return shouldShow;")]
    assert "n.notification_type === 'preferred_request' &&" in venue
    assert "n.title === 'Preferred Status Requested'" in venue


# ── a decided request leaves no live buttons, on either side ──────────────
#
# 2026-11-30. The cleanup beside the decision was scoped to
# `user_id = :artist_user_id` -- one user, on the side that does not hold
# the buttons. The venue team's copy of the request is
# `notification_type='preferred_request'` too, and `activity-center.js`
# draws APPROVE and DENY on it, so every venue user kept an actionable
# pair for a decision already made. The artist's copy survived for anyone
# on the act who was not its owner, which the same day's fan-out of that
# row made reachable.
#
# Behavioral, not a source sweep: the defect was in a WHERE clause, and
# `tests/test_a_green_suite...` aside, a source test for "the clause is
# wide enough" is the shape that looks like coverage and proves nothing.

VENUE_USER = type("U", (), {"id": 821, "is_admin": "false",
                            "email": "pref-venue@example.com"})()

# Approve/deny/revoke are rate-limited, and slowapi insists on a real
# starlette Request -- with a fresh client IP per call, or the second
# test in a run is refused by the limiter rather than by the code under
# test. Same stub as `tests/test_preferred_emails_actually_send.py`.
import itertools as _it

from starlette.requests import Request as _StarReq

_ips = _it.count(1)


def _real_req():
    n = next(_ips)
    return _StarReq({"type": "http", "http_version": "1.1", "method": "PUT",
                     "path": "/x", "raw_path": b"/x", "query_string": b"",
                     "root_path": "", "scheme": "http",
                     "headers": [(b"host", b"testserver")],
                     "client": (f"10.45.{n // 256 % 256}.{n % 256}", 1234),
                     "server": ("testserver", 80), "app": None})


@pytest.fixture
def two_up(seeded, monkeypatch):
    """The act and the venue each with a second person on them, and the
    mailer intercepted -- an approval mails both sides."""
    db = seeded
    db.execute(text("INSERT OR IGNORE INTO users (id, first_name, last_name, "
                    "email, password_hash, is_admin) VALUES "
                    "(822, 'V', 'Manager', 'pref-vmgr@example.com', 'x', 'false')"))
    db.execute(text("INSERT OR IGNORE INTO users (id, first_name, last_name, "
                    "email, password_hash, is_admin) VALUES "
                    "(823, 'A', 'Bandmate', 'pref-mate@example.com', 'x', 'false')"))
    for etype, eid, uid in (("venue", 97, 822), ("artist", 97, 823)):
        db.execute(text("INSERT OR IGNORE INTO entity_users "
                        "(entity_type, entity_id, user_id, role) VALUES "
                        "(:t, :e, :u, 'member')"),
                   {"t": etype, "e": eid, "u": uid})
    db.commit()

    class _Svc:
        def __init__(self, _db):
            pass

        def send_notification_email(self, **kw):
            return True

    import backend.email_service as es
    monkeypatch.setattr(es, "EmailService", _Svc)
    return db


def _rows(db, ntype):
    return db.execute(
        text("SELECT user_id, title, message, entity_type, entity_id "
             "FROM notifications WHERE notification_type = :t "
             "AND artist_id = 97 AND venue_id = 97 ORDER BY user_id"),
        {"t": ntype}).mappings().all()


def test_the_request_reaches_both_teams(two_up):
    _ask(two_up)
    rows = _rows(two_up, "preferred_request")
    by_user = {r["user_id"]: r for r in rows}
    assert set(by_user) == {820, 821, 822, 823}, sorted(by_user)
    # The venue side holds the buttons; the act side holds a receipt and,
    # for everyone else on the act, the same news in the third person.
    assert by_user[821]["entity_type"] == "venue"
    assert by_user[822]["entity_type"] == "venue"
    assert by_user[820]["message"].startswith("You requested")
    assert by_user[823]["message"].startswith("Test Artist New requested"), \
        by_user[823]["message"]
    assert "You requested" not in by_user[823]["message"], \
        "a bandmate is told they did something they did not"


def test_approving_clears_the_pending_rows_on_BOTH_sides(two_up):
    _ask(two_up)
    assert len(_rows(two_up, "preferred_request")) == 4
    pid = two_up.execute(
        text("SELECT id FROM preferred_artists WHERE venue_id = 97 "
             "AND artist_id = 97")).scalar()

    pa.approve_preferred_artist(id=pid, request=_real_req(), data=None,
                               user=VENUE_USER, db=two_up)

    assert _rows(two_up, "preferred_request") == [], (
        "a decided request still shows as pending somewhere -- on the "
        "venue side that is a live Approve/Deny pair")


def test_approving_tells_every_person_on_each_side_once(two_up):
    _ask(two_up)
    pid = two_up.execute(
        text("SELECT id FROM preferred_artists WHERE venue_id = 97 "
             "AND artist_id = 97")).scalar()
    pa.approve_preferred_artist(id=pid, request=_real_req(), data=None,
                               user=VENUE_USER, db=two_up)

    rows = _rows(two_up, "preferred_approved")
    by_user = {r["user_id"]: r for r in rows}
    assert set(by_user) == {820, 821, 822, 823}, sorted(by_user)
    assert len(rows) == 4, "somebody was told twice"

    # Each row is stamped with the side it is written for, which is what
    # keeps it off the other party's page for a user who owns both.
    assert by_user[820]["entity_type"] == "artist"
    assert by_user[823]["entity_type"] == "artist"
    assert by_user[821]["entity_type"] == "venue"
    assert by_user[822]["entity_type"] == "venue"

    # The receipt is for whoever pressed it; everyone else on the venue
    # reads it in the third person.
    assert by_user[821]["message"].startswith("You approved"), \
        by_user[821]["message"]
    assert not by_user[822]["message"].startswith("You approved"), \
        "a venue manager who did not press it is told they did"
    assert "was approved" in by_user[822]["message"], by_user[822]["message"]

    # And the act's own copy is the news, in second person, to all of it.
    for uid in (820, 823):
        assert "has approved you" in by_user[uid]["message"], \
            by_user[uid]["message"]

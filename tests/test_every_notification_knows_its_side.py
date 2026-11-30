"""An Activity Center row says whose side it is written for.

2026-11-28, the owner, reading the ACT's revoked-offer line in the
VENUE's Activity Center:

    The Aztec Shawnee Theater has withdrawn the offer for Tuesday,
    December 1, 2026. The date is no longer held for you. The Aztec
    Shawnee Theater are still on their list as available for it...

    "make sure all activity center messages are appropriate for venue or
    artist pages"

The stored sentence was correct -- *"**You** are still on their list as
available for it"* -- and it was the artist's. Read by the venue that
withdrew the offer, "you" and "their" swap places and it becomes a
statement about the wrong party. Notifications are keyed on `user_id`,
and one account can own a venue AND an act (every demo does), so both
pages showed both sides' rows.

Not a wording bug, then: in-app copy is written in the second person, so
every such row only reads correctly to ONE audience, and the row has to
say which. `activity-center.js` has filtered on `entity_type`/`entity_id`
since 2026-11-17 -- when this exact bug was found and fixed for ONE
feature, `preferred_artists`, through its own raw INSERTs. The shared
`create_notification` took no such argument, so all 39 other rows were
unstamped, and an unstamped row is deliberately not filtered.

What is pinned here is the thing that cannot be re-checked by hand: that
EVERY call site declares an audience. The copy itself is reviewed by a
person; the declaration is reviewed by this file.
"""
import ast
import io
import pathlib
import re

import pytest
from sqlalchemy import text

from backend.services.notification_service import (create_notification,
                                                   notify_artist_team,
                                                   notify_venue_team)

ROOT = pathlib.Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"

#: What a SENDER may write. 'artist' and 'venue' are filtered to their own
#: page; 'admin' is an operator alert and never filtered.
VALID = {"artist", "venue", "admin"}

#: Accepted by `_wrongSide` but written by nothing, so it stays out of
#: VALID above. 'both' was `notify_gig_booked`'s merged row for one human
#: owning the venue and the act, removed 2026-11-30: a merged row carries
#: ONE side's second person, which is the fault this column exists to end.
#: The renderer still passes it, for rows already in a database.
TOLERATED_BY_THE_RENDERER = {"both"}


#: A notification whose audience is neither side of a booking, and so
#: must not be filtered to one. The affiliate program's rows go to an
#: affiliate's own account; `_wrongSide` lets an unstamped row through,
#: which is the behavior those need. Stamping one 'venue' or 'artist'
#: would hide it, and inventing a fourth value would hide it from BOTH
#: pages, since the renderer only knows three.
NO_SIDE = {"affiliate_link_removed"}


def _calls():
    """Every `create_notification(...)` call in the backend, with text.

    **Aliased imports count.** This matched the literal name only, and
    eleven call sites import the helper as `_cn` / `_cnw` / `_cnd` -- the
    payout scheduler's eight, the affiliate cleanup, and the chargeback
    webhook's pair. `_cn(` is not the string `create_notification(`, so
    the audience column was added everywhere the sweep could see and
    nowhere it could not: nine unstamped money-path rows, each shown on
    both pages, reported as full coverage. Found and fixed 2026-11-30.
    """
    out = []
    for p in sorted(BACKEND.rglob("*.py")):
        src = io.open(p, encoding="utf-8").read()
        names = {"create_notification"} | set(
            re.findall(r"import create_notification as (\w+)", src))
        for name in sorted(names):
            for m in re.finditer(r"\b" + name + r"\(", src):
                if src[:m.start()].rstrip().endswith("def"):
                    continue
                i = src.index("(", m.start())
                d = 0
                for j in range(i, len(src)):
                    if src[j] == "(":
                        d += 1
                    elif src[j] == ")":
                        d -= 1
                        if d == 0:
                            break
                call = src[m.start():j + 1]
                if any(f'"{t}"' in call or f"'{t}'" in call for t in NO_SIDE):
                    continue
                out.append((str(p.relative_to(ROOT)),
                            src[:m.start()].count("\n") + 1, call))
    return out


def test_an_aliased_import_is_still_a_call_site():
    """The guard on the line above, which is the whole reason nine rows
    went unstamped for two days: a sweep that reads the helper's NAME
    stops working the moment somebody writes `as _cn`."""
    seen = set()
    for p in sorted(BACKEND.rglob("*.py")):
        src = io.open(p, encoding="utf-8").read()
        seen |= set(re.findall(r"import create_notification as (\w+)", src))
    if not seen:
        pytest.skip("no aliased imports left to prove the point against")
    found = {f for f, l, t in _calls()
             for a in seen if re.search(r"\b" + a + r"\(", t)}
    assert found, (
        "aliases %s are imported somewhere and this sweep sees none of "
        "their calls" % sorted(seen))


def test_there_are_call_sites_to_check():
    """The guard below passes trivially against an empty list, which is
    the shape of a check that silently stopped looking."""
    calls = _calls()
    assert len(calls) >= 30, len(calls)


def test_every_call_site_declares_its_audience():
    """A row with no `entity_type` is shown on BOTH pages, so an omission
    here is not a missing nicety -- it is the bug, restored."""
    missing = [f"{f}:{l}" for f, l, t in _calls() if "entity_type" not in t]
    assert not missing, (
        "these write an Activity Center row without saying whose side it "
        "is for; pass entity_type=, or call notify_artist_team / "
        "notify_venue_team: " + ", ".join(missing))


def test_no_call_site_invents_an_audience():
    """Only four values mean anything to the renderer. A typo would read
    as 'neither page', which is worse than unstamped: the row would be
    filtered off both."""
    bad = []
    for f, l, t in _calls():
        for m in re.finditer(r"""entity_type\s*=\s*["']([a-z]+)["']""", t):
            if m.group(1) not in VALID:
                bad.append(f"{f}:{l} -> {m.group(1)!r}")
    assert not bad, bad


def test_the_two_team_helpers_stamp_their_own_side():
    """Fourteen venue call sites and twenty artist ones go through these,
    which is why they stamp here rather than at each caller."""
    src = io.open(BACKEND / "services/notification_service.py",
                  encoding="utf-8").read()
    for fn, want in (("notify_venue_team", '"venue"'),
                     ("notify_artist_team", '"artist"')):
        i = src.index(f"def {fn}(")
        nxt = src.find("\ndef ", i + 1)
        body = src[i:nxt if nxt > 0 else len(src)]
        assert f"entity_type={want}" in body, fn


# ── it actually lands on the row ─────────────────────────────────────────

@pytest.fixture
def pair(db):
    """One user owning a venue AND an act -- the only configuration in
    which this bug is visible, and the one every demo account is in."""
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password_hash)
        VALUES (900, 'Owns', 'Both', 'both900@t.test', 'h')"""))
    db.execute(text("""
        INSERT INTO venues (id, user_id, venue_name, city, state, timezone)
        VALUES (900, 900, 'Both Room', 'Shawnee', 'OK', 'America/Chicago')"""))
    db.execute(text("""
        INSERT INTO artists (id, user_id, name, city, state, artist_type)
        VALUES (910, 900, 'Both Act', 'Shawnee', 'OK', 'Live Band')"""))
    db.commit()
    return {"user": 900, "venue": 900, "artist": 910}


def _rows(db, user_id=900):
    return db.execute(
        text("""SELECT notification_type, entity_type, entity_id, message
                  FROM notifications WHERE user_id = :u ORDER BY id"""),
        {"u": user_id}).mappings().all()


def test_the_artist_helper_writes_an_artist_row(db, pair):
    notify_artist_team(db, pair["artist"], "offer_revoked", "T",
                       "The date is no longer held for you.",
                       venue_id=pair["venue"])
    db.commit()
    r = _rows(db)[0]
    assert r["entity_type"] == "artist", dict(r)
    assert r["entity_id"] == pair["artist"], dict(r)


def test_the_context_venue_survives_the_stamp(db, pair):
    """The venue is still attached as CONTEXT -- the Activity Center
    hyperlinks its name off `venue_id` -- which is precisely why the
    context ids could never double as the audience. This row carries
    both, and only `entity_type` says who it is for."""
    notify_artist_team(db, pair["artist"], "offer_revoked", "T", "body",
                       venue_id=pair["venue"])
    db.commit()
    r = db.execute(text("""SELECT venue_id, artist_id, entity_type
                             FROM notifications WHERE user_id = 900"""),
                   ).mappings().first()
    assert r["venue_id"] == pair["venue"] and r["artist_id"] == pair["artist"]
    assert r["entity_type"] == "artist"


def test_the_venue_helper_writes_a_venue_row(db, pair):
    notify_venue_team(db, pair["venue"], "hold_update", "T",
                      "They are still on your list for that date.")
    db.commit()
    r = _rows(db)[0]
    assert r["entity_type"] == "venue", dict(r)
    assert r["entity_id"] == pair["venue"], dict(r)


def test_the_two_sides_of_one_event_are_told_apart(db, pair):
    """The revoke writes to both sides, and before this the owner of both
    saw each page render the other's sentence."""
    notify_artist_team(db, pair["artist"], "offer_revoked", "T",
                       "The date is no longer held for you.",
                       venue_id=pair["venue"])
    notify_venue_team(db, pair["venue"], "offer_revoked", "T",
                      "They are still on your list for that date.",
                      artist_id=pair["artist"])
    db.commit()
    sides = {r["entity_type"]: r["message"] for r in _rows(db)}
    assert set(sides) == {"artist", "venue"}, sides
    assert "held for you" in sides["artist"]
    assert "your list" in sides["venue"]


def test_an_admin_alert_carries_no_entity_id(db, pair):
    """`_wrongSide` lets a row with no `entity_id` through, so an operator
    alert reaches the admin on whichever page they are on. Pinned because
    stamping one with an id would hide it from the other page."""
    create_notification(db, pair["user"], "admin_zero_pay_booking",
                        "T", "body", entity_type="admin")
    db.commit()
    r = _rows(db)[0]
    assert r["entity_type"] == "admin" and r["entity_id"] is None, dict(r)


# ── the renderer's half of the contract ─────────────────────────────────

def test_the_side_filter_never_drops_admin_unstamped_or_legacy_both():
    """'admin' is an operator alert and must reach the admin on whichever
    page they are on. An unstamped row is from before any of this existed.
    'both' is no longer written by anything, but rows carrying it are
    sitting in databases and must keep rendering."""
    js = io.open(ROOT / "app/static/js/activity-center.js",
                 encoding="utf-8").read()
    i = js.index("const _wrongSide")
    block = js[i:js.index("};", i)]
    assert "'admin'" in block, "an operator alert would be filtered off both pages"
    assert "'both'" in block, "rows already written with 'both' would vanish"
    assert "if (!n.entity_type) return false" in block, (
        "rows written before any of this existed must still pass")


def test_no_sender_writes_the_merged_audience():
    """The companion to the line above: the renderer tolerates 'both',
    and nothing may produce it. A merged row cannot be framed for the
    page it lands on -- see `notify_gig_booked`."""
    offenders = [f"{f}:{l}" for f, l, t in _calls()
                 if any(v in t for v in ('entity_type="both"',
                                         "entity_type='both'"))]
    assert not offenders, (
        "these merge two audiences into one row, which can only read "
        "correctly on one of the two pages: " + ", ".join(offenders))


def _code_only(src_: str) -> str:
    """Blank every docstring and `#` comment, preserving offsets.

    A module's prose mentions the SQL it writes -- this very file's
    sibling in `services/` opens with *"Replaces 16+ copy-pasted INSERT
    INTO notifications blocks"* -- and a source scan that counts prose as
    code reports a bug in a sentence. That has bitten twice already
    (`date('now')`, both times), so the stripping is done the only way
    that holds: `ast` for docstrings, since no regex tight enough to
    match the statement fails to match the sentence about it.
    """
    out = list(src_)
    try:
        tree = ast.parse(src_)
    except SyntaxError:
        return src_
    lines = [0]
    for line in src_.splitlines(keepends=True):
        lines.append(lines[-1] + len(line))

    def off(lineno, col):
        return lines[lineno - 1] + col

    # Blank only a string standing alone as a statement, which is exactly
    # what a docstring is -- an SQL string is an argument, never an `Expr`.
    for node in ast.walk(tree):
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) \
                and isinstance(node.value.value, str):
            n = node.value
            a, b = off(n.lineno, n.col_offset), off(n.end_lineno, n.end_col_offset)
            for k in range(a, b):
                if out[k] != "\n":
                    out[k] = " "
    res = "".join(out)
    return re.sub(r"(?m)#[^\n]*", lambda m: " " * len(m.group(0)), res)


def test_the_prose_stripper_keeps_the_sql_it_is_looking_for():
    """A stripper that blanked too much would make the sweep below pass
    against nothing -- the shape of a check that stopped looking."""
    sample = ('"""A docstring with INSERT INTO notifications in it."""\n'
              'x = text("INSERT INTO notifications (user_id, entity_type)")\n'
              '# a comment with INSERT INTO notifications\n')
    stripped = _code_only(sample)
    assert stripped.count("INSERT INTO notifications") == 1, stripped
    assert len(stripped) == len(sample)


def test_every_raw_insert_names_an_audience_too():
    """`create_notification` is not the only door. Seventeen rows were
    written with hand-rolled SQL that simply had no `entity_type` column
    -- ten payment rows in stripe_connect, the contract status pairs, the
    preferred approve/deny -- and an unstamped row is deliberately NOT
    filtered, so every one of them showed on both pages. Checked on the
    COLUMN LIST, because a value bound to a column the INSERT never names
    is the silent half of this bug."""
    missing = []
    for p in sorted(BACKEND.rglob("*.py")):
        src_ = _code_only(io.open(p, encoding="utf-8").read())
        for m in re.finditer(r"INSERT INTO notifications", src_):
            i = src_.index("(", m.end())
            d = 0
            for j in range(i, len(src_)):
                if src_[j] == "(":
                    d += 1
                elif src_[j] == ")":
                    d -= 1
                    if d == 0:
                        break
            if "entity_type" not in src_[i + 1:j]:
                missing.append(f"{p.relative_to(ROOT)}:"
                               f"{src_[:m.start()].count(chr(10)) + 1}")
    assert not missing, (
        "these INSERT an Activity Center row with no audience column: "
        + ", ".join(missing))


def test_the_cache_buster_moved_with_the_filter():
    """The fix is inert until every page's `?v=` moves, and this script
    loads on two of them."""
    seen = set()
    for page in ("app/artist-book-gigs.html", "app/venue-create-gigs.html"):
        html = io.open(ROOT / page, encoding="utf-8").read()
        m = re.search(r"activity-center\.js\?v=(\d+)", html)
        assert m, page
        seen.add(m.group(1))
    assert len(seen) == 1, f"the two pages disagree on the version: {seen}"
    assert int(seen.pop()) >= 112


# ── and every file still parses, since the stamps were applied in bulk ──

def test_every_touched_module_still_parses():
    """The stamping pass edited twelve files by offset. A syntax error in
    one would be caught at import, but only for the modules a test happens
    to import -- so check them all."""
    for p in sorted(BACKEND.rglob("*.py")):
        ast.parse(io.open(p, encoding="utf-8").read(), filename=str(p))


# ── the merged row: one event, one row PER PAGE ─────────────────────────

def test_a_booking_writes_one_framed_row_for_each_side(db, pair):
    """User 900 owns venue 900 AND act 910, so before 2026-11-30 this
    booking produced a SINGLE row -- the venue's sentence, *"Your artist
    Both Act booked your venue Both Room"*, stamped `entity_type='artist'`.
    That put the venue's wording on the artist's page and dropped the
    booking from the venue's page altogether.

    Two rows now, one per page, each in its own side's voice. That is the
    same "one event, once" the merge was reaching for: each page filters
    to its own side, and each page's unread count is computed from its
    own filtered list.
    """
    from backend.services.notification_service import notify_gig_booked
    notify_gig_booked(db, {"venue_name": "Both Room", "artist_name": "Both Act",
                           "date": "2026-12-05", "start_time": "20:00"},
                      7001, pair["venue"], pair["artist"])
    db.commit()
    rows = [r for r in _rows(db) if r["notification_type"] == "gig_booked"]
    sides = {r["entity_type"]: r["message"] for r in rows}
    assert len(rows) == 2, rows
    assert set(sides) == {"artist", "venue"}, sides
    # the act's row names the act and the room it is playing
    assert "Both Act booked a gig at Both Room" in sides["artist"], sides
    # the venue's row is about its own gig, and says so
    assert "booked your gig" in sides["venue"], sides
    # neither row is addressed to the other party
    assert "your venue" not in sides["artist"], sides
    assert "your gig" not in sides["artist"], sides
    assert "booked a gig at" not in sides["venue"], sides


def test_each_booking_row_is_stamped_with_its_own_entity(db, pair):
    """The sentence and the stamp have to agree, or the fix routes the
    wrong wording to the right page."""
    from backend.services.notification_service import notify_gig_booked
    notify_gig_booked(db, {"venue_name": "Both Room", "artist_name": "Both Act",
                           "date": "2026-12-05", "start_time": "20:00"},
                      7002, pair["venue"], pair["artist"])
    db.commit()
    got = {r["entity_type"]: r["entity_id"]
           for r in _rows(db) if r["notification_type"] == "gig_booked"}
    assert got == {"artist": pair["artist"], "venue": pair["venue"]}, got


@pytest.mark.parametrize("by,artist_says,venue_says", [
    ("venue", "cancelled by the venue", "has cancelled the Gig"),
    ("artist", "You cancelled your gig", "cancelled gig at"),
])
def test_a_cancellation_tells_each_side_who_cancelled(db, pair, by,
                                                      artist_says, venue_says):
    """The merged cancellation row was worse than mis-framed: it read
    *"{artist} cancelled gig at {venue}"* whichever side had cancelled,
    so a venue that cancelled its own gig was told its ACT had walked
    away. Each side now gets the sentence written for it, and
    `cancelled_by` decides what that sentence says."""
    from backend.services.notification_service import notify_gig_cancelled
    notify_gig_cancelled(db, {"venue_name": "Both Room",
                              "artist_name": "Both Act",
                              "date": "2026-12-05"},
                         7003, pair["venue"], pair["artist"], cancelled_by=by)
    db.commit()
    rows = [r for r in _rows(db) if r["notification_type"] == "gig_cancelled"]
    sides = {r["entity_type"]: r["message"] for r in rows}
    assert len(rows) == 2 and set(sides) == {"artist", "venue"}, rows
    assert artist_says in sides["artist"], sides
    assert venue_says in sides["venue"], sides


def test_a_venue_cancellation_never_blames_the_act(db, pair):
    """The exact sentence the merge produced, pinned as forbidden."""
    from backend.services.notification_service import notify_gig_cancelled
    notify_gig_cancelled(db, {"venue_name": "Both Room",
                              "artist_name": "Both Act",
                              "date": "2026-12-05"},
                         7004, pair["venue"], pair["artist"],
                         cancelled_by="venue")
    db.commit()
    for r in _rows(db):
        assert "Both Act cancelled" not in r["message"], (
            "the venue cancelled; this tells the owner the act did: "
            + r["message"])


def _nested_def(src_: str, name: str) -> str:
    """One `def name(` and its body, sliced by INDENTATION rather than to
    the next `def` -- a def-to-def slice swallows whatever follows the
    body, and a fixed window truncates it (see the `slice to braces`
    rule in CLAUDE.md)."""
    i = src_.index("def " + name + "(")
    head = src_.rfind("\n", 0, i) + 1
    indent = i - head
    lines = src_[head:].splitlines(keepends=True)
    out = [lines[0]]
    for ln in lines[1:]:
        if ln.strip() and (len(ln) - len(ln.lstrip())) <= indent:
            break
        out.append(ln)
    return "".join(out)


def test_the_contract_rows_do_not_suppress_one_side(db):
    """`routes/contracts.py` writes a pair of rows per contract state --
    *"Download, sign, and upload ... within 24 hours"* against
    *"Awaiting their signed contract"* -- and `_ins_artist` used to SKIP
    any user who was also on the venue, so a human owning both got the
    venue's row only. The two closures must be symmetric: each writes to
    its own side's users, unconditionally, and stamps its own side.

    Pinned on the shape, not on the old line: a membership guard inside
    either body is the bug whatever the set is called."""
    src_ = _code_only(io.open(BACKEND / "routes/contracts.py",
                              encoding="utf-8").read())
    for name, want in (("_ins_venue", '"venue"'), ("_ins_artist", '"artist"')):
        body = _nested_def(src_, name)
        assert f'"etype": {want}' in body, (name, body)
        assert "continue" not in body, (
            f"{name} drops a row for someone who is also on the other "
            f"side; that person then reads the other side's sentence")

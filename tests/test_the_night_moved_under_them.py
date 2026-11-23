"""A night changed under the acts who had said they could play it.

2026-11-23, from the end-to-end audit of the hand-booking feature. An act
marks itself available, the venue then edits that night, and the
availability row survives pointing at something the act never agreed to.
The owner's answer: *"yes, notify artists that date has changed ask them
if still available."*

One correction, which is why this file watches times and not dates: **no
endpoint in the codebase writes `gigs.date`**. `update_gig` accepts a
`date` in its payload and ignores it, which is why the audit probe had to
change it with raw SQL to see the problem. What a venue really moves is
the TIMES -- and four endpoints move them, which is the thing a per-case
test would not have noticed.

What this deliberately does NOT assert is that the availability row is
withdrawn. It is not, and the reason is load-bearing: Finalize sends an
OFFER the act has to accept, carrying the night's current time, so the
act's consent is taken again against the new shape. The gap was never
that an act could be booked without agreeing; it was that it was never
told.
"""
import re
import types

import pytest
from sqlalchemy import text

from backend.services import venue_lineup as vl


# ── the world: the same hand-booking venue the rest of the feature uses ──

@pytest.fixture
def night(db):
    """A `venue_books` venue, one two-slot night, three acts who said yes."""
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password_hash) VALUES
            (400, 'Az', 'Owner', 'az@t.test', 'h'),
            (401, 'Head', 'Liner', 'head@t.test', 'h'),
            (402, 'Op', 'Ener',   'open@t.test', 'h'),
            (403, 'Dee', 'Jay',   'dj@t.test', 'h')"""))
    db.execute(text("""
        INSERT INTO venues (id, user_id, venue_name, city, state,
                            booking_mode, timezone)
        VALUES (400, 400, 'Roster Room', 'Shawnee', 'OK',
                'venue_books', 'America/Chicago')"""))
    db.execute(text("""
        INSERT INTO artists (id, user_id, name, city, state, artist_type,
                             band_formats, styles) VALUES
            (410, 401, 'Headline Act', 'Shawnee', 'OK', 'Live Band',
             'Full Band', 'Rock'),
            (411, 402, 'Opening Act',  'Shawnee', 'OK', 'Live Band',
             'Duo,Trio', 'Rock'),
            (412, 403, 'DJ Nobody',    'Shawnee', 'OK', 'DJ', NULL, NULL)"""))
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, artist_type, is_multi_slot, is_draft, title)
        VALUES (400, 400, '2099-06-01', '20:00', '23:00', 400, 'open',
                'Live Band', 1, 0, 'Saturday Night')"""))
    db.execute(text("""
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               pay, status, artist_type, band_formats, styles)
        VALUES
            (450, 400, 1, '20:00', '21:00', 150, 'open', 'Live Band',
             'Duo,Trio', 'Rock'),
            (451, 400, 2, '21:30', '23:00', 400, 'open', 'Live Band',
             'Full Band', 'Rock')"""))
    db.execute(text("""
        INSERT INTO gig_waitlist (id, gig_id, artist_id, source, position)
        VALUES
            (460, 400, 410, 'availability', 0),
            (461, 400, 411, 'availability', 0),
            (462, 400, 412, 'availability', 0)"""))
    db.commit()
    return {"venue": 400, "gig": 400, "head": 410, "open": 411, "dj": 412,
            "slot_open": 450, "slot_head": 451}


@pytest.fixture
def no_transport(monkeypatch):
    """Capture the dispatch instead of mailing.

    Patched at `gig_hold._dispatch_template`, which is where the sender
    imports it from, so the assertion is about the real call and not a
    seam built for the test.
    """
    calls = []
    import backend.services.gig_hold as gh
    monkeypatch.setattr(
        gh, "_dispatch_template",
        lambda db, to_email, template_key, vars: calls.append(
            {"to": to_email, "key": template_key, "vars": vars}))
    return calls


def _retime(db, gig_id, start, end, slots=None):
    """Move the night, the way an editor endpoint does: snapshot, write,
    notify. The endpoints' own wiring is asserted separately below."""
    before = vl.edit_snapshot(db, gig_id)
    db.execute(text("UPDATE gigs SET start_time = :s, end_time = :e "
                    "WHERE id = :g"),
               {"s": start, "e": end, "g": gig_id})
    for sid, (s, e) in (slots or {}).items():
        db.execute(text("UPDATE gig_slots SET start_time = :s, end_time = :e "
                        "WHERE id = :i"), {"s": s, "e": e, "i": sid})
    db.commit()
    return vl.notify_availability_of_edit(db, gig_id, before)


# ── the thing the owner asked for ────────────────────────────────────────

def test_everyone_who_said_yes_is_told_the_time_moved(db, night, no_transport):
    out = _retime(db, night["gig"], "21:00", "23:59",
                  {450: ("21:00", "22:00"), 451: ("22:30", "23:59")})
    assert out["notified"] == 3, out
    assert sorted(c["to"] for c in no_transport) == [
        "dj@t.test", "head@t.test", "open@t.test"], no_transport
    assert {c["key"] for c in no_transport} == {"venue_availability_changed"}


def test_the_email_names_the_old_time_and_the_new_one(db, night, no_transport):
    """A notice that says only "something changed" sends the act back to
    the calendar to find out what. The sentence is the whole point."""
    _retime(db, night["gig"], "21:00", "23:59",
            {450: ("21:00", "22:00"), 451: ("22:30", "23:59")})
    what = no_transport[0]["vars"]["what_changed"]
    assert "8:00 PM" in what and "11:00 PM" in what, what   # was
    assert "9:00 PM" in what and "11:59 PM" in what, what   # now
    assert what == ("the set time moved from 8:00 PM \u2013 11:00 PM to "
                    "9:00 PM \u2013 11:59 PM"), what
    # Spelling the spans with the word "to" produced "moved from 8:00 PM to
    # 11:00 PM to 9:00 PM to 11:59 PM", which no reader can parse. One "to"
    # in the sentence, and it is the one joining was to now.
    assert what.count(" to ") == 1, what


def test_a_save_that_changed_nothing_sends_nothing(db, night, no_transport):
    """The idempotency rule for this whole gesture, and the reason there is
    no `gig_email_log` claim behind it: a venue double-clicking Save
    applies the change once, and the second request compares the new shape
    against itself.

    Mutating `_what_changed` to return a sentence unconditionally mails
    every available act every time any venue saves any gig edit."""
    out = _retime(db, night["gig"], "20:00", "23:00")
    assert out["notified"] == 0, out
    assert no_transport == [], no_transport
    assert "nothing" in out["reason"]


def test_a_slot_shuffle_inside_the_same_hours_still_counts(db, night,
                                                           no_transport):
    """The night's start/end is DERIVED from the slots (`update_gig`
    recomputes it as slot 1's start and the last slot's end), so two sets
    swapping times leaves the envelope identical while changing what every
    act was asked about.

    Drop the slot list from `_night_shape` and this is silent."""
    out = _retime(db, night["gig"], "20:00", "23:00",
                  {450: ("20:00", "21:30"), 451: ("22:00", "23:00")})
    assert out["notified"] == 3, out
    assert no_transport[0]["vars"]["what_changed"] == \
        "the set times for the night changed"


def test_reinserting_the_same_slots_with_new_ids_is_not_a_change(db, night,
                                                                 no_transport):
    """`update_gig` DELETEs every open slot and re-INSERTs it on every
    save, so every slot id is new whether anything moved or not. Comparing
    ids instead of times mails every act on every save -- which is the
    failure that would look exactly like the feature working."""
    before = vl.edit_snapshot(db, night["gig"])
    db.execute(text("DELETE FROM gig_slots WHERE gig_id = 400"))
    db.execute(text("""
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               pay, status, artist_type, band_formats, styles)
        VALUES
            (470, 400, 1, '20:00', '21:00', 150, 'open', 'Live Band',
             'Duo,Trio', 'Rock'),
            (471, 400, 2, '21:30', '23:00', 400, 'open', 'Live Band',
             'Full Band', 'Rock')"""))
    db.commit()
    out = vl.notify_availability_of_edit(db, night["gig"], before)
    assert out["notified"] == 0, out
    assert no_transport == []


def test_the_date_arm_works_even_though_nothing_can_reach_it(db, night,
                                                             no_transport):
    """No endpoint writes `gigs.date` -- the audit probe had to use raw SQL,
    and so does this. Tested anyway because the arm is two lines and the
    day someone adds a reschedule door is not the day to remember this
    existed. If `gigs.date` becomes editable, this is already covering it."""
    before = vl.edit_snapshot(db, night["gig"])
    db.execute(text("UPDATE gigs SET date = '2099-06-08' WHERE id = 400"))
    db.commit()
    out = vl.notify_availability_of_edit(db, night["gig"], before)
    assert out["notified"] == 3, out
    what = no_transport[0]["vars"]["what_changed"]
    assert "the date moved from" in what, what
    assert "June 1" in what and "June 8" in what, what


# ── who hears, and who does not ──────────────────────────────────────────

def test_a_picked_act_hears_too(db, night, no_transport):
    """A picked act does not know it is picked -- nothing has gone out. So
    from its side there is one thing it said yes to and that thing moved."""
    vl.pick(db, night["venue"], night["gig"], night["head"],
            slot_id=night["slot_head"])
    db.commit()
    _retime(db, night["gig"], "21:00", "23:59")
    assert "head@t.test" in [c["to"] for c in no_transport], no_transport


def test_a_banned_act_is_not_told(db, night, no_transport):
    db.execute(text("""INSERT INTO venue_artist_bans (venue_id, artist_id)
                       VALUES (400, 410)"""))
    db.commit()
    out = _retime(db, night["gig"], "21:00", "23:59")
    assert out["notified"] == 2, out
    assert "head@t.test" not in [c["to"] for c in no_transport], no_transport


def test_an_act_already_booked_on_the_night_is_not_told(db, night,
                                                        no_transport):
    """They are not waiting on an answer. A booked act's edit email is
    `send_gig_edited_emails`' job."""
    db.execute(text("""UPDATE gig_slots SET status = 'booked', artist_id = 410
                        WHERE id = 451"""))
    db.commit()
    out = _retime(db, night["gig"], "21:00", "23:59")
    assert out["notified"] == 2, out
    assert "head@t.test" not in [c["to"] for c in no_transport], no_transport


def test_a_tombstoned_act_is_not_told(db, night, no_transport):
    db.execute(text("UPDATE artists SET deleted_at = '2099-01-01' "
                    "WHERE id = 410"))
    db.commit()
    out = _retime(db, night["gig"], "21:00", "23:59")
    assert out["notified"] == 2, out
    assert "head@t.test" not in [c["to"] for c in no_transport], no_transport


def test_an_act_whose_offer_was_already_declined_is_not_told(db, night,
                                                             no_transport):
    db.execute(text("UPDATE gig_waitlist SET offer_declined = 1 WHERE id = 460"))
    db.commit()
    out = _retime(db, night["gig"], "21:00", "23:59")
    assert out["notified"] == 2, out


def test_a_finalized_row_is_outside_this_entirely(db, night, no_transport):
    """Once finalized the row is an ordinary hold with a live offer and an
    expiry, and the hold machinery owns it. `edit_snapshot` does not count
    it, so a night where everybody has been finalized costs one COUNT."""
    db.execute(text("""UPDATE gig_waitlist
                          SET source = 'hold', finalized_at = '2099-01-01'
                        WHERE gig_id = 400"""))
    db.commit()
    assert vl.edit_snapshot(db, night["gig"]) is None
    out = _retime(db, night["gig"], "21:00", "23:59")
    assert out["notified"] == 0, out
    assert no_transport == []


def test_a_night_nobody_answered_costs_one_count(db, night, no_transport):
    """`edit_snapshot` returns None before reading anything else, because
    every venue on the platform saves gig edits and only a hand-booking one
    has rows here."""
    db.execute(text("DELETE FROM gig_waitlist WHERE gig_id = 400"))
    db.commit()
    assert vl.edit_snapshot(db, night["gig"]) is None
    out = _retime(db, night["gig"], "21:00", "23:59")
    assert out["notified"] == 0 and no_transport == []


# ── the three nights that are nobody's problem any more ──────────────────

@pytest.mark.parametrize("sql,reason", [
    ("UPDATE gigs SET status = 'cancelled' WHERE id = 400", "cancelled"),
    ("UPDATE gigs SET is_draft = 1 WHERE id = 400", "draft"),
    ("UPDATE gigs SET date = '2020-01-01' WHERE id = 400", "passed"),
])
def test_an_unreachable_night_tells_nobody(db, night, no_transport, sql,
                                            reason):
    """The same three refusals `_reachable` makes: a cancelled night is the
    cancellation email's business, a draft cannot be opened by the artist
    the link would send them to, and a past one is over.

    Note the past case changes the date, so `_what_changed` has a real
    change to report -- the gate is what stops it, not the comparison."""
    before = vl.edit_snapshot(db, night["gig"])
    db.execute(text(sql))
    db.execute(text("UPDATE gigs SET start_time = '21:00' WHERE id = 400"))
    db.commit()
    out = vl.notify_availability_of_edit(db, night["gig"], before)
    assert out["notified"] == 0, out
    assert reason in out["reason"], out
    assert no_transport == []


# ── it cannot break the venue's save ─────────────────────────────────────

def test_neither_half_can_raise(db, night, monkeypatch):
    """Both halves run inside the venue's Save. A snapshot or a notice that
    raised would turn a failure to describe an email into a failure to edit
    the gig -- so both swallow, and both are asserted swallowing."""
    boom = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("nope"))
    monkeypatch.setattr(vl, "_night_shape", boom)
    assert vl.edit_snapshot(db, night["gig"]) is None

    monkeypatch.undo()
    before = vl.edit_snapshot(db, night["gig"])
    assert before is not None
    monkeypatch.setattr(vl, "roster_for_gig", boom)
    db.execute(text("UPDATE gigs SET start_time = '21:00' WHERE id = 400"))
    db.commit()
    out = vl.notify_availability_of_edit(db, night["gig"], before)
    assert out["notified"] == 0 and "nope" in out["error"]


# ── every endpoint that moves a night takes the snapshot ─────────────────

ROOT = __file__.rsplit("/tests/", 1)[0]


def _routes():
    """`routes/gigs.py` with `#` comments stripped, and ONLY those.

    The comment above each snapshot call explains what it is for, so
    reading the prose would let these checks pass on the comment
    describing the bug -- the self-match that has caught checks in this
    repo repeatedly.

    Triple-quoted blocks are deliberately kept. The first draft of this
    helper stripped them as docstrings and took every `text(\"\"\"UPDATE
    gigs ...\"\"\")` with them, so the registry below found two of the four
    endpoints and reported the list complete. `test_the_scan_can_still_see
    _the_sql` is what makes that failure loud instead of quiet.
    """
    src = open(ROOT + "/backend/routes/gigs.py", encoding="utf-8").read()
    return re.sub(r"(^|[^:])#[^\n]*", r"\1 ", src)


def test_the_scan_can_still_see_the_sql():
    """Verify the harness before its verdict. Everything below reads the
    stripped source; if stripping ever eats the SQL or the call, the checks
    pass against nothing."""
    src = _routes()
    assert src.count("UPDATE gigs") >= 5, src.count("UPDATE gigs")
    assert src.count("UPDATE gig_slots") >= 3, src.count("UPDATE gig_slots")
    assert src.count("_vl.edit_snapshot") == 4, src.count("_vl.edit_snapshot")
    assert "# Who said they could play" not in src, "comments not stripped"


def _fn(src, name):
    """One Python function, sliced to the next top-level `def`/decorator.

    Not a fixed window: these four are 60 to 450 lines apart and a window
    wide enough for the longest would swallow the next endpoint's snapshot
    and report a function covered by its neighbour's.
    """
    m = re.search(r"^def %s\(" % re.escape(name), src, re.M)
    assert m, "not found: %s" % name
    rest = src[m.end():]
    nxt = re.search(r"^(@router|def )", rest, re.M)
    return rest[:nxt.start()] if nxt else rest


# The endpoints that write a gig's or a slot's start/end time. Derived, not
# typed: `test_the_registry_is_still_the_whole_list` rebuilds it from the
# source, so an endpoint added later joins this list on its own and fails
# the two checks below until it is wired.
TIME_WRITERS = ["update_gig", "booked_edit_gig", "update_recurring_gigs",
                "update_recurring_series"]


def _time_writers_in_source():
    src = _routes()
    defs = [(m.start(), m.group(1))
            for m in re.finditer(r"^def (\w+)\(", src, re.M)]

    def owner(pos):
        name = None
        for s, n in defs:
            if s <= pos:
                name = n
            else:
                break
        return name

    found = set()
    for m in re.finditer(r"UPDATE\s+(gigs|gig_slots)\b", src):
        seg = src[m.start():m.start() + 900]
        w = re.search(r"\bWHERE\b", seg, re.I)
        seg = seg[:w.start()] if w else seg
        if re.search(r"(^|[\s,])(start_time|end_time)\s*=", seg, re.M):
            found.add(owner(m.start()))
    return found - {None}


def test_the_registry_is_still_the_whole_list():
    """The list above, rebuilt from the source. An endpoint that starts
    re-timing gigs appears here the moment it is written, and then fails
    the next two tests until somebody wires it -- which is the only shape
    that survives the NEXT editor being added, and this defect was an
    omission in exactly that way."""
    found = _time_writers_in_source()
    assert found == set(TIME_WRITERS), (
        "endpoints in routes/gigs.py that write a gig or slot start/end "
        "time: %s. If this is a new editor, add the availability snapshot "
        "and notice (see update_gig) and add it to TIME_WRITERS."
        % sorted(found))


@pytest.mark.parametrize("name", TIME_WRITERS)
def test_every_editor_snapshots_before_it_writes(name):
    body = _fn(_routes(), name)
    assert re.search(r"_vl\.edit_snapshots?\(", body), (
        "%s re-times a night without first recording what the acts who "
        "said they could play it were told" % name)


@pytest.mark.parametrize("name", TIME_WRITERS)
def test_every_editor_notifies_after_it_commits(name):
    body = _fn(_routes(), name)
    m = re.search(r"_vl\.notify_availability_of_edits?\(", body)
    assert m, "%s never sends the notice" % name
    commits = [c.start() for c in re.finditer(r"db\.commit\(\)", body)]
    assert commits and m.start() > commits[-1], (
        "%s sends the notice before its last commit -- the acts would be "
        "told about a change that could still roll back" % name)


# ── the template is a template, and admin can see it ─────────────────────

def test_the_notice_is_a_template_admin_can_find_and_edit():
    """The owner's rule (CLAUDE.md): every email to a user is a template,
    and a template nothing can select is the second way to break it."""
    from backend.email_templates import TEMPLATES
    key = "venue_availability_changed"
    assert key in TEMPLATES
    js = open(ROOT + "/app/static/js/admin-templates.js",
              encoding="utf-8").read()
    m = re.search(re.escape(key) + r":\s*'([^']*)'", js)
    assert m, "no TEMPLATE_VARS hint, so admin is shown no variables"
    hint = set(re.findall(r"\{\{(\w+)\}\}", m.group(1)))
    body = set(re.findall(r"\{\{(\w+)\}\}",
                          TEMPLATES[key]["subject"] + TEMPLATES[key]["body"]))
    assert hint == body, (
        "the hint and the body disagree: hint-only %s, body-only %s. A hint "
        "naming a variable no sender supplies tells admin to use something "
        "that mails as a literal {{tag}}."
        % (sorted(hint - body), sorted(body - hint)))


def test_the_sender_supplies_every_variable_the_body_declares(db, night,
                                                              no_transport):
    """The trap `_nudge_vars`' docstring names. Asserted against a real
    send, so a variable the body gains later fails here."""
    from backend.email_templates import TEMPLATES
    from backend.services.gig_hold import _render
    _retime(db, night["gig"], "21:00", "23:59")
    v = no_transport[0]["vars"]
    body = TEMPLATES["venue_availability_changed"]
    declared = set(re.findall(r"\{\{(\w+)\}\}", body["subject"] + body["body"]))
    assert not (declared - set(v)), sorted(declared - set(v))
    rendered = _render(body["body"], v)
    assert "{{" not in rendered, re.findall(r"\{\{[^}]*\}\}", rendered)
    assert "Headline Act" in _render(body["subject"] + body["body"], v) \
        or "Roster Room" in rendered


def test_the_email_shows_the_act_the_new_times_not_the_old(db, night,
                                                           no_transport):
    """The notice carries the night's CURRENT slot rows, which is what makes
    "open the date and withdraw if it does not work" an answerable ask. Read
    through the rendered body, because the rows are built as HTML."""
    from backend.email_templates import TEMPLATES
    from backend.services.gig_hold import _render
    _retime(db, night["gig"], "21:00", "23:59",
            {450: ("21:00", "22:00"), 451: ("22:30", "23:59")})
    head = [c for c in no_transport if c["to"] == "head@t.test"][0]
    rendered = _render(TEMPLATES["venue_availability_changed"]["body"],
                       head["vars"])
    flat = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", rendered))
    assert "10:30 PM" in flat, flat        # the act's own slot, re-timed
    assert "9:30 PM" not in flat, flat     # the time it used to be


# ── and the wiring actually runs ─────────────────────────────────────────

def test_the_venue_editing_a_gig_really_sends_it(db, night, no_transport):
    """The registry checks above read source, which proves the calls are
    written and nothing about whether they work -- a green source check
    over a helper that has never once run is a failure this repo has
    shipped. So this drives the real endpoint.

    `update_gig` is called as a function with its two `Depends` supplied
    directly, which is what the route does with them anyway."""
    from backend.routes.gigs import update_gig
    out = update_gig(night["gig"],
                     {"title": "Saturday Night", "start_time": "21:00",
                      "end_time": "23:59", "pay": 400},
                     user=types.SimpleNamespace(id=400), db=db)
    assert out == {"ok": True}
    assert len(no_transport) == 3, no_transport
    assert {c["key"] for c in no_transport} == {"venue_availability_changed"}
    assert "9:00 PM" in no_transport[0]["vars"]["what_changed"]
    # And the edit itself landed -- a notice about a change that did not
    # happen would pass every assertion above.
    row = db.execute(text("SELECT start_time, end_time FROM gigs "
                          "WHERE id = 400")).mappings().first()
    assert (row["start_time"], row["end_time"]) == ("21:00", "23:59")


def test_the_editor_still_works_when_the_notice_cannot_be_sent(db, night,
                                                               monkeypatch):
    """The notice runs inside the venue's Save. A venue must never be told
    its gig edit failed because an email about it did."""
    from backend.routes.gigs import update_gig
    import backend.services.gig_hold as gh
    monkeypatch.setattr(gh, "_dispatch_template",
                        lambda *a, **k: (_ for _ in ()).throw(
                            RuntimeError("smtp is down")))
    out = update_gig(night["gig"],
                     {"title": "Saturday Night", "start_time": "21:00",
                      "end_time": "23:59", "pay": 400},
                     user=types.SimpleNamespace(id=400), db=db)
    assert out == {"ok": True}
    row = db.execute(text("SELECT start_time FROM gigs "
                          "WHERE id = 400")).mappings().first()
    assert row["start_time"] == "21:00"

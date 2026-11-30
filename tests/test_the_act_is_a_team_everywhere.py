"""A notification about an act reaches everyone ON the act -- every door.

2026-11-24, the owner, about the venue side: *"make sure all users of a
Venue see everything, they are all one in the same. just double check!
all emails, all site notifications, everything."* That produced
`notify_venue_team` and `tests/test_a_venue_team_is_one_venue.py`.

2026-11-30, after the money routes were fixed: *"now check the artist
side same way"*. Ten sites, in four shapes -- and the shapes are the
useful part, because each one hides from a different kind of checking:

1. **The email fans out and the in-app row does not.** The Wolfe Canyon
   finding exactly inverted, so confirming "the notice went out" confirms
   nothing. `preferred_artists.ban_artist` (whose email comment SAYS it
   fans out, ten lines above a row that did not) and
   `waitlist._send_sequential_offer`.
2. **The venue half fans out and the artist half does not**, the two
   loops within twenty lines of each other -- `gigs.delete_gig_with_slots`,
   which is the button the venue UI's "Cancel Gig" actually calls, and
   `scheduler.process_review_requests`, whose venue half was fixed on
   11-24 and whose artist half was not.
3. **Neither side fans out**: `entity_delete._notify_cancelled_gigs_for_venue`
   (a venue account deleted under booked acts),
   `gigs.delete_gig`'s waitlist-offer row,
   `venues.resolve_preferred_request` -- a SECOND door into preferred
   approve/deny, missed that morning because the pass was scoped to
   `preferred_artists.py` -- and `waitlist._blast_waitlist_and_nearby`.
4. **A fan-out that asks the wrong person's permission.**
   `send_notification_email` passes `user_id` to
   `user_has_email_enabled(user_id, type)`, so the id decides whether the
   mail is sent at all. `_send_sequential_offer` looped over every address
   on the act and passed the OWNER's id each time: an owner who had
   switched waitlist offers off silenced the offer for bandmates who had
   not, and a bandmate who had switched them off was mailed anyway.

**Why this sweep is per CALL SITE and the venue one is per function.**
Three of the ten sit in functions that fan out elsewhere, so function
granularity reports them as fine -- `ban_artist` mails the whole act,
`_send_sequential_offer` mails the whole act, and the venue-side
duplicate below is *inside* the venue mail loop. This is the same
correction `tests/test_modal_backdrop.py` made on 11-25, when one
`closeAllModals` anywhere in a file was passing every handler in it and
seven more shipped behind that.

**One venue-side bug came out of it.** `entity_delete.py`'s
`create_notification` sat INSIDE `for _vp in _venue_people` while naming
`gig["venue_user_id"]` on every pass, so a two-person venue got the
owner's row twice and the manager -- whose address had just been mailed
-- got none. The 11-24 pass fanned out the email beside it and left this
where it was. A duplicate row is what a fan-out looks like when the thing
inside it is really a receipt.
"""
import ast
import io
import os
import re

import pytest
from sqlalchemy import text

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BACKEND = os.path.join(ROOT, "backend")

#: A send door. The notification doors are swept for their audience; the
#: email door is swept for the preference-id pairing.
DOOR = re.compile(r"create_notification|_cn\w*|send_notification_email")

#: Text that means "this list came from a fan-out". Matched against the
#: SOURCE of whatever a loop iterates, following assignments back inside
#: the enclosing function.
FANOUT_SRC = re.compile(r"get_all_entity_users|_gaeu|_artist_addresses|"
                        r"entity_users|_people\b|_emails\b|_addresses\b|"
                        r"_recipients\b")

#: `notification_service` DEFINES the fan-out helpers, so its own rows are
#: the implementation rather than a call site.
SELF = "backend/services/notification_service.py"


def _names(node):
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}


def _sweep_source(src, relpath):
    """Every notification/email call site, with whether its recipient is
    iterated over a fan-out.

    Takes source TEXT rather than a path so the self-test below can feed
    it a known-bad snippet. A sweep that silently stops matching reports
    the whole tree as clean, which is the failure mode this file exists
    to prevent -- see `feedback_verify_the_harness_before_its_verdict`.
    """
    try:
        tree = ast.parse(src)
    except SyntaxError:                                  # pragma: no cover
        return []
    parent = {}
    for n in ast.walk(tree):
        for c in ast.iter_child_nodes(n):
            parent[c] = n

    out = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fname = (node.func.id if isinstance(node.func, ast.Name)
                 else node.func.attr if isinstance(node.func, ast.Attribute)
                 else "")
        if not fname or not DOOR.fullmatch(fname):
            continue

        kw = {k.arg: k.value for k in node.keywords if k.arg}
        et = kw.get("entity_type")
        side = et.value if isinstance(et, ast.Constant) else None

        rec = kw.get("user_id")
        if rec is None and fname != "send_notification_email" \
                and len(node.args) > 1:
            rec = node.args[1]
        if rec is None:
            continue
        rec_src = (ast.get_source_segment(src, rec) or "?").strip()

        # The enclosing function bounds name resolution. Walking the whole
        # module instead let `booked_slots` -- assigned in seven different
        # functions of routes/gigs.py -- pick up a fan-out from an
        # unrelated one, and the first version of this sweep passed the
        # venue UI's Cancel Gig button because of it.
        scope, w = tree, parent.get(node)
        while w is not None:
            if isinstance(w, (ast.FunctionDef, ast.AsyncFunctionDef)):
                scope = w
                break
            w = parent.get(w)

        def _is_iterated(expr, require_fanout=True):
            """Is `expr` built from a loop variable -- and, when asked, is
            the thing being looped a fan-out?

            `require_fanout=False` answers only "does this vary per
            iteration", which is what the email-preference rule needs: an
            address that varies beside an id that does not is wrong
            whatever the list came from.
            """
            want_names = _names(expr)
            q = parent.get(node)
            while q is not None:
                if isinstance(q, ast.For) and (_names(q.target) & want_names):
                    if not require_fanout:
                        return True
                    itsrc = ast.get_source_segment(src, q.iter) or ""
                    if FANOUT_SRC.search(itsrc):
                        return True
                    seen, frontier = set(), _names(q.iter)
                    for _hop in range(6):
                        nxt = set()
                        for want in frontier - seen:
                            seen.add(want)
                            for a in ast.walk(scope):
                                if isinstance(a, ast.Assign):
                                    tgts, val = a.targets, a.value
                                elif isinstance(a, ast.For):
                                    tgts, val = [a.target], a.iter
                                else:
                                    continue
                                if not any(want in _names(t) for t in tgts):
                                    continue
                                vs = ast.get_source_segment(src, val) or ""
                                if FANOUT_SRC.search(vs):
                                    return True
                                nxt |= _names(val)
                        if not (nxt - seen):
                            break
                        frontier = nxt
                    return False
                q = parent.get(q)
            return False

        iterated = _is_iterated(rec)

        # The email door's second question: does the ADDRESS vary while
        # the id stays put? See the test for why that is not cosmetic.
        addr = kw.get("user_email")
        addr_src = (ast.get_source_segment(src, addr) or "").strip() if addr else ""
        addr_varies = bool(addr is not None
                           and _is_iterated(addr, require_fanout=False))
        rec_varies = bool(_is_iterated(rec, require_fanout=False))

        iterated, p = iterated, parent.get(node)
        rec_names = _names(rec)
        while False:
            pass

        # A receipt is allowed to name one person -- but only the ACTOR,
        # and only with the matching fan-out beside it. Checked on the
        # enclosing function, which is the unit the pair lives in.
        scope_src = ast.get_source_segment(src, scope) or src
        paired = "exclude_user_id=user.id" in scope_src.replace(" ", "")

        out.append({
            "file": relpath,
            "line": node.lineno,
            "func": getattr(scope, "name", "<module>"),
            "door": fname,
            "side": side,
            "recipient": rec_src,
            "iterated": iterated,
            "paired_exclude": paired,
            "address": addr_src,
            "address_varies": addr_varies,
            "recipient_varies": rec_varies,
        })
    return out


_SWEEP_CACHE = []


def _sweep():
    """Memoised: four tests read it and the walk is the slow part."""
    if _SWEEP_CACHE:
        return _SWEEP_CACHE[0]
    rows = []
    for dp, _d, fs in os.walk(BACKEND):
        if "__pycache__" in dp:
            continue
        for f in sorted(fs):
            if not f.endswith(".py"):
                continue
            p = os.path.join(dp, f)
            rel = os.path.relpath(p, ROOT)
            if rel.replace(os.sep, "/") == SELF:
                continue
            rows += _sweep_source(io.open(p, encoding="utf-8").read(), rel)
    _SWEEP_CACHE.append(rows)
    return rows


# ── the harness, before its verdict ──────────────────────────────────────

def test_the_sweep_is_actually_finding_call_sites():
    """A positive control. Every assertion below is of the form "nothing
    matches", which an empty sweep satisfies perfectly."""
    rows = _sweep()
    assert len(rows) >= 50, "the sweep found almost nothing: %d" % len(rows)
    artist = [r for r in rows if r["side"] == "artist"]
    assert len(artist) >= 10, (
        "the sweep sees no artist-side rows, so the rule below is vacuous: "
        "%d" % len(artist))
    assert sum(1 for r in artist if r["iterated"]) >= 10, (
        "no artist row is recognised as fanned out, which means the "
        "fan-out detector has stopped matching and everything will read "
        "as a bug (or, inverted, nothing will)")


def test_the_sweep_catches_a_row_written_one_user_at_a_time():
    """Fed the shape it is looking for, it has to say so. Two snippets,
    identical but for the thing that matters."""
    bad = '''
def notify(db, artist_id):
    artist = db.execute("...").first()
    create_notification(db, artist["user_id"], "t", "T", "B",
                        entity_type="artist", entity_id=artist_id)
'''
    good = '''
def notify(db, artist_id):
    for u in get_all_entity_users(db, "artist", artist_id):
        create_notification(db, u["user_id"], "t", "T", "B",
                            entity_type="artist", entity_id=artist_id)
'''
    b = _sweep_source(bad, "x.py")
    g = _sweep_source(good, "x.py")
    assert len(b) == 1 and b[0]["side"] == "artist" and not b[0]["iterated"], b
    assert len(g) == 1 and g[0]["iterated"], g


def test_the_sweep_does_not_resolve_a_name_from_another_function():
    """The bug in this sweep's first draft, pinned. `rows` is iterated
    over a fan-out in one function and over a query in another; the
    second must not inherit the first's clean bill."""
    src = '''
def fans_out(db, artist_id):
    rows = get_all_entity_users(db, "artist", artist_id)
    for u in rows:
        create_notification(db, u["user_id"], "t", "T", "B",
                            entity_type="artist", entity_id=artist_id)

def does_not(db, gig_id):
    rows = db.execute("SELECT artist_user_id FROM gig_slots").all()
    for u in rows:
        create_notification(db, u["artist_user_id"], "t", "T", "B",
                            entity_type="artist", entity_id=1)
'''
    got = {r["func"]: r["iterated"] for r in _sweep_source(src, "x.py")}
    assert got == {"fans_out": True, "does_not": False}, got


# ── the rule ─────────────────────────────────────────────────────────────

#: Artist-side rows that are correctly addressed to one person. Empty on
#: purpose: there is no receipt on this side, because nobody on the act
#: presses the venue's buttons. An entry here needs a reason beside it.
ARTIST_SINGLE_RECIPIENT_OK = set()


def test_no_artist_row_is_written_one_user_at_a_time():
    offenders = [r for r in _sweep()
                 if r["side"] == "artist" and not r["iterated"]
                 and (r["file"], r["func"]) not in ARTIST_SINGLE_RECIPIENT_OK]
    assert not offenders, (
        "these write ONE Activity Center row for an act and so reach "
        "whoever registered it and nobody else; use notify_artist_team:\n  "
        + "\n  ".join("%s:%s  %s  recipient=%s"
                      % (o["file"], o["line"], o["func"], o["recipient"])
                      for o in offenders))


def test_a_single_recipient_venue_row_is_a_receipt_and_has_its_fan_out():
    """The venue side DOES have a legitimate single-recipient row: the
    receipt, *"You cancelled payment to ..."*, which must not be fanned
    out or it tells the rest of the team they did something they did not.

    Two conditions, and the pair is the point. The recipient must be
    `user.id` -- whoever pressed the button, not `venues.user_id`, which
    is the 2026-11-30 fix in the five money routes and in
    `preferred_artists` -- and the matching
    `notify_venue_team(..., exclude_user_id=user.id)` must sit in the same
    function, or the actor gets both rows and somebody gets none.
    """
    offenders = []
    for r in _sweep():
        if r["side"] != "venue" or r["iterated"]:
            continue
        if r["recipient"] == "user.id" and r["paired_exclude"]:
            continue
        offenders.append(r)
    assert not offenders, (
        "these write ONE venue row that is not a receipt-plus-fan-out "
        "pair; a row naming anything but the actor tells the wrong person "
        "they acted, and one with no `exclude_user_id=user.id` beside it "
        "is either a duplicate or a silence:\n  "
        + "\n  ".join("%s:%s  %s  recipient=%s  paired=%s"
                      % (o["file"], o["line"], o["func"], o["recipient"],
                         o["paired_exclude"]) for o in offenders))


def test_every_mail_fan_out_asks_each_recipients_own_preference():
    """`send_notification_email(user_email=, user_id=)` looks up
    `user_has_email_enabled(user_id, type)`, so `user_id` is not a label
    on a log line -- it decides whether the mail is sent at all. A loop
    that varies the ADDRESS while fixing the ID answers the preference
    question for people who were never asked, and silences the ones who
    were.

    Asked of the AST, not the text. The first version of this test only
    looked at SUBSCRIPTED addresses (`_ap["email"]`), which skipped the
    exact shape of the live bug -- `user_email=_wto`, a bare loop
    variable, beside `user_id=entry["user_id"]`. It passed against the
    unfixed file, which is the only mutation in this session that
    survived its first draft.
    """
    bad = [r for r in _sweep()
           if r["door"] == "send_notification_email"
           and r["address_varies"] and not r["recipient_varies"]]
    assert not bad, (
        "these mail every address on an entity but ask ONE person whether "
        "they want it, so one person's setting answers for everybody:\n  "
        + "\n  ".join("%s:%s  %s  to=%s prefs_of=%s"
                       % (b["file"], b["line"], b["func"], b["address"],
                          b["recipient"]) for b in bad))


def test_the_sweep_can_tell_a_varying_address_from_a_fixed_id():
    """The harness for the rule above, since its first draft could not."""
    bug = """
def send(svc, rows, entry):
    for addr in rows:
        svc.send_notification_email(user_email=addr,
                                    user_id=entry["user_id"],
                                    notification_type="t", variables={})
"""
    ok = """
def send(svc, rows):
    for r in rows:
        svc.send_notification_email(user_email=r["email"],
                                    user_id=r["user_id"],
                                    notification_type="t", variables={})
"""
    b = _sweep_source(bug, "x.py")[0]
    g = _sweep_source(ok, "x.py")[0]
    assert b["address_varies"] and not b["recipient_varies"], b
    assert g["address_varies"] and g["recipient_varies"], g


# ── the email door, at function granularity ──────────────────────────────
#
# The per-call-site rule above reads `entity_type`, which only the
# notification door carries. An EMAIL has no such stamp, so this half is
# the mirror of `tests/test_a_venue_team_is_one_venue.py`: a function that
# mails an act and reaches for `artists.user_id` has to fan out somewhere
# in it. Coarser on purpose, and it is why the call-site rule exists
# beside it rather than instead of it.

ARTIST_OWNER = re.compile(
    r"a\.user_id|artists\.user_id|user_id\s+FROM\s+artists|"
    r"artist_info\[.user_id.\]|artist_data\[.user_id.\]|"
    r"artist\[.user_id.\]|artist_user_id|artist_owner")

SEND = re.compile(
    r"INSERT INTO notifications|create_notification\s*\(|_cn\w*\s*\(|"
    r"send_notification_email\s*\(|notify_entity\s*\(")

ARTIST_FANOUT = re.compile(
    r"notify_artist_team\s*\(|_artist_addresses\s*\(|"
    r"\w*get_all_entity_users\w*\s*\(\s*[^,)]+,\s*['\"]artist['\"]|"
    r"_gaeu\w*\s*\(\s*[^,)]+,\s*['\"]artist['\"]|"
    r"entity_type\s*=\s*.artist.\s*AND")

#: Senders correctly addressed to ONE person, with the reason.
ALLOWED = {
    # You invite one named person onto the act; fanning this out mails the
    # whole band somebody else's invitation link.
    ("backend/routes/entity_users.py", "reinvite_user"),
    ("backend/routes/entity_users.py", "_invite_user_to_entity"),
    # Already fans out, in raw SQL: it UNIONs the owner with every
    # `entity_users` row and dedupes by address, so the helper never
    # appears. Listed rather than loosened -- a regex taught to accept
    # that shape would accept a plain `JOIN users ON u.id = a.user_id`
    # too, which is the bug.
    ("backend/routes/venue_emails.py", "send_venue_email"),
}


def _top_level_functions(src):
    lines = src.split("\n")
    out, cur, start = [], None, 0
    for i, line in enumerate(lines):
        m = re.match(r"(async )?def (\w+)\s*\(", line)
        if m and not line.startswith(" "):
            if cur:
                out.append((cur, start, i))
            cur, start = m.group(2), i
    if cur:
        out.append((cur, start, len(lines)))
    return out, lines


def _artist_senders():
    found = []
    for dp, _d, fs in os.walk(BACKEND):
        if "__pycache__" in dp:
            continue
        for f in sorted(fs):
            if not f.endswith(".py"):
                continue
            path = os.path.join(dp, f)
            rel = os.path.relpath(path, ROOT).replace(os.sep, "/")
            if rel == SELF:
                continue
            src = io.open(path, encoding="utf-8").read()
            if not SEND.search(src):
                continue
            fns, lines = _top_level_functions(src)
            for name, a, b in fns:
                body = "\n".join(lines[a:b])
                if not SEND.search(body) or not ARTIST_OWNER.search(body):
                    continue
                found.append((rel, name, a + 1,
                              bool(ARTIST_FANOUT.search(body))))
    return found


def test_no_artist_sender_tells_the_owner_alone():
    senders = _artist_senders()
    assert len(senders) >= 10, (
        "the scan found almost nothing, so it is not scanning: %r" % senders)
    offenders = [s for s in senders
                 if not s[3] and (s[0], s[1]) not in ALLOWED]
    assert not offenders, (
        "these mail or notify an act and reach whoever registered it "
        "alone:\n  " + "\n  ".join("%s:%s  %s" % (o[0], o[2], o[1])
                                    for o in offenders))


def test_the_allowed_single_recipient_senders_still_exist():
    """An exemption for a renamed function covers nothing -- or worse,
    covers whatever later takes the name."""
    names = {(s[0], s[1]) for s in _artist_senders()}
    for entry in ALLOWED:
        assert entry in names, (
            "%s no longer matches an artist-directed sender; re-check "
            "whether it still needs its exemption" % (entry,))



# ── and it lands on the rows ─────────────────────────────────────────────
#
# The sweep above reads source. These drive the four paths that mattered
# most, because a source rule proves the shape and not the delivery --
# `a_green_suite_can_mean_untested_not_passing` is this repo's own note on
# the difference.

import asyncio
import json
import types


@pytest.fixture(autouse=True)
def no_mail(monkeypatch):
    """Nothing leaves the process. The standing instruction on this
    project is that a test never puts a message in front of a real user."""
    import backend.email_service as _es
    sent = []
    monkeypatch.setattr(_es, "_smtp_send",
                        lambda *a, **k: sent.append((a, k)), raising=False)
    return sent


@pytest.fixture
def two_up(db, seed_entities):
    """Artist 10 is a two-person act: user 1 registered it, user 7 is on
    `entity_users`. Venue 20 is likewise user 2 plus manager 8.

    Both halves matter: the artist half is what these fixes are about, and
    the venue half is what makes the duplicate in `entity_delete` visible.
    """
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password_hash)
        VALUES (7, 'Band', 'Mate', 'mate7@example.test', 'h'),
               (8, 'Venue', 'Manager', 'mgr8@example.test', 'h')"""))
    db.execute(text("""
        INSERT INTO entity_users (entity_type, entity_id, user_id, role)
        VALUES ('artist', 10, 7, 'member'),
               ('venue', 20, 8, 'member')"""))
    db.commit()
    return {"artist": 10, "artist_users": {1, 7},
            "venue": 20, "venue_users": {2, 8}}


def _rows(db, side):
    return db.execute(text(
        "SELECT user_id, message FROM notifications "
        "WHERE entity_type = :s ORDER BY user_id"),
        {"s": side}).mappings().all()


def _who(db, side):
    return {r["user_id"] for r in _rows(db, side)}


def test_the_venue_ui_cancel_button_tells_the_whole_act(db, two_up):
    """`DELETE /api/gigs/{id}/with-slots` -- the one CLAUDE.md names as the
    button the venue UI's Cancel Gig actually uses. Its venue loop has
    fanned out since 11-24; the artist row beside it reached one person."""
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, is_multi_slot, artist_type)
        VALUES (901, 20, '2099-04-10', '19:00', '23:00', 200, 'booked', 1,
                'Live Band')"""))
    db.execute(text("""
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               pay, status, artist_id)
        VALUES (9011, 901, 1, '19:00', '21:00', 150, 'booked', 10)"""))
    db.commit()

    class _Req:
        headers = {"content-type": "application/json"}
        query_params = {}
        client = types.SimpleNamespace(host="127.0.0.1")

        async def json(self):
            return {"keep_cancelled": True}

        async def body(self):
            return json.dumps({"keep_cancelled": True}).encode()

    from backend.routes.gigs import delete_gig_with_slots
    asyncio.run(delete_gig_with_slots(901, _Req(), db=db,
                                      user=types.SimpleNamespace(id=2)))

    assert _who(db, "artist") == two_up["artist_users"], (
        "the act's cancellation row reached %s; user 7 is the bandmate on "
        "`entity_users`, who is on the gig too" % sorted(_who(db, "artist")))
    assert _who(db, "venue") == two_up["venue_users"], sorted(
        _who(db, "venue"))


def test_banning_an_act_tells_everyone_on_it(db, two_up):
    """The email here already fanned out -- its own comment says so --
    while the in-app row went to `artists.user_id`. That asymmetry is
    invisible to anyone checking that the notice "went out"."""
    db.execute(text("""
        INSERT INTO preferred_artists (venue_id, artist_id, status)
        VALUES (20, 10, 'approved')"""))
    db.commit()
    from backend.routes.preferred_artists import ban_artist
    ban_artist(20, 10, {"reason": "no-show"}, db=db,
               user=types.SimpleNamespace(id=2, is_admin="false"))

    got = {r["user_id"]: r["message"] for r in _rows(db, "artist")}
    assert set(got) == two_up["artist_users"], sorted(got)
    for uid, msg in got.items():
        assert "no longer able to book" in msg, (uid, msg)


def test_the_other_preferred_door_tells_everyone_on_the_act(db, two_up):
    """`resolve_preferred_request` in `routes/venues.py` is a SECOND door
    into approve/deny. The 11-30 pass fixed `preferred_artists.py`'s three
    routes and never saw this one, because it was scoped to that file."""
    db.execute(text("""
        INSERT INTO preferred_artists (venue_id, artist_id, status)
        VALUES (20, 10, 'pending')"""))
    db.commit()
    from backend.routes.venues import resolve_preferred_request
    resolve_preferred_request(20, 10, {"action": "approved"},
                              user=types.SimpleNamespace(id=2,
                                                         is_admin="false"),
                              db=db)

    got = {r["user_id"]: r["message"] for r in _rows(db, "artist")}
    assert set(got) == two_up["artist_users"], sorted(got)
    for uid, msg in got.items():
        assert "preferred artist" in msg, (uid, msg)


def test_deleting_a_venue_tells_every_act_member_their_gig_is_gone(db,
                                                                   two_up):
    """A venue account is deleted and every future gig at it is cancelled.
    Neither channel fanned out here, so a bandmate's first notice was the
    empty date."""
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, is_multi_slot)
        VALUES (902, 20, '2099-05-11', '19:00', '23:00', 200, 'booked', 1)"""))
    db.execute(text("""
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               pay, status, artist_id)
        VALUES (9021, 902, 1, '19:00', '21:00', 150, 'booked', 10)"""))
    db.commit()
    from backend.services.entity_delete import \
        _notify_cancelled_gigs_for_venue
    _notify_cancelled_gigs_for_venue(db, 20)
    db.commit()

    assert _who(db, "artist") == two_up["artist_users"], sorted(
        _who(db, "artist"))


def test_deleting_an_act_writes_one_venue_row_per_person(db, two_up):
    """The venue-side bug this audit turned up: the row sat INSIDE the mail
    loop while naming `venues.user_id`, so a two-person venue got the
    owner's row twice and the manager none. Asserted as a COUNT, because
    the shape failed in both directions at once and only the count tells
    them apart."""
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, is_multi_slot)
        VALUES (903, 20, '2099-06-12', '19:00', '23:00', 200, 'booked', 1)"""))
    db.execute(text("""
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time,
                               pay, status, artist_id)
        VALUES (9031, 903, 1, '19:00', '21:00', 150, 'booked', 10)"""))
    db.commit()
    from backend.services.entity_delete import \
        _notify_cancelled_gigs_for_artist
    _notify_cancelled_gigs_for_artist(db, 10)
    db.commit()

    rows = _rows(db, "venue")
    assert {r["user_id"] for r in rows} == two_up["venue_users"], sorted(
        r["user_id"] for r in rows)
    assert len(rows) == 2, (
        "one row per venue user, not two for the owner: %s"
        % [dict(r) for r in rows])

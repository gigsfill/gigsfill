"""Nothing may SEND while this request still holds SQLite's write lock.

**The mechanism.** A statement error does not invalidate a SQLAlchemy session:
reads keep working, a later `commit()` succeeds, the request returns 200. But
SQLite made that transaction a WRITE transaction the moment the statement was
attempted, and holds the write lock until commit or rollback. An `except` that
logs and continues therefore holds it for the rest of the request -- and so,
just as much, does a *successful* write that nothing has committed yet.

**Why that is not a local matter.** `email_service._log_email` records every
outbound message through its OWN short-lived `SessionLocal` -- deliberately, so
a booking that rolls back cannot erase the record of mail already sent, and
therefore exactly the thing that deadlocks against its own caller. So any send
that happens while the caller holds the lock waits the full
`PRAGMA busy_timeout` (10000ms, `db.py:83`) and then loses the row. On
2026-12-07 one countersign cost the venue 21 seconds, lost both `email_log`
rows, and separately ERRORed out `process_waitlist_expirations` -- a whole
hourly sweep in the *scheduler* unit, which expired no offers that hour.

**And it happened again, on the button a venue presses most.** On 2026-12-15
20:23:45 `DELETE /api/gigs/794/with-slots` -- the venue UI's Cancel Gig target,
at a real venue -- took 31 SECONDS and lost all three of its `email_log` rows,
one per recipient, each wait exactly 10s. What that exposed was worse than a
missing rollback: in the full-delete branch NOTHING committed.
`delete_gig_completely` commits once near its top and runs every core DELETE
after it, and `get_db` only closes -- which rolls back. The gig was being
persisted by `log_admin_action`, an audit helper at the very end of the
function, wrapped in `except Exception: pass`. An accidental commit boundary.

So the rule this file pins is not "every handler rolls back". Both halves of
that would be wrong here: a rollback is frequently NOT available (the
countersign had five substantive booking writes pending; a rollback would have
discarded the countersignature), and a handler that COMMITS releases the lock
perfectly well (`affiliate.run_quarterly_affiliate_payouts` deliberately
records `transfer_failed` and commits it). The rule is the one that matters:

    between a swallowed session write and the next commit or rollback,
    nothing may send mail, call Stripe, or open a second session.

What the fix looks like is per-site and still needs reading -- "has everything
before this been committed?" is a question about STATE AT A POINT, and a
line-order classifier that tried to answer it named eight sites provably clean
when the first one checked by hand was wrong, its commit sitting inside an
earlier `if ... return` branch.

**Three ways this sweep was wrong in its own favor**, each now pinned below by
a site that must NOT be reported:
  * `delete`/`update` matched as substrings, so `WHERE deleted_at IS NULL`
    made six read-only GET endpoints look like swallowed writes. The verb is
    read from the START of the statement.
  * `db.execute(text(_s), ...)` takes its SQL from a VARIABLE, so there is no
    literal to read -- and `delete_gig_with_slots` executes four DELETEs that
    way. Unreadable SQL is REPORTED, not skipped.
  * ...but `"SELECT ... IN (%(d)s)" % binds` IS readable, its verb being the
    literal's first word, and treating it as opaque reported three of
    `member_availability`'s SELECTs as possible writes.

And one in my own analysis, which the control run caught: a statement inside an
`else:` arm lives in `.orelse`, so reading `.body` for it returned the OTHER
arm and every else-branch site came back with an empty window. That is this
repo's standing "source order is not control flow" trap, inside the tool
written to apply it.

There is no database here and nothing in this file measures a lock. The
behavioral harness -- a file-backed engine with production's pragmas, a
shortened `busy_timeout`, and a control proving it can see the bug -- is
`tests/test_a_failed_audit_row_lets_go_of_the_lock.py`.
"""

import ast
import os

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BACKEND = os.path.join(REPO, "backend")

VERBS = ("INSERT", "UPDATE", "DELETE", "REPLACE")

# Things that reach a real send, a card, or a second session.
DIRECT = ("send_email", "send_notification_email", "_log_email", "_smtp_send",
          "EmailService", "SessionLocal", "stripe.", "notify_entity",
          "send_sms", "_send_html_email", "PaymentIntent", "Transfer.create")


# --------------------------------------------------------------------------
# reading the SQL
# --------------------------------------------------------------------------
def _sql_head_is_write(call):
    for n in ast.walk(call):
        s = None
        if (isinstance(n, ast.BinOp) and isinstance(n.op, ast.Mod)
                and isinstance(n.left, ast.Constant)
                and isinstance(n.left.value, str)):
            s = n.left.value          # "SELECT ... IN (%(d)s)" % binds
        elif isinstance(n, ast.Constant) and isinstance(n.value, str):
            s = n.value
        elif isinstance(n, ast.JoinedStr):
            for v in n.values:
                if isinstance(v, ast.Constant) and isinstance(v.value, str):
                    s = v.value
                    break
        if not s:
            continue
        head = s.strip().lstrip("(").strip()
        while head.startswith("--"):
            head = head.split("\n", 1)[1].strip() if "\n" in head else ""
        if any(head.upper().startswith(v) for v in VERBS):
            return True
    return False


def _opaque_sql(call):
    """`db.execute(text(X))` whose SQL this cannot read at all."""
    for n in ast.walk(call):
        if (isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                and n.func.id == "text" and n.args):
            a = n.args[0]
            if isinstance(a, (ast.Constant, ast.JoinedStr)):
                continue
            if (isinstance(a, ast.BinOp) and isinstance(a.op, ast.Mod)
                    and isinstance(a.left, ast.Constant)
                    and isinstance(a.left.value, str)):
                continue
            return True
    return False


def _is_session_write(node):
    opaque = False
    for n in ast.walk(node):
        if not isinstance(n, ast.Call):
            continue
        f = n.func
        if (isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name)
                and f.value.id in ("db", "session")):
            if f.attr in ("add", "add_all"):
                return True
            if f.attr == "execute":
                if _sql_head_is_write(n):
                    return True
                if _opaque_sql(n):
                    opaque = True
    return opaque


def _calls(node):
    out = []
    for n in ast.walk(node):
        if isinstance(n, ast.Call):
            f = n.func
            if isinstance(f, ast.Name):
                out.append(f.id)
            elif isinstance(f, ast.Attribute):
                out.append(f.attr)
                if isinstance(f.value, ast.Name):
                    out.append(f"{f.value.id}.{f.attr}")
    return out


# --------------------------------------------------------------------------
# which functions can reach a send
# --------------------------------------------------------------------------
@pytest.fixture(scope="module")
def tainted():
    edges, direct = {}, set()
    for dirpath, _d, files in os.walk(BACKEND):
        if "__pycache__" in dirpath:
            continue
        for fn in files:
            if not fn.endswith(".py"):
                continue
            path = os.path.join(dirpath, fn)
            try:
                src = open(path, encoding="utf-8").read()
                tree = ast.parse(src)
            except Exception:
                continue
            for n in ast.walk(tree):
                if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                seg = ast.get_source_segment(src, n) or ""
                if any(d in seg for d in DIRECT):
                    direct.add(n.name)
                edges.setdefault(n.name, set()).update(_calls(n))
    out = set(direct)
    changed = True
    while changed:
        changed = False
        for name, cs in edges.items():
            if name not in out and (cs & out):
                out.add(name)
                changed = True
    return out


# --------------------------------------------------------------------------
# the window: what runs before the lock is let go
# --------------------------------------------------------------------------
def _stmt_lists(parent):
    """Every sibling statement list a child of `parent` can live in.

    NOT just `.body` -- see this module's docstring. An `else:` arm is
    `.orelse`, and reading `.body` for a statement in it silently returns the
    other arm.
    """
    out = []
    for attr in ("body", "orelse", "finalbody"):
        v = getattr(parent, attr, None)
        if isinstance(v, list):
            out.append(v)
    for h in getattr(parent, "handlers", []) or []:
        if isinstance(getattr(h, "body", None), list):
            out.append(h.body)
    return out


def _releases(st):
    for n in ast.walk(st):
        if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                and n.func.attr in ("commit", "rollback")
                and isinstance(n.func.value, ast.Name)
                and n.func.value.id in ("db", "session")):
            return True
    return False


def _window_calls(fnnode, trynode):
    chain = []

    def find_chain(node, path):
        for ch in ast.iter_child_nodes(node):
            if ch is trynode:
                chain.extend(path + [node])
                return True
            if find_chain(ch, path + [node]):
                return True
        return False

    find_chain(fnnode, [])
    found = []
    cur = trynode
    for parent in (list(reversed(chain)) or [fnnode]):
        rest = []
        for body in _stmt_lists(parent):
            for i, st in enumerate(body):
                if st is cur:
                    rest = body[i + 1:]
                    break
            if rest:
                break
        for st in rest:
            if _releases(st):
                return found
            found.extend(_calls(st))
        cur = parent
    return found


def _scan(path, tainted_names):
    src = open(path, encoding="utf-8").read()
    tree = ast.parse(src)
    rows = []
    for fnnode in ast.walk(tree):
        if not isinstance(fnnode, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for t in ast.walk(fnnode):
            if not isinstance(t, ast.Try):
                continue
            if not any(_is_session_write(s) for s in t.body):
                continue
            # A handler that commits releases the lock as surely as one that
            # rolls back -- see the affiliate payout, which records
            # `transfer_failed` on purpose.
            if any(isinstance(x, ast.Call) and isinstance(x.func, ast.Attribute)
                   and x.func.attr in ("rollback", "commit")
                   for h in t.handlers for x in ast.walk(h)):
                continue
            # innermost enclosing function only
            if any(isinstance(o, (ast.FunctionDef, ast.AsyncFunctionDef))
                   and o is not fnnode
                   and o.lineno <= t.lineno <= (o.end_lineno or 0)
                   for o in ast.walk(fnnode)):
                continue
            risky = sorted({c for c in _window_calls(fnnode, t)
                            if c in tainted_names
                            or any(d in c for d in DIRECT)})
            rows.append((os.path.relpath(path, REPO), t.lineno,
                         fnnode.name, risky))
    return rows


@pytest.fixture(scope="module")
def sites(tainted):
    out = []
    for dirpath, _d, files in os.walk(BACKEND):
        if "__pycache__" in dirpath:
            continue
        for fn in sorted(files):
            if fn.endswith(".py"):
                out.extend(_scan(os.path.join(dirpath, fn), tainted))
    return out


# --------------------------------------------------------------------------
# the rule
# --------------------------------------------------------------------------
def test_the_scan_actually_found_the_sites(sites, tainted):
    """Presence half.

    The rule below is an ABSENCE, and an absence over an empty scan passes for
    free -- this repo's standing trap. These floors are far below the real
    counts (around 150 sites and well over a thousand reachable senders), so
    they fail only if the parser or the taint closure has broken.
    """
    assert len(sites) >= 100, (
        f"only {len(sites)} try-blocks with a session write were found; the "
        f"scanner is broken, and every assertion below is passing vacuously")
    assert len(tainted) >= 200, (
        f"only {len(tainted)} functions reach a send; the taint closure is "
        f"broken and nothing can be reported as risky")
    for anchor in ("_log_email", "send_cancellation_emails",
                   "delete_gig_completely", "cleanup_hold_records"):
        assert anchor in tainted, (
            f"{anchor} is no longer seen as reaching a send -- it does, and "
            f"it is how these windows get flagged")


def test_nothing_sends_while_the_lock_is_held(sites):
    """The rule itself."""
    bad = [(f, ln, fn, r) for f, ln, fn, r in sites if r]
    assert not bad, (
        "these swallowed session writes reach a SEND before anything commits "
        "or rolls back, so `_log_email`'s own session blocks for the full "
        "10s busy_timeout and loses the record of mail already sent -- and in "
        "the scheduler process, one unreleased lock has cost a whole hourly "
        "sweep:\n"
        + "\n".join(f"  {f}:{ln}  {fn}  ->  {', '.join(r[:5])}" for f, ln, fn, r in bad)
        + "\n\nThe fix is per-site and a rollback is often NOT available: "
          "where substantive work is pending, HOIST a commit above the "
          "cleanup instead; where the write should not happen at all, delete "
          "it. See this file's docstring.")


# --------------------------------------------------------------------------
# the three false positives, pinned as decisions
# --------------------------------------------------------------------------
@pytest.mark.parametrize("fname,why", [
    ("recheck_standing_availability",
     "its three statements are SELECTs written as `\"...\" % binds`; reading "
     "the literal's first word is what keeps them out"),
    ("run_quarterly_affiliate_payouts",
     "its handler records `transfer_failed` and COMMITS, which releases the "
     "lock just as a rollback would"),
    ("list_gigs",
     "a read-only endpoint whose SELECTs say `deleted_at IS NULL`; matching "
     "the verb as a substring reported six such GETs as writes"),
])
def test_the_known_false_positives_stay_out(sites, fname, why):
    hits = [(f, ln) for f, ln, fn, r in sites if fn == fname and r]
    assert not hits, (
        f"{fname} is being reported again at {hits}. It is not an offender: "
        f"{why}. A sweep that cries wolf gets switched off, which is the "
        f"failure mode behind every absence assertion in this file.")


def test_a_swallowed_write_is_still_detected_at_all(tainted):
    """Negative control: the scanner must see a deliberately-built offender.

    Every assertion above says "nothing found". This builds the exact shape
    the sweep exists to catch and requires it to be caught -- otherwise a
    predicate that quietly stopped matching would read as a clean tree.
    """
    import tempfile
    src = '''
def pretend_handler(db, gig_id):
    try:
        db.execute(text("INSERT INTO gig_email_log (gig_id) VALUES (:gid)"), {"gid": gig_id})
    except Exception as e:
        logger.warning("swallowed: %s", e)
    send_cancellation_emails(db, {"id": gig_id})
    return True
'''
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "offender.py")
        open(p, "w", encoding="utf-8").write(src)
        rows = _scan(p, tainted)
    assert rows, "the scanner did not even see the swallowed write"
    assert any(r for _f, _ln, _fn, r in rows), (
        "the scanner saw the swallowed write but not the send after it -- "
        "the window analysis is broken, so every absence above is vacuous")


# --------------------------------------------------------------------------
# gig 794: an UNCOMMITTED write, which the sweep above structurally cannot see
# --------------------------------------------------------------------------
GIGS = os.path.join(BACKEND, "routes", "gigs.py")

# Everything in `delete_gig_with_slots` that tells somebody.
_SENDS = ("notify_artist_team", "notify_venue_team", "create_notification",
          "send_cancellation_emails", "notify_waitlist",
          "fire_cancelled_gig_blast")


def _fn(path, name):
    src = open(path, encoding="utf-8").read()
    for n in ast.walk(ast.parse(src)):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name:
            return n
    raise AssertionError(f"{name} not found in {os.path.basename(path)}")


def test_the_cancel_button_commits_before_it_tells_anybody():
    """`DELETE /api/gigs/{id}/with-slots` must commit before the first send.

    This needs its own assertion, and the reason is the useful part: the sweep
    above only examines try-blocks that SWALLOW a write, and what cost gig 794
    its 31 seconds was an *uncommitted* one -- `delete_gig_completely` commits
    near its top and then runs every core DELETE after it, leaving them open
    across every cancellation email. Removing the boundary commit therefore
    survives the sweep; both mutations of it did, which is why this is here.

    Broadening the sweep to every uncommitted write before a send is not the
    answer -- that is most endpoints in the tree, and a sweep that cries wolf
    gets switched off. So the boundary is pinned where it matters: on the one
    button a venue presses most, which had no commit of its own at all and was
    being persisted by `log_admin_action`'s, at the very end of the request,
    inside `except Exception: pass`.

    Pinned by POSITION, because presence is not the property: a commit after
    the sends is exactly the bug.
    """
    fn = _fn(GIGS, "delete_gig_with_slots")

    # The branch that decides reset-vs-delete.
    branch = None
    for n in ast.walk(fn):
        if isinstance(n, ast.If):
            t = ast.dump(n.test)
            if "keep_open" in t and "keep_cancelled" in t:
                span = (n.end_lineno or n.lineno) - n.lineno
                if branch is None or span > branch[1]:
                    branch = (n, span)
    assert branch, ("the keep_open / keep_cancelled branch is gone from "
                    "delete_gig_with_slots; this test needs repointing")
    branch = branch[0]

    # Its siblings, after it.
    rest = []
    for parent in ast.walk(fn):
        for body in _stmt_lists(parent):
            for i, st in enumerate(body):
                if st is branch:
                    rest = body[i + 1:]
                    break
            if rest:
                break
        if rest:
            break
    assert rest, "nothing follows the branch, so nothing is being asserted"

    commit_at = send_at = None
    for st in rest:
        calls = set(_calls(st))
        if commit_at is None and _releases(st):
            commit_at = st.lineno
        if send_at is None and (calls & set(_SENDS)):
            send_at = st.lineno
        if commit_at is not None and send_at is not None:
            break

    assert send_at is not None, (
        "no send was found after the cancel branch -- either the "
        "notification block moved or _SENDS needs updating; as written this "
        "test would now pass without checking anything")
    assert commit_at is not None, (
        "delete_gig_with_slots no longer commits between deciding the "
        "cancellation and telling anybody about it. In the full-delete branch "
        "NOTHING else commits: delete_gig_completely commits near its top and "
        "runs its core DELETEs after, and get_db only closes (which rolls "
        "back) -- so the gig was being persisted by log_admin_action at the "
        "very end of the request, wrapped in `except Exception: pass`. That "
        "is both a 31-second request with every email_log row lost (gig 794, "
        "2026-12-15) and a delete that silently does not happen if one audit "
        "INSERT fails.")
    assert commit_at < send_at, (
        f"the commit at line {commit_at} comes AFTER the first send at line "
        f"{send_at}. That is the bug exactly: every `_log_email` below it "
        f"opens its own session and blocks on this request's write lock for "
        f"the full 10s busy_timeout, once per recipient.")


# --------------------------------------------------------------------------
# the window that escapes into the CALLER
# --------------------------------------------------------------------------
#: Helpers whose swallowed write is followed by NO commit before they return,
#: and whose callers then send. The sweep at the top of this file is scoped to
#: one function, so it cannot see these: the send is in the caller.
#:
#: Found by a second pass that follows an escaping window one level up by name
#: -- a reading list, not a gate. It is not shipped as a sweep because after
#: every true positive was fixed it still reported three outer, function-wide
#: `try:` blocks whose bodies commit internally, and an allowlist of three
#: names would mask the next real fault in those same functions. What IS
#: pinned is the outcome: each of these handlers must still let the lock go.
_ESCAPING = [
    ("routes/gigs.py", "_delete_flyer_if_no_bookings_remain",
     "returns into cancel_slot / cancel_gig / delete_gig_with_slots, each of "
     "which then sends the cancellation emails"),
    ("routes/gigs.py", "_remove_artist_logo_from_flyer",
     "same cancel paths, one level further down"),
    ("routes/waitlist.py", "_clear_waitlist_offer_notification",
     "leave_waitlist and respond_to_offer both call advance_waitlist_offer "
     "straight afterwards, which offers the night to the next artist"),
    ("routes/waitlist.py", "notify_waitlist",
     "its offer-cycle reset went uncommitted on the failure path, and it "
     "returns into cancel_gig / deny_booking / fire_cancelled_gig_blast"),
    ("services/venue_lineup.py", "mark_needs_reaffirm",
     "its own comment says the email is what matters -- and that email is "
     "what the held lock was costing an email_log row"),
    ("scheduler.py", "process_waitlist_expirations",
     "the per-row loop advances the offer, i.e. sends, in the same body; and "
     "this is the unit whose hourly sweep a held lock killed on 2026-12-07"),
]


@pytest.mark.parametrize("relpath,fname,why", _ESCAPING,
                         ids=[f"{m.split('/')[-1]}:{f}" for m, f, _ in _ESCAPING])
def test_an_escaping_window_still_lets_the_lock_go(relpath, fname, why):
    """Every handler over a session write in these helpers must release.

    `release` means commit OR rollback -- both free the lock, and which one is
    right is per site. Five of these commit first and fall back to rolling
    back, because their success path commits unconditionally and so already
    makes the caller's pending work durable: rolling back would discard what
    succeeding would have kept, and an asymmetry between the two paths is its
    own bug. `process_waitlist_expirations` owns its session, so a plain
    rollback is correct there and nothing of a caller's is at stake.
    """
    fn = _fn(os.path.join(BACKEND, *relpath.split("/")), fname)
    offenders = []
    for t in ast.walk(fn):
        if not isinstance(t, ast.Try):
            continue
        if not any(_is_session_write(s) for s in t.body):
            continue
        # INNERMOST blocks only. An outer wrapper's release is its nested
        # structure's business: `process_waitlist_expirations` wraps
        # everything in one `try:` whose body holds a `try/finally` that
        # closes the session, and demanding a handler on the wrapper would be
        # pinning a fix that function does not need.
        if any(isinstance(inner, ast.Try) and inner is not t
               and any(_is_session_write(s) for s in inner.body)
               for inner in ast.walk(t)):
            continue
        if any(_releases(x) for h in t.handlers for x in ast.walk(h)):
            continue
        # `finally: db.close()` releases it too -- closing a session rolls
        # back. That is how `process_waitlist_expirations`' two outer blocks
        # are safe, and requiring a handler there would be pinning a fix the
        # function does not need.
        if any(isinstance(x, ast.Call) and isinstance(x.func, ast.Attribute)
               and x.func.attr == "close"
               and isinstance(x.func.value, ast.Name)
               and x.func.value.id in ("db", "session")
               for st in getattr(t, "finalbody", []) or []
               for x in ast.walk(st)):
            continue
        offenders.append(t.lineno)
    assert not offenders, (
        f"{fname} has a session write at line(s) {offenders} whose handler "
        f"neither commits nor rolls back, so SQLite's write lock is still "
        f"held when the function returns -- and {why}. `_log_email` opens its "
        f"own SessionLocal per message, so it then waits the full 10s "
        f"busy_timeout and loses the record of mail that did go out.")


def test_the_escape_list_is_not_empty_and_the_helpers_still_exist():
    """Presence half for the list above -- an empty parametrize passes."""
    assert len(_ESCAPING) >= 6
    for relpath, fname, _why in _ESCAPING:
        path = os.path.join(BACKEND, *relpath.split("/"))
        assert os.path.exists(path), f"{relpath} moved"
        _fn(path, fname)          # raises if the function is gone

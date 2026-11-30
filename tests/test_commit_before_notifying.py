"""A route must commit its decision before it talks to the outside world.

2026-11-20, the owner: *"trying to revoke artist preferred status...the
button doesn't do anything, then 10 seconds later get the popup 'Could not
revoke preferred status. Please try again.'"*

The journal said `sqlite3.OperationalError: database is locked`, raised by
the route's OWN `UPDATE preferred_artists SET status = 'revoked'`. SQLite
takes one writer. `db.commit()` sat after the email loop, so the
transaction was held open across several seconds of SMTP per recipient
while `EmailService` wrote `email_log` on a different connection
("email_log write failed: database is locked"). The second click could not
get the lock at all.

Two costs, and the second is the one that matters: the venue could not
revoke, AND four real artists were emailed "your preferred status ended"
for a change that never committed. Each retry sent them again.

This is the lesson CLAUDE.md already records for `_claim_once` ("Claim
everything first, then open the session"), one route along. The rule here:
**do the database work, commit, and only then send.**
"""
import io
import pathlib
import re

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent

# Routes that change something AND then tell somebody about it. The shape
# is what is being held, not these three functions -- a fourth added later
# with the same ordering is the regression.
ROUTES = [
    ("backend/routes/preferred_artists.py", "approve_preferred_artist"),
    ("backend/routes/preferred_artists.py", "deny_preferred_artist"),
    ("backend/routes/preferred_artists.py", "revoke_preferred_artist"),
]


def _body(rel, name):
    src = io.open(ROOT / rel, encoding="utf-8").read()
    lines = src.split("\n")
    m = re.search(r"^def " + name + r"\(", src, re.M)
    assert m, f"{rel}: {name} is gone"
    start = src[:m.start()].count("\n")
    end = start + 1
    while end < len(lines) and not lines[end].startswith("def "):
        end += 1
    return lines[start:end]


@pytest.mark.parametrize("rel,name", ROUTES)
def test_the_decision_is_committed_before_anyone_is_emailed(rel, name):
    body = _body(rel, name)
    sends = [i for i, l in enumerate(body)
             if "send_notification_email" in l and not l.strip().startswith("#")]
    commits = [i for i, l in enumerate(body)
               if "db.commit()" in l and not l.strip().startswith("#")]
    assert sends, f"{name} no longer emails -- re-check this test"
    assert commits, f"{name} does not commit at all"
    assert min(commits) < min(sends), (
        f"{name} sends email at line {min(sends)} of its body but does not "
        f"commit until {min(commits)}. SQLite takes one writer, so the "
        f"transaction is held open across the whole SMTP round trip -- "
        f"which is how the revoke button started answering 'database is "
        f"locked' ten seconds after the click, having already emailed the "
        f"artist about a change that never landed."
    )


@pytest.mark.parametrize("rel,name", ROUTES)
def test_no_write_happens_after_the_first_email(rel, name):
    """Committing early is only half of it: a write that runs AFTER the
    send re-opens a transaction and holds the lock again for the rest of
    the loop. Notification INSERTs belong before the commit with
    everything else."""
    body = _body(rel, name)
    sends = [i for i, l in enumerate(body) if "send_notification_email" in l]
    first = min(sends)
    after = [(i, l.strip()) for i, l in enumerate(body[first:], start=first)
             if re.search(r"text\(\s*\"\"\"\s*(INSERT|UPDATE|DELETE)", l)
             or re.search(r'text\(\s*"(INSERT|UPDATE|DELETE)', l)]
    assert not after, (
        f"{name} writes to the database after it starts sending email: "
        + "; ".join(f"line {i}: {t[:70]}" for i, t in after)
    )


def test_the_revoke_button_surfaces_the_real_reason():
    """The frontend threw the reason away. `if (response.ok) ... else
    <generic string>` is the pattern CLAUDE.md says to migrate: it discards
    FastAPI's `detail`, so a venue staring at "Please try again" had no way
    to know the server had said `database is locked` -- and neither did I
    until the journal was read."""
    js = io.open(ROOT / "app/static/js/my-artists.js", encoding="utf-8").read()
    code = "\n".join(l for l in js.split("\n")
                     if not l.strip().startswith("//"))
    i = code.index("async revokePreferred(")
    handler = code[i:i + 2600]
    assert "apiPutSafe" in handler, (
        "the revoke handler must use the error-surfacing helper")
    assert "error.message" in handler, (
        "the failure message must carry the backend's own reason")


@pytest.mark.parametrize("rel,name", ROUTES)
def test_a_commit_sits_between_the_last_write_and_the_first_email(rel, name):
    """The precise invariant, and stronger than "some commit comes first":
    the transaction must be CLOSED when the first email goes out. A commit
    that happens to sit earlier than an unrelated later write proves
    nothing.

    Comment lines are excluded, because a line of prose containing
    `db.commit()` is not a commit -- my first mutation run deleted exactly
    such a comment and reported the mutant as surviving. That is the sixth
    time in this codebase a test or a harness has matched its own
    documentation; `tests/test_pay_tbd.py:_js_code_lines` is the JS
    equivalent."""
    body = [l for l in _body(rel, name) if not l.strip().startswith("#")]
    sends = [i for i, l in enumerate(body) if "send_notification_email" in l]
    assert sends, f"{name} no longer emails -- re-check this test"
    first_send = min(sends)

    writes = [i for i, l in enumerate(body[:first_send])
              if re.search(r'text\(\s*"{1,3}\s*(INSERT|UPDATE|DELETE)', l)]
    assert writes, (
        f"{name} sends email but writes nothing before it -- re-check this "
        f"test, the route may have been restructured")
    last_write = max(writes)

    commits = [i for i, l in enumerate(body)
               if "db.commit()" in l and last_write < i < first_send]
    assert commits, (
        f"{name}: its last database write is at body line {last_write} and "
        f"its first email at {first_send}, with NO commit between them. The "
        f"transaction is therefore open across the SMTP round trip, which "
        f"on SQLite means every other writer gets 'database is locked' -- "
        f"and the artist is told about a change that has not landed."
    )


def test_a_preferred_notification_renders_its_own_stored_message():
    """2026-11-20, the owner: *"why are their two noticies for aztec has
    approved...and 2 different revoked messages?"*

    Each of these events writes TWO rows, one per side, and the stored
    text is already side-specific -- "You approved X" to the venue, "X has
    approved you" to the artist. The client discarded both and rebuilt ONE
    sentence from the `notification_type`, so the pair rendered identically
    and read as a duplicate.

    Rebuilding a message the server already wrote can only lose
    information, and it is the same principle as the owner's rule about
    email templates: the stored text IS the record of what the user was
    told."""
    import io as _io
    js = _io.open(ROOT / "app/static/js/activity-center.js",
                  encoding="utf-8").read()
    code = "\n".join(l for l in js.split("\n")
                     if not l.strip().startswith("//"))
    i = code.index("switch (n.notification_type)")
    sw = code[i:i + 2000]

    # No hand-built sentence for the preferred_* family.
    assert "has approved ${artistLink} as a preferred artist" not in sw, (
        "the approved notification is being rebuilt from its type again, "
        "so the venue's row and the artist's row will read the same")
    assert "has denied ${artistLink} preferred artist request" not in sw
    # All four render what the server stored.
    for t in ("preferred_approved", "preferred_denied", "preferred_revoked",
              "preferred_request"):
        assert f"case '{t}':" in sw, f"{t} lost its case"
    assert "return n.message ? linkify(n.message)" in sw, (
        "the preferred family must render the stored message")


def test_the_venue_sees_its_own_preferred_notices():
    """2026-11-20, the owner: *"Venue activity center I don't see any of
    the approved/revoked notices."*

    Each of these events writes TWO rows with the SAME
    `notification_type`, and the venue-side filter keyed on that type -- so
    the heuristic meant to hide the ARTIST's copy hid the VENUE'S OWN copy
    with it. A venue never saw "You approved X" or "You revoked X".

    `entity_type` is stamped on every row these routes write now -- the
    two remaining raw inserts name the column, and the rest go through
    the stamping helpers -- so a row that says which side it is settles
    it. The type heuristic is confined to legacy rows, and for those the
    message is the tell -- except for `preferred_request`, whose two sides
    carry different TITLES and whose artist copy also starts with "You".
    Reusing the message test there put the artist's row back on the venue's
    page, which `tests/test_preferred_request_js.py` caught."""
    import io as _io
    py = _io.open(ROOT / "backend/routes/preferred_artists.py",
                  encoding="utf-8").read()
    # Every notification insert names `entity_type` in its COLUMN list.
    # Counting the params dict instead would miss the two request inserts,
    # which set the side as a SQL literal ('venue' / 'artist') rather than
    # as a bound parameter -- my first version of this test did exactly
    # that and reported 6 of 8.
    import re as _re
    blocks = [m.start() for m in
              _re.finditer(r"INSERT INTO notifications", py)]
    # Not a fixed count. Six of the eight became helper calls on
    # 2026-11-30 -- `notify_artist_team` / `notify_venue_team` /
    # `create_notification`, which stamp the side themselves -- so
    # `== 8` was pinning the shape of the code rather than the rule, and
    # would have failed on the fix while still passing on a ninth
    # unstamped insert. The rule is that whatever inserts are left name
    # the column; the helper door is swept by
    # `tests/test_activity_center_sides.py` and
    # `tests/test_every_notification_knows_its_side.py`.
    assert blocks, "preferred_artists.py writes no notifications at all"
    missing = []
    for i, start in enumerate(blocks):
        cols = py[start:py.index("VALUES", start)]
        if "entity_type" not in cols:
            missing.append(py[start:start + 90].split("\n")[1].strip()[:60])
    assert not missing, (
        "these notification inserts do not record which side they are, so "
        "the venue-side filter falls back to the type heuristic and hides "
        "the venue's own copy:\n  " + "\n  ".join(missing))

    js = _io.open(ROOT / "app/static/js/activity-center.js",
                  encoding="utf-8").read()
    code = "\n".join(l for l in js.split("\n")
                     if not l.strip().startswith("//"))
    # A stamped row is never treated as artist-side by the heuristic.
    assert "_stamped ? false :" in code, (
        "a row that states its own side must bypass the type heuristic")
    # And the request type is not swept into the message heuristic.
    assert "_reqArtistSide" in code and "_otherArtistSide" in code, (
        "preferred_request must keep its title discriminator rather than "
        "share the message heuristic")

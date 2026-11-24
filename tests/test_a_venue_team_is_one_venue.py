"""Every user on a venue sees everything the venue sees.

2026-11-24, the owner: *"yes make sure all users of a Venue see
everything, they are all one in the same. just double check! all emails,
all site notifications, everything."*

What prompted it: Wolfe Canyon is owned by the founder's account with the
venue's own manager on it as an `entity_users` member. An artist asked to
be preferred. She got the EMAIL -- that path already fanned out -- and had
ZERO in-app notifications, because it wrote one row for `venues.user_id`.

An audit of every notification and email sender in `backend/` then found
twelve more, four of them BLOCKING actions: both "Booking Approval
Needed" notices and both "Countersign Needed" ones. The person who had to
act was the person not told.

This file holds the rule rather than the instances: the scan below fails
if any venue-directed sender goes to the owner alone. The instances are
covered by the behavioral tests in `tests/test_showcases.py`.
"""
import io
import os
import re

import pytest

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BACKEND = os.path.join(ROOT_DIR, "backend")

# A send site: an in-app notification or an email.
SEND = re.compile(
    r"INSERT INTO notifications|create_notification\s*\(|"
    r"send_notification_email\s*\(|notify_entity\s*\(")

# A venue fan-out: the shared helper, or `get_all_entity_users` for a
# venue under any local alias (five files import it under one).
FANOUT = re.compile(
    r"notify_venue_team\s*\(|"
    r"\w*get_all_entity_users\w*\s*\(\s*[^,)]+,\s*['\"]venue['\"]|"
    r"_gaeu\w*\s*\(\s*[^,)]+,\s*['\"]venue['\"]")

# The function reaches for a venue's OWNER specifically.
VENUE_OWNER = re.compile(
    r"v\.user_id|venues\.user_id|user_id\s+FROM\s+venues|"
    r"venue_info\[.user_id.\]|venue_data\[.user_id.\]|venue\[.user_id.\]|"
    r"venue_user_id|venue_owner")

# Senders that are CORRECTLY addressed to one person, with the reason.
ALLOWED = {
    # You invite one specific person onto the team; fanning this out would
    # mail the whole venue somebody else's invitation link.
    ("backend/routes/entity_users.py", "reinvite_user"),
    ("backend/routes/entity_users.py", "_invite_user_to_entity"),
}


def _functions(src):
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


def _venue_senders():
    """(relpath, function, line, fans_out) for every venue-directed sender."""
    found = []
    for dirpath, _dirs, files in os.walk(BACKEND):
        if "__pycache__" in dirpath:
            continue
        for fn in sorted(files):
            if not fn.endswith(".py"):
                continue
            path = os.path.join(dirpath, fn)
            src = io.open(path, encoding="utf-8").read()
            if not SEND.search(src):
                continue
            fns, lines = _functions(src)
            for name, a, b in fns:
                body = "\n".join(lines[a:b])
                if not SEND.search(body) or not VENUE_OWNER.search(body):
                    continue
                found.append((os.path.relpath(path, ROOT_DIR), name, a + 1,
                              bool(FANOUT.search(body))))
    return found


def test_no_venue_sender_tells_the_owner_alone():
    senders = _venue_senders()
    # Positive control: the scan has to be FINDING things, or an empty
    # result reads as "all clear". Nineteen were found when written.
    assert len(senders) >= 12, (
        "the scan found almost nothing, so it is not scanning: %r" % senders)

    offenders = [s for s in senders
                 if not s[3] and (s[0], s[1]) not in ALLOWED]
    assert not offenders, (
        "these tell the venue OWNER and nobody else on the venue:\n  "
        + "\n  ".join("%s:%s  %s" % (o[0], o[2], o[1]) for o in offenders))


def test_the_allowed_single_recipient_senders_still_exist():
    """An exemption for a function that has been renamed or deleted is an
    exemption that silently covers nothing -- or worse, covers a new
    function that happens to take the old name."""
    names = {(s[0], s[1]) for s in _venue_senders()}
    for entry in ALLOWED:
        assert entry in names, (
            "%s no longer matches a venue-directed sender; re-check whether "
            "it still needs its exemption" % (entry,))


def test_the_helper_fans_out_and_can_exclude_the_actor(db):
    """The two things `notify_venue_team` promises."""
    from backend.services.notification_service import notify_venue_team
    from sqlalchemy import text
    import uuid

    ids = []
    for who in ("Owner", "Manager"):
        # `password_hash` is NOT NULL under this conftest's schema, which
        # is stricter than tests/test_showcases.py's own `db` fixture.
        db.execute(text("""INSERT INTO users (first_name, email, password_hash)
                           VALUES (:n, :e, 'x')"""),
                   {"n": who, "e": "%s-%s@x.example" % (who, uuid.uuid4().hex[:6])})
        ids.append(db.execute(
            text("SELECT id FROM users ORDER BY id DESC LIMIT 1")).scalar())
    db.execute(text("INSERT INTO venues (user_id, venue_name) "
                    "VALUES (:u, 'The Room')"), {"u": ids[0]})
    vid = db.execute(text("SELECT id FROM venues ORDER BY id DESC LIMIT 1")).scalar()
    db.execute(text("""INSERT INTO entity_users
                         (entity_type, entity_id, user_id, role, added_by_user_id)
                       VALUES ('venue', :v, :u, 'member', :o)"""),
               {"v": vid, "u": ids[1], "o": ids[0]})
    db.commit()

    n = notify_venue_team(db, vid, "t", "Title", "Body")
    db.commit()
    assert n == 2, n
    got = sorted(r[0] for r in db.execute(
        text("SELECT user_id FROM notifications WHERE venue_id = :v"),
        {"v": vid}))
    assert got == sorted(ids), got

    # ...and the actor can be left out, for the money paths whose existing
    # row is a receipt addressed to whoever acted.
    db.execute(text("DELETE FROM notifications WHERE venue_id = :v"), {"v": vid})
    db.commit()
    n2 = notify_venue_team(db, vid, "t", "Title", "Body",
                           exclude_user_id=ids[0])
    db.commit()
    assert n2 == 1, n2
    got2 = [r[0] for r in db.execute(
        text("SELECT user_id FROM notifications WHERE venue_id = :v"),
        {"v": vid})]
    assert got2 == [ids[1]], got2


def test_a_venue_with_no_users_is_not_an_exception(db):
    """A tombstoned venue notifies nobody and must not raise: these calls
    sit inside booking and payment paths."""
    from backend.services.notification_service import notify_venue_team
    from sqlalchemy import text
    db.execute(text("INSERT INTO venues (user_id, venue_name) "
                    "VALUES (NULL, 'Gone')"))
    vid = db.execute(text("SELECT id FROM venues ORDER BY id DESC LIMIT 1")).scalar()
    db.commit()
    assert notify_venue_team(db, vid, "t", "T", "B") == 0

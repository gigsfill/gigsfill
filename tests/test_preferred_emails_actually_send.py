"""The preferred-artist emails are built by running them, not by reading them.

2026-11-21, the owner: *"And, the emails didn't come through, so something
is not quite right."*

They had not come through since 2026-11-20, and the journal said exactly
why:

    WARNING:gigsfill.preferred_artists:preferred-artist email dispatch
    failed (silent-pass replaced by log): unsupported operand type(s) for
    ** or pow(): 'str' and 'dict'

My own bug, in four variables dicts. A patch added the mode variables as

    'requires_w9': _w9_flag        <- no trailing comma

    # True wording for this venue's mode
    **_bmode_vars,

and Python read that as `_w9_flag ** _bmode_vars`: exponentiation of a
string by a dict. Every approve, deny and revoke email raised on the way
out, into an `except` that logs and moves on.

**Why the existing tests passed.** `test_preferred_wording_follows_the_mode`
checks that the string "booking_vars" appears within 1,800 characters of
each send, and `tests/test_no_undefined_names.py` checks names resolve.
Neither EXECUTES the dict. A structural test cannot see an operator fault,
and the full 3,219-test suite was green across the whole outage.

So this file runs the three endpoints with a recording EmailService and
asserts what each send actually received. It is slower and clumsier than a
grep, and it is the only shape that catches this class of fault -- which is
the lesson, not the comma.
"""
import itertools

import pytest
from sqlalchemy import text
from starlette.requests import Request

from backend.routes import preferred_artists as pa

_ips = itertools.count()


class _Venue:
    """The venue's own login."""
    id = 1001


def _req():
    n = next(_ips)
    return Request({"type": "http", "http_version": "1.1", "method": "PUT",
                    "path": "/x", "raw_path": b"/x", "query_string": b"",
                    "root_path": "", "scheme": "http",
                    "headers": [(b"host", b"testserver")],
                    "client": (f"10.44.{n // 256 % 256}.{n % 256}", 1234),
                    "server": ("testserver", 80), "app": None})


class _RecordingEmail:
    """Stands in for EmailService and keeps every send.

    `enabled` is True so the senders take the path they take in production;
    nothing leaves the process. CLAUDE.md's rule about never mailing a real
    user is satisfied by intercepting the transport, which is what this is.
    """

    instances = []

    def __init__(self, *a, **kw):
        self.sent = []
        self.raw = []
        self.enabled = True
        _RecordingEmail.instances.append(self)

    def send_notification_email(self, user_email=None, user_id=None,
                                notification_type=None, variables=None,
                                **kw):
        self.sent.append({"to": user_email, "type": notification_type,
                          "variables": dict(variables or {})})
        return True

    def _send_raw_email(self, to_email=None, subject=None, html_body=None,
                        **kw):
        self.raw.append({"to": to_email, "subject": subject})
        return True

    @classmethod
    def all_sends(cls):
        out = []
        for inst in cls.instances:
            out.extend(inst.sent)
        return out


@pytest.fixture
def pref(db, monkeypatch):
    _RecordingEmail.instances = []
    monkeypatch.setattr("backend.email_service.EmailService", _RecordingEmail)
    for col in ("request_note TEXT", "decision_note TEXT"):
        try:
            db.execute(text(f"ALTER TABLE preferred_artists ADD COLUMN {col}"))
        except Exception:
            db.rollback()
    db.execute(text(
        "INSERT INTO users (id, email, password_hash) VALUES "
        "(1000, 'artist@x.test', 'x'), (1001, 'venue@x.test', 'x')"))
    db.execute(text(
        "INSERT INTO artists (id, user_id, name) VALUES "
        "(60, 1000, 'Fridays Past')"))
    db.execute(text(
        "INSERT INTO venues (id, user_id, venue_name) VALUES "
        "(61, 1001, 'The Aztec Shawnee Theater')"))
    db.commit()
    return db


def _row(db, status="pending", pid=70):
    db.execute(text(
        "INSERT INTO preferred_artists (id, venue_id, artist_id, status) "
        "VALUES (:id, 61, 60, :s)"), {"id": pid, "s": status})
    db.commit()
    return pid


def _types(sends):
    return sorted(s["type"] for s in sends)


# ── the three decisions, run for real ──────────────────────────────────
def test_approving_actually_sends_both_emails(pref, caplog):
    _row(pref, "pending")
    pa.approve_preferred_artist(70, _req(), {"decision_note": ""},
                                db=pref, user=_Venue())
    sends = _RecordingEmail.all_sends()
    assert sends, (
        "the approval sent NOTHING. The dispatch block raises and logs: "
        + "; ".join(r.message for r in caplog.records) or "(no log)")
    assert "artist_preferred_approved" in _types(sends), _types(sends)
    assert "venue_preferred_approved" in _types(sends), _types(sends)


def test_denying_actually_sends_both_emails(pref, caplog):
    _row(pref, "pending")
    pa.deny_preferred_artist(70, _req(), {"decision_note": ""},
                             db=pref, user=_Venue())
    sends = _RecordingEmail.all_sends()
    assert sends, "the denial sent nothing"
    assert "artist_preferred_denied" in _types(sends), _types(sends)


def test_revoking_actually_sends(pref, caplog):
    _row(pref, "approved")
    pa.revoke_preferred_artist(70, _req(), db=pref, user=_Venue())
    sends = _RecordingEmail.all_sends()
    assert sends, "the revoke sent nothing"
    assert any("revoked" in s["type"] for s in sends), _types(sends)


# ── and the dispatch block did not swallow an exception ────────────────
@pytest.mark.parametrize("action,status", [
    ("approve", "pending"), ("deny", "pending"), ("revoke", "approved")])
def test_no_decision_logs_a_dispatch_failure(pref, caplog, action, status):
    """The `except` around these sends logs rather than raising, which is
    right -- a failed email must not undo an approval. It also means a
    fault in there is invisible unless something reads the log. This does.
    """
    import logging
    caplog.set_level(logging.WARNING)
    _row(pref, status)
    fn = {"approve": pa.approve_preferred_artist,
          "deny": pa.deny_preferred_artist,
          "revoke": pa.revoke_preferred_artist}[action]
    if action == "revoke":
        fn(70, _req(), db=pref, user=_Venue())
    else:
        fn(70, _req(), {"decision_note": ""}, db=pref, user=_Venue())

    bad = [r.message for r in caplog.records
           if "email dispatch failed" in r.message]
    assert not bad, f"{action} logged a dispatch failure: {bad}"


# ── every send carries the mode variables ──────────────────────────────
@pytest.mark.parametrize("action,status", [
    ("approve", "pending"), ("deny", "pending"), ("revoke", "approved")])
def test_every_send_carries_the_booking_mode_variables(pref, action, status):
    """The reason those dicts were edited at all: each of these templates
    carries both a `venue_books` and an `artist_books` section, and a
    section whose variable never arrives collapses -- so the email goes out
    missing the one sentence that says what preferred status means at this
    venue. The deny block computed the variables and passed neither."""
    _row(pref, status)
    fn = {"approve": pa.approve_preferred_artist,
          "deny": pa.deny_preferred_artist,
          "revoke": pa.revoke_preferred_artist}[action]
    if action == "revoke":
        fn(70, _req(), db=pref, user=_Venue())
    else:
        fn(70, _req(), {"decision_note": ""}, db=pref, user=_Venue())

    sends = _RecordingEmail.all_sends()
    assert sends, f"{action} sent nothing"
    for s in sends:
        v = s["variables"]
        assert "venue_books" in v and "artist_books" in v, (
            f"{s['type']} was sent without the mode variables, so one of "
            f"its two sentences will silently vanish: {sorted(v)}")
        # Complementary, never both and never neither: the renderer has no
        # inverse section, which is why there are two variables.
        assert bool(v["venue_books"]) != bool(v["artist_books"]), (
            f"{s['type']} got venue_books={v['venue_books']!r} "
            f"artist_books={v['artist_books']!r}")


def test_the_module_contains_no_exponentiation_at_all(pref):
    """The shape to refuse, not just today's four instances. There is no
    legitimate `**` arithmetic in a routes module, so any `BinOp(Pow)` here
    is a `**kwargs` splat that lost its preceding comma -- which is a
    TypeError at runtime and invisible to every structural test."""
    import ast
    import inspect
    tree = ast.parse(inspect.getsource(pa))
    pows = [n.lineno for n in ast.walk(tree)
            if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Pow)]
    assert not pows, (
        "exponentiation in preferred_artists.py at line(s) "
        f"{pows} -- almost certainly a `**splat` after a missing comma")

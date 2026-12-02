"""A preferred-artist invitation can be answered, and taken back.

2026-12-02, three reports in a row, all with the same cause:

  1. *"on the Search Artists page ... after I send, this button should
     change to 'Invitation Sent' or something we already have this built
     somewhere I think!"*
  2. *"The 'Review Invitation' button takes me to the artist page on
     gigsfill ... i think we should have a splash page with Accept and
     Decline buttons"*
  3. *"after preferred request send by venue, that artist should be
     listed under My Artists ... and it should show the status, a Revoke
     button"*

ONE ROOT CAUSE. `preferred_artists.status = 'invited'` has existed since
2026-09-29 -- `make_artist_preferred` writes it, and its docstring is
careful about why -- and **no venue-facing surface ever read it**. The
feed returned the row; `venue.create-gigs.js` kept only the `approved`
ids; `my-artists.js` had no filter arm and no `statusBadge` branch; and
the invitation email's button pointed at the act's OWN profile page, so
the one email asking for a decision landed somewhere with no decision on
it. The accept/decline endpoints were already there and nothing pointed
at them.

This file pins the server half: the withdrawal (a new door, with its own
email), and the enrichment the splash page needs. The page itself is
static and is checked by `tests/js/an_invitation_is_answerable.js`.
"""
import pytest
from sqlalchemy import text


@pytest.fixture
def invited(db):
    """A venue that has invited an artist, and a second artist it has not."""
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password_hash)
        VALUES (1200,'V','O','v1200@t.test','h'),
               (1201,'A','O','a1200@t.test','h'),
               (1202,'B','O','b1200@t.test','h')"""))
    db.execute(text("""
        INSERT INTO venues (id, user_id, venue_name, city, state, timezone,
                            booking_mode, is_live)
        VALUES (1200,1200,'The Aztec','Shawnee','KS','America/Chicago',
                'venue_books',1)"""))
    db.execute(text("""
        INSERT INTO artists (id, user_id, name, city, state, artist_type)
        VALUES (1210,1201,'Fifty Proof','Shawnee','KS','Live Band'),
               (1211,1202,'Other Act','Shawnee','KS','Live Band')"""))
    db.commit()
    return {"venue": 1200, "venue_user": 1200,
            "artist": 1210, "artist_user": 1201, "other": 1211}


@pytest.fixture
def no_mail(monkeypatch):
    """Captured, never delivered. Standing rule: a test must not mail a
    real artist (`never-send-test-email-to-real-users`)."""
    sent = []
    import backend.email_service as es

    def _capture(self, user_email=None, user_id=None, notification_type=None,
                 variables=None, **kw):
        sent.append({"to": user_email, "key": notification_type,
                     "vars": dict(variables or {})})
        return True

    monkeypatch.setattr(es.EmailService, "send_notification_email", _capture)
    return sent


def _invite(db, invited, message=""):
    import types
    from backend.routes.preferred_artists import make_artist_preferred
    r = make_artist_preferred(
        invited["venue"], invited["artist"], data={"message": message},
        user=types.SimpleNamespace(id=invited["venue_user"]), db=db)
    db.commit()
    return r["preferred_id"]


# ── the status the UIs could not see ────────────────────────────────────

def test_inviting_writes_invited_not_approved(db, invited, no_mail):
    """Pinned because every privilege check tests `approved` explicitly,
    so a row at `invited` must stay inert. The whole reason the status
    exists is that this used to set `approved` outright."""
    pid = _invite(db, invited)
    st = db.execute(text("SELECT status FROM preferred_artists WHERE id=:p"),
                    {"p": pid}).scalar()
    assert st == "invited"


def test_the_venue_feed_returns_the_invited_row(db, invited, no_mail):
    """`venue.create-gigs.js` and `my-artists.js` both read a feed that
    never filtered status -- they discarded the row themselves. If this
    ever starts filtering, both UIs silently lose the state again."""
    import types
    from backend.routes.venues import get_venue_preferred_artists
    _invite(db, invited)
    out = get_venue_preferred_artists(
        invited["venue"], user=types.SimpleNamespace(id=invited["venue_user"]),
        db=db)
    rows = out if isinstance(out, list) else out.get("artists", out)
    byid = {r["artist_id"]: r for r in rows}
    assert invited["artist"] in byid, sorted(byid)
    assert byid[invited["artist"]]["status"] == "invited"


# ── what the splash page needs ──────────────────────────────────────────

def _invitations(db, invited):
    import types
    from backend.routes.preferred_artists import list_preferred_invitations
    out = list_preferred_invitations(
        invited["artist"],
        user=types.SimpleNamespace(id=invited["artist_user"]), db=db)
    return out if isinstance(out, list) else out.get("invitations", out)


def test_the_note_survives_to_the_splash_page(db, invited, no_mail):
    """The note used to go into the email and the in-app row and NOWHERE
    else, so the page carrying the Accept button would have shown less
    than the email that sent them to it."""
    _invite(db, invited, message="Caught your set last month.")
    rows = _invitations(db, invited)
    assert len(rows) == 1
    assert rows[0]["venue_note"] == "Caught your set last month."


def test_no_note_is_not_an_empty_string(db, invited, no_mail):
    """The page renders the note block only when there IS one; an empty
    string would draw an empty quote box."""
    _invite(db, invited, message="")
    assert _invitations(db, invited)[0]["venue_note"] is None


def test_the_page_is_told_how_the_venue_books(db, invited, no_mail):
    """The invitation email branches on this (`booking_vars`) because four
    emails once promised an act they could "auto-book gigs at this venue"
    -- exactly what `block_direct_booking` refuses at a hand-booking
    venue. The page with the Accept button on it must not be the one that
    gets that wrong."""
    _invite(db, invited)
    row = _invitations(db, invited)[0]
    assert str(row.get("venue_books")) == "1"
    assert not str(row.get("artist_books") or "")


def test_accepting_grants_it(db, invited, no_mail):
    import types
    from backend.routes.preferred_artists import respond_to_preferred_invitation
    pid = _invite(db, invited)
    respond_to_preferred_invitation(
        pid, data={"action": "accept"},
        user=types.SimpleNamespace(id=invited["artist_user"]), db=db)
    db.commit()
    assert db.execute(text("SELECT status FROM preferred_artists WHERE id=:p"),
                      {"p": pid}).scalar() == "approved"
    assert _invitations(db, invited) == []


# ── the withdrawal ──────────────────────────────────────────────────────

def _withdraw(db, pid, user_id):
    import types
    from backend.routes.preferred_artists import withdraw_preferred_invitation
    return withdraw_preferred_invitation(
        pid, user=types.SimpleNamespace(id=user_id), db=db)


def test_withdrawing_removes_the_row(db, invited, no_mail):
    """Removed, not parked in a new status. `gig_modal` treats any
    unrecognised `preferred_status` as BLOCKED, so a `withdrawn` value
    would leave an act who was invited and un-invited worse off than one
    never invited at all."""
    pid = _invite(db, invited)
    out = _withdraw(db, pid, invited["venue_user"])
    assert out["withdrawn"] == 1
    assert db.execute(text("SELECT COUNT(*) FROM preferred_artists "
                           "WHERE id=:p"), {"p": pid}).scalar() == 0


def test_withdrawing_emails_the_act(db, invited, no_mail):
    """The owner's choice when asked: *withdraw and email them*. They were
    already sent "You've Been Invited" and their Review Invitation link
    now answers 409, so silence is the dead-link failure."""
    pid = _invite(db, invited)
    no_mail.clear()
    _withdraw(db, pid, invited["venue_user"])
    keys = [m["key"] for m in no_mail]
    assert "artist_preferred_invite_withdrawn" in keys, keys
    msg = [m for m in no_mail
           if m["key"] == "artist_preferred_invite_withdrawn"][0]
    assert msg["to"] == "a1200@t.test"
    # Every variable the body names has to be supplied, or it mails a
    # literal {{tag}} -- the renderer leaves an unknown key alone.
    import re
    from backend.email_templates import TEMPLATES
    body = TEMPLATES["artist_preferred_invite_withdrawn"]
    named = set(re.findall(r"\{\{(\w+)\}\}", body["subject"] + body["body"]))
    missing = named - set(msg["vars"])
    assert not missing, "the sender supplies none of: %s" % sorted(missing)


def test_withdrawing_leaves_an_in_app_row_on_the_acts_side(db, invited,
                                                           no_mail):
    pid = _invite(db, invited)
    _withdraw(db, pid, invited["venue_user"])
    row = db.execute(text("""
        SELECT notification_type, entity_type, entity_id, artist_id
          FROM notifications
         WHERE notification_type = 'artist_preferred_invite_withdrawn'
         ORDER BY id DESC LIMIT 1""")).mappings().first()
    assert row, "the act gets no Activity Center row"
    # Whose SIDE it is written for -- one account can own the venue AND
    # the act, so the context ids do not say (CLAUDE.md).
    assert row["entity_type"] == "artist"
    assert row["entity_id"] == invited["artist"]


def test_the_act_can_be_invited_again_afterwards(db, invited, no_mail):
    """Removing the row restores exactly the state before the invitation,
    which is the point of removing it."""
    pid = _invite(db, invited)
    _withdraw(db, pid, invited["venue_user"])
    pid2 = _invite(db, invited)
    assert pid2
    assert db.execute(text("SELECT status FROM preferred_artists WHERE id=:p"),
                      {"p": pid2}).scalar() == "invited"


def test_withdraw_is_idempotent(db, invited, no_mail):
    """A double-click on the button must not raise a red modal at the
    venue -- the same reasoning the generic DELETE gives."""
    pid = _invite(db, invited)
    _withdraw(db, pid, invited["venue_user"])
    out = _withdraw(db, pid, invited["venue_user"])
    assert out["ok"] is True and out["withdrawn"] == 0


@pytest.mark.parametrize("status,word", [
    ("approved", "Revoke"),
    ("pending", "Deny"),
    ("denied", "declined"),
    ("revoked", "revoked"),
])
def test_withdraw_refuses_every_other_status_and_says_which_door(
        db, invited, no_mail, status, word):
    """Each other status has its own door, and naming it is the difference
    between a dead button and an answer."""
    from fastapi import HTTPException
    pid = _invite(db, invited)
    db.execute(text("UPDATE preferred_artists SET status=:s WHERE id=:p"),
               {"s": status, "p": pid})
    db.commit()
    with pytest.raises(HTTPException) as e:
        _withdraw(db, pid, invited["venue_user"])
    assert e.value.status_code == 409
    assert word.lower() in str(e.value.detail).lower(), e.value.detail
    # And it did NOT delete the row on the way to refusing.
    assert db.execute(text("SELECT COUNT(*) FROM preferred_artists "
                           "WHERE id=:p"), {"p": pid}).scalar() == 1


def test_another_venue_cannot_withdraw_it(db, invited, no_mail):
    """`check_venue_access`, not a bespoke check."""
    from fastapi import HTTPException
    pid = _invite(db, invited)
    with pytest.raises(HTTPException) as e:
        _withdraw(db, pid, invited["artist_user"])
    assert e.value.status_code in (401, 403), e.value.status_code


# ── and the email points at the page that can answer it ─────────────────

def test_the_invitation_email_links_to_the_splash_page():
    """It used to point at `artist-profile.html?...&tab=preferred` -- the
    act's OWN page -- so the one email asking for a decision landed
    somewhere with no decision on it."""
    import pathlib
    from backend.email_templates import TEMPLATES
    body = TEMPLATES["artist_preferred_invited"]["body"]
    assert "preferred-invite.html" in body, (
        "the Review Invitation button does not point at the splash page")
    assert "artist_id={{artist_id}}" in body, (
        "the link must carry the act: a calendar URL with no artist_id "
        "bounces to the login screen, and /api/showcases guessing the "
        "account's lowest artist id is the trap this repeats")
    assert "tab=preferred" not in body
    root = pathlib.Path(__file__).resolve().parents[1]
    assert (root / "app" / "preferred-invite.html").exists(), (
        "the email links to a page that does not exist")
    # And the page it links to really loads its own script.
    page = (root / "app" / "preferred-invite.html").read_text()
    assert "preferred-invite.js?v=" in page, (
        "the splash page's script is missing or has no cache-buster")


def test_no_template_links_to_a_page_that_does_not_exist():
    """The withdrawal email offers "See their open dates". The first
    draft pointed at `venue-public.html`, which this tree does not have --
    only `venue-profile.html`. A 404 in the one email that exists to stop
    somebody wondering why a link is dead."""
    import pathlib
    import re
    root = pathlib.Path(__file__).resolve().parents[1]
    from backend.email_templates import TEMPLATES
    pages = {p.name for p in (root / "app").glob("*.html")}
    missing = {}
    for key in ("artist_preferred_invited",
                "artist_preferred_invite_withdrawn"):
        blob = TEMPLATES[key]["subject"] + TEMPLATES[key]["body"]
        for ref in re.findall(r"gigsfill\.com/app/([A-Za-z0-9_.-]+\.html)", blob):
            if ref not in pages:
                missing.setdefault(key, set()).add(ref)
    assert not missing, "templates link to missing pages: %r" % missing


def test_the_three_surfaces_know_the_status():
    """Drives `tests/js/an_invitation_is_answerable.js`.

    The three UI branches are each one arm of a render function too large
    to reach without its whole page, so that suite reads them as source
    while this file drives the endpoints behind them. What it pins is
    that the branches EXIST and name `invited` -- which is precisely what
    was missing for three months.
    """
    import pathlib
    import subprocess
    root = pathlib.Path(__file__).resolve().parents[1]
    res = subprocess.run(
        ["node", "tests/js/an_invitation_is_answerable.js"],
        cwd=root, capture_output=True, text=True, timeout=120)
    assert "ALL PASS" in res.stdout, res.stdout + res.stderr
    assert res.returncode == 0, res.stdout + res.stderr


def test_the_artist_can_see_and_answer_it():
    """Drives `tests/js/an_artist_sees_who_asked_for_them.js`.

    The banner, its Accept/Decline buttons and `respondToInvite` were all
    written on 2026-09-29 and `#preferredInvitesBanner` existed in no HTML
    file, so `loadPreferredInvites`'s first line made the whole feature a
    no-op -- the artist's only sight of an invitation was an Activity
    Center row. That suite is behavioral throughout, because a
    source-text check passes against both a dead container and a dead
    assignment, which is how two correct-looking badges shipped without
    ever appearing.
    """
    import pathlib
    import subprocess
    root = pathlib.Path(__file__).resolve().parents[1]
    res = subprocess.run(
        ["node", "tests/js/an_artist_sees_who_asked_for_them.js"],
        cwd=root, capture_output=True, text=True, timeout=120)
    assert "ALL PASS" in res.stdout, res.stdout + res.stderr
    assert res.returncode == 0, res.stdout + res.stderr

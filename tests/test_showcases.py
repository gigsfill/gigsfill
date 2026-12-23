"""Artist showcases: gathering a headcount before anyone has a venue.

2026-11-10. These call the route functions directly against a real
`setup_database()` schema — there is no TestClient in this project because
httpx is not a dependency, and adding one to a live droplet's venv to run
tests is not a trade worth making. The rate limiter is disabled for the
module so the decorated public endpoints can be called without a Starlette
Request; everything else is the real code path.

The rules under test, in order of what they would cost to get wrong:

  1. The public page must not leak who replied. It is the artist's own
     mailing list and the page is open to the internet.
  2. One artist must not reach another's showcase, RSVPs or contacts.
  3. An RSVP is free and is not a ticket. Nothing here touches money.
  4. Replies and heads are counted separately — conflating them is how a
     venue gets told the wrong number.
"""
import os
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path

import pytest

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
from fastapi import HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker


# ── a real schema in a throwaway file ─────────────────────────────────────

@pytest.fixture(scope="module")
def Session():
    """Build the REAL schema into a file of our own.

    GIGSFILL_DB_PATH is read by backend.db at import, so pointing it here
    means reloading the module — and it is put back, and reloaded again,
    before any test runs. Leaving it changed breaks
    test_tests_do_not_touch_production, which exists precisely to catch a
    test run writing somewhere it should not; this fixture must not be the
    thing that defeats it. Our own engine below is bound to the file
    directly, so nothing after this point depends on the env var.
    """
    import importlib
    import backend.db as bdb

    path = Path(tempfile.gettempdir()) / f"gigsfill-showcase-{uuid.uuid4().hex[:8]}.db"
    previous = os.environ.get("GIGSFILL_DB_PATH")
    try:
        os.environ["GIGSFILL_DB_PATH"] = str(path)
        importlib.reload(bdb)
        bdb.setup_database()
    finally:
        if previous is None:
            os.environ.pop("GIGSFILL_DB_PATH", None)
        else:
            os.environ["GIGSFILL_DB_PATH"] = previous
        importlib.reload(bdb)

    yield sessionmaker(bind=create_engine(f"sqlite:///{path}"))
    try:
        path.unlink()
    except OSError:
        pass


@pytest.fixture(scope="module", autouse=True)
def no_rate_limit():
    """slowapi's decorator demands a real Request unless it is disabled."""
    from backend.rate_limiter import limiter
    was, limiter.enabled = limiter.enabled, False
    yield
    limiter.enabled = was


@pytest.fixture
def db(Session):
    s = Session()
    yield s
    s.close()


class FakeUser:
    def __init__(self, uid):
        self.id = uid
        self.is_admin = "false"


@pytest.fixture
def artists(db):
    """Two artists on two accounts, so cross-tenant reads can be tried."""
    made = []
    for name in ("Cannons", "Driftwood"):
        suffix = uuid.uuid4().hex[:8]
        db.execute(text("INSERT INTO users (first_name, email, password) "
                        "VALUES (:n, :e, 'x')"),
                   {"n": name, "e": f"{name.lower()}-{suffix}@example.com"})
        uid = db.execute(text("SELECT id FROM users ORDER BY id DESC LIMIT 1")).scalar()
        db.execute(text("INSERT INTO artists (user_id, name, city, state) "
                        "VALUES (:u, :n, 'Ventura', 'CA')"), {"u": uid, "n": name})
        aid = db.execute(text("SELECT id FROM artists ORDER BY id DESC LIMIT 1")).scalar()
        made.append({"user": FakeUser(uid), "artist_id": aid, "name": name})
    db.commit()
    return made


# ── helpers ───────────────────────────────────────────────────────────────

def calgig(db, artist_id, date="2027-02-22", venue="TBD"):
    """A real `artist_external_gigs` row, and its id.

    2026-11-21: `create_showcase` now refuses an `external_gig_id` that is
    not on the calendar, and takes the showcase's ARTIST from that row --
    which is the fix for a showcase landing on one artist while its
    calendar row belonged to another, on an account with two artist
    profiles. So a test about "the showcase attached to a gig" has to build
    the gig; before this, three of them passed against an id pointing at
    nothing, which is not the thing they claim to test.
    """
    db.execute(text("""INSERT INTO artist_external_gigs
                         (artist_id, venue_name, venue_city, date)
                       VALUES (:a, :v, 'Ventura', :d)"""),
               {"a": artist_id, "v": venue, "d": date})
    db.commit()
    return db.execute(text("SELECT id FROM artist_external_gigs "
                           "ORDER BY id DESC LIMIT 1")).scalar()


def mk(db, user, **over):
    from backend.routes import showcases as sc
    body = {"title": "Spring run", "city": "Ventura", "state": "CA",
            "target_date": "2027-02-22", "pitch": "Two sets, all originals.",
            "target_headcount": 40}
    body.update(over)
    return sc.create_showcase(payload=body, user=user, db=db)


def rsvp(db, slug, email, answer="yes", **kw):
    from backend.routes import showcases as sc
    return sc.public_rsvp(slug=slug, request=None,
                          payload=dict(email=email, answer=answer, **kw), db=db)


def status_of(exc):
    return exc.value.status_code


# ── creating ──────────────────────────────────────────────────────────────

def test_an_artist_can_announce_a_show_with_no_venue(db, artists):
    row = mk(db, artists[0]["user"])
    assert row["status"] == "gathering"
    assert row["venue_name"] is None
    assert row["slug"] and len(row["slug"]) >= 8


def test_a_rough_window_is_enough_when_there_is_no_date(db, artists):
    """The announce-before-a-date case, which is the point of the feature."""
    row = mk(db, artists[0]["user"], target_date=None, window_text="early July")
    assert row["window_text"] == "early July" and row["target_date"] is None


def test_neither_a_date_nor_a_window_is_refused(db, artists):
    from backend.routes import showcases as sc
    with pytest.raises(HTTPException) as e:
        sc.create_showcase(payload={"city": "Ventura"}, user=artists[0]["user"], db=db)
    assert status_of(e) == 400 and "window" in e.value.detail


def test_a_town_is_required(db, artists):
    """People answer "is this near me" before anything else."""
    from backend.routes import showcases as sc
    with pytest.raises(HTTPException) as e:
        sc.create_showcase(payload={"target_date": "2027-02-22"},
                           user=artists[0]["user"], db=db)
    assert status_of(e) == 400 and "town" in e.value.detail.lower()


def test_a_malformed_date_is_refused(db, artists):
    from backend.routes import showcases as sc
    with pytest.raises(HTTPException) as e:
        sc.create_showcase(payload={"city": "Ventura", "target_date": "22/02/2027"},
                           user=artists[0]["user"], db=db)
    assert status_of(e) == 400


def test_slugs_are_not_guessable_from_each_other(db, artists):
    """The RSVP page is unauthenticated, so a sequential id would let
    anyone walk every artist's showcases and their headcounts."""
    slugs = [mk(db, artists[0]["user"])["slug"] for _ in range(5)]
    assert len(set(slugs)) == 5
    assert not any(s.isdigit() for s in slugs)
    for a, b in zip(slugs, slugs[1:]):
        assert sum(x != y for x, y in zip(a, b)) > 2, (a, b)


# ── the public page ───────────────────────────────────────────────────────

def test_a_stranger_can_read_the_page_with_no_account(db, artists):
    from backend.routes import showcases as sc
    row = mk(db, artists[0]["user"])
    body = sc.public_showcase(slug=row["slug"], request=None, db=db)
    assert body["artist_name"] == "Cannons"
    assert body["city"] == "Ventura"
    assert body["yes_count"] == 0


def test_the_public_page_never_lists_who_replied(db, artists):
    """The rule that would be expensive to get wrong: these are the
    artist's own people and this page is open to the internet."""
    from backend.routes import showcases as sc
    row = mk(db, artists[0]["user"])
    rsvp(db, row["slug"], "fan@example.com", name="A Fan")

    body = sc.public_showcase(slug=row["slug"], request=None, db=db)
    blob = str(body).lower()
    assert "fan@example.com" not in blob
    assert "a fan" not in blob
    assert not any(k in body for k in ("rsvps", "emails", "contacts", "replies"))
    assert body["yes_count"] == 1          # the count, and only the count


def test_an_unknown_slug_is_a_404(db):
    from backend.routes import showcases as sc
    with pytest.raises(HTTPException) as e:
        sc.public_showcase(slug="nope123456", request=None, db=db)
    assert status_of(e) == 404


def test_a_cancelled_showcase_stops_taking_replies(db, artists):
    from backend.routes import showcases as sc
    row = mk(db, artists[0]["user"])
    sc.update_showcase(showcase_id=row["id"], payload={"status": "cancelled"},
                       user=artists[0]["user"], db=db)
    with pytest.raises(HTTPException) as e:
        sc.public_showcase(slug=row["slug"], request=None, db=db)
    assert status_of(e) == 404
    with pytest.raises(HTTPException) as e2:
        rsvp(db, row["slug"], "fan@example.com")
    assert status_of(e2) == 404


# ── replying ──────────────────────────────────────────────────────────────

def test_yes_no_and_maybe_are_counted_separately(db, artists):
    from backend.routes import showcases as sc
    row = mk(db, artists[0]["user"])
    for who, ans in (("a", "yes"), ("b", "yes"), ("c", "maybe"), ("d", "no")):
        rsvp(db, row["slug"], f"{who}@example.com", answer=ans)
    t = sc.showcase_rsvps(showcase_id=row["id"], user=artists[0]["user"], db=db)["tally"]
    assert t["yes"]["replies"] == 2
    assert t["maybe"]["replies"] == 1
    assert t["no"]["replies"] == 1
    assert t["total_replies"] == 4


def test_party_size_is_counted_apart_from_replies(db, artists):
    """Four people replying for two each is four replies and eight heads.
    Conflating them is how a venue gets told the wrong number."""
    from backend.routes import showcases as sc
    row = mk(db, artists[0]["user"])
    for i in range(4):
        rsvp(db, row["slug"], f"p{i}@example.com", party_size=2)
    t = sc.showcase_rsvps(showcase_id=row["id"], user=artists[0]["user"], db=db)["tally"]
    assert t["yes"]["replies"] == 4 and t["yes"]["heads"] == 8


def test_changing_your_mind_edits_your_reply(db, artists):
    from backend.routes import showcases as sc
    row = mk(db, artists[0]["user"])
    rsvp(db, row["slug"], "fan@example.com", answer="maybe")
    rsvp(db, row["slug"], "FAN@example.com", answer="yes", party_size=3)
    data = sc.showcase_rsvps(showcase_id=row["id"], user=artists[0]["user"], db=db)
    assert len(data["rsvps"]) == 1
    assert data["rsvps"][0]["answer"] == "yes"
    assert data["rsvps"][0]["party_size"] == 3


def test_a_reply_needs_an_address(db, artists):
    row = mk(db, artists[0]["user"])
    with pytest.raises(HTTPException) as e:
        rsvp(db, row["slug"], "")
    assert status_of(e) == 400


def test_a_nonsense_answer_is_refused(db, artists):
    row = mk(db, artists[0]["user"])
    with pytest.raises(HTTPException) as e:
        rsvp(db, row["slug"], "f@example.com", answer="definitely")
    assert status_of(e) == 400


def test_party_size_is_clamped(db, artists):
    """Nobody is bringing 900 people to a bar, and this number goes in
    front of a venue."""
    from backend.routes import showcases as sc
    row = mk(db, artists[0]["user"])
    rsvp(db, row["slug"], "f@example.com", party_size=900)
    data = sc.showcase_rsvps(showcase_id=row["id"], user=artists[0]["user"], db=db)
    assert data["rsvps"][0]["party_size"] == 20


def test_a_yes_joins_the_artists_contact_list(db, artists):
    """They came to the artist's page and typed their address to say they
    were coming. That is the clearest opt-in there is."""
    from backend.routes import showcases as sc
    row = mk(db, artists[0]["user"])
    rsvp(db, row["slug"], "newfan@example.com", name="New Fan")
    out = sc.get_contacts(q=None, user=artists[0]["user"], db=db)["contacts"]
    assert any(c["email"] == "newfan@example.com" and c["source"] == "rsvp"
               for c in out)


def test_a_no_does_not_join_the_contact_list(db, artists):
    """"I can't make it" is not a request to be emailed."""
    from backend.routes import showcases as sc
    row = mk(db, artists[0]["user"])
    rsvp(db, row["slug"], "busy@example.com", answer="no")
    out = sc.get_contacts(q=None, user=artists[0]["user"], db=db)["contacts"]
    assert not any(c["email"] == "busy@example.com" for c in out)


# ── one artist must not reach another's ───────────────────────────────────

def test_another_artist_cannot_read_the_rsvps(db, artists):
    from backend.routes import showcases as sc
    row = mk(db, artists[0]["user"])
    rsvp(db, row["slug"], "fan@example.com")
    with pytest.raises(HTTPException) as e:
        sc.showcase_rsvps(showcase_id=row["id"], user=artists[1]["user"], db=db)
    assert status_of(e) == 404


def test_another_artist_cannot_edit_or_delete_it(db, artists):
    from backend.routes import showcases as sc
    row = mk(db, artists[0]["user"])
    with pytest.raises(HTTPException):
        sc.update_showcase(showcase_id=row["id"], payload={"title": "mine now"},
                           user=artists[1]["user"], db=db)
    with pytest.raises(HTTPException):
        sc.delete_showcase(showcase_id=row["id"], user=artists[1]["user"], db=db)
    still = sc.showcase_rsvps(showcase_id=row["id"], user=artists[0]["user"], db=db)
    assert still["showcase"]["title"] == "Spring run"


def test_an_artist_only_lists_their_own_showcases(db, artists):
    from backend.routes import showcases as sc
    mine = mk(db, artists[0]["user"], title="Mine")
    theirs = mk(db, artists[1]["user"], title="Theirs")
    ids = [s["id"] for s in sc.list_showcases(user=artists[1]["user"], db=db)["showcases"]]
    assert theirs["id"] in ids and mine["id"] not in ids


def test_a_contact_list_is_not_visible_to_another_artist(db, artists):
    from backend.routes import showcases as sc
    sc.add_contacts(request=None, payload={"contacts": "secret@example.com",
                                           "confirm_own_list": True},
                    user=artists[0]["user"], db=db)
    out = sc.get_contacts(q=None, user=artists[1]["user"], db=db)["contacts"]
    assert not any(c["email"] == "secret@example.com" for c in out)


# ── the contact list ──────────────────────────────────────────────────────

def test_pasting_a_list_needs_no_ceremony(db, artists):
    """The "these are my own contacts" tick was removed on 2026-11-10: it
    asked an honest artist to click something and asked a dishonest one
    nothing at all. The controls that work are on the SEND side."""
    from backend.routes import showcases as sc
    out = sc.add_contacts(request=None, payload={"contacts": "a@example.com"},
                          user=artists[0]["user"], db=db)
    assert out["added"] == 1


def test_pasting_a_list_stores_it(db, artists):
    from backend.routes import showcases as sc
    out = sc.add_contacts(
        request=None,
        payload={"contacts": "Jo Blog <jo@example.com>\nsam@example.com"},
        user=artists[0]["user"], db=db)
    assert out["added"] == 2


def test_unsubscribing_needs_no_account_and_gives_nothing_away(db, artists):
    """Public by necessity, so it must answer identically whether or not
    the address was ever on the list."""
    from backend.routes import showcases as sc
    aid = artists[0]["artist_id"]
    sc.add_contacts(request=None,
                    payload={"contacts": "real@example.com"},
                    user=artists[0]["user"], db=db)

    from backend.services.artist_blast import unsubscribe_token
    on = sc.public_unsubscribe(
        request=None, t=unsubscribe_token(aid, "real@example.com"), db=db)
    off = sc.public_unsubscribe(
        request=None, t=unsubscribe_token(aid, "never@example.com"), db=db)
    forged = sc.public_unsubscribe(request=None, t="not-a-real-token", db=db)
    assert on == off == forged

    from backend.services import artist_contacts as ac
    assert all(c["email"] != "real@example.com" for c in ac.mailable_contacts(db, aid))


def test_deleting_a_showcase_takes_its_rsvps_with_it(db, artists):
    """They were given for this show. Keeping them attached to nothing is
    a list nobody consented to."""
    from backend.routes import showcases as sc
    row = mk(db, artists[0]["user"])
    rsvp(db, row["slug"], "fan@example.com")
    sc.delete_showcase(showcase_id=row["id"], user=artists[0]["user"], db=db)
    left = db.execute(text("SELECT COUNT(*) FROM showcase_rsvps "
                           "WHERE showcase_id = :i"), {"i": row["id"]}).scalar()
    assert left == 0


# ── blasting the artist's own list ────────────────────────────────────────
#
# The transport is intercepted in every one of these. Nothing here is
# allowed to reach a real mailbox.

@pytest.fixture
def outbox():
    sent = []

    def sender(to_email, subject, html):
        sent.append({"to": to_email, "subject": subject, "html": html})
        return True
    sender.sent = sent
    return sender


def seed_list(db, artist, n=5):
    from backend.routes import showcases as sc
    blob = "\n".join(f"Fan {i} <fan{i}@example.com>" for i in range(n))
    sc.add_contacts(request=None,
                    payload={"contacts": blob, "confirm_own_list": True},
                    user=artist["user"], db=db)


def test_a_blast_goes_to_everyone_mailable(db, artists, outbox):
    from backend.services import artist_blast as ab
    a = artists[0]
    seed_list(db, a, 5)
    row = mk(db, a["user"])
    out = ab.send_blast(db, a["artist_id"], row["id"],
                        message="We're trying to put a show together.",
                        sender=outbox)
    assert out["sent"] == 5 and out["failed"] == 0
    assert sorted(m["to"] for m in outbox.sent) == [
        f"fan{i}@example.com" for i in range(5)]


def test_a_blast_skips_anyone_who_unsubscribed(db, artists, outbox):
    from backend.services import artist_blast as ab
    from backend.services import artist_contacts as ac
    a = artists[0]
    seed_list(db, a, 4)
    ac.unsubscribe(db, a["artist_id"], "fan1@example.com")
    row = mk(db, a["user"])
    out = ab.send_blast(db, a["artist_id"], row["id"], message="Hello",
                        sender=outbox)
    assert out["sent"] == 3
    assert "fan1@example.com" not in [m["to"] for m in outbox.sent]


def test_every_email_carries_a_working_unsubscribe(db, artists, outbox):
    """The single thing that keeps this off a blocklist."""
    from backend.services import artist_blast as ab
    from backend.services import artist_contacts as ac
    a = artists[0]
    seed_list(db, a, 2)
    row = mk(db, a["user"])
    ab.send_blast(db, a["artist_id"], row["id"], message="Hello", sender=outbox)

    html = outbox.sent[0]["html"]
    assert "Unsubscribe" in html
    token = html.split("showcase-unsubscribe?t=")[1].split('"')[0]
    aid, email = ab.read_unsubscribe_token(token)
    assert (aid, email) == (a["artist_id"], "fan0@example.com")

    # ...and it actually takes effect.
    ac.unsubscribe(db, aid, email)
    assert "fan0@example.com" not in [c["email"]
                                      for c in ac.mailable_contacts(db, aid)]


def test_each_recipient_gets_their_own_unsubscribe_link(db, artists, outbox):
    """A shared link would unsubscribe whoever clicked it from nothing, or
    everyone from everything."""
    from backend.services import artist_blast as ab
    a = artists[0]
    seed_list(db, a, 3)
    row = mk(db, a["user"])
    ab.send_blast(db, a["artist_id"], row["id"], message="Hello", sender=outbox)
    tokens = [m["html"].split("showcase-unsubscribe?t=")[1].split('"')[0]
              for m in outbox.sent]
    assert len(set(tokens)) == 3
    assert [ab.read_unsubscribe_token(t)[1] for t in tokens] == [
        f"fan{i}@example.com" for i in range(3)]


def test_an_unsubscribe_token_cannot_be_forged(db, artists):
    """Otherwise anyone could unsubscribe anyone else out of spite."""
    from backend.services import artist_blast as ab
    good = ab.unsubscribe_token(artists[0]["artist_id"], "fan0@example.com")
    assert ab.read_unsubscribe_token(good + "x") == (None, None)
    assert ab.read_unsubscribe_token("eyJhIjo5OSwiZSI6ImFAYi5jb20ifQ") == (None, None)


def test_the_email_says_who_it_is_from_and_links_the_rsvp_page(db, artists, outbox):
    from backend.services import artist_blast as ab
    a = artists[0]
    seed_list(db, a, 1)
    row = mk(db, a["user"])
    out = ab.send_blast(db, a["artist_id"], row["id"],
                        message="Two sets, all originals.", sender=outbox)

    html = outbox.sent[0]["html"]
    assert "Cannons" in html                       # the artist, by name
    assert f"/s/{row['slug']}" in html             # one link, to the page
    assert "Two sets, all originals." in html      # what they wrote
    assert "February 22, 2027" in html             # when
    assert "Ventura" in html                       # where
    assert "nothing to pay" in html.lower()        # the honest framing
    assert out["subject"].startswith("Cannons")


def test_the_recipients_first_name_is_used_when_known(db, artists, outbox):
    from backend.services import artist_blast as ab
    from backend.routes import showcases as sc
    a = artists[0]
    sc.add_contacts(request=None,
                    payload={"contacts": "Jo Blog <jo@example.com>"},
                    user=a["user"], db=db)
    row = mk(db, a["user"])
    ab.send_blast(db, a["artist_id"], row["id"], message="Hello", sender=outbox)
    assert "Hi Jo," in outbox.sent[0]["html"]


def test_an_empty_message_is_refused(db, artists, outbox):
    """An empty email from a band nobody is expecting reads as spam."""
    from backend.services import artist_blast as ab
    a = artists[0]
    seed_list(db, a, 2)
    row = mk(db, a["user"])
    with pytest.raises(ValueError, match="line or two"):
        ab.send_blast(db, a["artist_id"], row["id"], message="   ", sender=outbox)
    assert outbox.sent == []


def test_a_blast_with_nobody_to_send_to_says_so(db, artists, outbox):
    from backend.services import artist_blast as ab
    a = artists[1]                     # no contacts imported
    row = mk(db, a["user"])
    with pytest.raises(ValueError, match="Nobody to send to"):
        ab.send_blast(db, a["artist_id"], row["id"], message="Hello",
                      sender=outbox)


def test_two_sends_in_a_row_are_refused(db, artists, outbox):
    """A double send is the fastest way to get marked as spam."""
    from backend.services import artist_blast as ab
    a = artists[0]
    seed_list(db, a, 3)
    row = mk(db, a["user"])
    ab.send_blast(db, a["artist_id"], row["id"], message="Hello", sender=outbox)
    with pytest.raises(ValueError, match="moment ago"):
        ab.send_blast(db, a["artist_id"], row["id"], message="Hello again",
                      sender=outbox)


def test_the_daily_cap_counts_what_was_actually_sent(db, artists, outbox):
    from backend.services import artist_blast as ab
    a = artists[0]
    seed_list(db, a, 3)
    row = mk(db, a["user"])
    ab.send_blast(db, a["artist_id"], row["id"], message="Hello", sender=outbox)
    assert ab.sent_today(db, a["artist_id"]) == 3


def test_a_cancelled_show_cannot_be_blasted(db, artists, outbox):
    from backend.routes import showcases as sc
    from backend.services import artist_blast as ab
    a = artists[0]
    seed_list(db, a, 2)
    row = mk(db, a["user"])
    sc.update_showcase(showcase_id=row["id"], payload={"status": "cancelled"},
                       user=a["user"], db=db)
    with pytest.raises(ValueError, match="isn't taking replies"):
        ab.send_blast(db, a["artist_id"], row["id"], message="Hello",
                      sender=outbox)


def test_an_artist_cannot_blast_another_artists_showcase(db, artists, outbox):
    from backend.services import artist_blast as ab
    a, b = artists
    seed_list(db, b, 2)
    row = mk(db, a["user"])
    with pytest.raises(ValueError, match="No such showcase"):
        ab.send_blast(db, b["artist_id"], row["id"], message="Hello",
                      sender=outbox)
    assert outbox.sent == []


def test_the_send_is_recorded_for_the_artist_to_see(db, artists, outbox):
    from backend.services import artist_blast as ab
    a = artists[0]
    seed_list(db, a, 4)
    row = mk(db, a["user"])
    out = ab.send_blast(db, a["artist_id"], row["id"], message="Hello",
                        sender=outbox)
    rec = db.execute(text("SELECT * FROM artist_blasts WHERE id = :i"),
                     {"i": out["blast_id"]}).mappings().first()
    assert rec["recipient_count"] == 4 and rec["sent_count"] == 4
    assert rec["failed_count"] == 0 and rec["sent_at"]


def test_a_failing_transport_is_counted_not_swallowed(db, artists):
    from backend.services import artist_blast as ab
    a = artists[0]
    seed_list(db, a, 3)
    row = mk(db, a["user"])

    calls = []

    def flaky(to_email, subject, html):
        calls.append(to_email)
        return len(calls) != 2          # the second one fails

    out = ab.send_blast(db, a["artist_id"], row["id"], message="Hello",
                        sender=flaky)
    assert (out["sent"], out["failed"]) == (2, 1)
    # ...and one bad address does not stop the rest of the send.
    assert len(calls) == 3


def test_a_transport_that_raises_does_not_stop_the_send(db, artists):
    """Different path from one that returns False: a bad address can make
    the mail library throw, and that must not strand the other 200 people
    mid-blast."""
    from backend.services import artist_blast as ab
    a = artists[0]
    seed_list(db, a, 4)
    row = mk(db, a["user"])

    calls = []

    def explodes(to_email, subject, html):
        calls.append(to_email)
        if to_email == "fan1@example.com":
            raise RuntimeError("550 mailbox unavailable")
        return True

    out = ab.send_blast(db, a["artist_id"], row["id"], message="Hello",
                        sender=explodes)
    assert (out["sent"], out["failed"]) == (3, 1)
    assert len(calls) == 4


# ── the reply deadline ────────────────────────────────────────────────────
#
# An open-ended "are you coming?" gets answered later, which means never.
# The artist needs the number BEFORE they walk into a venue.

def test_a_deadline_is_stored_and_published(db, artists):
    from backend.routes import showcases as sc
    row = mk(db, artists[0]["user"], rsvp_deadline="2027-02-01")
    assert row["rsvp_deadline"] == "2027-02-01"
    pub = sc.public_showcase(slug=row["slug"], request=None, db=db)
    assert pub["rsvp_deadline"] == "2027-02-01"
    assert pub["closed"] is False


def test_a_deadline_after_the_show_is_refused(db, artists):
    """A reply that lands after the gig is a reply too late to be worth
    having."""
    from backend.routes import showcases as sc
    with pytest.raises(HTTPException) as e:
        sc.create_showcase(
            payload={"city": "Ventura", "target_date": "2027-02-22",
                     "rsvp_deadline": "2027-03-01"},
            user=artists[0]["user"], db=db)
    assert status_of(e) == 400 and "on or before" in e.value.detail


def test_a_malformed_deadline_is_refused(db, artists):
    from backend.routes import showcases as sc
    with pytest.raises(HTTPException) as e:
        sc.create_showcase(payload={"city": "Ventura", "target_date": "2027-02-22",
                                    "rsvp_deadline": "next friday"},
                           user=artists[0]["user"], db=db)
    assert status_of(e) == 400


def test_replies_are_still_taken_once_the_deadline_has_passed(db, artists):
    """2026-11-21, the owner: *"deadline past, we should still tally
    responses if people act. deadline is more for artist to have actionable
    data."*

    This asserted the opposite until today: a 410 with the deadline in the
    message. Someone who finally opened the group chat on Thursday was told
    replies had closed and their yes was never recorded -- backwards for a
    feature whose whole premise is proving demand to a venue that has not
    agreed yet. A head is worth the same whenever it arrives, and the artist
    is the one who decides whether it is too late to use.

    The deadline still MEANS something: `closed` in the artist's own payload
    (see `test_a_closed_showcase_still_renders_rather_than_404ing`) and a
    note on the public page. It just refuses nothing.
    """
    row = mk(db, artists[0]["user"], rsvp_deadline="2020-01-01")
    out = rsvp(db, row["slug"], "late@example.com")
    assert out["success"] is True, out
    # Accepted and not counted would be the same bug wearing a 200.
    assert out["yes_count"] >= 1, out
    kept = db.execute(text("""SELECT answer FROM showcase_rsvps
                               WHERE showcase_id = :i"""),
                      {"i": row["id"]}).mappings().all()
    assert [r["answer"] for r in kept] == ["yes"], kept


def test_the_deadline_day_itself_is_still_open(db, artists):
    """A deadline of "Friday" means you can reply on Friday. Off by one
    here shuts the page a day early, in front of the artist's own people."""
    import datetime as _dt
    today = _dt.date.today().isoformat()
    row = mk(db, artists[0]["user"], target_date="2099-01-01", rsvp_deadline=today)
    out = rsvp(db, row["slug"], "ontime@example.com")
    assert out["success"] is True


def test_a_closed_showcase_still_renders_rather_than_404ing(db, artists):
    """Someone following an old link should be told the window shut, not
    shown a 404 that reads like the band made the whole thing up."""
    from backend.routes import showcases as sc
    row = mk(db, artists[0]["user"], rsvp_deadline="2020-01-01")
    pub = sc.public_showcase(slug=row["slug"], request=None, db=db)
    assert pub["closed"] is True
    assert pub["rsvp_deadline"] == "2020-01-01"


def test_no_deadline_means_open_forever(db, artists):
    from backend.routes import showcases as sc
    row = mk(db, artists[0]["user"])
    assert row["rsvp_deadline"] is None
    assert sc.public_showcase(slug=row["slug"], request=None, db=db)["closed"] is False
    assert rsvp(db, row["slug"], "any@example.com")["success"] is True


def test_the_deadline_can_be_changed_later(db, artists):
    from backend.routes import showcases as sc
    row = mk(db, artists[0]["user"], rsvp_deadline="2027-01-01")
    out = sc.update_showcase(showcase_id=row["id"],
                             payload={"rsvp_deadline": "2027-02-10"},
                             user=artists[0]["user"], db=db)
    assert out["rsvp_deadline"] == "2027-02-10"
    cleared = sc.update_showcase(showcase_id=row["id"],
                                 payload={"rsvp_deadline": ""},
                                 user=artists[0]["user"], db=db)
    assert cleared["rsvp_deadline"] is None


# ── reachable from the gig on the calendar ────────────────────────────────
#
# Clicking the gig is where an artist looks for "how many said yes". The
# Showcases page is where they go to manage; the calendar is where they
# already are.

def test_a_showcase_can_be_found_from_its_calendar_gig(db, artists):
    from backend.routes import showcases as sc
    gid = calgig(db, artists[0]["artist_id"])
    row = mk(db, artists[0]["user"], external_gig_id=gid)
    rsvp(db, row["slug"], "a@example.com", answer="yes", party_size=2)
    rsvp(db, row["slug"], "b@example.com", answer="maybe")
    rsvp(db, row["slug"], "c@example.com", answer="no")

    out = sc.showcase_for_external_gig(external_gig_id=gid,
                                       user=artists[0]["user"], db=db)
    assert out["showcase"]["slug"] == row["slug"]
    assert out["tally"]["yes"]["replies"] == 1
    assert out["tally"]["yes"]["heads"] == 2
    assert out["tally"]["maybe"]["replies"] == 1
    assert [r["email"] for r in out["rsvps"]] == [
        "a@example.com", "b@example.com", "c@example.com"]


def test_a_gig_with_no_showcase_answers_null_rather_than_404ing(db, artists):
    """The caller is asking a question, not fetching a thing it believes
    exists — every gig bubble asks this, and most have no showcase."""
    from backend.routes import showcases as sc
    out = sc.showcase_for_external_gig(external_gig_id=9999,
                                       user=artists[0]["user"], db=db)
    assert out == {"showcase": None}


def test_another_artists_gig_id_reveals_nothing(db, artists):
    """External gig ids are sequential and guessable, so the artist scope
    is the only thing standing between one artist and another's repliers."""
    from backend.routes import showcases as sc
    gid = calgig(db, artists[0]["artist_id"])
    mk(db, artists[0]["user"], external_gig_id=gid)
    out = sc.showcase_for_external_gig(external_gig_id=gid,
                                       user=artists[1]["user"], db=db)
    assert out == {"showcase": None}


def test_the_calendar_view_reports_a_closed_window(db, artists):
    from backend.routes import showcases as sc
    gid = calgig(db, artists[0]["artist_id"])
    mk(db, artists[0]["user"], external_gig_id=gid,
       rsvp_deadline="2020-01-01")
    out = sc.showcase_for_external_gig(external_gig_id=gid,
                                       user=artists[0]["user"], db=db)
    assert out["closed"] is True


# ── sending to a chosen few ───────────────────────────────────────────────

def test_a_blast_can_be_narrowed_to_chosen_contacts(db, artists, outbox):
    from backend.services import artist_blast as ab
    from backend.services import artist_contacts as ac
    a = artists[0]
    seed_list(db, a, 5)
    ids = {c["email"]: c["id"] for c in ac.mailable_contacts(db, a["artist_id"])}
    row = mk(db, a["user"])
    out = ab.send_blast(db, a["artist_id"], row["id"], message="Hello",
                        sender=outbox,
                        contact_ids=[ids["fan1@example.com"], ids["fan3@example.com"]])
    assert out["sent"] == 2
    assert sorted(m["to"] for m in outbox.sent) == [
        "fan1@example.com", "fan3@example.com"]


def test_naming_an_unsubscribed_contact_does_not_mail_them(db, artists, outbox):
    """The chosen set is intersected with the mailable list, never used in
    its place. An opt-out must not be undone by being named explicitly."""
    from backend.services import artist_blast as ab
    from backend.services import artist_contacts as ac
    a = artists[0]
    seed_list(db, a, 4)
    ids = {c["email"]: c["id"] for c in ac.mailable_contacts(db, a["artist_id"])}
    gone = ids["fan2@example.com"]
    ac.unsubscribe(db, a["artist_id"], "fan2@example.com")
    row = mk(db, a["user"])
    out = ab.send_blast(db, a["artist_id"], row["id"], message="Hello",
                        sender=outbox, contact_ids=[gone, ids["fan0@example.com"]])
    assert out["sent"] == 1
    assert [m["to"] for m in outbox.sent] == ["fan0@example.com"]


def test_another_artists_contact_id_cannot_be_mailed(db, artists, outbox):
    """Contact ids are sequential. The artist scope on mailable_contacts is
    what stops one artist mailing another's list."""
    from backend.services import artist_blast as ab
    from backend.services import artist_contacts as ac
    a, b = artists
    seed_list(db, a, 2)
    seed_list(db, b, 2)
    theirs = [c["id"] for c in ac.mailable_contacts(db, b["artist_id"])]
    row = mk(db, a["user"])
    with pytest.raises(ValueError, match="Nobody to send to"):
        ab.send_blast(db, a["artist_id"], row["id"], message="Hello",
                      sender=outbox, contact_ids=theirs)
    assert outbox.sent == []


def test_an_empty_choice_is_refused_rather_than_sending_to_everyone(db, artists, outbox):
    """The dangerous failure mode: "I picked nobody" must not fall back to
    "send to all 200"."""
    from backend.services import artist_blast as ab
    a = artists[0]
    seed_list(db, a, 5)
    row = mk(db, a["user"])
    with pytest.raises(ValueError, match="Nobody to send to"):
        ab.send_blast(db, a["artist_id"], row["id"], message="Hello",
                      sender=outbox, contact_ids=[])
    assert outbox.sent == []


def test_no_contact_ids_still_means_everyone(db, artists, outbox):
    from backend.services import artist_blast as ab
    a = artists[0]
    seed_list(db, a, 3)
    row = mk(db, a["user"])
    out = ab.send_blast(db, a["artist_id"], row["id"], message="Hello",
                        sender=outbox, contact_ids=None)
    assert out["sent"] == 3


# ── pitching a venue with the headcount ───────────────────────────────────
#
# The whole point of a showcase: go to a room and say "forty people have
# put their name down". The transport is intercepted throughout.

def test_the_pitch_carries_the_numbers_and_the_night(db, artists, outbox):
    from backend.services import venue_pitch as vp
    from backend.routes import showcases as sc
    a = artists[0]
    row = mk(db, a["user"], start_time="19:00", end_time="22:00")
    for i in range(3):
        rsvp(db, row["slug"], f"y{i}@example.com", answer="yes", party_size=2)
    rsvp(db, row["slug"], "m@example.com", answer="maybe")

    tally = sc._tally(db, row["id"])
    out = vp.send_pitch(db, a["artist_id"], row["id"],
                        venue_email="booking@themint.la",
                        message="We'd like to play.", venue_name="The Mint",
                        contact_name="Dana Ruiz", sender=outbox, tally=tally)
    assert out["sent"] is True
    html = outbox.sent[0]["html"]
    assert "Hi Dana," in html
    assert "3</strong> people have said yes" in html
    assert "6</strong> counting the people they" in html   # party sizes
    assert "1</strong> said maybe" in html
    assert "7:00 PM – 10:00 PM" in html
    # 2026-11-24: it used to carry `/s/<slug>`, the public FAN page, under
    # a "See who's coming" button -- so the booker being pitched was one
    # click from being counted in the headcount shown to them as evidence.
    # The link is now this pitch's own reply page.
    assert f"/s/{row['slug']}" not in html, "the fan RSVP link is back"
    assert "/app/showcase-reply.html?t=" in html
    assert "Cannons" in html


def test_the_pitch_never_says_anyone_is_coming(db, artists, outbox):
    """"Said yes" is a reply; "coming" is a promise the artist cannot make
    and GigsFill's name is on the email."""
    from backend.services import venue_pitch as vp
    from backend.routes import showcases as sc
    a = artists[0]
    row = mk(db, a["user"])
    for i in range(4):
        rsvp(db, row["slug"], f"y{i}@example.com", answer="yes")
    vp.send_pitch(db, a["artist_id"], row["id"], venue_email="b@v.com",
                  message="Hello", sender=outbox, tally=sc._tally(db, row["id"]))
    html = outbox.sent[0]["html"].lower()
    assert "said yes" in html
    assert "are coming" not in html and "will be there" not in html
    assert "not ticket sales" in html


def test_a_pitch_with_no_replies_yet_still_reads_sensibly(db, artists, outbox):
    from backend.services import venue_pitch as vp
    a = artists[0]
    row = mk(db, a["user"])
    vp.send_pitch(db, a["artist_id"], row["id"], venue_email="b@v.com",
                  message="Hello", sender=outbox, tally={})
    assert "gathering replies" in outbox.sent[0]["html"]


def test_a_bad_address_is_refused_before_anything_is_sent(db, artists, outbox):
    from backend.services import venue_pitch as vp
    a = artists[0]
    row = mk(db, a["user"])
    with pytest.raises(ValueError, match="email address"):
        vp.send_pitch(db, a["artist_id"], row["id"], venue_email="the mint",
                      message="Hello", sender=outbox)
    assert outbox.sent == []


def test_an_empty_pitch_is_refused(db, artists, outbox):
    from backend.services import venue_pitch as vp
    a = artists[0]
    row = mk(db, a["user"])
    with pytest.raises(ValueError, match="line or two"):
        vp.send_pitch(db, a["artist_id"], row["id"], venue_email="b@v.com",
                      message="  ", sender=outbox)


def test_every_pitch_is_recorded_so_nobody_gets_asked_twice(db, artists, outbox):
    """The fastest way to look unprofessional is to email the same booker
    twice in a week without knowing it."""
    from backend.services import venue_pitch as vp
    a = artists[0]
    row = mk(db, a["user"])
    vp.send_pitch(db, a["artist_id"], row["id"], venue_email="b@v.com",
                  venue_name="The Mint", message="Hello", sender=outbox)
    already = vp.already_pitched(db, row["id"])
    assert len(already) == 1
    assert already[0]["venue_email"] == "b@v.com"
    assert already[0]["venue_name"] == "The Mint"
    assert already[0]["sent"] == 1


def test_a_failed_send_is_recorded_and_reported(db, artists):
    from backend.services import venue_pitch as vp
    a = artists[0]
    row = mk(db, a["user"])

    def dead(to_email, subject, html):
        raise RuntimeError("550 no such mailbox")

    with pytest.raises(ValueError, match="550"):
        vp.send_pitch(db, a["artist_id"], row["id"], venue_email="b@v.com",
                      message="Hello", sender=dead)
    already = vp.already_pitched(db, row["id"])
    assert already[0]["sent"] == 0


def test_the_daily_pitch_cap_holds(db, artists, outbox):
    from backend.services import venue_pitch as vp
    a = artists[0]
    row = mk(db, a["user"])
    for i in range(vp.MAX_PITCHES_PER_DAY):
        vp.send_pitch(db, a["artist_id"], row["id"], venue_email=f"v{i}@x.com",
                      message="Hello", sender=outbox)
    with pytest.raises(ValueError, match="last 24 hours"):
        vp.send_pitch(db, a["artist_id"], row["id"], venue_email="one@more.com",
                      message="Hello", sender=outbox)


def test_an_artist_cannot_pitch_from_another_artists_showcase(db, artists, outbox):
    from backend.services import venue_pitch as vp
    a, b = artists
    row = mk(db, a["user"])
    with pytest.raises(ValueError, match="No such showcase"):
        vp.send_pitch(db, b["artist_id"], row["id"], venue_email="b@v.com",
                      message="Hello", sender=outbox)
    assert outbox.sent == []


def test_the_draft_is_written_from_the_showcase(db, artists):
    from backend.routes import showcases as sc
    a = artists[0]
    row = mk(db, a["user"], start_time="19:00", end_time="22:00")
    rsvp(db, row["slug"], "y@example.com", answer="yes")
    draft = sc.venue_pitch_draft(showcase_id=row["id"], user=a["user"], db=db)
    assert "Cannons" in draft["message"]
    assert "Ventura" in draft["message"]
    assert "7:00 PM" in draft["message"]
    assert "said yes" in draft["headcount_line"]
    assert draft["already"] == []


# ── turning it into a real gig ────────────────────────────────────────────

def test_announcing_a_venue_confirms_it_and_tells_the_yes_crowd(db, artists, outbox):
    from backend.services import venue_pitch as vp
    a = artists[0]
    row = mk(db, a["user"], start_time="19:00", end_time="22:00")
    rsvp(db, row["slug"], "yes1@example.com", answer="yes")
    rsvp(db, row["slug"], "yes2@example.com", answer="yes")
    rsvp(db, row["slug"], "maybe@example.com", answer="maybe")
    rsvp(db, row["slug"], "no@example.com", answer="no")

    out = vp.announce_venue(db, a["artist_id"], row["id"],
                            venue_name="The Mint", address="6010 W Pico Blvd",
                            sender=outbox)
    assert out["venue_name"] == "The Mint"
    assert out["notified"] == 3

    after = db.execute(text("SELECT * FROM artist_showcases WHERE id = :i"),
                       {"i": row["id"]}).mappings().first()
    assert after["status"] == "confirmed"
    assert after["venue_name"] == "The Mint"
    assert after["confirmed_at"]


def test_somebody_who_said_no_is_not_emailed_again(db, artists, outbox):
    """They have not asked for a follow-up, and mailing them anyway is how
    a band's own list turns into a list people leave."""
    from backend.services import venue_pitch as vp
    a = artists[0]
    row = mk(db, a["user"])
    rsvp(db, row["slug"], "yes@example.com", answer="yes")
    rsvp(db, row["slug"], "no@example.com", answer="no")
    vp.announce_venue(db, a["artist_id"], row["id"], venue_name="The Mint",
                      address="6010 W Pico Blvd", sender=outbox)
    assert [m["to"] for m in outbox.sent] == ["yes@example.com"]


def test_the_confirmation_carries_the_venue_date_and_time(db, artists, outbox):
    from backend.services import venue_pitch as vp
    a = artists[0]
    row = mk(db, a["user"], start_time="19:00", end_time="22:00")
    rsvp(db, row["slug"], "Jo <jo@example.com>".split("<")[1].rstrip(">"),
         answer="yes", name="Jo Blog")
    vp.announce_venue(db, a["artist_id"], row["id"], venue_name="The Mint",
                      address="6010 W Pico Blvd", sender=outbox)
    html = outbox.sent[0]["html"]
    assert "Hi Jo," in html
    assert "The Mint" in html
    assert "February 22, 2027" in html
    assert "7:00 PM – 10:00 PM" in html
    assert "6010 W Pico Blvd" in html
    assert outbox.sent[0]["subject"] == "It's on — Cannons at The Mint"


def test_a_venue_name_is_required_to_announce(db, artists, outbox):
    from backend.services import venue_pitch as vp
    a = artists[0]
    row = mk(db, a["user"])
    with pytest.raises(ValueError, match="Which venue"):
        vp.announce_venue(db, a["artist_id"], row["id"], venue_name="  ",
                          address="6010 W Pico Blvd", sender=outbox)


def test_an_address_is_required_to_announce(db, artists, outbox):
    """"It's at The Mint" is not an answer to "where do I go on Friday",
    and the people being emailed cannot ask a follow-up of a send-only
    mailbox."""
    from backend.services import venue_pitch as vp
    a = artists[0]
    row = mk(db, a["user"])
    rsvp(db, row["slug"], "y@example.com", answer="yes")
    with pytest.raises(ValueError, match="address"):
        vp.announce_venue(db, a["artist_id"], row["id"],
                          venue_name="The Mint", address="  ", sender=outbox)
    # And nothing went out, and nothing was confirmed: the guard is before
    # the write, not after it.
    assert outbox.sent == []
    assert db.execute(text("SELECT status FROM artist_showcases WHERE id = :i"),
                      {"i": row["id"]}).scalar() == "gathering"


def test_announcing_stores_the_address_and_can_move_the_town(db, artists, outbox):
    """The showcase row is what the email and the public page render from,
    so the address and town have to land on it."""
    from backend.services import venue_pitch as vp
    a = artists[0]
    row = mk(db, a["user"])
    rsvp(db, row["slug"], "y@example.com", answer="yes")
    out = vp.announce_venue(db, a["artist_id"], row["id"],
                            venue_name="The Mint", address="6010 W Pico Blvd",
                            city="Los Angeles", state="ca", sender=outbox)
    after = db.execute(text("SELECT * FROM artist_showcases WHERE id = :i"),
                       {"i": row["id"]}).mappings().first()
    assert after["venue_address"] == "6010 W Pico Blvd"
    assert after["city"] == "Los Angeles"
    assert after["state"] == "CA"          # upper-cased, like the gig form
    assert out["city"] == "Los Angeles"


def test_announcing_without_a_town_keeps_the_one_already_there(db, artists,
                                                               outbox):
    """A blank city field must not wipe the town the artist chose when they
    started the showcase."""
    from backend.services import venue_pitch as vp
    a = artists[0]
    row = mk(db, a["user"])
    rsvp(db, row["slug"], "y@example.com", answer="yes")
    vp.announce_venue(db, a["artist_id"], row["id"], venue_name="The Mint",
                      address="6010 W Pico Blvd", city="", state="",
                      sender=outbox)
    after = db.execute(text("SELECT city, state FROM artist_showcases "
                            "WHERE id = :i"), {"i": row["id"]}).mappings().first()
    assert after["city"] == "Ventura"


def test_announcing_writes_the_venue_onto_the_calendar_row(db, artists, outbox,
                                                           monkeypatch):
    """The gig stops saying TBD in the place the artist looks at it."""
    from backend.routes import showcases as sc
    from backend.services import venue_pitch as vp
    a = artists[0]
    db.execute(text("""INSERT INTO artist_external_gigs
                         (artist_id, venue_name, venue_city, date)
                       VALUES (:a, 'TBD', 'Ventura', '2027-02-22')"""),
               {"a": a["artist_id"]})
    db.commit()
    gid = db.execute(text("SELECT id FROM artist_external_gigs "
                          "ORDER BY id DESC LIMIT 1")).scalar()
    row = mk(db, a["user"], external_gig_id=gid)
    rsvp(db, row["slug"], "y@example.com", answer="yes")

    # Capture the real function FIRST — patching with a lambda that calls
    # vp.announce_venue calls the patch, forever.
    real = vp.announce_venue
    monkeypatch.setattr(vp, "announce_venue",
                        lambda *args, **kw: real(*args, **dict(kw, sender=outbox)))
    sc.announce_venue(showcase_id=row["id"], request=None,
                      payload={"venue_name": "The Mint",
                               "address": "6010 W Pico Blvd"},
                      user=a["user"], db=db)
    gig = db.execute(text("SELECT venue_name, venue_address FROM "
                          "artist_external_gigs WHERE id = :g"),
                     {"g": gid}).mappings().first()
    assert gig["venue_name"] == "The Mint"
    assert gig["venue_address"] == "6010 W Pico Blvd"


def test_an_unusually_large_blast_alerts_the_operator(db, artists, outbox,
                                                      monkeypatch):
    """What replaced the checkbox. Not a block — a genuinely popular act
    has a list this size — but an operator should see it, because a bought
    list costs the whole platform its deliverability."""
    from backend.services import artist_blast as ab
    from backend.routes import showcases as sc
    a = artists[0]
    monkeypatch.setattr(ab, "ALERT_OVER", 5)

    alerts = []
    monkeypatch.setattr(ab, "_alert_admin_large_send",
                        lambda *args: alerts.append(args))

    seed_list(db, a, 4)
    row = mk(db, a["user"])
    ab.send_blast(db, a["artist_id"], row["id"], message="Hi", sender=outbox)
    assert alerts == []                      # 4 recipients, under the line

    sc.add_contacts(request=None,
                    payload={"contacts": "\n".join(f"more{i}@example.com"
                                                   for i in range(3))},
                    user=a["user"], db=db)
    db.execute(text("UPDATE artist_blasts SET created_at = '2020-01-01 00:00:00'"))
    db.commit()
    row2 = mk(db, a["user"])
    ab.send_blast(db, a["artist_id"], row2["id"], message="Hi", sender=outbox)
    assert len(alerts) == 1
    assert alerts[0][3] == 7                 # the recipient count


def test_a_failed_alert_does_not_cost_the_artist_their_send(db, artists,
                                                            outbox, monkeypatch):
    """Breaks the ALERTING, not the alert function — patching the whole
    helper to raise would only prove that a function which raises raises,
    and would step straight over the try/except being tested."""
    from backend.services import artist_blast as ab
    from backend.services import system_alerts
    a = artists[0]
    monkeypatch.setattr(ab, "ALERT_OVER", 1)

    def boom(*args, **kw):
        raise RuntimeError("alerting is down")
    monkeypatch.setattr(system_alerts, "record_alert", boom)

    seed_list(db, a, 3)
    row = mk(db, a["user"])
    out = ab.send_blast(db, a["artist_id"], row["id"], message="Hi",
                        sender=outbox)
    assert out["sent"] == 3


# ── the shareable link ────────────────────────────────────────────────────

def test_the_share_url_carries_the_bands_name(db, artists):
    from backend.routes import showcases as sc
    a = artists[0]
    db.execute(text("INSERT INTO vanity_urls (slug, entity_type, entity_id) "
                    "VALUES ('fridayspast', 'artist', :a)"), {"a": a["artist_id"]})
    db.commit()
    row = mk(db, a["user"])
    assert sc.share_url(db, a["artist_id"], row["slug"]) == \
        f"https://gigsfill.com/fridayspast/{row['slug']}"
    assert sc.list_showcases(user=a["user"], db=db)["showcases"][0]["share_url"] \
        .endswith(f"/fridayspast/{row['slug']}")


def test_an_artist_with_no_vanity_still_gets_a_working_link(db, artists):
    """/s/<token> is the fallback and keeps working for ever — links
    already sent must not rot."""
    from backend.routes import showcases as sc
    a = artists[1]
    row = mk(db, a["user"])
    assert sc.share_url(db, a["artist_id"], row["slug"]) == \
        f"https://gigsfill.com/s/{row['slug']}"


def test_one_artists_vanity_cannot_serve_anothers_showcase(db, artists,
                                                           monkeypatch):
    """The whole risk of a two-segment route: a loose join would let
    /theirband/<token> render a showcase that is not theirs."""
    import backend.main as main
    from fastapi import HTTPException
    a, b = artists
    db.execute(text("INSERT INTO vanity_urls (slug, entity_type, entity_id) "
                    "VALUES ('cannons', 'artist', :a)"), {"a": a["artist_id"]})
    db.execute(text("INSERT INTO vanity_urls (slug, entity_type, entity_id) "
                    "VALUES ('driftwood', 'artist', :b)"), {"b": b["artist_id"]})
    db.commit()
    row = mk(db, a["user"])

    import backend.db as bdb
    monkeypatch.setattr(bdb, "SessionLocal", lambda: db)
    monkeypatch.setattr(db, "close", lambda: None)

    assert main.showcase_page_vanity(vanity="cannons", slug=row["slug"])
    with pytest.raises(HTTPException) as e:
        main.showcase_page_vanity(vanity="driftwood", slug=row["slug"])
    assert e.value.status_code == 404


def test_the_vanity_route_refuses_reserved_prefixes(db, artists, monkeypatch):
    """It must never shadow /app, /api or the static mount — and must say
    so WITHOUT a database round trip, since this route sees every
    two-segment path that reaches the app.

    SessionLocal is booby-trapped rather than merely checking for a 404:
    without the guard the query simply finds nothing and 404s anyway, so a
    status assertion alone passes with the guard deleted."""
    import backend.db as bdb
    import backend.main as main
    from fastapi import HTTPException

    def trap():
        raise AssertionError("reserved prefix reached the database")
    monkeypatch.setattr(bdb, "SessionLocal", trap)

    for reserved in ("app", "api", "static", "s", "admin", "favicon.ico"):
        with pytest.raises(HTTPException) as e:
            main.showcase_page_vanity(vanity=reserved, slug="anything")
        assert e.value.status_code == 404


# ── one-tap yes / no / maybe from an email ────────────────────────────────

def test_a_signed_token_answers_without_an_email_address(db, artists):
    """The whole point: somebody the artist already has on their list does
    not retype an address the artist already has."""
    from backend.routes import showcases as sc
    from backend.services.showcase_rsvp_links import rsvp_token
    a = artists[0]
    row = mk(db, a["user"])
    out = sc.public_rsvp(
        slug=row["slug"], request=None,
        payload={"token": rsvp_token(row["id"], "Jo@Example.com", "Jo Blog"),
                 "answer": "maybe"},
        db=db)
    assert out["answer"] == "maybe"
    got = db.execute(text("SELECT email, name, answer FROM showcase_rsvps "
                          "WHERE showcase_id = :s"),
                     {"s": row["id"]}).mappings().first()
    assert got["email"] == "jo@example.com"      # normalized
    assert got["name"] == "Jo Blog"              # carried by the token
    assert got["answer"] == "maybe"


def test_a_token_for_one_showcase_cannot_answer_another(db, artists):
    """Without this check a single valid link would let somebody write a
    reply onto every other showcase on the platform."""
    from backend.routes import showcases as sc
    from backend.services.showcase_rsvp_links import rsvp_token
    a = artists[0]
    mine = mk(db, a["user"])
    theirs = mk(db, artists[1]["user"], city="Ojai")
    with pytest.raises(HTTPException) as e:
        sc.public_rsvp(slug=theirs["slug"], request=None,
                       payload={"token": rsvp_token(mine["id"], "jo@example.com"),
                                "answer": "yes"}, db=db)
    assert status_of(e) == 400
    # Scoped to the two showcases in play: the db fixture is shared across
    # this module, so a global count would depend on test order.
    assert db.execute(
        text("SELECT COUNT(*) FROM showcase_rsvps WHERE showcase_id IN (:a, :b)"),
        {"a": mine["id"], "b": theirs["id"]}).scalar() == 0


def test_a_tampered_token_is_refused(db, artists):
    from backend.routes import showcases as sc
    from backend.services.showcase_rsvp_links import rsvp_token
    a = artists[0]
    row = mk(db, a["user"])
    bad = rsvp_token(row["id"], "jo@example.com")[:-3] + "zzz"
    with pytest.raises(HTTPException) as e:
        sc.public_rsvp(slug=row["slug"], request=None,
                       payload={"token": bad, "answer": "yes"}, db=db)
    assert status_of(e) == 400


def test_switching_by_token_keeps_the_party_size(db, artists):
    """A one-tap button carries no party size. Resetting "three of us" to
    one would quietly shrink the headcount the artist takes to a venue."""
    from backend.routes import showcases as sc
    from backend.services.showcase_rsvp_links import rsvp_token
    a = artists[0]
    row = mk(db, a["user"])
    rsvp(db, row["slug"], "jo@example.com", answer="yes", party_size=3)
    sc.public_rsvp(slug=row["slug"], request=None,
                   payload={"token": rsvp_token(row["id"], "jo@example.com"),
                            "answer": "maybe"}, db=db)
    got = db.execute(text("SELECT answer, party_size FROM showcase_rsvps "
                          "WHERE showcase_id = :s"),
                     {"s": row["id"]}).mappings().first()
    assert got["answer"] == "maybe"
    assert got["party_size"] == 3


def test_an_explicit_party_size_still_wins(db, artists):
    """The guard above must not make the form's own number unwritable."""
    from backend.routes import showcases as sc
    a = artists[0]
    row = mk(db, a["user"])
    rsvp(db, row["slug"], "jo@example.com", answer="yes", party_size=3)
    sc.public_rsvp(slug=row["slug"], request=None,
                   payload={"email": "jo@example.com", "answer": "yes",
                            "party_size": 1}, db=db)
    assert db.execute(text("SELECT party_size FROM showcase_rsvps "
                           "WHERE showcase_id = :s"),
                      {"s": row["id"]}).scalar() == 1


def test_the_two_reply_doors_agree_after_the_deadline(db, artists):
    """A one-tap button in an email and the page itself must behave the same.

    This asserted the reverse until 2026-11-21 -- that a token could not
    "beat" the deadline -- which stopped being a rule when the deadline
    stopped refusing. Kept, inverted, because the agreement is the thing
    worth pinning: two doors into one action that disagree is how somebody
    gets told their answer counted on one screen and not on the other.

    NOTE, and recorded rather than fixed: that old docstring said the
    deadline was "the real gate, which is why the token has no expiry of its
    own". With the gate gone, an `rsvp_token` now has no time bound at all.
    It names one email for one showcase, so the exposure is narrow, but a
    forwarded link stays answerable for ever. Whether these should expire on
    their own is the owner's call.
    """
    from backend.routes import showcases as sc
    from backend.services.showcase_rsvp_links import rsvp_token
    a = artists[0]
    row = mk(db, a["user"], rsvp_deadline="2020-01-01")
    out = sc.public_rsvp(
        slug=row["slug"], request=None,
        payload={"token": rsvp_token(row["id"], "jo@example.com"),
                 "answer": "yes"}, db=db)
    assert out["success"] is True, out
    assert out["yes_count"] >= 1, out


def test_the_ask_email_carries_three_one_tap_buttons(db, artists, outbox,
                                                     monkeypatch):
    from backend.services import artist_blast as ab
    from backend.routes import showcases as sc
    a = artists[0]
    row = mk(db, a["user"])
    sc.add_contacts(request=None, payload={"contacts": "jo@example.com"},
                    user=a["user"], db=db)
    monkeypatch.setattr(ab, "last_blast_at", lambda *x: None)
    ab.send_blast(db, a["artist_id"], row["id"], message="Can you come?",
                  sender=outbox)
    html = outbox.sent[0]["html"]
    for answer in ("a=yes", "a=maybe", "a=no"):
        assert answer in html, answer
    assert "t=" in html


def test_the_confirmation_email_asks_again_with_buttons(db, artists, outbox):
    """Someone who said yes to "somewhere in Ventura" has not agreed to a
    Tuesday across town, and someone who said no may well come now there
    is a venue and a time."""
    from backend.services import venue_pitch as vp
    a = artists[0]
    row = mk(db, a["user"], start_time="19:00", end_time="22:00")
    rsvp(db, row["slug"], "jo@example.com", answer="yes")
    vp.announce_venue(db, a["artist_id"], row["id"], venue_name="The Mint",
                      address="6010 W Pico Blvd", sender=outbox)
    html = outbox.sent[0]["html"]
    for answer in ("a=yes", "a=maybe", "a=no"):
        assert answer in html, answer


def test_the_default_announcement_quotes_the_date_times_and_address(db, artists):
    from backend.services import venue_pitch as vp
    a = artists[0]
    row = mk(db, a["user"], start_time="19:00", end_time="22:00")
    showcase = db.execute(text("SELECT * FROM artist_showcases WHERE id = :i"),
                          {"i": row["id"]}).mappings().first()
    msg = vp.default_confirmation(dict(showcase), "The Mint", "6010 W Pico Blvd")
    assert "Great news!" in msg
    assert "February 22, 2027" in msg
    assert "7:00 PM" in msg and "10:00 PM" in msg
    assert "The Mint" in msg
    assert "6010 W Pico Blvd" in msg


def test_a_blank_message_falls_back_to_the_written_one(db, artists, outbox):
    """The artist clearing the box must not send an empty email."""
    from backend.services import venue_pitch as vp
    a = artists[0]
    row = mk(db, a["user"])
    rsvp(db, row["slug"], "jo@example.com", answer="yes")
    vp.announce_venue(db, a["artist_id"], row["id"], venue_name="The Mint",
                      address="6010 W Pico Blvd", message="   ", sender=outbox)
    assert "Great news!" in outbox.sent[0]["html"]


def test_the_one_tap_answer_is_not_recorded_by_the_link_itself(db, artists):
    """Mail scanners follow every URL in a message. If a GET recorded the
    answer they would file replies on behalf of people who never opened
    the mail, and the artist would carry that number into a venue.

    So the ONLY route that writes an RSVP is the POST. Asserted against
    the app's own route table rather than by reading the page, because the
    page is not what a scanner talks to."""
    import backend.main as main
    # Only the PUBLIC rsvp path. /api/showcases/{id}/rsvps is the artist
    # reading their own replies behind auth, and is meant to be a GET.
    writers = [
        r.path for r in main.app.routes
        if "/api/public/showcase" in getattr(r, "path", "")
        and "rsvp" in getattr(r, "path", "")
        and set(getattr(r, "methods", []) or []) & {"GET", "HEAD"}
    ]
    assert writers == [], writers


def test_the_one_tap_landing_posts_from_javascript(db):
    """The other half of the guard above: the page has to do the writing,
    and it has to read the answer out of the query string to do it."""
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "app" / "showcase.html").read_text()
    assert 'q.get("a")' in src
    assert 'q.get("t")' in src
    # The call site, not just the function: deleting this one line is what
    # would quietly turn a one-tap button back into "here is a form".
    assert "return sendToken(onetap.answer);" in src
    # And the token goes in the POST body, not appended to the URL.
    assert "token: onetap.token" in src
    # The answer is recorded BEFORE the form is painted, or the person
    # would see the question again having just answered it. load() is the
    # only place that may paint it, so the tap has to be handled there.
    load_fn = src[src.index("async function load()"):]
    assert load_fn.index("sendToken(onetap.answer)") < load_fn.index("render();")


# ── the list, paged ───────────────────────────────────────────────────────

def test_the_contacts_endpoint_pages_and_counts_the_same_way(db, artists):
    from backend.routes import showcases as sc
    a = artists[0]
    sc.add_contacts(request=None, user=a["user"], db=db, payload={
        "contacts": "\n".join(f"p{i:03d}@example.com" for i in range(1, 121))})

    first = sc.get_contacts(user=a["user"], db=db)
    assert len(first["contacts"]) == sc.CONTACTS_PAGE
    assert first["matched"] == 120
    assert first["total"] == 120

    last = sc.get_contacts(offset=100, user=a["user"], db=db)
    assert len(last["contacts"]) == 20
    assert last["offset"] == 100

    hit = sc.get_contacts(q="p007", user=a["user"], db=db)
    assert hit["matched"] == 1
    assert len(hit["contacts"]) == 1
    assert hit["total"] == 120          # still says how big the list is


def test_a_hand_made_request_cannot_ask_for_the_whole_table(db, artists):
    """The cap is the point of paging. A client asking for 100,000 rows
    gets 500."""
    from backend.routes import showcases as sc
    a = artists[0]
    out = sc.get_contacts(limit=100000, offset=-5, user=a["user"], db=db)
    assert out["limit"] == 500
    assert out["offset"] == 0


def test_a_junk_limit_falls_back_rather_than_500ing(db, artists):
    from backend.routes import showcases as sc
    a = artists[0]
    out = sc.get_contacts(limit="lots", offset="back a bit",
                          user=a["user"], db=db)
    assert out["limit"] == sc.CONTACTS_PAGE
    assert out["offset"] == 0


def test_the_blast_subject_names_the_band_and_asks(db, artists, outbox,
                                                   monkeypatch):
    from backend.services import artist_blast as ab
    from backend.routes import showcases as sc
    a = artists[0]
    row = mk(db, a["user"])
    sc.add_contacts(request=None, payload={"contacts": "jo@example.com"},
                    user=a["user"], db=db)
    monkeypatch.setattr(ab, "last_blast_at", lambda *x: None)
    out = ab.send_blast(db, a["artist_id"], row["id"], message="Come?",
                        sender=outbox)
    assert out["subject"] == "Cannons New Gig - Can You Make It?"
    assert outbox.sent[0]["subject"] == "Cannons New Gig - Can You Make It?"


def test_the_artists_own_subject_still_wins(db, artists, outbox, monkeypatch):
    from backend.services import artist_blast as ab
    from backend.routes import showcases as sc
    a = artists[0]
    row = mk(db, a["user"])
    sc.add_contacts(request=None, payload={"contacts": "jo@example.com"},
                    user=a["user"], db=db)
    monkeypatch.setattr(ab, "last_blast_at", lambda *x: None)
    out = ab.send_blast(db, a["artist_id"], row["id"], message="Come?",
                        subject="  Back at The Mint  ", sender=outbox)
    assert out["subject"] == "Back at The Mint"


def test_the_preview_hands_the_ui_the_real_default(db, artists):
    """So the placeholder in the box is what will actually be sent, not a
    paraphrase of it that drifts."""
    from backend.routes import showcases as sc
    from backend.services import artist_blast as ab
    a = artists[0]
    row = mk(db, a["user"])
    pre = sc.blast_preview(showcase_id=row["id"], user=a["user"], db=db)
    assert pre["default_subject"] == ab.default_subject("Cannons")


def test_email_my_list_opens_with_what_the_artist_already_wrote(db, artists):
    """Asked for twice. The artist wrote the ask once, on the calendar,
    when they made the showcase. Opening "Email My List" and finding an
    empty box is being asked to write it again."""
    from backend.routes import showcases as sc
    a = artists[0]
    row = mk(db, a["user"], pitch="Hey everyone, we want to play Feb 27. "
                                  "Can you make it?")
    pre = sc.blast_preview(showcase_id=row["id"], user=a["user"], db=db)
    assert pre["last_message"] == ("Hey everyone, we want to play Feb 27. "
                                   "Can you make it?")


def test_and_after_a_send_it_opens_with_what_went_out(db, artists, outbox,
                                                      monkeypatch):
    """Once there IS a previous send, that is the thing to repeat --
    including any edit the artist made on the way."""
    from backend.routes import showcases as sc
    from backend.services import artist_blast as ab
    a = artists[0]
    row = mk(db, a["user"], pitch="The original pitch.")
    sc.add_contacts(request=None, payload={"contacts": "jo@example.com"},
                    user=a["user"], db=db)
    monkeypatch.setattr(ab, "last_blast_at", lambda *x: None)
    ab.send_blast(db, a["artist_id"], row["id"],
                  message="What I actually sent.", sender=outbox)
    pre = sc.blast_preview(showcase_id=row["id"], user=a["user"], db=db)
    assert pre["last_message"] == "What I actually sent."


# ── the pitch draft ───────────────────────────────────────────────────────

def test_the_draft_weaves_in_the_venue_and_the_booker_when_given(db, artists):
    from backend.services import venue_pitch as vp
    a = artists[0]
    row = mk(db, a["user"], start_time="19:00", end_time="22:00")
    sc = dict(db.execute(text("SELECT * FROM artist_showcases WHERE id = :i"),
                         {"i": row["id"]}).mappings().first())
    msg = vp.default_message("Cannons", sc, {}, venue_name="The Mint",
                             contact_name="Dana Reeves")
    assert msg.startswith("Hi Dana, we're Cannons")
    assert "at The Mint" in msg


def test_and_leaves_them_out_when_not(db, artists):
    """A cold email with nobody's name on it is honest. One that reads
    "Hi , we'd like to play " is a mistake the artist has to clean up."""
    from backend.services import venue_pitch as vp
    a = artists[0]
    row = mk(db, a["user"])
    sc = dict(db.execute(text("SELECT * FROM artist_showcases WHERE id = :i"),
                         {"i": row["id"]}).mappings().first())
    msg = vp.default_message("Cannons", sc, {})
    assert msg.startswith("We're Cannons")
    assert "Hi ," not in msg
    assert "play  " not in msg
    assert " at " not in msg.split("\n")[0]
    assert "in Ventura" in msg          # falls back to the town


def test_only_the_first_name_of_the_booker_is_used(db, artists):
    from backend.services import venue_pitch as vp
    a = artists[0]
    row = mk(db, a["user"])
    sc = dict(db.execute(text("SELECT * FROM artist_showcases WHERE id = :i"),
                         {"i": row["id"]}).mappings().first())
    msg = vp.default_message("Cannons", sc, {}, contact_name="Dana Reeves")
    assert "Hi Dana," in msg
    assert "Reeves" not in msg


def test_the_date_in_a_draft_is_not_zero_padded(db, artists):
    """The JS that mirrors this draft in the dialog prints "December 3".
    A server default that said "December 03" went out whenever the artist
    did not touch the box."""
    from backend.services import venue_pitch as vp
    assert vp._pretty_date("2026-12-03") == "Thursday, December 3, 2026"


def test_the_pitch_email_carries_the_artists_name_phone_and_email(db, artists):
    """A booker will not make an account to reply, and Reply-To is
    invisible until they hit reply."""
    from backend.services import venue_pitch as vp
    a = artists[0]
    row = mk(db, a["user"])
    sc = dict(db.execute(text("SELECT * FROM artist_showcases WHERE id = :i"),
                         {"i": row["id"]}).mappings().first())
    html = vp.render_pitch(
        "Cannons", sc, {}, "Hello", "https://gigsfill.com/x",
        contact={"name": "John Carta", "email": "john@example.com",
                 "phone": "(805) 231-0046", "fallback": ""})
    assert "John Carta" in html
    assert "(805) 231-0046" in html
    assert "john@example.com" in html
    assert "tel:(805) 231-0046" in html        # tappable on a phone


def test_the_signature_never_shows_a_blank_line(db, artists):
    """Each line is omitted when we do not have it, so the block cannot
    print a label with nothing after it."""
    from backend.services import venue_pitch as vp
    html = vp.render_pitch("Cannons", {}, {}, "Hello", "u",
                           contact={"name": "", "email": "", "phone": "",
                                    "fallback": ""})
    assert "Thanks,<br><strong" in html
    assert "<br><br>" not in html


def test_booking_contact_is_only_the_fallback(db, artists):
    """It is one free-text field in the shape "John - j@x.com - 805",
    so it cannot be split and may be years old. Used only when the user
    row gives us nothing."""
    from backend.services import venue_pitch as vp
    rich = vp.render_pitch("Cannons", {}, {}, "Hi", "u",
                           contact={"name": "John Carta", "email": "j@x.com",
                                    "phone": "", "fallback": "STALE - old@x.com"})
    assert "STALE" not in rich
    bare = vp.render_pitch("Cannons", {}, {}, "Hi", "u",
                           contact={"name": "", "email": "", "phone": "",
                                    "fallback": "STALE - old@x.com"})
    assert "STALE" in bare


def test_the_draft_endpoint_hands_the_dialog_the_contact(db, artists):
    """So the artist sees the phone number the booker will see, and can
    catch a stale one before it goes out."""
    from backend.routes import showcases as sc
    a = artists[0]
    row = mk(db, a["user"])
    d = sc.venue_pitch_draft(showcase_id=row["id"], user=a["user"], db=db)
    assert "contact" in d
    assert set(d["contact"]) >= {"name", "email", "phone", "fallback"}
    assert d["artist_name"] == "Cannons"


# ══ one user, two artists ═══════════════════════════════════════════════
#
# 2026-11-21, the owner: *"artist public calendar, show if a gig is a
# showcase, now it just says TBD."* The styling was already there. What was
# missing was the join: `_artist_for_user` ran
# `SELECT id FROM artists WHERE user_id = :u` with no ORDER BY and no LIMIT
# and read it with `.scalar()`, so on an account with two artist profiles
# every showcase endpoint acted as an arbitrary one of them.
#
# In production that produced showcase #3 (Test Artist New) attached to
# calendar gig #10 (Fridays Past). Both public endpoints match on
# `s.external_gig_id = e.id AND s.artist_id = e.artist_id`, so the join
# silently failed: `showcase_status` came back NULL, the gig rendered on the
# WRONG artist's public page as a booking at a venue called "TBD", and the
# right artist's showcase had no date on its own calendar.
#
# The lesson is the one CLAUDE.md already records one column over -- a
# filter reading something its query never supplied looks perfectly correct
# and matches nothing.

@pytest.fixture
def two_artists_one_user(db):
    """One account, two artist profiles. The owner's actual shape."""
    db.execute(text("INSERT INTO users (first_name, email, password) "
                    "VALUES ('Both', :e, 'x')"),
               {"e": f"both-{uuid.uuid4().hex[:8]}@example.com"})
    uid = db.execute(text("SELECT id FROM users ORDER BY id DESC LIMIT 1")).scalar()
    ids = []
    for name in ("First Band", "Second Band"):
        db.execute(text("INSERT INTO artists (user_id, name, city, state) "
                        "VALUES (:u, :n, 'Ventura', 'CA')"),
                   {"u": uid, "n": name})
        ids.append(db.execute(
            text("SELECT id FROM artists ORDER BY id DESC LIMIT 1")).scalar())
    db.commit()
    return {"user": FakeUser(uid), "first": ids[0], "second": ids[1]}


def test_a_showcase_belongs_to_the_artist_whose_gig_it_is(db,
                                                          two_artists_one_user):
    """The bug, stated as the invariant it broke.

    The showcase's `artist_id` and its calendar row's `artist_id` MUST
    agree, because that equality is the entire join both public endpoints
    use. A disagreement does not error -- it silently stops the gig being
    recognized as a showcase.
    """
    from backend.routes import showcases as sc
    t = two_artists_one_user
    # The SECOND artist's calendar gig. The guess returns the first.
    gid = calgig(db, t["second"], date="2027-03-03")
    row = sc.create_showcase(
        payload={"city": "Ventura", "state": "CA", "target_date": "2027-03-03",
                 "external_gig_id": gid},
        user=t["user"], db=db)
    assert row["artist_id"] == t["second"], (
        "the showcase landed on artist %s; the gig belongs to %s"
        % (row["artist_id"], t["second"]))

    # And the public join -- the thing that actually failed -- now matches.
    from backend.routes.artist_external_gigs import public_list_external_gigs
    pub = public_list_external_gigs(artist_id=t["second"], db=db)
    mine = [g for g in pub if g["id"] == gid]
    assert mine, "the gig vanished from its own artist's public calendar"
    assert mine[0]["showcase_status"] == "gathering", mine[0]

    # The first artist's public calendar must not carry it at all.
    other = public_list_external_gigs(artist_id=t["first"], db=db)
    assert gid not in [g["id"] for g in other], (
        "the gig is on the wrong artist's public calendar")


def test_an_explicit_artist_id_is_honored_with_no_calendar_row(
        db, two_artists_one_user):
    """A showcase announced before it has a date on the calendar has no gig
    row to take the artist from, so the caller says which one."""
    from backend.routes import showcases as sc
    t = two_artists_one_user
    row = sc.create_showcase(
        payload={"city": "Ventura", "window_text": "early July",
                 "artist_id": t["second"]},
        user=t["user"], db=db)
    assert row["artist_id"] == t["second"], row["artist_id"]


def test_a_named_artist_on_another_account_is_still_refused(db, artists,
                                                            two_artists_one_user):
    """`artist_id` is a request parameter, so it goes through the same
    access gate as everything else -- naming somebody else's artist must
    not be a way to write into their calendar."""
    from backend.routes import showcases as sc
    with pytest.raises(HTTPException) as e:
        sc.create_showcase(
            payload={"city": "Ventura", "window_text": "early July",
                     "artist_id": artists[0]["artist_id"]},
            user=two_artists_one_user["user"], db=db)
    assert status_of(e) == 403, status_of(e)


def test_a_gig_that_is_not_on_the_calendar_is_refused(db,
                                                      two_artists_one_user):
    """A dangling `external_gig_id` is a showcase pointing at nothing: it
    can never be recognized as a showcase and `delete_showcase`'s calendar
    cleanup has nothing to remove."""
    from backend.routes import showcases as sc
    with pytest.raises(HTTPException) as e:
        sc.create_showcase(
            payload={"city": "Ventura", "target_date": "2027-03-03",
                     "external_gig_id": 999999},
            user=two_artists_one_user["user"], db=db)
    assert status_of(e) == 404, status_of(e)


def test_each_artists_showcases_list_separately(db, two_artists_one_user):
    """Without `?artist_id=` this guessed, so the second artist's Showcases
    page showed the FIRST artist's showcases -- which reads as the artist's
    own work having been lost rather than as the wrong question."""
    from backend.routes import showcases as sc
    t = two_artists_one_user
    sc.create_showcase(payload={"city": "Ventura", "window_text": "July",
                                "artist_id": t["first"], "title": "One"},
                       user=t["user"], db=db)
    sc.create_showcase(payload={"city": "Ventura", "window_text": "August",
                                "artist_id": t["second"], "title": "Two"},
                       user=t["user"], db=db)
    first = sc.list_showcases(artist_id=t["first"], user=t["user"], db=db)
    second = sc.list_showcases(artist_id=t["second"], user=t["user"], db=db)
    assert [s["title"] for s in first["showcases"]] == ["One"], first
    assert [s["title"] for s in second["showcases"]] == ["Two"], second


def test_the_second_artist_can_open_its_own_showcase(db, two_artists_one_user):
    """`_artist_for_user()` + `_owned()` 404d a showcase the account really
    owns, because the guess disagreed with the row -- so the second
    artist's showcase could not be read, edited, blasted or deleted at
    all."""
    from backend.routes import showcases as sc
    t = two_artists_one_user
    row = sc.create_showcase(payload={"city": "Ventura", "window_text": "July",
                                      "artist_id": t["second"]},
                             user=t["user"], db=db)
    out = sc.showcase_rsvps(showcase_id=row["id"], user=t["user"], db=db)
    assert out["showcase"]["id"] == row["id"], out


def test_another_accounts_showcase_is_a_404_not_a_403(db, artists,
                                                      two_artists_one_user):
    """Showcase ids are sequential and guessable. The old
    `WHERE id = :i AND artist_id = :a` answered 404 for somebody else's, and
    reading the row first then refusing with the access gate's 403 would
    newly confirm to a stranger that an id is real."""
    from backend.routes import showcases as sc
    theirs = mk(db, artists[0]["user"])
    with pytest.raises(HTTPException) as e:
        sc.showcase_rsvps(showcase_id=theirs["id"],
                          user=two_artists_one_user["user"], db=db)
    assert status_of(e) == 404, status_of(e)


def test_an_ambiguous_account_is_logged_rather_than_silently_guessed(
        db, two_artists_one_user, caplog):
    """The guess stays, because one artist is the normal case and making it
    an error would break every page that does not send the id. What must
    not stay is its SILENCE: this bug reached production data and left
    nothing in the log to find it by.

    Which of the two it picks is deliberately not asserted -- it is a guess
    either way, and pinning `ORDER BY id ASC` over `DESC` would be pinning
    an arbitrary choice as though it were a rule. What is asserted is that
    the request is answered, that the ambiguity is on the record, and that
    the message says how to avoid it.
    """
    import logging
    from backend.routes import showcases as sc
    t = two_artists_one_user
    with caplog.at_level(logging.WARNING, logger="gigsfill.showcases"):
        out = sc.list_showcases(user=t["user"], db=db)
    assert out["showcases"] == [], out
    warned = [r.getMessage() for r in caplog.records
              if "artist profiles" in r.getMessage()]
    assert warned, "an ambiguous account was guessed with nothing logged"
    assert "Pass artist_id" in warned[0], warned[0]
    assert str(t["user"].id) in warned[0], warned[0]


def test_one_artist_still_needs_no_artist_id(db, artists):
    """The normal account. Every existing page calls these without the
    parameter, so the fallback has to keep working -- a fix that made the
    id mandatory would have broken the whole feature for everyone to
    correct a two-artist edge case."""
    from backend.routes import showcases as sc
    row = mk(db, artists[0]["user"], title="Solo account")
    out = sc.list_showcases(user=artists[0]["user"], db=db)
    assert [s["title"] for s in out["showcases"]] == ["Solo account"], out
    assert out["showcases"][0]["id"] == row["id"]


# ══ a walk-up off the artist's own public calendar ═════════════════════
#
# 2026-11-21, the owner: *"on gig modal allow random people to enter name
# email and choose yes/maybe/no"*, and the tally on hover or click.
#
# This reverses PART of 2026-11-11, when unconfirmed showcases came off the
# city-wide calendar and the tally stayed off the public page because of
# *who would be looking*: a stranger browsing a town pads the headcount an
# artist carries to a venue. The reversal is scoped to ONE artist's own
# page, reached from a link that artist handed out, and the padding
# objection is answered rather than dropped -- a reply from here is filed
# `source='public'` BY THE ENDPOINT and counted apart for good.
#
# The two things these tests are really for: the source cannot be claimed
# by the caller, and the two numbers never merge.

def _sc_on_calendar(db, artist, date="2027-04-04"):
    from backend.routes import showcases as sc
    gid = calgig(db, artist["artist_id"], date=date)
    row = sc.create_showcase(
        payload={"city": "Ventura", "state": "CA", "target_date": date,
                 "external_gig_id": gid, "title": "Ventura run"},
        user=artist["user"], db=db)
    return gid, row


def test_a_stranger_can_reply_from_the_artists_calendar(db, artists):
    from backend.routes import showcases as sc
    a = artists[0]
    gid, row = _sc_on_calendar(db, a)
    out = sc.public_gig_rsvp(artist_id=a["artist_id"], external_gig_id=gid,
                             request=None,
                             payload={"email": "walkup@example.com",
                                      "name": "Walk Up", "answer": "yes"},
                             db=db)
    assert out["showcase"]["tally"]["yes"]["replies"] == 1, out
    saved = db.execute(text("SELECT name, answer, source FROM showcase_rsvps "
                            "WHERE email = 'walkup@example.com'")
                       ).mappings().first()
    assert saved["name"] == "Walk Up" and saved["answer"] == "yes"
    assert saved["source"] == "public", dict(saved)


def test_maybe_and_no_are_both_accepted_from_the_public_page(db, artists):
    """All three answers, because a `no` is information the artist needs
    as much as a yes -- it is the difference between 'nobody answered' and
    'they answered and cannot come'."""
    from backend.routes import showcases as sc
    a = artists[0]
    gid, row = _sc_on_calendar(db, a)
    for i, ans in enumerate(("yes", "maybe", "no")):
        sc.public_gig_rsvp(artist_id=a["artist_id"], external_gig_id=gid,
                           request=None,
                           payload={"email": f"p{i}@example.com",
                                    "answer": ans}, db=db)
    t = sc.public_gig_showcase(artist_id=a["artist_id"], external_gig_id=gid,
                               request=None, db=db)["showcase"]["tally"]
    assert (t["yes"]["replies"], t["maybe"]["replies"], t["no"]["replies"]) \
        == (1, 1, 1), t
    assert t["total_replies"] == 3, t


def test_walkups_are_counted_apart_from_the_artists_own_list(db, artists):
    """The number is the whole product: it is what the artist carries to a
    venue. *"40 from my list, 12 from the public page"* is a claim they can
    defend; *"52 replies"* is not, once a stranger can add to it."""
    from backend.routes import showcases as sc
    a = artists[0]
    gid, row = _sc_on_calendar(db, a)
    # Two the artist asked (the share link / blast door).
    rsvp(db, row["slug"], "asked1@example.com", answer="yes", party_size=3)
    rsvp(db, row["slug"], "asked2@example.com", answer="yes")
    # One walk-up.
    sc.public_gig_rsvp(artist_id=a["artist_id"], external_gig_id=gid,
                       request=None,
                       payload={"email": "stranger@example.com",
                                "answer": "yes", "party_size": 2}, db=db)

    full = sc.showcase_rsvps(showcase_id=row["id"], user=a["user"], db=db)
    t = full["tally"]
    assert t["yes"]["replies"] == 3 and t["yes"]["heads"] == 6, t
    assert t["by_source"]["list"]["yes"]["replies"] == 2, t["by_source"]
    assert t["by_source"]["list"]["yes"]["heads"] == 4, t["by_source"]
    assert t["by_source"]["public"]["yes"]["replies"] == 1, t["by_source"]
    assert t["by_source"]["public"]["yes"]["heads"] == 2, t["by_source"]


def test_the_caller_cannot_claim_its_own_source(db, artists):
    """The whole reason this is a separate endpoint. A `source` in the body
    is a claim the client makes about itself, and this is the one field
    worth lying about -- it decides which number the artist shows a
    venue."""
    from backend.routes import showcases as sc
    a = artists[0]
    gid, row = _sc_on_calendar(db, a)
    sc.public_gig_rsvp(artist_id=a["artist_id"], external_gig_id=gid,
                       request=None,
                       payload={"email": "liar@example.com", "answer": "yes",
                                "source": "list"}, db=db)
    got = db.execute(text("SELECT source FROM showcase_rsvps "
                          "WHERE email = 'liar@example.com'")).scalar()
    assert got == "public", got

    # And the other way: the share-link door cannot be talked into
    # filing somebody as a walk-up either.
    rsvp(db, row["slug"], "honest@example.com", answer="yes", source="public")
    got2 = db.execute(text("SELECT source FROM showcase_rsvps "
                           "WHERE email = 'honest@example.com'")).scalar()
    assert got2 == "list", got2


def test_somebody_the_artist_asked_stays_on_their_list(db, artists):
    """They do not become a stranger by answering on a different page, and
    re-filing them would quietly shrink the number the artist can
    defend."""
    from backend.routes import showcases as sc
    a = artists[0]
    gid, row = _sc_on_calendar(db, a)
    rsvp(db, row["slug"], "known@example.com", answer="maybe")
    sc.public_gig_rsvp(artist_id=a["artist_id"], external_gig_id=gid,
                       request=None,
                       payload={"email": "known@example.com",
                                "answer": "yes"}, db=db)
    got = db.execute(text("SELECT answer, source FROM showcase_rsvps "
                          "WHERE email = 'known@example.com'")).mappings().first()
    # The answer changed; where they came from did not.
    assert got["answer"] == "yes", dict(got)
    assert got["source"] == "list", dict(got)
    # One person, one row.
    n = db.execute(text("SELECT COUNT(*) FROM showcase_rsvps "
                        "WHERE showcase_id = :s"), {"s": row["id"]}).scalar()
    assert n == 1, n


def test_rows_written_before_the_column_existed_count_as_the_list(db, artists):
    """Every reply that predates the split came in through a link the
    artist handed out. Bucketing an unknown source as a walk-up would
    retroactively strip an artist's real numbers out of the figure they
    show a venue."""
    from backend.routes import showcases as sc
    a = artists[0]
    gid, row = _sc_on_calendar(db, a)
    rsvp(db, row["slug"], "old@example.com", answer="yes")
    db.execute(text("UPDATE showcase_rsvps SET source = NULL "
                    "WHERE email = 'old@example.com'"))
    db.commit()
    t = sc.showcase_rsvps(showcase_id=row["id"], user=a["user"],
                          db=db)["tally"]
    assert t["by_source"]["list"]["yes"]["replies"] == 1, t["by_source"]
    assert t["by_source"]["public"]["yes"]["replies"] == 0, t["by_source"]

    # A value that is neither, which is a different branch: the SQL
    # COALESCEs NULL, and the Python fallback is what catches anything
    # else. Both have to land on the artist's own list, because a reply
    # whose provenance we cannot read is one we must not use to pad the
    # figure -- and must not strip out of it either.
    rsvp(db, row["slug"], "weird@example.com", answer="yes")
    db.execute(text("UPDATE showcase_rsvps SET source = 'from-a-future-door' "
                    "WHERE email = 'weird@example.com'"))
    db.commit()
    t2 = sc.showcase_rsvps(showcase_id=row["id"], user=a["user"],
                           db=db)["tally"]
    assert t2["yes"]["replies"] == 2, t2
    assert t2["by_source"]["list"]["yes"]["replies"] == 2, t2["by_source"]
    assert t2["by_source"]["public"]["yes"]["replies"] == 0, t2["by_source"]
    # And nothing is lost: the two buckets add up to the total.
    assert (t2["by_source"]["list"]["total_replies"]
            + t2["by_source"]["public"]["total_replies"]) \
        == t2["total_replies"], t2


def test_the_public_payload_never_names_who_replied(db, artists):
    """The 2026-11-11 rule that does NOT get reversed: the people on an
    artist's list are not public, and a page that showed them would be a
    mailing list anyone could scrape. Counts only."""
    from backend.routes import showcases as sc
    a = artists[0]
    gid, row = _sc_on_calendar(db, a)
    rsvp(db, row["slug"], "private@example.com", answer="yes")
    out = sc.public_gig_showcase(artist_id=a["artist_id"],
                                 external_gig_id=gid, request=None, db=db)
    import json as _json
    blob = _json.dumps(out, default=str)
    assert "private@example.com" not in blob, blob
    assert "rsvps" not in out["showcase"], out["showcase"].keys()
    # Nor the share link. It is the artist's to hand out; republishing it
    # to every visitor turns a channel they chose to distribute into one
    # anybody can forward, and the feed leaves it out for the same reason.
    # Nothing on this surface needs it -- the reply door is gig-scoped.
    assert "slug" not in out["showcase"], out["showcase"].keys()
    assert "share_url" not in out["showcase"], out["showcase"].keys()
    assert row["slug"] not in blob, blob


def test_an_ordinary_gig_answers_null_rather_than_404ing(db, artists):
    """Every bubble on the calendar asks, and most are ordinary gigs."""
    from backend.routes import showcases as sc
    a = artists[0]
    gid = calgig(db, a["artist_id"], date="2027-05-05", venue="The Mint")
    out = sc.public_gig_showcase(artist_id=a["artist_id"],
                                 external_gig_id=gid, request=None, db=db)
    assert out == {"showcase": None}, out


def test_another_artists_page_cannot_read_or_write_this_showcase(db, artists):
    """External gig ids are sequential and guessable. Without the artist in
    the predicate, any artist's public page would be a door onto every
    other artist's showcases -- and onto adding replies to them."""
    from backend.routes import showcases as sc
    mine, theirs = artists[0], artists[1]
    gid, row = _sc_on_calendar(db, mine, date="2027-06-06")

    out = sc.public_gig_showcase(artist_id=theirs["artist_id"],
                                 external_gig_id=gid, request=None, db=db)
    assert out == {"showcase": None}, out

    with pytest.raises(HTTPException) as e:
        sc.public_gig_rsvp(artist_id=theirs["artist_id"],
                           external_gig_id=gid, request=None,
                           payload={"email": "x@example.com",
                                    "answer": "yes"}, db=db)
    assert status_of(e) == 404, status_of(e)
    assert db.execute(text("SELECT COUNT(*) FROM showcase_rsvps "
                           "WHERE showcase_id = :s"),
                      {"s": row["id"]}).scalar() == 0


def test_a_mismatched_pair_is_refused_by_the_public_lookup(db, artists):
    """Defense in depth against the bug this session fixed one layer up.

    `create_showcase` now takes the artist from the GIG row so the two can
    no longer disagree. The public lookup joins on that agreement anyway,
    because the rows it serves predate the fix and because the agreement is
    the only thing that makes "this artist's page shows this artist's
    showcases" true. Constructed directly, since the endpoint can no longer
    produce it.
    """
    from backend.routes import showcases as sc
    mine, theirs = artists[0], artists[1]
    gid, row = _sc_on_calendar(db, mine, date="2027-10-10")
    # The gig stays mine; the showcase is moved to the other artist, which
    # is exactly the shape production had.
    db.execute(text("UPDATE artist_showcases SET artist_id = :o WHERE id = :i"),
               {"o": theirs["artist_id"], "i": row["id"]})
    db.commit()

    # Neither artist's page serves it: mine because the showcase is not
    # mine, theirs because the gig is not theirs.
    assert sc.public_gig_showcase(artist_id=mine["artist_id"],
                                  external_gig_id=gid, request=None,
                                  db=db) == {"showcase": None}
    assert sc.public_gig_showcase(artist_id=theirs["artist_id"],
                                  external_gig_id=gid, request=None,
                                  db=db) == {"showcase": None}
    with pytest.raises(HTTPException):
        sc.public_gig_rsvp(artist_id=theirs["artist_id"],
                           external_gig_id=gid, request=None,
                           payload={"email": "x@example.com",
                                    "answer": "yes"}, db=db)


def test_a_cancelled_showcase_takes_no_walkups(db, artists):
    from backend.routes import showcases as sc
    a = artists[0]
    gid, row = _sc_on_calendar(db, a, date="2027-07-07")
    db.execute(text("UPDATE artist_showcases SET status = 'cancelled' "
                    "WHERE id = :i"), {"i": row["id"]})
    db.commit()
    assert sc.public_gig_showcase(artist_id=a["artist_id"],
                                  external_gig_id=gid, request=None,
                                  db=db) == {"showcase": None}
    with pytest.raises(HTTPException):
        sc.public_gig_rsvp(artist_id=a["artist_id"], external_gig_id=gid,
                           request=None,
                           payload={"email": "x@example.com",
                                    "answer": "yes"}, db=db)


def test_a_late_walkup_is_still_counted(db, artists):
    """The 2026-11-21 rule, which applies to this door too: the deadline is
    the artist's planning signal, not a gate. A head is a head whenever it
    arrives."""
    from backend.routes import showcases as sc
    a = artists[0]
    gid = calgig(db, a["artist_id"], date="2027-08-08")
    row = sc.create_showcase(
        payload={"city": "Ventura", "target_date": "2027-08-08",
                 "rsvp_deadline": "2020-01-01", "external_gig_id": gid},
        user=a["user"], db=db)
    out = sc.public_gig_rsvp(artist_id=a["artist_id"], external_gig_id=gid,
                             request=None,
                             payload={"email": "late@example.com",
                                      "answer": "yes"}, db=db)
    assert out["showcase"]["tally"]["yes"]["replies"] == 1, out
    assert out["showcase"]["closed"] is True, out["showcase"]


def test_a_walkup_with_no_email_is_refused(db, artists):
    """The artist has to be able to tell them where and when."""
    from backend.routes import showcases as sc
    a = artists[0]
    gid, row = _sc_on_calendar(db, a, date="2027-09-09")
    for bad in ({}, {"email": ""}, {"email": "not-an-address"}):
        with pytest.raises(HTTPException) as e:
            sc.public_gig_rsvp(artist_id=a["artist_id"], external_gig_id=gid,
                               request=None,
                               payload=dict(bad, answer="yes"), db=db)
        assert status_of(e) == 400, (bad, status_of(e))


# ── the venue's end of a pitch ────────────────────────────────────────────
#
# 2026-11-24, the owner, reading a real pitch email as the booker would:
#
#     *"the 'See who's coming' button in email takes the venue user that
#     the artist is trying to convince to book them, to the response page,
#     that asks if people are coming or not. this is the wrong page...
#     The other thing, is communication is now off GigsFill. what happens
#     if venue user says yes, let's book you that night?"*
#
# It was not only the wrong page. `rsvp_url` is the public FAN page, so the
# booker was one click from being counted in the headcount that had just
# been shown to them as evidence -- the artist's own proof, corrupted by
# the person they showed it to.


def _pitch(db, artist, showcase_id, email="booker@theroom.example",
           venue_name="The Room", ok=True):
    """Send one pitch with the transport stubbed, and return its row."""
    from backend.services import venue_pitch as vp
    sent = {}

    def sender(to_email, subject, body_html):
        sent.update(to=to_email, subject=subject, html=body_html)
        return ok

    vp.send_pitch(db, artist["artist_id"], showcase_id, email,
                  "Hi, we'd like to play.", venue_name=venue_name,
                  contact_name="Jimbo", sender=sender,
                  tally={"yes": {"replies": 2}})
    row = db.execute(text("SELECT * FROM showcase_venue_pitches "
                          "ORDER BY id DESC LIMIT 1")).mappings().first()
    return dict(row), sent


def test_the_pitch_email_no_longer_sends_the_booker_to_the_fan_page(db, artists):
    """The link that was there counted the booker as an attendee."""
    a = artists[0]
    row = mk(db, a["user"])
    _p, sent = _pitch(db, a, row["id"])
    html = sent["html"]
    assert "See who's coming" not in html
    # The fan page is reached by slug; no form of it may appear.
    assert row["slug"] not in html, "the pitch still carries the fan RSVP link"
    assert "/app/showcase.html" not in html


def test_the_pitch_email_offers_both_answers(db, artists):
    a = artists[0]
    row = mk(db, a["user"])
    p, sent = _pitch(db, a, row["id"])
    html = sent["html"]
    assert p["reply_token"], "no token was stored"
    assert "/app/showcase-reply.html?t=" + p["reply_token"] in html
    assert "r=yes" in html and "r=no" in html
    assert "Book It" in html and "Not This Time" in html
    # Nothing is answered by the email itself.
    assert p["reply"] is None and p["replied_at"] is None


def test_a_pitch_that_never_sent_cannot_be_answered(db, artists):
    """No token on a failed send: nobody received it, so there is no
    answer to record -- and a token in the table that nothing in the world
    holds is a loose capability."""
    from backend.services import venue_pitch as vp
    a = artists[0]
    row = mk(db, a["user"])
    with pytest.raises(ValueError):
        vp.send_pitch(db, a["artist_id"], row["id"], "x@y.example", "Hi",
                      sender=lambda *_a, **_k: False, tally={})
    p = db.execute(text("SELECT * FROM showcase_venue_pitches "
                        "ORDER BY id DESC LIMIT 1")).mappings().first()
    assert p["sent"] == 0
    assert p["reply_token"] is None


def test_the_reply_page_reads_a_pitch_by_its_token(db, artists):
    from backend.routes import showcases as sc
    a = artists[0]
    row = mk(db, a["user"], city="Ventura", state="CA")
    p, _sent = _pitch(db, a, row["id"])
    view = sc.public_pitch_reply_view(token=p["reply_token"], request=None, db=db)
    assert view["artist_name"] == a["name"]
    assert view["venue_name"] == "The Room"
    assert view["yes_count"] == 2
    assert view["already"] is None
    assert "Ventura" in view["town"]
    # It discloses nothing the booker was not already emailed.
    assert "reply_token" not in view


def test_an_unknown_token_is_a_404(db, artists):
    from backend.routes import showcases as sc
    for bad in ("", "nope", "x" * 90):
        with pytest.raises(HTTPException) as e:
            sc.public_pitch_reply_view(token=bad, request=None, db=db)
        assert status_of(e) == 404, bad


def test_yes_is_recorded_and_the_artist_is_told(db, artists, monkeypatch):
    from backend.routes import showcases as sc
    from backend.services import venue_pitch as vp
    a = artists[0]
    row = mk(db, a["user"])
    p, _sent = _pitch(db, a, row["id"])

    mailed = {}
    monkeypatch.setattr(vp, "notify_artist_of_reply",
                        lambda db, pitch, reply, note="": mailed.update(
                            pitch=pitch["id"], reply=reply, note=note) or True)
    out = sc.public_pitch_reply(token=p["reply_token"], request=None,
                                payload={"reply": "yes"}, db=db)
    after = db.execute(text("SELECT * FROM showcase_venue_pitches WHERE id = :i"),
                       {"i": p["id"]}).mappings().first()
    assert after["reply"] == "yes"
    assert after["replied_at"], "the answer was not stamped"
    assert mailed["reply"] == "yes" and mailed["pitch"] == p["id"]
    assert out["already"] == "yes"


def test_a_decline_carries_the_venues_own_note(db, artists, monkeypatch):
    """The owner: *"have the option for the user to send a note back to
    artist too, so it's not just a cold No."*"""
    from backend.routes import showcases as sc
    from backend.services import venue_pitch as vp
    a = artists[0]
    row = mk(db, a["user"])
    p, _sent = _pitch(db, a, row["id"])

    seen = {}
    monkeypatch.setattr(vp, "notify_artist_of_reply",
                        lambda db, pitch, reply, note="": seen.update(
                            reply=reply, note=note) or True)
    sc.public_pitch_reply(token=p["reply_token"], request=None,
                          payload={"reply": "no",
                                   "note": "Nothing till March, try us then."},
                          db=db)
    after = db.execute(text("SELECT * FROM showcase_venue_pitches WHERE id = :i"),
                       {"i": p["id"]}).mappings().first()
    assert after["reply"] == "no"
    assert after["reply_note"] == "Nothing till March, try us then."
    assert seen["note"] == "Nothing till March, try us then.", (
        "the artist was told no, without the reason the venue typed")


def test_an_empty_note_is_stored_as_nothing_not_as_blank(db, artists, monkeypatch):
    """`{{#note}}` in the template has to evaluate falsy."""
    from backend.routes import showcases as sc
    from backend.services import venue_pitch as vp
    a = artists[0]
    row = mk(db, a["user"])
    p, _sent = _pitch(db, a, row["id"])
    monkeypatch.setattr(vp, "notify_artist_of_reply", lambda *_a, **_k: True)
    sc.public_pitch_reply(token=p["reply_token"], request=None,
                          payload={"reply": "no", "note": "   "}, db=db)
    after = db.execute(text("SELECT reply_note FROM showcase_venue_pitches "
                            "WHERE id = :i"), {"i": p["id"]}).mappings().first()
    assert after["reply_note"] is None


def test_only_yes_or_no_is_an_answer(db, artists):
    from backend.routes import showcases as sc
    a = artists[0]
    row = mk(db, a["user"])
    p, _sent = _pitch(db, a, row["id"])
    for bad in ({}, {"reply": "maybe"}, {"reply": "YES please"}, {"reply": 1}):
        with pytest.raises(HTTPException) as e:
            sc.public_pitch_reply(token=p["reply_token"], request=None,
                                  payload=bad, db=db)
        assert status_of(e) == 400, bad


def test_an_answer_can_be_changed_and_the_artist_hears_again(db, artists,
                                                             monkeypatch):
    """A misclick has no other way back to the band, which is the whole
    complaint this endpoint answers."""
    from backend.routes import showcases as sc
    from backend.services import venue_pitch as vp
    a = artists[0]
    row = mk(db, a["user"])
    p, _sent = _pitch(db, a, row["id"])
    calls = []
    monkeypatch.setattr(vp, "notify_artist_of_reply",
                        lambda db, pitch, reply, note="": calls.append(reply) or True)
    sc.public_pitch_reply(token=p["reply_token"], request=None,
                          payload={"reply": "no"}, db=db)
    out = sc.public_pitch_reply(token=p["reply_token"], request=None,
                               payload={"reply": "yes"}, db=db)
    assert calls == ["no", "yes"]
    assert out["already"] == "yes"


def _venue(db, email, name="The Room", deleted=None, via_team=False):
    """A venue reachable from `email`, as owner or as a team member."""
    db.execute(text("INSERT INTO users (first_name, email, password) "
                    "VALUES ('V', :e, 'x')"), {"e": email})
    uid = db.execute(text("SELECT id FROM users ORDER BY id DESC LIMIT 1")).scalar()
    owner = uid if not via_team else None
    if owner is None:
        db.execute(text("INSERT INTO users (first_name, email, password) "
                        "VALUES ('Other', :e, 'x')"),
                   {"e": f"other-{uuid.uuid4().hex[:8]}@example.com"})
        owner = db.execute(text("SELECT id FROM users ORDER BY id DESC LIMIT 1")).scalar()
    db.execute(text("INSERT INTO venues (user_id, venue_name, city, state, deleted_at) "
                    "VALUES (:u, :n, 'Ventura', 'CA', :d)"),
               {"u": owner, "n": name, "d": deleted})
    vid = db.execute(text("SELECT id FROM venues ORDER BY id DESC LIMIT 1")).scalar()
    if via_team:
        db.execute(text("INSERT INTO entity_users (entity_type, entity_id, user_id, role) "
                        "VALUES ('venue', :v, :u, 'admin')"), {"v": vid, "u": uid})
    db.commit()
    return vid


def test_a_yes_from_a_gigsfill_venue_points_at_that_venue(db, artists, monkeypatch):
    from backend.routes import showcases as sc
    from backend.services import venue_pitch as vp
    monkeypatch.setattr(vp, "notify_artist_of_reply", lambda *_a, **_k: True)
    a = artists[0]
    row = mk(db, a["user"])
    email = f"booker-{uuid.uuid4().hex[:8]}@theroom.example"
    vid = _venue(db, email)
    p, _sent = _pitch(db, a, row["id"], email=email)
    out = sc.public_pitch_reply(token=p["reply_token"], request=None,
                               payload={"reply": "yes"}, db=db)
    assert out["venue"] and out["venue"]["id"] == vid
    assert out["next"]["kind"] == "venue"
    assert f"venue_id={vid}" in out["next"]["url"]
    # And which night -- without the token the venue lands on their
    # calendar with no idea what they just agreed to.
    assert "pitch=" + p["reply_token"] in out["next"]["url"], out["next"]["url"]


def test_a_team_member_counts_as_the_venue(db, artists, monkeypatch):
    """A booker invited onto the team is as much the venue as the account
    that created it -- the pair every other surface treats as its people."""
    from backend.routes import showcases as sc
    from backend.services import venue_pitch as vp
    monkeypatch.setattr(vp, "notify_artist_of_reply", lambda *_a, **_k: True)
    a = artists[0]
    row = mk(db, a["user"])
    email = f"team-{uuid.uuid4().hex[:8]}@theroom.example"
    vid = _venue(db, email, via_team=True)
    p, _sent = _pitch(db, a, row["id"], email=email)
    out = sc.public_pitch_reply(token=p["reply_token"], request=None,
                               payload={"reply": "yes"}, db=db)
    assert out["venue"] and out["venue"]["id"] == vid, out["venue"]


def test_a_tombstoned_venue_is_not_a_venue(db, artists, monkeypatch):
    from backend.routes import showcases as sc
    from backend.services import venue_pitch as vp
    monkeypatch.setattr(vp, "notify_artist_of_reply", lambda *_a, **_k: True)
    a = artists[0]
    row = mk(db, a["user"])
    email = f"gone-{uuid.uuid4().hex[:8]}@theroom.example"
    _venue(db, email, deleted="2026-01-01 00:00:00")
    p, _sent = _pitch(db, a, row["id"], email=email)
    out = sc.public_pitch_reply(token=p["reply_token"], request=None,
                               payload={"reply": "yes"}, db=db)
    assert out["venue"] is None
    assert out["next"]["kind"] == "signup", out["next"]


def test_a_yes_from_a_stranger_walks_them_into_signup(db, artists, monkeypatch):
    """The owner: *"if they don't, take them to the create venue page and
    get them signed up."*  The pitch token rides along so the next pass
    can pick the thread back up on the other side."""
    from backend.routes import showcases as sc
    from backend.services import venue_pitch as vp
    monkeypatch.setattr(vp, "notify_artist_of_reply", lambda *_a, **_k: True)
    a = artists[0]
    row = mk(db, a["user"])
    p, _sent = _pitch(db, a, row["id"],
                      email=f"nobody-{uuid.uuid4().hex[:8]}@elsewhere.example")
    out = sc.public_pitch_reply(token=p["reply_token"], request=None,
                               payload={"reply": "yes"}, db=db)
    assert out["venue"] is None
    assert out["next"]["kind"] == "signup"
    assert "role=venue" in out["next"]["url"]
    assert "pitch=" + p["reply_token"] in out["next"]["url"]


def test_a_decline_sends_nobody_anywhere(db, artists, monkeypatch):
    """A room that passed is not a signup lead."""
    from backend.routes import showcases as sc
    from backend.services import venue_pitch as vp
    monkeypatch.setattr(vp, "notify_artist_of_reply", lambda *_a, **_k: True)
    a = artists[0]
    row = mk(db, a["user"])
    p, _sent = _pitch(db, a, row["id"])
    out = sc.public_pitch_reply(token=p["reply_token"], request=None,
                               payload={"reply": "no"}, db=db)
    assert out["next"] is None


def test_the_answer_survives_a_mail_failure(db, artists, monkeypatch):
    """The venue clicked; losing that because SMTP coughed would make them
    click again and change nothing."""
    from backend.routes import showcases as sc
    from backend.services import venue_pitch as vp
    a = artists[0]
    row = mk(db, a["user"])
    p, _sent = _pitch(db, a, row["id"])

    def boom(*_a, **_k):
        raise RuntimeError("smtp down")
    monkeypatch.setattr(vp, "notify_artist_of_reply", boom)
    out = sc.public_pitch_reply(token=p["reply_token"], request=None,
                               payload={"reply": "yes"}, db=db)
    after = db.execute(text("SELECT reply FROM showcase_venue_pitches "
                            "WHERE id = :i"), {"i": p["id"]}).scalar()
    assert after == "yes", "the answer was rolled back by a mail failure"
    assert out["already"] == "yes"


def test_both_replies_are_templates_admin_can_see(db, artists):
    """The owner's standing rule: every communication to a user is a
    template, and reachable in the admin UI."""
    from backend.email_templates import TEMPLATES
    for key in ("showcase_pitch_reply_yes", "showcase_pitch_reply_no"):
        assert key in TEMPLATES, key
        body = TEMPLATES[key]["body"]
        assert "{{artist_name}}" in body and "{{venue_name}}" in body
        # The branded shell, not a bare fragment.
        assert "gigsfill-logo_light.png" in body
    yes = TEMPLATES["showcase_pitch_reply_yes"]["body"]
    no = TEMPLATES["showcase_pitch_reply_no"]["body"]
    # The venue's note is optional in both, so it must be sectioned.
    assert "{{#note}}" in yes and "{{/note}}" in yes
    assert "{{#note}}" in no and "{{/note}}" in no


def test_the_reply_notification_supplies_what_the_templates_declare(db, artists):
    """A variable the body names and the sender does not supply mails as
    literal `{{text}}` -- but only outside a section.

    `{{#artist_type}}` is different in kind: an absent key makes that row
    not render, which is the point of sectioning it, and is what an act
    that never answered should get. So the rule is per shape: a BARE
    `{{x}}` must be supplied; a `{{#x}}`-guarded one may be missing.
    """
    import re
    from backend.email_templates import TEMPLATES
    from backend.services import venue_pitch as vp
    a = artists[0]
    row = mk(db, a["user"])
    p, _sent = _pitch(db, a, row["id"])
    v = vp.reply_vars(db, p, "yes", "a note")
    for key in ("showcase_pitch_reply_yes", "showcase_pitch_reply_no"):
        t = TEMPLATES[key]
        text_ = t["body"] + t["subject"]
        named = set(re.findall(r"\{\{#?/?(\w+)\}\}", text_))
        optional = set(re.findall(r"\{\{#(\w+)\}\}", text_))
        missing = sorted((named - optional) - set(v))
        assert not missing, (key, missing)
    assert v["artist_name"] == a["name"]
    assert v["venue_name"] == "The Room"
    assert v["yes_count"] == "2"


def test_the_reply_names_the_act_type_when_the_act_has_answered(db, artists):
    """The owner's rule, 2026-11-15: *"just make sure all emails contain
    artist type and lineup for gig"*. A showcase has no `gigs` row, so
    these come off the ACT -- and the absence above has to be a genuine
    "not answered", not a lookup that never works.
    """
    from backend.services import venue_pitch as vp
    a = artists[0]
    db.execute(text("UPDATE artists SET artist_type = 'Live Band', "
                    "band_formats = 'Trio,Full Band', "
                    "repertoire = 'Covers,Originals' WHERE id = :i"),
               {"i": a["artist_id"]})
    db.commit()
    row = mk(db, a["user"])
    p, _sent = _pitch(db, a, row["id"])
    v = vp.reply_vars(db, p, "yes")
    assert v["artist_type"] == "Live Band"
    assert v["band_formats"] == "Trio,Full Band"
    # Repertoire travels with Lineup: a `{{#band_formats}}` row obliges a
    # `{{#repertoire}}` one, and a cover band whose email says "Trio"
    # without saying "Covers" has told the reader the less useful half.
    assert v["repertoire"] == "Covers,Originals"
    # And an act that has not answered leaves the rows out entirely,
    # rather than mailing an empty label.
    db.execute(text("UPDATE artists SET artist_type = NULL, "
                    "band_formats = '', repertoire = NULL WHERE id = :i"),
               {"i": a["artist_id"]})
    db.commit()
    v2 = vp.reply_vars(db, p, "yes")
    for k in ("artist_type", "band_formats", "repertoire"):
        assert k not in v2, (k, v2)


def test_the_notifier_picks_the_template_from_the_answer(db, artists, monkeypatch):
    """Two keys, and sending the wrong one tells the artist the opposite
    of what the room said."""
    from backend.services import venue_pitch as vp
    a = artists[0]
    row = mk(db, a["user"])
    p, _sent = _pitch(db, a, row["id"])
    used = []

    class FakeES:
        def __init__(self, _db):
            pass

        def send_notification_email(self, email, uid, key, variables,
                                    **kw):
            used.append((key, email, variables.get("note", "")))
            return True

    import backend.email_service as es
    monkeypatch.setattr(es, "EmailService", FakeES)
    assert vp.notify_artist_of_reply(db, p, "yes") is True
    assert vp.notify_artist_of_reply(db, p, "no", "sorry") is True
    assert [u[0] for u in used] == ["showcase_pitch_reply_yes",
                                    "showcase_pitch_reply_no"]
    assert used[1][2] == "sorry"


def test_the_reply_page_exists_and_asks_the_server(db):
    """The pitch email now links it, so a missing page is a dead button in
    front of the one person the artist most wants to reach."""
    page = (Path(__file__).resolve().parent.parent / "app"
            / "showcase-reply.html").read_text()
    assert "/api/public/showcase-pitch/" in page
    # It READS the intent out of the link rather than deciding for them.
    assert 'params.get("r")' in page
    # Both screens exist, and each offers the other answer -- a booker who
    # clicked the wrong button in the email has nowhere else to go.
    assert "renderYes" in page and "renderNo" in page
    # Each screen by its OWN label, not a count: `>= 2` passed with one of
    # the three deleted, which is how a mutant survived this file.
    for screen, label in (("yes", "Actually, Not This Time"),
                          ("no", "Wait &mdash; yes"),
                          ("answered", "Change my answer")):
        assert label in page, (
            "the %s screen no longer offers the other answer" % screen)
    # And a link with no intent still asks, rather than assuming one.
    assert "renderAsk" in page
    # Answering is a POST: a link scanner prefetching the email's GET must
    # not be able to answer for the venue.
    assert 'method: "POST"' in page
    assert "noindex" in page


def test_the_same_answer_twice_does_not_mail_twice(db, artists, monkeypatch):
    """A booker who taps YES, loses the page and taps YES again from the
    email has told the artist nothing new -- and the rate limit would
    allow twenty of those an hour."""
    from backend.routes import showcases as sc
    from backend.services import venue_pitch as vp
    a = artists[0]
    row = mk(db, a["user"])
    p, _sent = _pitch(db, a, row["id"])
    calls = []
    monkeypatch.setattr(vp, "notify_artist_of_reply",
                        lambda db, pitch, reply, note="": calls.append(reply) or True)
    for _ in range(3):
        out = sc.public_pitch_reply(token=p["reply_token"], request=None,
                                    payload={"reply": "yes"}, db=db)
    assert calls == ["yes"], calls
    # Still idempotent for the page: the answer and the response stand.
    assert out["already"] == "yes"
    stamped = db.execute(text("SELECT replied_at FROM showcase_venue_pitches "
                              "WHERE id = :i"), {"i": p["id"]}).scalar()
    assert stamped, "the repeat click left the row unstamped"


def test_a_changed_mind_does_mail_again(db, artists, monkeypatch):
    """The misclick this endpoint exists to allow is news."""
    from backend.routes import showcases as sc
    from backend.services import venue_pitch as vp
    a = artists[0]
    row = mk(db, a["user"])
    p, _sent = _pitch(db, a, row["id"])
    calls = []
    monkeypatch.setattr(vp, "notify_artist_of_reply",
                        lambda db, pitch, reply, note="": calls.append(reply) or True)
    sc.public_pitch_reply(token=p["reply_token"], request=None,
                          payload={"reply": "no"}, db=db)
    sc.public_pitch_reply(token=p["reply_token"], request=None,
                          payload={"reply": "yes"}, db=db)
    assert calls == ["no", "yes"], calls


def test_a_second_thought_in_the_note_is_news_too(db, artists, monkeypatch):
    """Same answer, different words -- that is the venue talking, and the
    artist has not seen it."""
    from backend.routes import showcases as sc
    from backend.services import venue_pitch as vp
    a = artists[0]
    row = mk(db, a["user"])
    p, _sent = _pitch(db, a, row["id"])
    notes = []
    monkeypatch.setattr(vp, "notify_artist_of_reply",
                        lambda db, pitch, reply, note="": notes.append(note) or True)
    sc.public_pitch_reply(token=p["reply_token"], request=None,
                          payload={"reply": "no", "note": "Not this month."}, db=db)
    sc.public_pitch_reply(token=p["reply_token"], request=None,
                          payload={"reply": "no",
                                   "note": "Not this month, but try March."}, db=db)
    assert notes == ["Not this month.", "Not this month, but try March."], notes


def test_email_my_list_can_add_people_without_leaving():
    """Drives the real showcase-actions.js in jsdom.

    The rule that matters is invisible to a grep: a pasted address counts
    as CHOSEN. Its ids are not in the picker that was drawn a minute ago,
    so without ticking them, typing somebody in saves them to the list and
    then leaves them out of the send -- which looks like it worked. The
    creation flow learned this the hard way; this is the send dialog
    learning it once.
    """
    if not shutil.which("node"):
        pytest.skip("node not available")
    script = os.path.join(ROOT_DIR, "tests", "js",
                          "email_my_list_can_add_people.js")
    res = subprocess.run(["node", script], capture_output=True, text=True,
                         timeout=120, cwd=ROOT_DIR)
    assert res.returncode == 0, res.stdout + res.stderr
    for needed in ("an add control exists",
                   "it posted to the contacts API",
                   "the pasted people are ticked",
                   "the send carries them",
                   "the old tick survives and the new ones join it",
                   "and the send names nobody, so the server mails whoever is mailable",
                   "the message survives the redraw",
                   "it reports the server message"):
        assert needed in res.stdout, (
            "the suite no longer covers %r:\n%s" % (needed, res.stdout))
    assert "ALL PASS" in res.stdout, res.stdout


# ── a venue's YES becomes a real night ───────────────────────────────────
#
# 2026-11-24, the owner: *"If the Venue is existing on gigsfill, easy,
# link it up, create the gig on their calendar automatically, link the
# artist to it, etc, close the loop"* -- and, for a venue that is not:
# *"Probably full sign up, because we can't allow a booked gig with the
# venue not fully signed up with payment setup, etc."*
#
# It is an OFFER, not a booking. The night is agreed; the PAY is not --
# the pitch email carries no figure and the venue types it here for the
# first time, so the act has to accept it. That is the owner's own
# precedent from Send Offers.


def _ready_venue(db, email=None, live=1, card=True, tax=True):
    """A venue that can be offered a night, or one missing a prerequisite."""
    email = email or ("booker-%s@theroom.example" % uuid.uuid4().hex[:8])
    db.execute(text("INSERT INTO users (first_name, email, password) "
                    "VALUES ('V', :e, 'x')"), {"e": email})
    uid = db.execute(text("SELECT id FROM users ORDER BY id DESC LIMIT 1")).scalar()
    db.execute(text("INSERT INTO venues (user_id, venue_name, city, state, "
                    "booking_mode, is_live) "
                    "VALUES (:u, 'The Room', 'Shawnee', 'KS', 'venue_books', :l)"),
               {"u": uid, "l": live})
    vid = db.execute(text("SELECT id FROM venues ORDER BY id DESC LIMIT 1")).scalar()
    if card:
        db.execute(text("""INSERT INTO entity_payment_settings
                             (entity_type, entity_id, stripe_payment_method_id)
                           VALUES ('venue', :v, 'pm_test_123')"""), {"v": vid})
    if tax:
        db.execute(text("INSERT INTO venue_tax_settings (venue_id, require_w9) "
                        "VALUES (:v, 0)"), {"v": vid})
    db.commit()
    return vid, email, FakeUser(uid)


def _said_yes(db, artist, vid, email, date="2027-02-22", act_type="Live Band"):
    """A pitch to that venue's address, answered yes.

    The act is given an `artist_type` because `_artist_matches_slot`
    needs one on BOTH sides -- an act that has never said what kind of
    act it is cannot be offered a slot anywhere in the product, which is
    its own test below.
    """
    from backend.routes import showcases as sc
    if act_type is not None:
        db.execute(text("UPDATE artists SET artist_type = :t WHERE id = :i"),
                   {"t": act_type, "i": artist["artist_id"]})
        db.commit()
    row = mk(db, artist["user"], target_date=date,
             start_time="19:00", end_time="22:00")
    p, _sent = _pitch(db, artist, row["id"], email=email)
    db.execute(text("UPDATE showcase_venue_pitches SET reply = 'yes', "
                    "replied_at = CURRENT_TIMESTAMP WHERE id = :i"),
               {"i": p["id"]})
    db.commit()
    return row, dict(db.execute(text(
        "SELECT * FROM showcase_venue_pitches WHERE id = :i"),
        {"i": p["id"]}).mappings().first())


def test_the_three_prerequisites_are_reported_not_just_enforced(db, artists):
    """The owner named payment setup. There are three: a new venue is
    created `is_live = 0`, and the 11-24 gate refuses to mail an act about
    a hidden venue's night -- so a venue that did payments and tax and
    never flipped the switch would press Confirm and be told no by a gate
    three files away."""
    from backend.services import showcase_booking as sb
    vid, _e, _u = _ready_venue(db)
    keys = [r["key"] for r in sb.readiness(db, vid)]
    assert keys == ["payments", "tax_settings", "is_live"], keys
    assert all(r["done"] for r in sb.readiness(db, vid))
    # Each one says where to go and why it matters.
    for r in sb.readiness(db, vid):
        assert r["url"] and r["why"] and r["title"], r


def test_each_missing_prerequisite_is_named(db, artists):
    from backend.services import showcase_booking as sb
    for kwargs, missing in (({"card": False}, "payments"),
                            ({"tax": False}, "tax_settings"),
                            ({"live": 0}, "is_live")):
        vid, _e, _u = _ready_venue(db, **kwargs)
        bad = [r["key"] for r in sb.readiness(db, vid) if not r["done"]]
        assert bad == [missing], (kwargs, bad)


def test_the_proposal_is_the_night_the_act_asked_for(db, artists):
    from backend.services import showcase_booking as sb
    a = artists[0]
    vid, email, _u = _ready_venue(db)
    db.execute(text("UPDATE artists SET artist_type = 'Live Band', "
                    "band_formats = 'Trio' WHERE id = :i"), {"i": a["artist_id"]})
    db.commit()
    _row, p = _said_yes(db, a, vid, email)
    out = sb.proposal(db, vid, p["reply_token"])
    assert out["artist_name"] == a["name"]
    assert out["date"] == "2027-02-22"
    assert out["start_time"] == "19:00" and out["end_time"] == "22:00"
    assert out["all_ready"] is True
    assert out["lineup"]["artist_type"] == "Live Band"
    assert out["gig_id"] is None
    # Pay is deliberately absent: the pitch email never carried one.
    assert "pay" not in out


def test_confirm_creates_the_night_and_offers_it(db, artists, monkeypatch):
    from backend.services import showcase_booking as sb
    from backend.services import venue_lineup as vl
    a = artists[0]
    vid, email, vuser = _ready_venue(db)
    row, p = _said_yes(db, a, vid, email)

    offered = {}
    monkeypatch.setattr(vl, "invite_to_slot",
                        lambda db, venue_id, gig_id, artist_id, slot_id:
                        offered.update(venue=venue_id, gig=gig_id,
                                       artist=artist_id, slot=slot_id) or True)
    out = sb.confirm(db, vid, p["reply_token"], vuser, pay=350)
    assert out["ok"] is True and out["gig_id"]

    gig = db.execute(text("SELECT * FROM gigs WHERE id = :g"),
                     {"g": out["gig_id"]}).mappings().first()
    assert gig["venue_id"] == vid
    assert str(gig["date"])[:10] == "2027-02-22"
    assert int(gig["is_draft"] or 0) == 0, "a draft cannot be offered to anyone"

    slot = db.execute(text("SELECT * FROM gig_slots WHERE gig_id = :g"),
                      {"g": out["gig_id"]}).mappings().first()
    assert float(slot["pay"]) == 350.0

    # The act is OFFERED it, not booked onto it: the pay is new
    # information and they have to accept it.
    assert slot["artist_id"] in (None, 0, ""), (
        "the act was booked without ever seeing the pay")
    assert offered["artist"] == a["artist_id"]
    assert offered["gig"] == out["gig_id"]
    assert offered["slot"] == slot["id"]


def test_confirm_approves_the_act_on_the_roster(db, artists, monkeypatch):
    """`invite_to_slot` is scoped to the approved roster on purpose. An
    act that pitched a cold room is not on it -- and clicking YES on their
    pitch IS the approval."""
    from backend.services import showcase_booking as sb
    from backend.services import venue_lineup as vl
    a = artists[0]
    vid, email, vuser = _ready_venue(db)
    _row, p = _said_yes(db, a, vid, email)
    monkeypatch.setattr(vl, "invite_to_slot", lambda *_a, **_k: True)
    sb.confirm(db, vid, p["reply_token"], vuser, pay=200)
    st = db.execute(text("SELECT status FROM preferred_artists "
                         " WHERE venue_id = :v AND artist_id = :a"),
                    {"v": vid, "a": a["artist_id"]}).scalar()
    assert st == "approved", st


def test_a_pending_roster_row_is_upgraded_not_duplicated(db, artists, monkeypatch):
    """UNIQUE(venue_id, artist_id) would turn a second INSERT into a 500."""
    from backend.services import showcase_booking as sb
    from backend.services import venue_lineup as vl
    a = artists[0]
    vid, email, vuser = _ready_venue(db)
    db.execute(text("INSERT INTO preferred_artists (venue_id, artist_id, status) "
                    "VALUES (:v, :a, 'pending')"),
               {"v": vid, "a": a["artist_id"]})
    db.commit()
    _row, p = _said_yes(db, a, vid, email)
    monkeypatch.setattr(vl, "invite_to_slot", lambda *_a, **_k: True)
    sb.confirm(db, vid, p["reply_token"], vuser, pay=200)
    rows = db.execute(text("SELECT status FROM preferred_artists "
                           " WHERE venue_id = :v AND artist_id = :a"),
                      {"v": vid, "a": a["artist_id"]}).fetchall()
    assert len(rows) == 1 and rows[0][0] == "approved", rows


def test_the_night_does_not_solicit_the_rest_of_the_roster(db, artists,
                                                           monkeypatch):
    """At an `artist_books` venue, posting it normally emails the whole
    roster -- and a regular could book it out from under the act who
    brought the venue in."""
    from backend.routes import gigs as gigs_routes
    from backend.services import showcase_booking as sb
    from backend.services import venue_lineup as vl
    a = artists[0]
    vid, email, vuser = _ready_venue(db)
    db.execute(text("UPDATE venues SET booking_mode = 'artist_books' "
                    "WHERE id = :v"), {"v": vid})
    db.commit()
    _row, p = _said_yes(db, a, vid, email)
    blasts = []
    monkeypatch.setattr(gigs_routes, "fire_catchup_blasts",
                        lambda gid, vid_: blasts.append((gid, vid_)))
    monkeypatch.setattr(vl, "invite_to_slot", lambda *_a, **_k: True)
    sb.confirm(db, vid, p["reply_token"], vuser, pay=250)
    assert blasts == [], blasts


def test_the_showcase_is_linked_to_the_real_night(db, artists, monkeypatch):
    """`artist_showcases.gig_id` and `venue_id` have existed since the
    table did and nothing filled them -- a showcase never became a
    GigsFill gig until now. This is what lets "We Got A Venue" announce
    something real."""
    from backend.services import showcase_booking as sb
    from backend.services import venue_lineup as vl
    a = artists[0]
    vid, email, vuser = _ready_venue(db)
    row, p = _said_yes(db, a, vid, email)
    monkeypatch.setattr(vl, "invite_to_slot", lambda *_a, **_k: True)
    out = sb.confirm(db, vid, p["reply_token"], vuser, pay=300)
    sc_row = db.execute(text("SELECT gig_id, venue_id, venue_name "
                             "FROM artist_showcases WHERE id = :i"),
                        {"i": row["id"]}).mappings().first()
    assert sc_row["gig_id"] == out["gig_id"]
    assert sc_row["venue_id"] == vid
    assert sc_row["venue_name"] == "The Room"


def test_a_blank_pay_is_refused_because_zero_means_charity(db, artists):
    """`create_gig` defaults a slot's pay to 0, and 0 is not "unset":
    NULL is TBD, 0 is a benefit night, a figure is a figure."""
    from backend.services import showcase_booking as sb
    a = artists[0]
    vid, email, vuser = _ready_venue(db)
    _row, p = _said_yes(db, a, vid, email)
    # The MESSAGE, not just the status. Without the blank check,
    # `float("")` raises and the next guard still answers 400 -- but with
    # "That pay figure is not a number", which for an empty field tells
    # the venue nothing about what to do. A mutant survived on exactly
    # that difference.
    for blank in (None, "", "   "):
        with pytest.raises(sb.ConfirmRefused) as e:
            sb.confirm(db, vid, p["reply_token"], vuser, pay=blank)
        assert e.value.status == 400, (blank, e.value.status)
        assert "pays" in e.value.message, (blank, e.value.message)
        assert "0" in e.value.message, (
            "it does not say an unpaid night is allowed: %r" % e.value.message)
    with pytest.raises(sb.ConfirmRefused) as e:
        sb.confirm(db, vid, p["reply_token"], vuser, pay="lots")
    assert e.value.status == 400
    assert "not a number" in e.value.message, e.value.message
    with pytest.raises(sb.ConfirmRefused):
        sb.confirm(db, vid, p["reply_token"], vuser, pay=-5)
    # Nothing was created by any of those.
    assert db.execute(text("SELECT COUNT(*) FROM gigs WHERE venue_id = :v"),
                      {"v": vid}).scalar() == 0


def test_an_explicit_zero_is_allowed(db, artists, monkeypatch):
    """A benefit night is real. It just has to be typed."""
    from backend.services import showcase_booking as sb
    from backend.services import venue_lineup as vl
    a = artists[0]
    vid, email, vuser = _ready_venue(db)
    _row, p = _said_yes(db, a, vid, email)
    monkeypatch.setattr(vl, "invite_to_slot", lambda *_a, **_k: True)
    out = sb.confirm(db, vid, p["reply_token"], vuser, pay=0)
    assert out["ok"] is True


def test_a_venue_that_is_not_ready_cannot_offer_anything(db, artists):
    from backend.services import showcase_booking as sb
    a = artists[0]
    for kwargs, word in (({"card": False}, "Payments"),
                         ({"tax": False}, "Tax"),
                         ({"live": 0}, "live")):
        vid, email, vuser = _ready_venue(db, **kwargs)
        _row, p = _said_yes(db, a, vid, email)
        with pytest.raises(sb.ConfirmRefused) as e:
            sb.confirm(db, vid, p["reply_token"], vuser, pay=100)
        assert e.value.status == 409
        assert word.lower() in e.value.message.lower(), (word, e.value.message)
        assert db.execute(text("SELECT COUNT(*) FROM gigs WHERE venue_id = :v"),
                          {"v": vid}).scalar() == 0, (
            "a night was created for a venue that cannot offer it")


def test_a_pitch_that_was_not_accepted_cannot_be_confirmed(db, artists):
    from backend.services import showcase_booking as sb
    a = artists[0]
    vid, email, vuser = _ready_venue(db)
    row = mk(db, a["user"])
    p, _sent = _pitch(db, a, row["id"], email=email)
    with pytest.raises(sb.ConfirmRefused) as e:
        sb.confirm(db, vid, p["reply_token"], vuser, pay=100)
    assert e.value.status == 409
    assert "not been accepted" in e.value.message


def test_confirming_twice_does_not_make_two_nights(db, artists, monkeypatch):
    from backend.services import showcase_booking as sb
    from backend.services import venue_lineup as vl
    a = artists[0]
    vid, email, vuser = _ready_venue(db)
    _row, p = _said_yes(db, a, vid, email)
    monkeypatch.setattr(vl, "invite_to_slot", lambda *_a, **_k: True)
    sb.confirm(db, vid, p["reply_token"], vuser, pay=100)
    with pytest.raises(sb.ConfirmRefused) as e:
        sb.confirm(db, vid, p["reply_token"], vuser, pay=100)
    assert e.value.status == 409
    assert "already on your calendar" in e.value.message
    assert db.execute(text("SELECT COUNT(*) FROM gigs WHERE venue_id = :v"),
                      {"v": vid}).scalar() == 1


def test_an_offer_that_fails_does_not_invite_a_second_night(db, artists,
                                                            monkeypatch):
    """The night exists and only the offer failed. Saying "try again"
    would put a second night on the calendar."""
    from backend.services import showcase_booking as sb
    from backend.services import venue_lineup as vl
    a = artists[0]
    vid, email, vuser = _ready_venue(db)
    row, p = _said_yes(db, a, vid, email)

    def boom(*_a, **_k):
        raise RuntimeError("transport down")
    monkeypatch.setattr(vl, "invite_to_slot", boom)
    with pytest.raises(sb.ConfirmRefused) as e:
        sb.confirm(db, vid, p["reply_token"], vuser, pay=100)
    assert e.value.status == 409
    assert "Offer Slot" in e.value.message, e.value.message
    # The night is there, and the showcase points at it, so the venue is
    # not told to create it again.
    assert db.execute(text("SELECT COUNT(*) FROM gigs WHERE venue_id = :v"),
                      {"v": vid}).scalar() == 1
    assert db.execute(text("SELECT gig_id FROM artist_showcases WHERE id = :i"),
                      {"i": row["id"]}).scalar() is not None


def test_a_cancelled_showcase_cannot_be_confirmed(db, artists):
    from backend.services import showcase_booking as sb
    a = artists[0]
    vid, email, vuser = _ready_venue(db)
    row, p = _said_yes(db, a, vid, email)
    db.execute(text("UPDATE artist_showcases SET status = 'cancelled' "
                    "WHERE id = :i"), {"i": row["id"]})
    db.commit()
    with pytest.raises(sb.ConfirmRefused) as e:
        sb.confirm(db, vid, p["reply_token"], vuser, pay=100)
    assert e.value.status == 409


def test_an_unknown_token_cannot_create_anything(db, artists):
    from backend.services import showcase_booking as sb
    vid, _e, vuser = _ready_venue(db)
    for bad in ("", "nope", "x" * 90):
        with pytest.raises(sb.ConfirmRefused) as e:
            sb.confirm(db, vid, bad, vuser, pay=100)
        assert e.value.status == 404, bad


def test_the_pitch_confirm_dialog_gates_on_readiness_and_pay():
    """Drives the real `?pitch=` block from venue-create-gigs-init.js.

    Both rules are invisible to a grep: Confirm is unpressable until the
    three prerequisites are met (the third, being LIVE, is the one that
    would otherwise fail against a gate three files away AFTER the venue
    typed a figure), and a blank pay never reaches the server, because
    `create_gig` would turn it into 0 -- a charity night, not "unset".
    """
    if not shutil.which("node"):
        pytest.skip("node not available")
    script = os.path.join(ROOT_DIR, "tests", "js", "the_pitch_confirm_dialog.js")
    res = subprocess.run(["node", script], capture_output=True, text=True,
                         timeout=120, cwd=ROOT_DIR)
    assert res.returncode == 0, res.stdout + res.stderr
    for needed in ("with both, it asks the server once",
                   "it is empty, because the act has never seen a figure",
                   "it says the act accepts, not that it is booked",
                   "nothing was posted",
                   "an explicit 0 is sent",
                   "the pay field is disabled",
                   "and it cannot be pressed",
                   "it says so",
                   "a refused confirm surfaces the real reason",
                   "a refresh cannot re-open it",
                   # the signup carry-through, and that it is validated
                   "the token is validated before use",
                   "an injected query is refused",
                   "it is only appended to a venue dashboard",
                   "an artist dashboard is left alone",
                   # the sign-in path (2026-11-24)
                   "no venue_id: it asks what venues this account has",
                   "it REDIRECTS to the working URL",
                   "and does NOT redirect anywhere",
                   "it does not ask for the night on the broken URL",
                   "and draws no dialog on the wiped page",
                   "two venues: it never guesses which",
                   "no venue at all: it says so rather than failing silently",
                   # the terms carried over from the reply page
                   "the pay is filled in",
                   "an agreed 0 comes up as 0, not blank",
                   "with nothing agreed it is still empty"):
        assert needed in res.stdout, (
            "the suite no longer covers %r:\n%s" % (needed, res.stdout))
    assert "ALL PASS" in res.stdout, res.stdout


def test_confirm_really_sets_the_hold_that_locks_other_artists_out(db, artists,
                                                                   monkeypatch):
    """The whole composition, with the REAL `invite_to_slot`.

    Every other confirm test stubs the offer, which means none of them
    proves the thing that actually protects the act who brought the venue
    in. `book_slot` refuses any other artist with WAITLIST_LOCKED while
    `gigs.hold_status` is active -- so the night being published with no
    blast is only safe if confirm genuinely leaves a hold behind. That is
    a composition of two services and is exactly what a stub hides.

    Only the transport is replaced, the way tests/test_venue_lineup.py
    does it.
    """
    import backend.services.gig_hold as gh
    from backend.services import showcase_booking as sb
    sent = []
    monkeypatch.setattr(gh, "_send_hold_offer_email",
                        lambda db, **k: sent.append(k))

    a = artists[0]
    vid, email, vuser = _ready_venue(db)
    _row, p = _said_yes(db, a, vid, email)
    out = sb.confirm(db, vid, p["reply_token"], vuser, pay=400)

    # The act was emailed an offer, once.
    assert len(sent) == 1, sent
    assert sent[0]["artist_id"] == a["artist_id"]
    assert sent[0]["gig_id"] == out["gig_id"]
    assert sent[0]["is_reminder"] is False

    # The hold is what makes `book_slot` refuse everybody else.
    gig = db.execute(text("SELECT hold_status FROM gigs WHERE id = :g"),
                     {"g": out["gig_id"]}).mappings().first()
    assert gig["hold_status"] == "active", dict(gig)

    # It is an ordinary hold row, owned by the existing machinery.
    row = db.execute(text("SELECT source, finalized_at, offer_token, "
                          "picked_slot_id FROM gig_waitlist "
                          " WHERE gig_id = :g AND artist_id = :a"),
                     {"g": out["gig_id"], "a": a["artist_id"]}).mappings().first()
    assert row and row["source"] == "hold"
    assert row["finalized_at"] and row["offer_token"]
    assert row["picked_slot_id"] == out["slot_id"]

    # And still nothing is booked: the act has not accepted the pay.
    slot = db.execute(text("SELECT status, artist_id FROM gig_slots WHERE id = :s"),
                      {"s": out["slot_id"]}).mappings().first()
    assert slot["status"] == "open" and slot["artist_id"] is None, dict(slot)


def test_an_act_with_no_type_is_refused_before_a_night_is_created(db, artists):
    """`gig_hold._artist_matches_slot` needs an `artist_type` on BOTH
    sides, so an act that never said what kind of act it is cannot be
    offered a slot anywhere -- and this path cannot answer that for them.

    Found by running the real `invite_to_slot` instead of a stub: the
    night was created and the offer then refused, leaving a stray gig on
    the venue's calendar. The check is before the write now.
    """
    from backend.services import showcase_booking as sb
    a = artists[0]
    vid, email, vuser = _ready_venue(db)
    _row, p = _said_yes(db, a, vid, email, act_type=None)
    db.execute(text("UPDATE artists SET artist_type = NULL WHERE id = :i"),
               {"i": a["artist_id"]})
    db.commit()
    with pytest.raises(sb.ConfirmRefused) as e:
        sb.confirm(db, vid, p["reply_token"], vuser, pay=300)
    assert e.value.status == 409
    assert "what kind of act" in e.value.message, e.value.message
    assert a["name"] in e.value.message, e.value.message
    # Nothing was created, and the act was not quietly put on the roster.
    assert db.execute(text("SELECT COUNT(*) FROM gigs WHERE venue_id = :v"),
                      {"v": vid}).scalar() == 0, (
        "a night was left on the calendar for an act that cannot be offered it")
    assert db.execute(text("SELECT COUNT(*) FROM preferred_artists "
                           " WHERE venue_id = :v"), {"v": vid}).scalar() == 0


def test_a_broken_match_lookup_refuses_rather_than_guessing(db, artists,
                                                            monkeypatch):
    """This check falls CLOSED, unlike the visibility gates.

    A gate that hides things falls open because a lookup failure must not
    silence the platform. This one is the other way round: failing open
    creates a night on a venue's calendar that cannot then be offered to
    anybody -- the exact outcome it exists to prevent. Nothing is lost by
    refusing, because the pitch link keeps working.
    """
    import backend.services.gig_hold as gh
    from backend.services import showcase_booking as sb
    a = artists[0]
    vid, email, vuser = _ready_venue(db)
    _row, p = _said_yes(db, a, vid, email)

    def boom(*_a, **_k):
        raise RuntimeError("matcher exploded")
    monkeypatch.setattr(gh, "_artist_matches_slot", boom)

    with pytest.raises(sb.ConfirmRefused) as e:
        sb.confirm(db, vid, p["reply_token"], vuser, pay=250)
    assert e.value.status == 409
    assert db.execute(text("SELECT COUNT(*) FROM gigs WHERE venue_id = :v"),
                      {"v": vid}).scalar() == 0, (
        "a night was created although the match could not be established")


# ── an empty list opens the door, it does not bar it ─────────────────────
#
# 2026-11-24, the owner, testing the act with no contacts: *"clicking
# Email My List, popup shows Not Right Now / Nobody to send to. Add
# contacts, or everyone on your list has unsubscribed ... should show the
# email section we already have from showcase, where can this fan email
# list be curated?"*
#
# `check_allowed` was never wrong: a send to nobody must not go. What was
# wrong is where that answer was GIVEN. `blast-preview` returned it as
# `blocked`, the dialog refused every `blocked` the same way, and so an
# act with nobody on its list -- which is every act, before its first
# send -- was shown a refusal telling it to add contacts, with the paste
# box that adds them sitting behind the refusal.
#
# The fix is one new field, and the reason it belongs on the SERVER is
# drift: the frontend could have re-derived "is this the empty-list one?"
# from `recipients == 0`, which is a second copy of a branch that lives in
# `check_allowed`. `blocked_fixable` compares the message to the constant
# that produced it instead.

def test_an_empty_list_is_a_block_the_dialog_can_clear(db, artists):
    from backend.routes import showcases as sc
    from backend.services import artist_blast as ab
    a = artists[0]
    row = mk(db, a["user"])
    pre = sc.blast_preview(showcase_id=row["id"], user=a["user"], db=db)
    assert pre["recipients"] == 0
    assert pre["blocked"] == ab.EMPTY_LIST
    assert pre["blocked_fixable"] is True


def test_a_list_where_everyone_opted_out_is_also_clearable(db, artists):
    """Not an empty list -- a list of people who said no. Same remedy
    (add somebody), so the dialog opens the same way; `total_contacts` is
    what lets it say the true thing rather than "nobody yet"."""
    from backend.routes import showcases as sc
    from backend.services import artist_blast as ab
    a = artists[0]
    row = mk(db, a["user"])
    sc.add_contacts(request=None,
                    payload={"contacts": "jo@example.com, sam@example.com"},
                    user=a["user"], db=db)
    db.execute(text("UPDATE artist_contacts SET unsubscribed_at = "
                    "CURRENT_TIMESTAMP WHERE artist_id = :a"),
               {"a": a["artist_id"]})
    db.commit()
    pre = sc.blast_preview(showcase_id=row["id"], user=a["user"], db=db)
    assert pre["recipients"] == 0
    assert pre["total_contacts"] == 2
    assert pre["blocked"] == ab.EMPTY_LIST
    assert pre["blocked_fixable"] is True


def test_a_rate_limit_is_not_a_block_the_dialog_can_clear(db, artists,
                                                          monkeypatch):
    """Nothing typed in the dialog makes the clock run faster, so this one
    still has to stop at the door. The point of the test is that
    `blocked_fixable` is False while `blocked` is set -- the pair the
    frontend branches on."""
    from backend.routes import showcases as sc
    from backend.services import artist_blast as ab
    from backend.utils import utcnow_naive
    a = artists[0]
    row = mk(db, a["user"])
    sc.add_contacts(request=None, payload={"contacts": "jo@example.com"},
                    user=a["user"], db=db)
    monkeypatch.setattr(ab, "last_blast_at",
                        lambda *x: utcnow_naive().strftime("%Y-%m-%d %H:%M:%S"))
    pre = sc.blast_preview(showcase_id=row["id"], user=a["user"], db=db)
    assert pre["recipients"] == 1
    assert pre["blocked"], "a send a moment ago should still be blocked"
    assert "moment ago" in pre["blocked"], pre["blocked"]
    assert pre["blocked_fixable"] is False


def test_a_daily_limit_is_not_clearable_either(db, artists, monkeypatch):
    from backend.routes import showcases as sc
    from backend.services import artist_blast as ab
    a = artists[0]
    row = mk(db, a["user"])
    sc.add_contacts(request=None, payload={"contacts": "jo@example.com"},
                    user=a["user"], db=db)
    monkeypatch.setattr(ab, "last_blast_at", lambda *x: None)
    monkeypatch.setattr(ab, "sent_today", lambda *x: ab.MAX_PER_DAY)
    pre = sc.blast_preview(showcase_id=row["id"], user=a["user"], db=db)
    assert pre["blocked"], pre["blocked"]
    assert pre["blocked_fixable"] is False


def test_a_list_that_can_be_emailed_is_not_blocked_at_all(db, artists,
                                                          monkeypatch):
    """The positive control: the ordinary case must report neither."""
    from backend.routes import showcases as sc
    from backend.services import artist_blast as ab
    a = artists[0]
    row = mk(db, a["user"])
    sc.add_contacts(request=None, payload={"contacts": "jo@example.com"},
                    user=a["user"], db=db)
    monkeypatch.setattr(ab, "last_blast_at", lambda *x: None)
    pre = sc.blast_preview(showcase_id=row["id"], user=a["user"], db=db)
    assert pre["recipients"] == 1
    assert pre["blocked"] is None
    assert pre["blocked_fixable"] is False


def test_the_send_itself_still_refuses_an_empty_list(db, artists, outbox):
    """The gate that matters did not move. Opening the dialog is not
    permission to send: `send_blast` is where a send to nobody is refused,
    and it still refuses."""
    from backend.services import artist_blast as ab
    a = artists[0]
    row = mk(db, a["user"])
    with pytest.raises(ValueError, match="Nobody to send to"):
        ab.send_blast(db, a["artist_id"], row["id"], message="Come?",
                      sender=outbox)
    assert outbox.sent == []


def test_an_empty_list_opens_the_door_in_the_browser():
    """Drives the real showcase-actions.js in jsdom.

    The server half above is two booleans; what the owner actually hit is
    a dialog that would not open, and that only exists in the browser.
    `tests/js/an_empty_list_opens_the_door.js` holds that half -- and the
    pointer to where the list is curated, which must not be offered to an
    artist already standing on the page it points at.
    """
    if not shutil.which("node"):
        pytest.skip("node not available")
    script = os.path.join(ROOT_DIR, "tests", "js",
                          "an_empty_list_opens_the_door.js")
    res = subprocess.run(["node", script], capture_output=True, text=True,
                         timeout=120, cwd=ROOT_DIR)
    assert res.returncode == 0, res.stdout + res.stderr
    for needed in ("the dialog opened",
                   "and it is already open, not collapsed",
                   "it names My Email List",
                   "and links to that panel",
                   "but offers no link to the page already open",
                   "it does not claim the list is empty",
                   "the send button is disabled",
                   "the send button comes back to life",
                   "the stale claim is gone",
                   "it named nobody, so the server mails whoever is mailable",
                   "and no dialog opened",
                   "no empty-list notice"):
        assert needed in res.stdout, (
            "the suite no longer covers %r:\n%s" % (needed, res.stdout))
    assert "ALL PASS" in res.stdout, res.stdout


# ── each act has its own list, and the caller says which ─────────────────
#
# 2026-11-24, the owner: *"looking at Test Artist New, click Show
# Showcases, takes me to showcases page. but im seeing Fridays Past
# showcases."*
#
# Not a date bug. `Fridays Past` is a DIFFERENT ACT on the same account.
# `/api/showcases` takes an `artist_id` and nothing passed one, so
# `_artist_for_user` fell back to its documented guess -- the account's
# lowest artist id -- and the page showed that act's showcases, that act's
# email list, and header links back to that act's calendar. Three artist
# profiles on user 1, so the guess was wrong two times in three. The
# server had been logging it all along:
#
#   WARNING [Showcase] user 1 has 3 artist profiles and the request named
#           none; acting as artist 1. Pass artist_id.
#
# The worse half was `add_contacts`, which did not even ACCEPT an
# artist_id. So an address pasted into the blast dialog of a showcase
# owned by the second act was filed under the FIRST act's list, the server
# answered "1 added", and the re-read -- scoped to the showcase's own
# artist -- found nothing. A write that lands somewhere else and reports
# success is the worst shape this can take.
#
# The tests below are mostly about the SECOND artist, because the first
# one passes either way: every assertion here would have held with the
# bug in place had it been written against `t["first"]`.

def test_a_pasted_address_lands_on_the_act_the_caller_names(
        db, two_artists_one_user):
    from backend.routes import showcases as sc
    from backend.services import artist_contacts as ac
    t = two_artists_one_user
    sc.add_contacts(request=None, payload={"contacts": "fan@example.com"},
                    artist_id=t["second"], user=t["user"], db=db)
    assert [c["email"] for c in ac.mailable_contacts(db, t["second"])] \
        == ["fan@example.com"]
    assert ac.mailable_contacts(db, t["first"]) == [], (
        "it was filed under the account's first act instead")


def test_the_artist_may_also_ride_in_the_body(db, two_artists_one_user):
    """The dialog posts JSON, so the id arrives in the body rather than the
    query string. Both are accepted; neither falls back to the guess."""
    from backend.routes import showcases as sc
    from backend.services import artist_contacts as ac
    t = two_artists_one_user
    sc.add_contacts(request=None,
                    payload={"contacts": "fan@example.com",
                             "artist_id": t["second"]},
                    user=t["user"], db=db)
    assert [c["email"] for c in ac.mailable_contacts(db, t["second"])] \
        == ["fan@example.com"]
    assert ac.mailable_contacts(db, t["first"]) == []


def test_the_blast_preview_names_the_showcases_own_act(db,
                                                       two_artists_one_user):
    """Where the dialog gets the answer from.

    `_owned_showcase` resolves the artist from the showcase row, which is
    the only authority that cannot be wrong, so the dialog scopes its own
    writes to this rather than letting /api/artist/contacts guess."""
    from backend.routes import showcases as sc
    t = two_artists_one_user
    gid = calgig(db, t["second"], date="2027-04-04")
    row = sc.create_showcase(
        payload={"city": "Ventura", "state": "CA", "target_date": "2027-04-04",
                 "external_gig_id": gid}, user=t["user"], db=db)
    pre = sc.blast_preview(showcase_id=row["id"], user=t["user"], db=db)
    assert pre["artist_id"] == t["second"], (
        "the preview named artist %s for a showcase owned by %s"
        % (pre["artist_id"], t["second"]))


def test_a_pasted_address_reaches_the_send_on_the_second_act(
        db, two_artists_one_user):
    """The whole claim, end to end, and the one that was false.

    Paste into the dialog of a showcase owned by the SECOND act, then ask
    the same question the dialog asks next -- "who would this send go
    to?". The pasted address has to be in that answer. Before this fix the
    paste succeeded, reported "1 added", and this list came back empty:
    every collaborator worked and the composition did not.
    """
    from backend.routes import showcases as sc
    t = two_artists_one_user
    gid = calgig(db, t["second"], date="2027-05-05")
    row = sc.create_showcase(
        payload={"city": "Ventura", "state": "CA", "target_date": "2027-05-05",
                 "external_gig_id": gid}, user=t["user"], db=db)
    pre = sc.blast_preview(showcase_id=row["id"], user=t["user"], db=db)
    assert pre["recipients"] == 0

    # Exactly what showcase-actions.js:wireAdd posts, artist and all.
    sc.add_contacts(request=None,
                    payload={"contacts": "fan@example.com"},
                    artist_id=pre["artist_id"], user=t["user"], db=db)

    again = sc.blast_preview(showcase_id=row["id"], user=t["user"], db=db)
    assert again["recipients"] == 1, (
        "the paste reported success and the send would have gone to nobody")
    assert [c["email"] for c in again["contacts"]] == ["fan@example.com"]
    assert again["blocked"] is None


def test_the_x_button_removes_from_the_act_it_was_shown_for(
        db, two_artists_one_user):
    """`delete_contact` is artist-scoped, so the wrong guess here deleted
    nothing rather than someone else's row -- it just made the x button do
    nothing at all on every act but the account's first."""
    from backend.routes import showcases as sc
    from backend.services import artist_contacts as ac
    t = two_artists_one_user
    sc.add_contacts(request=None, payload={"contacts": "fan@example.com"},
                    artist_id=t["second"], user=t["user"], db=db)
    cid = ac.mailable_contacts(db, t["second"])[0]["id"]
    sc.remove_contact(contact_id=cid, artist_id=t["second"],
                      user=t["user"], db=db)
    assert ac.mailable_contacts(db, t["second"]) == []


def test_the_list_itself_can_be_read_per_act(db, two_artists_one_user):
    """`get_contacts` already took the parameter; nothing passed it. Pinned
    so the page's own query string stays meaningful."""
    from backend.routes import showcases as sc
    t = two_artists_one_user
    sc.add_contacts(request=None, payload={"contacts": "a@example.com"},
                    artist_id=t["first"], user=t["user"], db=db)
    sc.add_contacts(request=None,
                    payload={"contacts": "b@example.com, c@example.com"},
                    artist_id=t["second"], user=t["user"], db=db)
    first = sc.get_contacts(artist_id=t["first"], user=t["user"], db=db)
    second = sc.get_contacts(artist_id=t["second"], user=t["user"], db=db)
    assert first["total"] == 1 and second["total"] == 2
    assert sorted(c["email"] for c in second["contacts"]) \
        == ["b@example.com", "c@example.com"]


def test_one_act_on_the_account_still_needs_no_id(db, artists):
    """The positive control, and the reason the fallback is a guess rather
    than an error: one act is the overwhelming case, and every page that
    sends no id must keep working."""
    from backend.routes import showcases as sc
    from backend.services import artist_contacts as ac
    a = artists[0]
    sc.add_contacts(request=None, payload={"contacts": "fan@example.com"},
                    user=a["user"], db=db)
    assert [c["email"] for c in ac.mailable_contacts(db, a["artist_id"])] \
        == ["fan@example.com"]


def test_another_accounts_artist_is_still_refused(db, two_artists_one_user,
                                                  artists):
    """The parameter is not a way in. `check_artist_access` runs on it, so
    a hand-typed id belonging to somebody else is a 403 -- which is also
    why the page may pass the id straight from its own URL."""
    from backend.routes import showcases as sc
    t = two_artists_one_user
    with pytest.raises(HTTPException) as e:
        sc.add_contacts(request=None, payload={"contacts": "x@example.com"},
                        artist_id=artists[0]["artist_id"],
                        user=t["user"], db=db)
    assert e.value.status_code in (403, 404), e.value.status_code


def test_nothing_sends_anyone_to_the_showcases_page_without_an_act():
    """The scan that catches the NEXT one -- in HTML **and** in JS.

    The first version of this scan read `<a>` tags in `app/*.html` only,
    and the owner hit the two it could not see within the hour:

      * `artist-external-gigs.js` built the calendar popup's "My List &
        Showcases" button with `onclick="window.location.href=..."`. That
        module already passed `?artist_id=` to `/api/showcases` eleven
        lines earlier -- it knew to scope the API call and not the link to
        the page that makes the same call.
      * `showcase-actions.js` built the empty-list notice's pointer to
        `#contactsPanel` as an `<a>` inside a JS string. Written the same
        day, in the fix for the dialog that would not open.

    So this scans every page and every script for the page's own path and
    demands the act, wherever the reference is spelled. A scan narrower
    than the thing it guards is not a guard -- it is a second place to be
    wrong.

    **It strips comment SPANS, not comment-looking lines (2026-12-01).**
    It used to skip a line whose first characters were `<!--`, `//`, `/*`
    or `*`, which is not the same thing: the CONTINUATION lines of a
    block comment start with ordinary words. When Showcases became a tab,
    an HTML comment explaining the move mentioned the retired page's path
    on its second line and this guard reported it as an unstamped link.
    That is the trap CLAUDE.md records twice over -- *"a comment or
    docstring quoting the old comparison is prose"* -- and the blanking
    below keeps the newlines so the line numbers it reports stay true.
    """
    import glob
    import io
    import re

    def decomment(text, html):
        """Comment spans blanked, newlines kept so line numbers hold."""
        pats = [r"/\*[\s\S]*?\*/", r"(?m)//[^\n]*"]
        if html:
            pats.insert(0, r"<!--[\s\S]*?-->")
        for pat in pats:
            text = re.sub(pat, lambda m: re.sub(r"[^\n]", " ", m.group(0)),
                          text)
        return text

    stamped = ("artistShowcasesHdrBtn", "artistShowcasesBtn")
    files = (sorted(glob.glob(os.path.join(ROOT_DIR, "app", "*.html")))
             + sorted(glob.glob(os.path.join(ROOT_DIR, "app", "static", "js",
                                             "*.js"))))
    def expression(lines, i):
        """The whole concatenated expression around line i.

        A single line is the wrong unit: this file's JS builds URLs across
        several lines joined by a trailing `+`, so the path can sit on one
        line and its `?artist_id=` on the next. The first version of this
        scan was line-based and reported both of the sites it had just been
        widened to cover. Grow while the join continues, in both
        directions.
        """
        lo = hi = i
        while lo > 0 and lines[lo - 1].rstrip().endswith(("+", "(", ",")):
            lo -= 1
        while hi < len(lines) - 1 and lines[hi].rstrip().endswith(("+", "(", ",")):
            hi += 1
        return "\n".join(lines[lo:hi + 1])

    offenders = []
    for path in files:
        name = os.path.basename(path)
        lines = decomment(io.open(path, encoding="utf-8").read(),
                          path.endswith(".html")).splitlines()
        for n, line in enumerate(lines, 1):
            if "artist-showcases.html" not in line:
                continue
            # Belt and braces behind `decomment` above: a `#` comment in
            # a template or a stray single-line form it does not model.
            bare = line.strip()
            if bare.startswith(("*", "//", "/*", "<!--", "#")):
                continue
            # The act, named anywhere in this expression, or stamped onto
            # this element by an init. Both forms are driven for real in
            # tests/js/the_page_knows_which_act.js.
            expr = expression(lines, n - 1)
            if "artist_id" in expr:
                continue
            if any(k in expr for k in stamped):
                continue
            offenders.append("%s:%s  %s" % (name, n, bare[:110]))
    assert not offenders, (
        "these send somebody to the Showcases page without saying which "
        "act, so the page has to guess:\n  " + "\n  ".join(offenders))


def test_each_stamping_init_actually_stamps_it():
    """And the ids above are stamped, not merely spelled.

    An id that no init writes to is the same silence as a bare href. The
    browser half -- the href really changing -- is driven for
    venue-discovery in `tests/js/the_page_knows_which_act.js`; the other
    two inits are too entangled with the calendar to eval in jsdom, so
    this pins that the write exists in each.
    """
    import io
    # 2026-12-01: Showcases became a TAB on artist-book-gigs.html, so
    # that page no longer has a header button to stamp -- its init stamps
    # `artistShowcasesBtn` (the link beside the month grid) only, and
    # stamping an id that is not on the page would be stamping nothing.
    # The other two pages still carry the header link.
    for init in ("artist-edit-init.js", "venue-discovery-init.js"):
        src = io.open(os.path.join(ROOT_DIR, "app", "static", "js",
                                   init), encoding="utf-8").read()
        assert "artistShowcasesHdrBtn" in src, init
        assert "artist-showcases.html?artist_id=" in src, init

    cal = io.open(os.path.join(ROOT_DIR, "app", "static", "js",
                               "artist-book-gigs-init.js"),
                  encoding="utf-8").read()
    assert "artistShowcasesBtn" in cal
    assert "artist-showcases.html?artist_id=" in cal
    # And the id it dropped really is absent from that page, rather than
    # present and now unstamped -- which would be the silent half of this.
    page = io.open(os.path.join(ROOT_DIR, "app", "artist-book-gigs.html"),
                   encoding="utf-8").read()
    assert 'id="artistShowcasesHdrBtn"' not in page, (
        "the header button is back on the page and nothing stamps it, so "
        "it sends a multi-act account to whichever act the server guesses")


def test_the_showcases_page_sends_the_act_on_every_call():
    """Drives the real inline script in jsdom.

    Four requests, and all four had to learn the act: the showcase list,
    the contact list, the paste box and the x button. Three of them
    reading the right act and one reading the account's first is the
    shape that made "2 added" and an empty list look like two unrelated
    glitches.
    """
    if not shutil.which("node"):
        pytest.skip("node not available")
    script = os.path.join(ROOT_DIR, "tests", "js",
                          "the_page_knows_which_act.js")
    res = subprocess.run(["node", script], capture_output=True, text=True,
                         timeout=120, cwd=ROOT_DIR)
    assert res.returncode == 0, res.stdout + res.stderr
    for needed in ("the showcase list asks for act 38",
                   "the contact list asks for act 38",
                   "a pasted address is filed under act 38",
                   "the x button names act 38",
                   "it names the act the URL asked for",
                   "and not the account's first act",
                   "each linking to that act's own page",
                   "the act on screen is not among them",
                   "it fell back to the first act and fetched again",
                   "the showcase list was fetched once",
                   "and no whose-row is claimed",
                   "naming the act the SHOWCASE belongs to",
                   "and it names act 38",
                   "it is left bare rather than stamped with a guess"):
        assert needed in res.stdout, (
            "the suite no longer covers %r:\n%s" % (needed, res.stdout))
    assert "ALL PASS" in res.stdout, res.stdout


# ── who "We Got A Venue" tells ───────────────────────────────────────────
#
# 2026-11-24, the owner: *"we got a venu button, who does this message go
# out to? we need to be clear, i think we should list all the people that
# responded and will receive this message...but, at the same time, the
# artist is announcing a gig, so wouldnt they want everyone to be told?
# so we should have the option for them to choose everyone on the list
# not just yes and maybe reaponses"*
#
# It went to `showcase_rsvps` where answer IN ('yes','maybe'), and nobody
# else -- so somebody on the artist's list who never replied heard
# nothing, and the dialog's own blurb was the only statement of that.
#
# Two pools now: `replied` (the old behavior, still the default) and
# `everyone` (the whole list plus anyone who replied, a no included).
#
# And a bug the reading turned up: that query never consulted the
# unsubscribe flag, which lives on `artist_contacts`. So somebody who said
# yes and then used the unsubscribe link still got this email -- after a
# page that told them "You won't hear from this artist again."

def _showcase_with_people(db, artist, rsvps=(), extra_contacts=()):
    """A showcase, some replies, and some list-only contacts."""
    from backend.routes import showcases as sc
    row = mk(db, artist["user"])
    for email in extra_contacts:
        sc.add_contacts(request=None, payload={"contacts": email},
                        artist_id=artist["artist_id"], user=artist["user"], db=db)
    for email, answer in rsvps:
        sc.public_rsvp(slug=row["slug"], request=None,
                       payload={"email": email, "answer": answer,
                                "name": email.split("@")[0]}, db=db)
    return row


def test_replied_is_yes_and_maybe_only(db, artists):
    from backend.services import venue_pitch as vp
    a = artists[0]
    row = _showcase_with_people(
        db, a,
        rsvps=[("y@example.com", "yes"), ("m@example.com", "maybe"),
               ("n@example.com", "no")],
        extra_contacts=["quiet@example.com"])
    people = vp.announce_recipients(db, a["artist_id"], row["id"], "replied")
    assert sorted(p["email"] for p in people) \
        == ["m@example.com", "y@example.com"]


def test_everyone_is_the_list_plus_every_reply(db, artists):
    """The owner's ask. A no IS included here -- it is an announcement, and
    the dialog shows each person's answer beside their name, so nobody is
    told something about this list that it does not say."""
    from backend.services import venue_pitch as vp
    a = artists[0]
    row = _showcase_with_people(
        db, a,
        rsvps=[("y@example.com", "yes"), ("n@example.com", "no")],
        extra_contacts=["quiet@example.com"])
    people = vp.announce_recipients(db, a["artist_id"], row["id"], "everyone")
    assert sorted(p["email"] for p in people) \
        == ["n@example.com", "quiet@example.com", "y@example.com"]


def test_each_person_carries_their_answer(db, artists):
    """What makes the list worth showing: "will this person be told, and
    what did they say" in one row."""
    from backend.services import venue_pitch as vp
    a = artists[0]
    row = _showcase_with_people(
        db, a,
        rsvps=[("y@example.com", "yes"), ("m@example.com", "maybe"),
               ("n@example.com", "no")],
        extra_contacts=["quiet@example.com"])
    got = {p["email"]: p["answer"] for p in
           vp.announce_recipients(db, a["artist_id"], row["id"], "everyone")}
    assert got == {"y@example.com": "yes", "m@example.com": "maybe",
                   "n@example.com": "no", "quiet@example.com": ""}


def test_an_unsubscribed_yes_is_listed_and_not_mailable(db, artists):
    """The bug. They said yes, then unsubscribed; the old query read
    showcase_rsvps alone and mailed them anyway.

    Listed rather than dropped, per the owner's rule on the ask dialog --
    'everyone is here' has to be literally true, with the reason."""
    from backend.services import artist_contacts as ac
    from backend.services import venue_pitch as vp
    a = artists[0]
    row = _showcase_with_people(db, a, rsvps=[("y@example.com", "yes"),
                                              ("ok@example.com", "yes")])
    ac.unsubscribe(db, a["artist_id"], "y@example.com")

    people = vp.announce_recipients(db, a["artist_id"], row["id"], "replied")
    blocked = {p["email"]: p["blocked"] for p in people}
    assert blocked["y@example.com"] == "unsubscribed"
    assert blocked["ok@example.com"] == ""
    assert [p["email"] for p in vp.announce_mailable(people)] \
        == ["ok@example.com"]


def test_a_bounced_address_says_so_too(db, artists):
    from backend.services import artist_contacts as ac
    from backend.services import venue_pitch as vp
    a = artists[0]
    row = _showcase_with_people(db, a, rsvps=[("b@example.com", "maybe")])
    ac.mark_bounced(db, a["artist_id"], "b@example.com")
    people = vp.announce_recipients(db, a["artist_id"], row["id"], "replied")
    assert [p["blocked"] for p in people] == ["bounced"]
    assert vp.announce_mailable(people) == []


def test_a_reply_with_no_contact_row_is_still_told(db, artists):
    """Built as a UNION for this: one such row exists in production, from
    before `upsert_from_rsvp` was wired in. Reading `artist_contacts`
    alone would have quietly shrunk an audience this already had."""
    from backend.services import venue_pitch as vp
    a = artists[0]
    row = _showcase_with_people(db, a, rsvps=[("orphan@example.com", "yes")])
    db.execute(text("DELETE FROM artist_contacts WHERE artist_id = :a"),
               {"a": a["artist_id"]})
    db.commit()
    people = vp.announce_recipients(db, a["artist_id"], row["id"], "replied")
    assert [p["email"] for p in people] == ["orphan@example.com"]
    assert vp.announce_mailable(people), "the orphan must still be mailable"


def test_an_optout_is_recorded_even_with_no_row_to_flag(db, artists):
    """Otherwise the promise on the unsubscribe page is not kept: the
    UPDATE matched nothing and the opt-out was stored nowhere."""
    from backend.services import artist_contacts as ac
    a = artists[0]
    ac.unsubscribe(db, a["artist_id"], "stranger@example.com")
    got = db.execute(
        text("""SELECT unsubscribed_at, unsubscribe_reason, source
                  FROM artist_contacts
                 WHERE artist_id = :a AND email = 'stranger@example.com'"""),
        {"a": a["artist_id"]}).mappings().first()
    assert got is not None, "the opt-out was accepted and stored nowhere"
    assert got["unsubscribed_at"]
    assert ac.mailable_contacts(db, a["artist_id"]) == []


def test_the_announcement_goes_to_the_chosen_pool(db, artists, outbox):
    from backend.services import venue_pitch as vp
    a = artists[0]
    row = _showcase_with_people(
        db, a, rsvps=[("y@example.com", "yes"), ("n@example.com", "no")],
        extra_contacts=["quiet@example.com"])
    out = vp.announce_venue(db, a["artist_id"], row["id"], venue_name="The Mint",
                            address="6010 W Pico", audience="everyone",
                            sender=outbox)
    assert out["recipients"] == 3, out
    assert sorted(m["to"] for m in outbox.sent) \
        == ["n@example.com", "quiet@example.com", "y@example.com"]


def test_the_default_pool_is_unchanged(db, artists, outbox):
    """The positive control: no `audience` behaves exactly as before."""
    from backend.services import venue_pitch as vp
    a = artists[0]
    row = _showcase_with_people(
        db, a, rsvps=[("y@example.com", "yes"), ("n@example.com", "no")],
        extra_contacts=["quiet@example.com"])
    vp.announce_venue(db, a["artist_id"], row["id"], venue_name="The Mint",
                      address="6010 W Pico", sender=outbox)
    assert [m["to"] for m in outbox.sent] == ["y@example.com"]


def test_unticking_narrows_the_send(db, artists, outbox):
    from backend.services import venue_pitch as vp
    a = artists[0]
    row = _showcase_with_people(
        db, a, rsvps=[("y@example.com", "yes"), ("m@example.com", "maybe")])
    vp.announce_venue(db, a["artist_id"], row["id"], venue_name="The Mint",
                      address="6010 W Pico", emails=["y@example.com"],
                      sender=outbox)
    assert [m["to"] for m in outbox.sent] == ["y@example.com"]


def test_a_posted_address_cannot_borrow_the_artists_name(db, artists, outbox):
    """`emails` narrows the pool; it is never the pool. Trusting it would
    let a crafted request send mail from this artist to anybody."""
    from backend.services import venue_pitch as vp
    a = artists[0]
    row = _showcase_with_people(db, a, rsvps=[("y@example.com", "yes")])
    with pytest.raises(ValueError, match="Nobody to tell"):
        vp.announce_venue(db, a["artist_id"], row["id"], venue_name="The Mint",
                          address="6010 W Pico",
                          emails=["victim@elsewhere.com"], sender=outbox)
    assert outbox.sent == []


def test_unticking_everybody_still_locks_the_venue_in(db, artists, outbox):
    """A venue is locked in whether or not anybody is told, so the dialog
    does not disable the button -- but the SERVICE must not then mail the
    whole pool because the list came in empty."""
    from backend.services import venue_pitch as vp
    a = artists[0]
    row = _showcase_with_people(db, a, rsvps=[("y@example.com", "yes")])
    with pytest.raises(ValueError, match="Nobody to tell"):
        vp.announce_venue(db, a["artist_id"], row["id"], venue_name="The Mint",
                          address="6010 W Pico", emails=[], sender=outbox)
    assert outbox.sent == []
    # ...and the refusal happened before any mail, not after some of it.
    assert db.execute(
        text("SELECT status FROM artist_showcases WHERE id = :i"),
        {"i": row["id"]}).scalar() == "confirmed"


def test_the_preview_hands_the_dialog_both_pools(db, artists):
    from backend.routes import showcases as sc
    a = artists[0]
    row = _showcase_with_people(
        db, a, rsvps=[("y@example.com", "yes"), ("n@example.com", "no")],
        extra_contacts=["quiet@example.com"])
    pre = sc.announce_preview(showcase_id=row["id"], user=a["user"], db=db)
    assert pre["replied"]["count"] == 1
    assert pre["everyone"]["count"] == 3
    assert len(pre["everyone"]["people"]) == 3
    # The count is what would be MAILED; the list is everyone, flagged.
    assert pre["replied"]["blocked"] == 0


def test_the_preview_count_is_the_mailable_count_not_the_row_count(
        db, artists):
    """The number on the radio and the rows under it describe different
    things on purpose, and the dialog says which: the count is who gets
    the email, the list is everyone with a reason."""
    from backend.routes import showcases as sc
    from backend.services import artist_contacts as ac
    a = artists[0]
    row = _showcase_with_people(
        db, a, rsvps=[("y@example.com", "yes"), ("gone@example.com", "yes")])
    ac.unsubscribe(db, a["artist_id"], "gone@example.com")
    pre = sc.announce_preview(showcase_id=row["id"], user=a["user"], db=db)
    assert pre["replied"]["count"] == 1
    assert len(pre["replied"]["people"]) == 2
    assert pre["replied"]["blocked"] == 1


def test_an_announcement_is_not_throttled_by_a_recent_blast(db, artists,
                                                            outbox, monkeypatch):
    """Deliberately NOT artist_blast.check_allowed: that refuses a send
    within ten minutes of the last, and ten minutes after asking the list
    is exactly when a venue says yes."""
    from backend.services import artist_blast as ab
    from backend.services import venue_pitch as vp
    from backend.utils import utcnow_naive
    a = artists[0]
    row = _showcase_with_people(db, a, rsvps=[("y@example.com", "yes")])
    monkeypatch.setattr(ab, "last_blast_at",
                        lambda *x: utcnow_naive().strftime("%Y-%m-%d %H:%M:%S"))
    vp.announce_venue(db, a["artist_id"], row["id"], venue_name="The Mint",
                      address="6010 W Pico", sender=outbox)
    assert [m["to"] for m in outbox.sent] == ["y@example.com"]


def test_the_daily_cap_still_applies(db, artists, outbox, monkeypatch):
    """`everyone` can now mean the whole list, where this was once bounded
    by however many people had replied."""
    from backend.services import artist_blast as ab
    from backend.services import venue_pitch as vp
    a = artists[0]
    row = _showcase_with_people(db, a, rsvps=[("y@example.com", "yes")])
    monkeypatch.setattr(ab, "sent_today", lambda *x: ab.MAX_PER_DAY)
    with pytest.raises(ValueError, match="daily limit"):
        vp.announce_venue(db, a["artist_id"], row["id"], venue_name="The Mint",
                          address="6010 W Pico", sender=outbox)
    assert outbox.sent == []


def test_the_announcement_dialog_names_who_hears_it():
    """Drives the real showcase-actions.js in jsdom.

    The server half above is two pools and a suppression filter. What only
    exists in the browser is the thing the owner actually asked for -- the
    PEOPLE, by name, with their answer, and the ones who cannot be mailed
    shown greyed with the reason instead of being left out of a list that
    claims to be everyone.
    """
    if not shutil.which("node"):
        pytest.skip("node not available")
    script = os.path.join(ROOT_DIR, "tests", "js",
                          "who_hears_we_got_a_venue.js")
    res = subprocess.run(["node", script], capture_output=True, text=True,
                         timeout=120, cwd=ROOT_DIR)
    assert res.returncode == 0, res.stdout + res.stderr
    for needed in ("three rows for the repliers",
                   "yes is marked yes",
                   "the unsubscribed person is still listed",
                   "saying why",
                   "and not tickable",
                   "said yes or maybe shows 2",
                   "everyone on my list shows 4",
                   "five rows now",
                   "the no is there, marked as a no",
                   "no second request -- both pools came in one payload",
                   "the message survives",
                   "the button says nobody",
                   "and is still pressable -- the venue locks in either way",
                   "but never the unsubscribed one",
                   "it names the pool",
                   "only the one still ticked",
                   "sending NO emails list, so the server mails its own pool"):
        assert needed in res.stdout, (
            "the suite no longer covers %r:\n%s" % (needed, res.stdout))
    assert "ALL PASS" in res.stdout, res.stdout


def test_the_endpoint_passes_the_chosen_pool_through(db, artists, monkeypatch):
    """The seam, not the service.

    A mutant that made the endpoint ignore `audience` and always announce
    to the repliers SURVIVED the first version of these tests: the Python
    ones called `venue_pitch.announce_venue` directly and the browser one
    only checked what was POSTED, so nothing covered the inch between
    them. That is the same gap that cost three rounds of reporting earlier
    today -- `/api/showcases` took an `artist_id` that no caller passed --
    so this drives the route function with the real service underneath and
    only the transport replaced.
    """
    from backend.routes import showcases as sc
    import backend.scheduler as _sched

    a = artists[0]
    row = _showcase_with_people(
        db, a, rsvps=[("y@example.com", "yes"), ("n@example.com", "no")],
        extra_contacts=["quiet@example.com"])

    got = []
    monkeypatch.setattr(_sched, "send_email",
                        lambda cfg, to, subj, html, **kw: got.append(to) or True)

    sc.announce_venue(
        showcase_id=row["id"], request=None,
        payload={"venue_name": "The Mint", "address": "6010 W Pico",
                 "audience": "everyone"},
        user=a["user"], db=db)
    assert sorted(got) == ["n@example.com", "quiet@example.com",
                           "y@example.com"], got


def test_the_endpoint_defaults_to_the_repliers(db, artists, monkeypatch):
    """And the positive control for the same seam: no `audience` in the
    payload must still mean yes-and-maybe, or every existing caller
    quietly starts mailing the whole list."""
    from backend.routes import showcases as sc
    import backend.scheduler as _sched

    a = artists[0]
    row = _showcase_with_people(
        db, a, rsvps=[("y@example.com", "yes"), ("n@example.com", "no")],
        extra_contacts=["quiet@example.com"])

    got = []
    monkeypatch.setattr(_sched, "send_email",
                        lambda cfg, to, subj, html, **kw: got.append(to) or True)

    sc.announce_venue(
        showcase_id=row["id"], request=None,
        payload={"venue_name": "The Mint", "address": "6010 W Pico"},
        user=a["user"], db=db)
    assert got == ["y@example.com"], got


def test_the_endpoint_passes_the_ticks_through(db, artists, monkeypatch):
    """Same seam, the other parameter."""
    from backend.routes import showcases as sc
    import backend.scheduler as _sched

    a = artists[0]
    row = _showcase_with_people(
        db, a, rsvps=[("y@example.com", "yes"), ("m@example.com", "maybe")])

    got = []
    monkeypatch.setattr(_sched, "send_email",
                        lambda cfg, to, subj, html, **kw: got.append(to) or True)

    sc.announce_venue(
        showcase_id=row["id"], request=None,
        payload={"venue_name": "The Mint", "address": "6010 W Pico",
                 "emails": ["m@example.com"]},
        user=a["user"], db=db)
    assert got == ["m@example.com"], got


# ── the venue fills in the night on its way to saying yes ────────────────
#
# 2026-11-24, the owner: *"venue clicks yes, taken to confirmation page,
# but i thought we were going to have this let venue input terms, pay,
# etc? seems like that this just adds steps?"* -- and then, choosing the
# shape: *"have the full gig creation fields here so the venue user fills
# in pay, can edit the times if they want, choose the lineup they want
# (present the lineups the artist has only), make this complete so when
# Yes is clicked, the gig is actually created on the site. only question
# is how to handle the venue still needs to officially sign up. so the gig
# is in a pending state until this is all done."*
#
# The pending gig is the artist's own `artist_external_gigs` row -- the
# table that exists for a gig not booked through GigsFill -- because a
# `gigs` row needs a venue with an owner and the venue saying yes has no
# account yet. The agreed terms live on the pitch and prefill the real
# Confirm screen once that account exists.

def _pitched(db, artist, venue_email="booker@themint.com", **sc_kw):
    """A showcase, a calendar row for it, and a pitch awaiting an answer."""
    from backend.routes import showcases as sc
    from backend.services import venue_pitch as vp
    gid = calgig(db, artist["artist_id"], date="2027-06-06")
    row = sc.create_showcase(
        payload=dict({"city": "Ventura", "state": "CA",
                      "target_date": "2027-06-06", "start_time": "20:00",
                      "end_time": "23:00", "external_gig_id": gid}, **sc_kw),
        user=artist["user"], db=db)
    out = vp.send_pitch(db, artist["artist_id"], row["id"],
                        venue_email=venue_email, venue_name="The Mint",
                        message="Can you take this?", sender=lambda *a: True)
    # send_pitch returns the token, not the row id.
    pitch = db.execute(
        text("SELECT * FROM showcase_venue_pitches WHERE reply_token = :t"),
        {"t": out["reply_token"]}).mappings().first()
    return {"showcase": row, "gig_id": gid, "pitch": dict(pitch),
            "token": pitch["reply_token"]}


def test_the_agreed_terms_are_stored_on_the_pitch(db, artists):
    from backend.services import venue_pitch as vp
    a = artists[0]
    db.execute(text("UPDATE artists SET band_formats = 'Solo,Duo' WHERE id = :i"),
               {"i": a["artist_id"]})
    db.commit()
    p = _pitched(db, a)
    vp.agree_terms(db, p["pitch"], pay=350, start_time="21:00",
                   end_time="23:30", band_formats="Duo")
    got = db.execute(
        text("SELECT * FROM showcase_venue_pitches WHERE id = :i"),
        {"i": p["pitch"]["id"]}).mappings().first()
    assert float(got["agreed_pay"]) == 350.0
    assert got["agreed_start_time"] == "21:00"
    assert got["agreed_end_time"] == "23:30"
    assert got["agreed_band_formats"] == "Duo"
    assert got["agreed_at"]


def test_a_blank_pay_is_refused_not_defaulted(db, artists):
    """0 is a charity night and NULL is "nobody has said". Defaulting a
    blank would offer the act an unpaid gig it never agreed to."""
    from backend.services import venue_pitch as vp
    a = artists[0]
    p = _pitched(db, a)
    with pytest.raises(vp.TermsRefused, match="what the night pays"):
        vp.agree_terms(db, p["pitch"], pay="")


def test_zero_pay_is_a_real_answer(db, artists):
    from backend.services import venue_pitch as vp
    a = artists[0]
    p = _pitched(db, a)
    vp.agree_terms(db, p["pitch"], pay=0)
    assert float(db.execute(
        text("SELECT agreed_pay FROM showcase_venue_pitches WHERE id = :i"),
        {"i": p["pitch"]["id"]}).scalar()) == 0.0


def test_a_negative_pay_and_a_bad_time_are_refused(db, artists):
    from backend.services import venue_pitch as vp
    a = artists[0]
    p = _pitched(db, a)
    with pytest.raises(vp.TermsRefused, match="negative"):
        vp.agree_terms(db, p["pitch"], pay=-10)
    with pytest.raises(vp.TermsRefused, match="HH:MM"):
        vp.agree_terms(db, p["pitch"], pay=100, start_time="half eight")
    with pytest.raises(vp.TermsRefused, match="not a number"):
        vp.agree_terms(db, p["pitch"], pay="three hundred")


def test_a_lineup_the_act_does_not_offer_is_refused(db, artists):
    """The <select> is built from the artist's own line-ups, and a select
    is a claim the client makes. Agreeing a Full Band for a solo act would
    invent a booking neither of them made."""
    from backend.services import venue_pitch as vp
    a = artists[0]
    db.execute(text("UPDATE artists SET band_formats = 'Solo' WHERE id = :i"),
               {"i": a["artist_id"]})
    db.commit()
    p = _pitched(db, a)
    with pytest.raises(vp.TermsRefused, match="not a line-up this act offers"):
        vp.agree_terms(db, p["pitch"], pay=300, band_formats="Full Band")


def test_the_pending_gig_lands_on_the_artists_calendar(db, artists):
    """The owner's "pending state": the artist's TBD row stops saying TBD
    the moment the venue says yes, with the agreed times on it."""
    from backend.services import venue_pitch as vp
    a = artists[0]
    p = _pitched(db, a)
    terms = vp.agree_terms(db, p["pitch"], pay=350, start_time="21:00",
                           end_time="23:30")
    vp.write_pending_gig(db, p["pitch"], terms)
    row = db.execute(
        text("""SELECT venue_name, start_time, end_time
                  FROM artist_external_gigs WHERE id = :g"""),
        {"g": p["gig_id"]}).mappings().first()
    assert row["venue_name"] == "The Mint"
    assert row["start_time"] == "21:00"
    assert row["end_time"] == "23:30"


def test_a_blank_time_does_not_wipe_the_one_already_there(db, artists):
    """Overwriting a time with a blank is how a gig loses its clock.

    The calendar row has to START with times or this proves nothing:
    `calgig` creates one without them, and the first version of this test
    passed against a NULL that was never written. A COALESCE has nothing
    to protect when the column was already empty.
    """
    from backend.services import venue_pitch as vp
    a = artists[0]
    p = _pitched(db, a)
    db.execute(text("""UPDATE artist_external_gigs
                          SET start_time = '20:00', end_time = '23:00'
                        WHERE id = :g"""), {"g": p["gig_id"]})
    db.commit()
    terms = vp.agree_terms(db, p["pitch"], pay=350)   # no times given
    vp.write_pending_gig(db, p["pitch"], terms)
    row = db.execute(
        text("SELECT start_time, end_time FROM artist_external_gigs WHERE id = :g"),
        {"g": p["gig_id"]}).mappings().first()
    assert row["start_time"] == "20:00", "the asked-for time was wiped"
    assert row["end_time"] == "23:00"


def test_a_refused_figure_does_not_tell_the_artist_yes(db, artists,
                                                       monkeypatch):
    """The owner chose "collect terms first, then send the yes", so the
    ORDER is the behavior: a refusal has to leave the venue on their own
    form, not having already told the artist yes with nothing attached."""
    from backend.routes import showcases as sc
    a = artists[0]
    p = _pitched(db, a)
    told = []
    monkeypatch.setattr(
        "backend.services.venue_pitch.notify_artist_of_reply",
        lambda *args, **kw: told.append(args) or True)

    with pytest.raises(HTTPException) as e:
        sc.public_pitch_reply(
            token=p["token"], request=None,
            payload={"reply": "yes", "pay": ""}, db=db)
    assert e.value.status_code == 400
    assert "what the night pays" in str(e.value.detail)
    assert told == [], "the artist was told yes on a refused form"
    assert db.execute(
        text("SELECT reply FROM showcase_venue_pitches WHERE id = :i"),
        {"i": p["pitch"]["id"]}).scalar() is None, "the yes was recorded anyway"


def test_the_endpoint_stores_the_terms_and_records_the_yes(db, artists,
                                                           monkeypatch):
    from backend.routes import showcases as sc
    a = artists[0]
    db.execute(text("UPDATE artists SET band_formats = 'Solo,Trio' WHERE id = :i"),
               {"i": a["artist_id"]})
    db.commit()
    p = _pitched(db, a)
    monkeypatch.setattr(
        "backend.services.venue_pitch.notify_artist_of_reply",
        lambda *args, **kw: True)

    view = sc.public_pitch_reply(
        token=p["token"], request=None,
        payload={"reply": "yes", "pay": "275", "start_time": "21:30",
                 "end_time": "00:30", "band_formats": "Trio"}, db=db)
    got = db.execute(
        text("SELECT * FROM showcase_venue_pitches WHERE id = :i"),
        {"i": p["pitch"]["id"]}).mappings().first()
    assert got["reply"] == "yes"
    assert float(got["agreed_pay"]) == 275.0
    assert got["agreed_band_formats"] == "Trio"
    # ...and the pending gig is on the artist's calendar, with those times
    cal = db.execute(
        text("SELECT venue_name, start_time FROM artist_external_gigs "
             "WHERE id = :g"), {"g": p["gig_id"]}).mappings().first()
    assert cal["venue_name"] == "The Mint"
    assert cal["start_time"] == "21:30"
    # ...and the reply page shows the terms back on a second visit
    assert view["agreed"]["pay"] == 275.0
    assert view["agreed"]["band_formats"] == "Trio"


def test_a_no_carries_no_terms_and_wipes_none(db, artists, monkeypatch):
    from backend.routes import showcases as sc
    from backend.services import venue_pitch as vp
    a = artists[0]
    p = _pitched(db, a)
    vp.agree_terms(db, p["pitch"], pay=300)
    monkeypatch.setattr(
        "backend.services.venue_pitch.notify_artist_of_reply",
        lambda *args, **kw: True)
    sc.public_pitch_reply(token=p["token"], request=None,
                          payload={"reply": "no", "note": "Not this one."},
                          db=db)
    got = db.execute(
        text("SELECT reply, agreed_pay FROM showcase_venue_pitches "
             "WHERE id = :i"), {"i": p["pitch"]["id"]}).mappings().first()
    assert got["reply"] == "no"
    assert float(got["agreed_pay"]) == 300.0, "changing the answer wiped the terms"


def test_the_reply_page_offers_only_the_acts_own_lineups(db, artists):
    from backend.routes import showcases as sc
    a = artists[0]
    db.execute(text("""UPDATE artists SET band_formats = 'Solo,Duo',
                              artist_type = 'Live Band' WHERE id = :i"""),
               {"i": a["artist_id"]})
    db.commit()
    p = _pitched(db, a)
    view = sc.public_pitch_reply_view(token=p["token"], request=None, db=db)
    assert view["lineups"] == ["Solo", "Duo"], view["lineups"]
    assert view["artist_type"] == "Live Band"
    # The raw times, so the venue can edit them -- not just the label.
    assert view["start_time"] == "20:00"
    assert view["end_time"] == "23:00"
    assert view["agreed"] is None


def test_the_artists_email_carries_the_figure_and_whose_move_it_is(
        db, artists):
    from backend.services import venue_pitch as vp
    a = artists[0]
    p = _pitched(db, a)
    vp.agree_terms(db, p["pitch"], pay=275, start_time="21:30",
                   end_time="23:30")
    pitch = dict(db.execute(
        text("SELECT * FROM showcase_venue_pitches WHERE id = :i"),
        {"i": p["pitch"]["id"]}).mappings().first())
    v = vp.reply_vars(db, pitch, "yes")
    assert v["pay"] == "$275"
    assert "9:30 PM" in v["slot_times"], v["slot_times"]
    # No GigsFill venue at booker@themint.com, so the artist is told the
    # venue is signing up -- not handed an address to go and chase.
    assert v["venue_needs_signup"] == "yes"
    assert v["venue_on_gigsfill"] == ""


def test_zero_pay_reads_as_unpaid_not_as_a_blank(db, artists):
    from backend.services import venue_pitch as vp
    a = artists[0]
    p = _pitched(db, a)
    vp.agree_terms(db, p["pitch"], pay=0)
    pitch = dict(db.execute(
        text("SELECT * FROM showcase_venue_pitches WHERE id = :i"),
        {"i": p["pitch"]["id"]}).mappings().first())
    v = vp.reply_vars(db, pitch, "yes")
    assert v["pay"] == "$0 (unpaid)", v["pay"]


def test_a_venue_already_on_gigsfill_gets_the_other_sentence(db, artists):
    """Both branches, because a missing one mails nothing where a sentence
    should be: `{{#venue_on_gigsfill}}` and `{{#venue_needs_signup}}` are
    two positive sections -- EmailService has no `{{^var}}` pass."""
    from backend.services import venue_pitch as vp
    a = artists[0]
    email = "owner-%s@themint.com" % uuid.uuid4().hex[:8]
    db.execute(text("INSERT INTO users (first_name, email, password) "
                    "VALUES ('Mint', :e, 'x')"), {"e": email})
    uid = db.execute(text("SELECT id FROM users ORDER BY id DESC LIMIT 1")).scalar()
    db.execute(text("INSERT INTO venues (user_id, venue_name, city, state) "
                    "VALUES (:u, 'The Mint', 'Ventura', 'CA')"), {"u": uid})
    db.commit()
    p = _pitched(db, a, venue_email=email)
    pitch = dict(db.execute(
        text("SELECT * FROM showcase_venue_pitches WHERE id = :i"),
        {"i": p["pitch"]["id"]}).mappings().first())
    v = vp.reply_vars(db, pitch, "yes")
    assert v["venue_on_gigsfill"] == "yes"
    assert v["venue_needs_signup"] == ""


def test_no_template_uses_an_inverted_section():
    """EmailService's renderer has a `{{#var}}` pass and no `{{^var}}`
    pass, so an inverted section mails as literal `{{^...}}` text. This is
    the guard, because the mistake is invisible until a user reads it."""
    import io as _io
    from tests.conftest import code_only
    src = _io.open(os.path.join(ROOT_DIR, "backend", "email_templates.py"),
                   encoding="utf-8").read()
    # Comments and docstrings stripped first: a comment that EXPLAINS the
    # absence of an inverted pass is prose, not a template, and this
    # assertion broke on one (2026-12-01). Fourth time this trap has fired
    # in the repo, which is why `code_only` is shared.
    assert "{{^" not in code_only(src), (
        "an inverted section will mail as literal text")


def test_the_confirm_screen_is_prefilled_from_what_was_agreed(db, artists):
    """The owner: *"seems like that this just adds steps?"* -- so the
    venue's own Confirm screen must not ask again what they already typed
    on the reply page."""
    from backend.services import showcase_booking as sb
    from backend.services import venue_pitch as vp
    a = artists[0]
    vid, email, _u = _ready_venue(db)
    db.execute(text("""UPDATE artists SET artist_type = 'Live Band',
                              band_formats = 'Solo,Duo' WHERE id = :i"""),
               {"i": a["artist_id"]})
    db.commit()
    _row, p = _said_yes(db, a, vid, email)
    vp.agree_terms(db, p, pay=275, start_time="21:30", end_time="23:30",
                   band_formats="Duo")

    prop = sb.proposal(db, vid, p["reply_token"])
    assert float(prop["agreed_pay"]) == 275.0
    assert prop["agreed_at"]
    assert prop["start_time"] == "21:30", "the agreed time lost to the asked-for one"
    assert prop["end_time"] == "23:30"
    # The line-up they PICKED, not everything the act offers -- writing
    # all of them would offer a night the act never agreed to, and would
    # make the slot match any line-up in the blast's overlap filter.
    assert prop["lineup"]["band_formats"] == "Duo", prop["lineup"]


def test_a_pitch_answered_before_terms_existed_still_opens(db, artists):
    """The positive control for the fallback: no agreed terms means the
    act's asked-for times and no figure, exactly as before."""
    from backend.services import showcase_booking as sb
    a = artists[0]
    vid, email, _u = _ready_venue(db)
    db.execute(text("UPDATE artists SET artist_type = 'Live Band' WHERE id = :i"),
               {"i": a["artist_id"]})
    db.commit()
    _row, p = _said_yes(db, a, vid, email)
    prop = sb.proposal(db, vid, p["reply_token"])
    assert prop["agreed_pay"] is None
    assert prop["agreed_at"] is None
    assert prop["start_time"] == "19:00"


def test_confirm_uses_the_agreed_pay_when_none_is_retyped(db, artists,
                                                          monkeypatch):
    """They answered the pay question once. Refusing the screen until they
    answer it twice is the "adds steps" the owner objected to."""
    from backend.services import showcase_booking as sb
    from backend.services import venue_lineup as vl
    from backend.services import venue_pitch as vp
    a = artists[0]
    vid, email, vuser = _ready_venue(db)
    db.execute(text("""UPDATE artists SET artist_type = 'Live Band',
                              band_formats = 'Solo,Duo' WHERE id = :i"""),
               {"i": a["artist_id"]})
    db.commit()
    _row, p = _said_yes(db, a, vid, email)
    vp.agree_terms(db, p, pay=275, band_formats="Duo")

    monkeypatch.setattr(vl, "invite_to_slot", lambda *x, **k: True)
    out = sb.confirm(db, vid, p["reply_token"], vuser, pay=None)
    assert out["ok"] is True

    slot = db.execute(
        text("""SELECT pay, band_formats FROM gig_slots
                 WHERE gig_id = :g ORDER BY id LIMIT 1"""),
        {"g": out["gig_id"]}).mappings().first()
    assert float(slot["pay"]) == 275.0, "the agreed figure was not used"
    assert slot["band_formats"] == "Duo", (
        "the slot carries a line-up the venue did not pick: %r"
        % slot["band_formats"])


def test_confirm_still_refuses_a_blank_pay_with_nothing_agreed(db, artists):
    """The fallback must not become a hole: a pitch with no agreed terms
    still has to be given a figure."""
    from backend.services import showcase_booking as sb
    a = artists[0]
    vid, email, vuser = _ready_venue(db)
    _row, p = _said_yes(db, a, vid, email)
    with pytest.raises(sb.ConfirmRefused) as e:
        sb.confirm(db, vid, p["reply_token"], vuser, pay=None)
    assert "what the night pays" in str(e.value.message)


def test_the_yes_screen_is_the_gig_form_in_the_browser():
    """Drives the real showcase-reply.html in jsdom.

    The server half is validation. What only exists here is the thing the
    owner objected to -- a screen that asked nothing and existed to be
    clicked through -- and the line-up picker being built from this act's
    own answers, which is what stops a venue agreeing a Full Band for a
    solo act.
    """
    if not shutil.which("node"):
        pytest.skip("node not available")
    script = os.path.join(ROOT_DIR, "tests", "js",
                          "the_yes_screen_is_the_gig_form.js")
    res = subprocess.run(["node", script], capture_output=True, text=True,
                         timeout=120, cwd=ROOT_DIR)
    assert res.returncode == 0, res.stdout + res.stderr
    for needed in ("there is a pay field",
                   "and the times, editable",
                   "prefilled with what the act asked for",
                   "it opens with the owner's wording",
                   "the flat default is filled in",
                   "picking Duo shows the Duo rate",
                   "their own figure survives a line-up change",
                   "0 shows as 0",
                   "and still no placeholder",
                   "only Solo and Duo are offered",
                   "Full Band is not on the list",
                   "an act with no line-ups gets no picker",
                   "nothing was sent",
                   "0 is a real answer, not a blank",
                   "the line-up",
                   "the reason is shown in the form",
                   "and the line-up is selected",
                   "with no pay key at all",
                   "the done screen offers a sign-in",
                   "and it carries the token through login",
                   "and does not also offer a sign-in"):
        assert needed in res.stdout, (
            "the suite no longer covers %r:\n%s" % (needed, res.stdout))
    assert "ALL PASS" in res.stdout, res.stdout


def test_the_pitch_email_no_longer_promises_a_reply_reaches_the_artist():
    """2026-11-24, the owner: *"email received, at bottom says reply to
    this email to reach artist directly. not true, it sends email back to
    booking@gigsfill.com, not the artist, so remove this line
    completely."*

    `Reply-To` *is* set to the artist account's address, so the line was
    not strictly false -- but it routes the conversation off GigsFill,
    which is the opposite of *"the more we keep this on the site the
    better"*. The buttons are the route.
    """
    import io as _io
    src = _io.open(os.path.join(ROOT_DIR, "backend", "services",
                                "venue_pitch.py"), encoding="utf-8").read()
    assert "Reply to this email to reach" not in src
    assert "hears straight away" in src


def test_the_artist_is_mailed_the_figure_through_the_real_endpoint(
        db, artists, monkeypatch):
    """The seam, not the builder.

    A mutant that mailed from the PRE-TERMS pitch row survived the first
    version of these tests: `reply_vars` was tested directly with a
    re-read row, and the endpoint test mocked `notify_artist_of_reply`
    away entirely. So nothing covered the one line that re-reads the
    pitch -- and without it the artist gets the "venue said yes" email
    with no pay figure in it, on the only path where a figure exists.

    This drives the endpoint with the real builder and the real template
    underneath, replacing only the transport.
    """
    from backend.email_service import EmailService
    from backend.routes import showcases as sc
    a = artists[0]
    p = _pitched(db, a)

    sent = []
    monkeypatch.setattr(
        EmailService, "send_notification_email",
        lambda self, *args, **kw: sent.append({"args": args, "kw": kw}) or True)

    sc.public_pitch_reply(
        token=p["token"], request=None,
        payload={"reply": "yes", "pay": "275", "start_time": "21:30",
                 "end_time": "23:30"}, db=db)

    assert sent, "the artist was not mailed at all"
    blob = repr(sent[0])
    assert "275" in blob, (
        "the email carries no pay figure -- mailed from the pre-terms "
        "pitch row:\n%s" % blob[:800])


# ── the pitch email's buttons, and the pay the venue is shown ────────────
#
# 2026-11-24, the owner, reading the email he received: *"the buttons suck
# on this email, let's make them look nicer"*, *"add parentheseis (These
# are replies, not ticket sales..."*, *"add '...until you have agreed on
# the details'"* -- and on the reply screen: *"For Pay, default enter their
# default pay, right now you have suggested text of 350"*, *"captialize
# the words: Confirm — tell them yes / Actually, not this time"*, *"Change
# 'Fill these in...' to 'Fill in the details below'"*.

def test_the_reply_buttons_stack_instead_of_crowding(db):
    """They were two cells side by side with an 8px spacer and
    `white-space:nowrap` on both labels, which on a phone squeezed two
    long labels onto one line.

    Stacked, full width, one row each. The assertions are about the
    email-client rules, not the look: a background on an inline `<a>` is
    ignored by Outlook, so the colour has to be on the `<td>`; the
    padding has to be on a `display:block` anchor so the whole cell is
    the hit target; and the spacer row needs a zero font-size or clients
    that collapse empty cells eat it.
    """
    from backend.services import venue_pitch as vp
    html = vp.reply_buttons("https://gigsfill.com/app/showcase-reply.html?t=T")

    assert html.count("<tr>") == 3, (
        "expected a row each plus a spacer, got:\n%s" % html)
    assert "nowrap" not in html, (
        "nowrap forces both labels onto one line on a phone")
    # The colour is on the cell, where Outlook will honour it.
    assert 'bgcolor="#059669"' in html and "background:#059669" in html
    # ...and the whole cell is clickable.
    assert html.count("display:block;padding:") == 2, html
    # The spacer cannot be collapsed away.
    assert "font-size:0;line-height:0" in html
    # YES carries the weight; the decline is available, not equally loud.
    assert "font-size:17px;font-weight:700" in html
    assert "font-size:15px;font-weight:600" in html
    assert "border:1px solid #d1d5db" in html


def test_both_answers_are_still_one_click_from_the_email(db):
    """The restyle must not cost either link: a venue that cannot decline
    from the email has only the YES, which is not a question."""
    from backend.services import venue_pitch as vp
    html = vp.reply_buttons("https://gigsfill.com/app/showcase-reply.html?t=T")
    assert "?t=T&r=yes" in html
    assert "?t=T&r=no" in html
    assert html.count("target=\"_blank\"") == 2


def test_the_email_says_agreed_on_the_details(db):
    from backend.services import venue_pitch as vp
    html = vp.reply_buttons("https://x/?t=T")
    assert "agreed on the details" in html
    assert "agreed the details" not in html.replace("agreed on the details", "")


def test_the_headcount_caveat_is_parenthetical(db, artists):
    from backend.services import venue_pitch as vp
    html = vp.render_pitch(
        "Cannons",
        {"target_date": "2026-12-03", "city": "Ventura", "state": "CA"},
        {"yes": {"replies": 2, "heads": 2}, "maybe": {"replies": 0, "heads": 0},
         "no": {"replies": 0}},
        "Can you take this?", "https://x/?t=T")
    assert "(These are replies, not ticket sales" in html
    assert "intend to come.)" in html


def test_the_pay_field_offers_the_venues_own_default(db, artists):
    """*"For Pay, default enter their default pay."* Only VENUES carry a
    pay on file in this codebase -- artists have none -- so that is the
    venue's own Default Pay, which is also the only sensible default on a
    form the venue is filling in."""
    from backend.routes import showcases as sc
    a = artists[0]
    vid, email, _u = _ready_venue(db)
    db.execute(text("UPDATE venues SET default_pay_dollars = 400 WHERE id = :v"),
               {"v": vid})
    db.commit()
    p = _pitched(db, a, venue_email=email)
    view = sc.public_pitch_reply_view(token=p["token"], request=None, db=db)
    assert view["default_pay"][""] == 400.0, view["default_pay"]


def test_a_rate_card_prices_the_line_up_the_venue_picks(db, artists):
    """A card prices Solo differently from Full Band, and the line-up is
    chosen on this very screen -- so the default is keyed by it."""
    from backend.routes import showcases as sc
    from backend.services import gig_pay as gp
    a = artists[0]
    vid, email, _u = _ready_venue(db)
    db.execute(text("UPDATE artists SET artist_type = 'Live Band' WHERE id = :i"),
               {"i": a["artist_id"]})
    db.execute(text("UPDATE venues SET default_pay_dollars = 300 WHERE id = :v"),
               {"v": vid})
    db.commit()
    # `cells` is an iterable of (artist_type, lineup_or_None, cents).
    gp.set_rate_card(db, vid, [("Live Band", "Solo", 20000),
                               ("Live Band", "Full Band", 50000)])
    db.commit()
    p = _pitched(db, a, venue_email=email)
    view = sc.public_pitch_reply_view(token=p["token"], request=None, db=db)
    assert view["default_pay"]["Solo"] == 200.0, view["default_pay"]
    assert view["default_pay"]["Full Band"] == 500.0, view["default_pay"]
    # ...and the flat Default Pay is still the fallback for no preference.
    assert view["default_pay"][""] == 300.0, view["default_pay"]


def test_a_venue_with_no_account_is_offered_no_figure(db, artists):
    """The common case on a cold pitch. A guessed number on a form about
    money is worse than a blank one -- which is why the "350" placeholder
    is gone rather than replaced by another invented figure."""
    from backend.routes import showcases as sc
    a = artists[0]
    p = _pitched(db, a, venue_email="stranger@nowhere.example")
    view = sc.public_pitch_reply_view(token=p["token"], request=None, db=db)
    assert view["default_pay"] == {}, view["default_pay"]


def test_a_switched_off_rate_card_cannot_price_this(db, artists):
    """Read through `gig_pay.rate_card`, never from `venue_default_fees`
    directly: that one gate is what keeps a card a venue turned off from
    pricing anything."""
    from backend.routes import showcases as sc
    from backend.services import gig_pay as gp
    import backend.services.gig_pay as _gp_mod
    a = artists[0]
    vid, email, _u = _ready_venue(db)
    db.execute(text("UPDATE artists SET artist_type = 'Live Band' WHERE id = :i"),
               {"i": a["artist_id"]})
    db.commit()
    gp.set_rate_card(db, vid, [("Live Band", "Solo", 20000)])
    db.commit()
    p = _pitched(db, a, venue_email=email)
    # The one gate, stubbed as "off", stands in for however
    # `rate_card_enabled` is wired at the time.
    import pytest as _pt
    orig = _gp_mod.rate_card
    try:
        _gp_mod.rate_card = lambda *x, **k: {}
        view = sc.public_pitch_reply_view(token=p["token"], request=None, db=db)
    finally:
        _gp_mod.rate_card = orig
    assert "Solo" not in view["default_pay"], view["default_pay"]


# ── an agreed night is findable without the link ─────────────────────────
#
# 2026-11-24, the owner, having signed in from a pitch email and picked
# his venue: *"i chose Venue Demo, it took me to the calendar and that's
# it. so, i don't see the gig, or anything."*
#
# A pitch is addressed to an EMAIL. Until Confirm nothing tied the agreed
# night to a venue, so the `?pitch=` link was the only route to it -- one
# dismissed dialog, or one browser that ate it, and the night was
# unreachable with the artist waiting on an offer that could no longer be
# sent. `proposal()` now claims the pitch for the venue that opens it, and
# the calendar reads a standing list.

def test_opening_a_pitch_claims_it_for_that_venue(db, artists):
    from backend.services import showcase_booking as sb
    a = artists[0]
    vid, email, _u = _ready_venue(db)
    db.execute(text("UPDATE artists SET artist_type = 'Live Band' WHERE id = :i"),
               {"i": a["artist_id"]})
    db.commit()
    _row, p = _said_yes(db, a, vid, email)

    assert sb.pending_for_venue(db, vid) == [], "nothing is pending before it opens"
    sb.proposal(db, vid, p["reply_token"])
    got = sb.pending_for_venue(db, vid)
    assert len(got) == 1, got
    assert got[0]["artist_name"] == a["name"]
    assert got[0]["token"] == p["reply_token"]
    assert "venue_id=%d" % vid in got[0]["url"]
    assert "pitch=%s" % p["reply_token"] in got[0]["url"]


def test_the_night_carries_the_figure_into_the_banner(db, artists):
    from backend.services import showcase_booking as sb
    from backend.services import venue_pitch as vp
    a = artists[0]
    vid, email, _u = _ready_venue(db)
    db.execute(text("UPDATE artists SET artist_type = 'Live Band' WHERE id = :i"),
               {"i": a["artist_id"]})
    db.commit()
    _row, p = _said_yes(db, a, vid, email)
    vp.agree_terms(db, p, pay=200, start_time="19:00", end_time="22:00")
    sb.proposal(db, vid, p["reply_token"])
    got = sb.pending_for_venue(db, vid)[0]
    assert float(got["agreed_pay"]) == 200.0
    assert got["start_time"] == "19:00"
    assert got["date"] == "2027-02-22"


def test_another_venue_never_sees_it(db, artists):
    """Scoped to `claimed_venue_id`, because a pitch is addressed to an
    email and an email is not an identity -- the owner's own three venues
    share one account."""
    from backend.services import showcase_booking as sb
    a = artists[0]
    v1, email, _u = _ready_venue(db)
    v2, _e2, _u2 = _ready_venue(db)
    db.execute(text("UPDATE artists SET artist_type = 'Live Band' WHERE id = :i"),
               {"i": a["artist_id"]})
    db.commit()
    _row, p = _said_yes(db, a, v1, email)
    sb.proposal(db, v1, p["reply_token"])
    assert len(sb.pending_for_venue(db, v1)) == 1
    assert sb.pending_for_venue(db, v2) == [], (
        "a venue that never opened this pitch is offered the night")


def test_the_first_venue_to_open_it_keeps_it(db, artists):
    """First-wins: two venues cannot both be sent one token, so a second
    claim is the same account opening it from elsewhere -- and moving the
    night would take it off the calendar already being used for it."""
    from backend.services import showcase_booking as sb
    a = artists[0]
    v1, email, _u = _ready_venue(db)
    v2, _e2, _u2 = _ready_venue(db)
    db.execute(text("UPDATE artists SET artist_type = 'Live Band' WHERE id = :i"),
               {"i": a["artist_id"]})
    db.commit()
    _row, p = _said_yes(db, a, v1, email)
    sb.proposal(db, v1, p["reply_token"])
    sb.proposal(db, v2, p["reply_token"])
    assert len(sb.pending_for_venue(db, v1)) == 1, "the first venue lost it"
    assert sb.pending_for_venue(db, v2) == []


def test_once_it_is_on_the_calendar_it_leaves_the_banner(db, artists,
                                                         monkeypatch):
    """Otherwise the banner nags about a night that is already posted."""
    from backend.services import showcase_booking as sb
    from backend.services import venue_lineup as vl
    a = artists[0]
    vid, email, vuser = _ready_venue(db)
    _row, p = _said_yes(db, a, vid, email)
    sb.proposal(db, vid, p["reply_token"])
    assert len(sb.pending_for_venue(db, vid)) == 1

    monkeypatch.setattr(vl, "invite_to_slot", lambda *x, **k: True)
    sb.confirm(db, vid, p["reply_token"], vuser, pay=350)
    assert sb.pending_for_venue(db, vid) == [], (
        "the night is on the calendar and still being advertised as pending")


def test_a_declined_pitch_is_never_pending(db, artists):
    from backend.services import showcase_booking as sb
    a = artists[0]
    vid, email, _u = _ready_venue(db)
    db.execute(text("UPDATE artists SET artist_type = 'Live Band' WHERE id = :i"),
               {"i": a["artist_id"]})
    db.commit()
    _row, p = _said_yes(db, a, vid, email)
    sb.proposal(db, vid, p["reply_token"])
    db.execute(text("UPDATE showcase_venue_pitches SET reply = 'no' WHERE id = :i"),
               {"i": p["id"]})
    db.commit()
    assert sb.pending_for_venue(db, vid) == []


def test_the_pending_endpoint_is_access_gated(db, artists):
    from backend.routes import showcases as sc
    a = artists[0]
    vid, email, _u = _ready_venue(db)
    _row, _p = _said_yes(db, a, vid, email)
    with pytest.raises(HTTPException) as e:
        sc.venue_pending_pitches(venue_id=vid, user=a["user"], db=db)
    assert e.value.status_code in (403, 404), e.value.status_code


# ── a booking inbox that is not a login address ──────────────────────────
#
# 2026-11-24, the owner: *"i used a new email to send the gig pitch to the
# venue...so maybe that was the issue...but we should account for that."*
#
# It was the issue, and it is the normal case: a venue's booking inbox is
# routinely not the address its GigsFill account was opened with
# (bookings@ versus somebody's own mailbox). So the email lookup missed
# and every pitch to that address took the long way round through
# sign-in, every time.

def test_a_claimed_booking_address_is_remembered(db, artists):
    """Taken from the VENUE's own prior action, not inferred: the claim is
    written when somebody authenticated as that venue opened a pitch sent
    to this address and chose that venue for it."""
    from backend.routes import showcases as sc
    from backend.services import showcase_booking as sb
    a = artists[0]
    vid, _login_email, _u = _ready_venue(db)
    booking = "bookings-%s@theroom.example" % uuid.uuid4().hex[:6]
    db.execute(text("UPDATE artists SET artist_type = 'Live Band' WHERE id = :i"),
               {"i": a["artist_id"]})
    db.commit()

    # Before anyone claims it, that inbox reaches no GigsFill venue.
    assert sc._venue_for_email(db, booking) is None

    _row, p = _said_yes(db, a, vid, booking)
    sb.proposal(db, vid, p["reply_token"])     # the venue opens it

    got = sc._venue_for_email(db, booking)
    assert got and got["id"] == vid, got


def test_an_unclaimed_cold_pitch_is_still_a_stranger(db, artists):
    """The positive control, and the thing that keeps this from being an
    identity guess: a pitch nobody has claimed must resolve to nothing."""
    from backend.routes import showcases as sc
    a = artists[0]
    vid, _e, _u = _ready_venue(db)
    booking = "cold-%s@elsewhere.example" % uuid.uuid4().hex[:6]
    _row, _p = _said_yes(db, a, vid, booking)       # sent, never opened
    assert sc._venue_for_email(db, booking) is None


def test_the_login_address_still_wins(db, artists):
    """Order matters: the account's own address is the stronger answer, so
    a stale claim can never shadow it."""
    from backend.routes import showcases as sc
    from backend.services import showcase_booking as sb
    a = artists[0]
    v1, login_email, _u = _ready_venue(db)
    v2, _e2, _u2 = _ready_venue(db)
    db.execute(text("UPDATE artists SET artist_type = 'Live Band' WHERE id = :i"),
               {"i": a["artist_id"]})
    db.commit()
    # A pitch to v1's LOGIN address, claimed by the other venue.
    _row, p = _said_yes(db, a, v1, login_email)
    sb.proposal(db, v2, p["reply_token"])
    got = sc._venue_for_email(db, login_email)
    assert got and got["id"] == v1, (
        "a claim shadowed the account that owns this address: %r" % got)


def test_a_tombstoned_venue_is_not_remembered(db, artists):
    from backend.routes import showcases as sc
    from backend.services import showcase_booking as sb
    a = artists[0]
    vid, _e, _u = _ready_venue(db)
    booking = "gone-%s@theroom.example" % uuid.uuid4().hex[:6]
    db.execute(text("UPDATE artists SET artist_type = 'Live Band' WHERE id = :i"),
               {"i": a["artist_id"]})
    db.commit()
    _row, p = _said_yes(db, a, vid, booking)
    sb.proposal(db, vid, p["reply_token"])
    db.execute(text("UPDATE venues SET deleted_at = CURRENT_TIMESTAMP "
                    "WHERE id = :v"), {"v": vid})
    db.commit()
    assert sc._venue_for_email(db, booking) is None


def test_the_next_pitch_to_that_inbox_skips_the_sign_in(db, artists,
                                                        monkeypatch):
    """What the owner actually gets out of it: the SECOND pitch to the same
    booking inbox lands the venue straight on its own calendar."""
    from backend.routes import showcases as sc
    from backend.services import showcase_booking as sb
    a = artists[0]
    vid, _e, _u = _ready_venue(db)
    booking = "bk-%s@theroom.example" % uuid.uuid4().hex[:6]
    db.execute(text("UPDATE artists SET artist_type = 'Live Band' WHERE id = :i"),
               {"i": a["artist_id"]})
    db.commit()

    _row1, p1 = _said_yes(db, a, vid, booking, date="2027-03-03")
    sb.proposal(db, vid, p1["reply_token"])        # claimed by the venue

    # A second, separate pitch to the same inbox.
    _row2, p2 = _said_yes(db, a, vid, booking, date="2027-04-04")
    monkeypatch.setattr(
        "backend.services.venue_pitch.notify_artist_of_reply",
        lambda *args, **kw: True)
    view = sc.public_pitch_reply(
        token=p2["reply_token"], request=None,
        payload={"reply": "yes", "pay": "300"}, db=db)
    assert view["next"]["kind"] == "venue", view["next"]
    assert "venue_id=%d" % vid in view["next"]["url"]


def test_the_pending_night_banner_does_the_work_in_one_click():
    """Drives the real banner block in jsdom.

    The owner: *"clicking made the page refresh, but no gig on the
    calendar. So, question is, this button I would think should add the
    gig with all the details correctly into the venue calendar."*

    It was a link to the Confirm dialog, which by then re-asked nothing --
    the venue typed the pay, times and line-up on the reply page before
    saying yes -- and which the journal showed fetching `200 OK` and then
    never rendering, twice, on a browser this cannot reproduce. The button
    posts the confirm itself.
    """
    if not shutil.which("node"):
        pytest.skip("node not available")
    script = os.path.join(ROOT_DIR, "tests", "js",
                          "the_pending_night_banner.js")
    res = subprocess.run(["node", script], capture_output=True, text=True,
                         timeout=120, cwd=ROOT_DIR)
    assert res.returncode == 0, res.stdout + res.stderr
    for needed in ("it asked for the pending list",
                   "and the figure already agreed",
                   "there is a button, not a link",
                   "labelled as the owner asked",
                   "it posted the confirm",
                   "to this venue and this pitch",
                   "sending no pay, so the agreed figure stands",
                   "and no Confirm dialog in the way",
                   "the reason is surfaced",
                   "the button comes back",
                   "the banner is empty",
                   "no error modal",
                   "each carrying its own pitch"):
        assert needed in res.stdout, (
            "the suite no longer covers %r:\n%s" % (needed, res.stdout))
    assert "ALL PASS" in res.stdout, res.stdout


def test_everything_about_artists_is_on_the_my_artists_tab():
    """Drives the real page and the real roster code in jsdom.

    2026-11-24, the owner, having hunted for the button: *"where is the
    Invite Artists button on the Venue page? I see it in the upper right
    corner drop down menu, but i thought we had it listed on the My
    Artists tab page too?"* -- then *"should we combine this page with the
    Invite Artists tab under Settings? so anthing dealing with Artists are
    on one page"*, and, once both sections were there, *"lose the Invite
    Artist button in the top section, no need to have it twice."*

    It had never been on that page: the two live entry points were the
    user dropdown and Settings -> Invite Artists, buried under a tab
    called "Settings". What IS on My Artists is a per-artist "Invite as
    Preferred Artist" -- a different job with a nearly identical name,
    which is most of why it felt like it should be here.

    The move keeps every element id, which is what lets
    `venue-email-center.js:loadInvitedArtists` work untouched; only its
    trigger moved onto `switchTab('artists')`.
    """
    if not shutil.which("node"):
        pytest.skip("node not available")
    script = os.path.join(ROOT_DIR, "tests", "js", "artists_live_on_one_tab.js")
    res = subprocess.run(["node", script], capture_output=True, text=True,
                         timeout=120, cwd=ROOT_DIR)
    assert res.returncode == 0, res.stdout + res.stderr
    for needed in ("one on the page, not two",
                   "none in the roster header",
                   "the one that stays is beside the invited list",
                   "the roster rendered rows at all",
                   "only ten of the twenty-five are on screen",
                   "it names how many are hidden",
                   "expanding shows the rest",
                   "boundary: ten is not \"more\"",
                   "the invited list is in the artists tab",
                   "and not in the Settings tab any more",
                   "its counters came with it",
                   "and so is its sub-tab button",
                   # Repointed 2026-12-23. The JS check was
                   # `.ec-subtab.length === 3`, which pinned the number of
                   # sub-tabs left over after Invite Artists was removed --
                   # so adding Licensing reddened this test about a
                   # different feature. It asserts the three by NAME now,
                   # which is the property, and this list follows it.
                   "the preferences sub-tab is still reachable",
                   "the notifications sub-tab is still reachable",
                   "the sendemail sub-tab is still reachable",
                   "every other tab panel still exists",
                   "switchTab(\"artists\") asks for the invited list",
                   "and another tab does not"):
        assert needed in res.stdout, (
            "the suite no longer covers %r:\n%s" % (needed, res.stdout))
    assert "ALL PASS" in res.stdout, res.stdout


# ── a venue's TEAM hears about a preferred request, not just the owner ───
#
# 2026-11-24, found while checking a real demo: Wolfe Canyon is owned by
# the founder's account with the venue's own manager on it as a `member`.
# Fridays Past asked to be preferred; the manager got the EMAIL and had
# ZERO notifications, because this one path wrote a single row for
# `v.user_id` while the email beside it -- and six other notifications in
# the same file -- fan out through `get_all_entity_users`.
#
# The bell was empty for the one person who had to answer.

class _Tasks:
    """Stands in for FastAPI's BackgroundTasks.

    Collected, not run: `_send_request_emails` opens its own session and
    sends real mail. The emails already fan out correctly through
    `get_all_entity_users` -- it is the NOTIFICATION rows these tests are
    about, and they are written inline before the task is queued.
    """
    def __init__(self):
        self.queued = []

    def add_task(self, fn, *a, **kw):
        self.queued.append(fn)


def _pa_request(artist_id):
    """A real Request: this endpoint reads `artist_id` off the QUERY
    STRING, not the body, so a None stand-in gets an AttributeError."""
    from starlette.requests import Request
    return Request({"type": "http", "method": "POST", "path": "/",
                    "headers": [], "client": ("203.0.113.9", 0),
                    "query_string": ("artist_id=%d" % artist_id).encode()})


def _venue_with_a_manager(db):
    """A venue owned by one account with a second user on the team."""
    own = "owner-%s@room.example" % uuid.uuid4().hex[:6]
    mgr = "manager-%s@room.example" % uuid.uuid4().hex[:6]
    db.execute(text("INSERT INTO users (first_name, email, password) "
                    "VALUES ('Owner', :e, 'x')"), {"e": own})
    ouid = db.execute(text("SELECT id FROM users ORDER BY id DESC LIMIT 1")).scalar()
    db.execute(text("INSERT INTO users (first_name, email, password) "
                    "VALUES ('Manager', :e, 'x')"), {"e": mgr})
    muid = db.execute(text("SELECT id FROM users ORDER BY id DESC LIMIT 1")).scalar()
    db.execute(text("INSERT INTO venues (user_id, venue_name, city, state) "
                    "VALUES (:u, 'The Room', 'Shawnee', 'KS')"), {"u": ouid})
    vid = db.execute(text("SELECT id FROM venues ORDER BY id DESC LIMIT 1")).scalar()
    db.execute(text("""INSERT INTO entity_users
                         (entity_type, entity_id, user_id, role, added_by_user_id)
                       VALUES ('venue', :v, :u, 'member', :o)"""),
               {"v": vid, "u": muid, "o": ouid})
    db.commit()
    return {"venue_id": vid, "owner_uid": ouid, "manager_uid": muid}


def test_a_preferred_request_notifies_the_whole_venue_team(db, artists):
    from backend.routes import preferred_artists as pa
    a = artists[0]
    v = _venue_with_a_manager(db)
    pa.request_preferred_artist(
        venue_id=v["venue_id"], request=_pa_request(a["artist_id"]),
        background_tasks=_Tasks(),
        data={"artist_id": a["artist_id"], "request_note": "We'd love in."},
        user=a["user"], db=db)

    got = [r["user_id"] for r in db.execute(
        text("""SELECT user_id FROM notifications
                 WHERE notification_type = 'preferred_request'
                   AND venue_id = :v
                   AND title = 'New Preferred Artist Request'"""),
        {"v": v["venue_id"]}).mappings()]
    assert v["owner_uid"] in got, got
    assert v["manager_uid"] in got, (
        "the venue's manager got no notification, so the bell is empty for "
        "the person who has to answer: %r" % got)


def test_the_request_note_rides_along_to_each_of_them(db, artists):
    """A venue deciding on a cold request needs the artist's case. It was
    already in the single row; it has to survive the fan-out."""
    from backend.routes import preferred_artists as pa
    a = artists[0]
    v = _venue_with_a_manager(db)
    pa.request_preferred_artist(
        venue_id=v["venue_id"], request=_pa_request(a["artist_id"]),
        background_tasks=_Tasks(),
        data={"artist_id": a["artist_id"],
              "request_note": "We pack the room on Fridays."},
        user=a["user"], db=db)
    # Scoped by TITLE: the artist's own "you requested..." confirmation
    # carries the same `notification_type` and the same `venue_id`, so a
    # filter on those alone counts three and the fan-out looks wrong.
    msgs = [r["message"] for r in db.execute(
        text("""SELECT message FROM notifications
                 WHERE notification_type = 'preferred_request'
                   AND venue_id = :v
                   AND title = 'New Preferred Artist Request'"""),
        {"v": v["venue_id"]}).mappings()]
    assert len(msgs) == 2, msgs
    for m in msgs:
        assert "We pack the room on Fridays." in m, m
        assert a["name"] in m, m


def test_the_pitch_box_knows_our_venues():
    """`tests/js/the_pitch_box_knows_our_venues.js` drives the real
    showcase module: the venue-name box suggests GigsFill venues and warns
    when the typed room is already a member.

    2026-12-01, the owner asked for the autocomplete and for the send to be
    gated until the venue signs up. The gate is deliberately absent:
    `venue_pitch.py` opens by explaining this email exists FOR venues that
    have never heard of GigsFill, so blocking until they join switches it
    off for every venue it was written for. The test asserts the warning
    does NOT claim sending is blocked, which is the half that would
    otherwise drift back.
    """
    import pathlib
    import shutil
    import subprocess
    if not shutil.which("node"):
        import pytest
        pytest.skip("node not available")
    root = pathlib.Path(__file__).resolve().parents[1]
    res = subprocess.run(
        ["node", "tests/js/the_pitch_box_knows_our_venues.js"],
        capture_output=True, text=True, timeout=120, cwd=str(root))
    assert res.returncode == 0, res.stdout + res.stderr


def test_the_pitch_never_fills_in_the_bookers_address_from_our_database():
    """An artist must not be handed a venue person's email. That is the one
    leak `venues.booking_contact` exists to have closed, and an
    autocomplete is exactly where it would reopen: the lookup returns a
    venue, and prefilling the address field from it would be two lines.

    `/api/venues/public` does not serve an address, and the handler must
    not reach for one by any other route either.
    """
    import pathlib
    js = pathlib.Path(__file__).resolve().parents[1].joinpath(
        "app/static/js/showcase-actions.js").read_text()
    fn = js[js.index("function wireVenueNameLookup"):]
    fn = fn[:fn.index("window.gfShowcaseWireVenueLookup")]
    # It READS the address box, to relabel it when a member is matched
    # (2026-12-01) -- that is fine. What it must never do is WRITE a value
    # into the address or contact field, or reach for a venue person's
    # details from the lookup result.
    import re
    for writer in (r'gfsc-vemail"\)\s*\.value\s*=',
                   r'gfsc-vcontact"\)\s*\.value\s*=',
                   r'em\.value\s*=',
                   r'\bv\.email\b', r'\bv\.booking_contact\b',
                   r'\bv\.contact_name\b'):
        assert not re.search(writer, fn), (
            f"the venue lookup writes {writer!r} -- it fills in only the "
            f"venue NAME; the booker's address stays something the artist "
            f"already has")
    for leak in ("booking_contact", "contact_name"):
        assert leak not in fn, (
            f"the venue lookup references {leak!r}")

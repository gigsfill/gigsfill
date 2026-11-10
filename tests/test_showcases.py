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
import tempfile
import uuid
from pathlib import Path

import pytest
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

def test_pasting_a_list_requires_confirming_it_is_yours(db, artists):
    """Not a formality: this mail leaves the same domain that carries
    contracts and payout notices."""
    from backend.routes import showcases as sc
    with pytest.raises(HTTPException) as e:
        sc.add_contacts(request=None, payload={"contacts": "a@example.com"},
                        user=artists[0]["user"], db=db)
    assert status_of(e) == 400 and "your own" in e.value.detail


def test_pasting_a_list_stores_it(db, artists):
    from backend.routes import showcases as sc
    out = sc.add_contacts(
        request=None,
        payload={"contacts": "Jo Blog <jo@example.com>\nsam@example.com",
                 "confirm_own_list": True},
        user=artists[0]["user"], db=db)
    assert out["added"] == 2


def test_unsubscribing_needs_no_account_and_gives_nothing_away(db, artists):
    """Public by necessity, so it must answer identically whether or not
    the address was ever on the list."""
    from backend.routes import showcases as sc
    aid = artists[0]["artist_id"]
    sc.add_contacts(request=None,
                    payload={"contacts": "real@example.com", "confirm_own_list": True},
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
                    payload={"contacts": "Jo Blog <jo@example.com>",
                             "confirm_own_list": True},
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

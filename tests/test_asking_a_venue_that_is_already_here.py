"""An artist asking a GigsFill venue for a showcase night, in-platform.

2026-12-01, the owner, after the pitch box learned to recognise our own
venues: *"so now artist pitches a venue, but if venue is member of gigsfill
it asks them for a gig, but non member venue does what we currently do,
sends them an email asks them to signup etc"*, then *"venue getting showcase
notified thru messages, they should have approve button etc so user can make
decision immediately and it follows same path as we currently have to book
the gig"*.

**What is new is delivery, and only delivery.** The YES-to-a-night path
already existed end to end in `services/showcase_booking.py`, built on the
owner's own 11-24 words. It claims the venue, puts the night on the calendar
banner, takes the venue to the Confirm screen for the pay, creates the gig
with `skip_blast` and hands it to `venue_lineup.invite_to_slot`. None of that
is touched: `send_member_ask` mints the same pitch row with the same
`reply_token` and delivers it inside the platform.
"""
import pytest
from fastapi import HTTPException
from sqlalchemy import text

from backend.services import venue_pitch
from tests.conftest import create_real_table

ARTIST_USER = type("U", (), {"id": 811, "is_admin": "false",
                             "email": "band@x.test"})()
VENUE_OWNER = 812
VENUE_MGR = 813
ARTIST = 821
VENUE = 822


@pytest.fixture(scope="module", autouse=True)
def no_rate_limit():
    """slowapi's decorator demands a real Request unless it is disabled."""
    from backend.rate_limiter import limiter
    was, limiter.enabled = limiter.enabled, False
    yield
    limiter.enabled = was


@pytest.fixture
def world(db, monkeypatch):
    create_real_table(db, "showcase_venue_pitches", "artist_showcases",
                      "venue_artist_bans", constraints=True)
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password_hash)
        VALUES (811, 'Band', 'Owner', 'band@x.test', 'h'),
               (812, 'Val', 'Owner', 'owner@room.test', 'h'),
               (813, 'Mo', 'Manager', 'mgr@room.test', 'h')"""))
    db.execute(text("""
        INSERT INTO artists (id, user_id, name, city, state)
        VALUES (:a, 811, 'Fridays Past', 'Ventura', 'CA')"""), {"a": ARTIST})
    db.execute(text("""
        INSERT INTO venues (id, user_id, venue_name, city, state, is_live,
                            is_test)
        VALUES (:v, 812, 'The Aztec', 'Shawnee', 'KS', 1, 0)"""), {"v": VENUE})
    db.execute(text("""
        INSERT INTO entity_users (entity_type, entity_id, user_id, role)
        VALUES ('venue', :v, 813, 'member')"""), {"v": VENUE})
    db.execute(text("""
        INSERT INTO artist_showcases (id, artist_id, slug, target_date,
                                      start_time, end_time, city, state,
                                      status)
        VALUES (900, :a, 'fp-feb-14', '2027-02-14', '20:00', '23:00',
                'Ventura', 'CA', 'open')"""), {"a": ARTIST})
    db.commit()
    # No real mail from a test.
    sent = []
    import backend.services.venue_pitch as vp
    monkeypatch.setattr(vp, "_email_member_ask",
                        lambda *a, **k: sent.append(a))
    db.sent_mail = sent
    return db


def _ask(db, **kw):
    return venue_pitch.send_member_ask(
        db, ARTIST, 900, VENUE, message=kw.pop("message", "Forty said yes."),
        **kw)


def _pitch(db):
    return db.execute(text(
        "SELECT * FROM showcase_venue_pitches WHERE showcase_id = 900"
    )).mappings().first()


def _notes(db):
    return db.execute(text("""
        SELECT user_id, notification_type, title, message, action_token,
               entity_type, entity_id, artist_id
          FROM notifications WHERE notification_type = 'showcase_ask'
         ORDER BY user_id""")).mappings().all()


# ── the record it leaves ──────────────────────────────────────────────────

def test_it_writes_the_same_pitch_row_the_email_path_writes(world):
    """Same table, same token, so everything downstream is untouched."""
    out = _ask(world)
    row = _pitch(world)
    assert row is not None
    assert row["reply_token"] == out["reply_token"]
    assert row["sent"] == 1
    assert row["artist_id"] == ARTIST and row["showcase_id"] == 900


def test_the_venue_is_claimed_up_front(world):
    """A cold pitch is addressed to an email, and an email is not an
    identity, so `_claim_for_venue` has to wait and see who opens the
    token. Here the artist picked the venue out of our own search, so the
    claim is known before anything is sent -- which is also what puts the
    night on this venue's calendar banner (`pending_for_venue` is scoped to
    `claimed_venue_id`)."""
    _ask(world)
    assert _pitch(world)["claimed_venue_id"] == VENUE


def test_the_claim_is_compatible_with_the_yes_path(world):
    """`_claim_for_venue` is first-wins and a no-op on an already-claimed
    row, so the existing YES handler runs unchanged over the top."""
    from backend.services import showcase_booking as sb
    _ask(world)
    row = _pitch(world)
    sb._claim_for_venue(world, dict(row), VENUE)
    assert _pitch(world)["claimed_venue_id"] == VENUE


def test_no_venue_address_is_stored(world):
    """`already_pitched` returns `venue_email` to the ARTIST, so writing a
    member venue's address there would hand an artist a venue person's
    email -- the leak `venues.booking_contact` exists to have closed. And
    none is needed: delivery is in-app."""
    _ask(world)
    row = _pitch(world)
    # Empty, not null: the column is NOT NULL and rebuilding the table to
    # relax that is a migration this does not need. Empty is the honest
    # value -- there is no address.
    assert not row["venue_email"], row["venue_email"]
    assert "@" not in (row["venue_email"] or ""), (
        "an address was stored for a member venue")
    assert row["venue_name"] == "The Aztec"
    shown = venue_pitch.already_pitched(world, 900)
    assert shown and not shown[0]["venue_email"]
    assert shown[0]["venue_name"] == "The Aztec"


# ── who hears about it ───────────────────────────────────────────────────

def test_the_whole_venue_team_is_told_each_with_the_token(world):
    """A decision row only the owner could act on is the bug
    `notify_venue_team` exists to end. The token authorises the DECISION,
    not the person."""
    out = _ask(world)
    rows = _notes(world)
    assert [r["user_id"] for r in rows] == [VENUE_OWNER, VENUE_MGR]
    for r in rows:
        assert r["action_token"] == out["reply_token"], (
            "a venue user got a row with no token, so their Approve button "
            "has nothing to act on")


def test_the_row_is_stamped_as_the_venues(world):
    """Or it shows on the artist page of whoever manages both sides."""
    _ask(world)
    for r in _notes(world):
        assert r["entity_type"] == "venue"
        assert r["entity_id"] == VENUE


def test_the_row_names_the_act_and_the_date(world):
    _ask(world)
    r = _notes(world)[0]
    assert "Fridays Past" in r["title"]
    assert r["artist_id"] == ARTIST
    assert "Approve" in r["message"]


def test_the_team_is_emailed_too(world):
    """Whoever is not looking at the site."""
    _ask(world)
    assert world.sent_mail, "nobody was emailed"


def test_a_failed_notification_does_not_lose_the_ask(world, monkeypatch):
    """The row is written and answerable before anybody is told."""
    from backend.services import notification_service as ns
    monkeypatch.setattr(ns, "notify_venue_team",
                        lambda *a, **k: (_ for _ in ()).throw(
                            RuntimeError("down")))
    out = _ask(world)
    assert out["sent"] is True
    assert _pitch(world)["reply_token"] == out["reply_token"]


# ── what it refuses ──────────────────────────────────────────────────────

def test_a_hidden_venue_is_refused(world):
    """A venue that has not switched itself live is nobody else's to see,
    and that takes no exceptions -- an ask it cannot be told about is
    worse than no button."""
    world.execute(text("UPDATE venues SET is_live = 0 WHERE id = :v"),
                  {"v": VENUE})
    world.commit()
    with pytest.raises(ValueError) as e:
        _ask(world)
    assert "not taking enquiries" in str(e.value)
    assert _pitch(world) is None


def test_a_banned_act_is_refused_without_saying_so(world):
    """A ban exists so the act cannot reach the venue; naming it would tell
    them they are banned."""
    world.execute(text("""INSERT INTO venue_artist_bans
            (venue_id, artist_id, banned_by) VALUES (:v, :a, 812)"""),
        {"v": VENUE, "a": ARTIST})
    world.commit()
    with pytest.raises(ValueError) as e:
        _ask(world)
    assert "banned" not in str(e.value).lower()
    assert _pitch(world) is None


def test_a_deleted_venue_is_refused(world):
    world.execute(text("UPDATE venues SET deleted_at = '2026-01-01' "
                       "WHERE id = :v"), {"v": VENUE})
    world.commit()
    with pytest.raises(ValueError):
        _ask(world)


def test_an_empty_message_is_refused(world):
    with pytest.raises(ValueError):
        _ask(world, message="   ")


def test_it_counts_against_the_same_daily_cap(world):
    """A cap a second door walks around is not a cap. The limit exists
    because a shared sending domain and "ask whoever you like" do not
    mix, and an in-app ask emails the team too."""
    for i in range(venue_pitch.MAX_PITCHES_PER_DAY):
        world.execute(text("""INSERT INTO showcase_venue_pitches
                (artist_id, showcase_id, venue_email, sent, created_at)
                VALUES (:a, 900, :e, 1, CURRENT_TIMESTAMP)"""),
            {"a": ARTIST, "e": f"v{i}@x.test"})
    world.commit()
    with pytest.raises(ValueError) as e:
        _ask(world)
    assert str(venue_pitch.MAX_PITCHES_PER_DAY) in str(e.value)


def test_another_artists_showcase_is_not_askable(world):
    with pytest.raises(ValueError):
        venue_pitch.send_member_ask(world, 99999, 900, VENUE, message="hi")


# ── the buttons on the venue's row ───────────────────────────────────────

def _ac():
    import pathlib
    return pathlib.Path(__file__).resolve().parents[1].joinpath(
        "app/static/js/activity-center.js").read_text()


def test_the_venues_row_carries_approve_and_a_decline():
    js = _ac()
    assert "notification_type === 'showcase_ask'" in js
    i = js.index("notification_type === 'showcase_ask'")
    block = js[i:i + 1400]
    assert "openShowcaseAsk" in block
    assert "declineShowcaseAsk" in block
    assert ">Approve<" in block


def test_the_buttons_are_venue_side_only():
    """`showcase_ask` is written to the venue, and both pages load this
    module -- the artist who SENT it must not see an Approve button for
    their own ask."""
    js = _ac()
    i = js.index("notification_type === 'showcase_ask'")
    assert "this.isVenue" in js[max(0, i - 120):i], (
        "the Approve button is drawn on the artist's page too")


def test_approve_opens_the_existing_decision_screen_rather_than_posting_yes():
    """The reply endpoint takes the terms WITH the yes, deliberately --
    *"collect terms first, then send the yes"* -- because the pitch names
    no pay and a yes recorded without one commits the venue to a figure
    they never saw. So Approve navigates to the screen that collects them,
    which is also "the same path as we currently have to book the gig"."""
    js = _ac()
    fn = js[js.index("openShowcaseAsk(token)"):]
    fn = fn[:fn.index("async declineShowcaseAsk")]
    assert "showcase-reply.html?t=" in fn
    assert "reply: 'yes'" not in fn and '"yes"' not in fn, (
        "Approve records a yes with no terms attached")


def test_decline_posts_straight_through_and_leaves_the_cleanup_to_the_server():
    """A no carries no terms, so it is a real one-click answer -- and the
    row goes, because a live Approve button on a settled ask is the
    dead-button shape this repo keeps finding.

    But NOT from here. This handler deleted the one row it was looking at,
    and `notify_venue_team` writes one per venue person, so every
    colleague kept a live pair of buttons on a settled ask. The server
    clears them by token; this reloads.
    """
    js = _ac()
    fn = js[js.index("async declineShowcaseAsk"):]
    fn = fn[:fn.index("async acceptEntityInvite")]
    assert "reply: 'no'" in fn
    assert "/api/public/showcase-pitch/" in fn
    assert "/api/notifications/" not in fn, (
        "deleting by notification id clears one person's row and leaves "
        "the rest of the venue team holding live buttons")
    assert "loadNotifications" in fn, (
        "nothing refreshes, so the answered row stays on screen until a "
        "reload -- which reads as a dead button either way")
    assert "showConfirm" in fn, "a decline with no confirmation"


# ── the artist's dialog picks its path ───────────────────────────────────

def _sc():
    import pathlib
    return pathlib.Path(__file__).resolve().parents[1].joinpath(
        "app/static/js/showcase-actions.js").read_text()


def test_the_dialog_asks_in_platform_when_the_venue_is_ours():
    """Both paths exist, and the in-platform one is reached by asking
    whether a member was matched.

    The CONDITION is the assertion, not the call's presence: a first draft
    checked only that `/venue-ask` appeared somewhere near
    `venue_id: member.id`, and a mutation changing `if (member)` to
    `if (false)` left both strings exactly where they were and passed.
    """
    import re
    js = _sc()
    assert "/venue-ask" in js and "/venue-pitch" in js, (
        "one of the two paths is gone")
    i = js.index('"/api/showcases/" + showcaseId + "/venue-ask"')
    assert "venue_id: member.id" in js[i:i + 300]

    # The branch that reaches it, in the ~200 characters before the call.
    guard = js[max(0, i - 220):i]
    assert re.search(r"if\s*\(\s*member\s*\)\s*\{", guard), (
        "the in-platform path is not gated on having matched a member "
        "venue: %r" % guard[-160:])

    # And the cold path is the else of the same branch, not a second
    # independent test that could both fire or neither. Searched AFTER the
    # member call: `/venue-pitch` also appears in the draft fetch higher up
    # the file, and `index` finds that one.
    j = js.index('"/api/showcases/" + showcaseId + "/venue-pitch"', i)
    assert re.search(r"\}\s*else\s*\{", js[max(0, j - 220):j]), (
        "the email path is not the else of the member branch")


def test_the_email_address_is_only_required_for_a_stranger():
    js = _sc()
    i = js.index("var member = _matchedMemberVenue;")
    block = js[i:i + 400]
    assert "if (!member && val(\"gfsc-vemail\")" in block, (
        "a member ask still demands an address it does not use")


def test_the_match_is_cleared_when_the_dialog_opens():
    """`_matchedMemberVenue` is module level and the dialog is rebuilt on
    every open, so a stale match would send the previous venue's ask to a
    freshly typed stranger."""
    js = _sc()
    i = js.index('wireVenueNameLookup("gfsc-vname", redraw)')
    assert "_matchedMemberVenue = null;" in js[max(0, i - 400):i]


def test_the_note_says_which_path_is_about_to_happen():
    """One button meaning two things with no visible difference is worse
    than either of them."""
    js = _sc()
    fn = js[js.index("function showNoteFor"):]
    fn = fn[:fn.index("function clearNote")]
    assert "inside " in fn and "GigsFill</strong>" in fn
    assert "Approve button" in fn
    assert "no email address is needed" in fn


# ── the act's own words have to reach somebody ───────────────────────────

def test_the_email_is_a_template_the_operator_can_read(world):
    """The owner's standing rule: *"all communications to users should be in
    email templates so I can always see what is going out."* The showcase
    feature's OTHER mail is hand-assembled by exception (the blast, the
    cold pitch and the confirmation are composed from the act's own text);
    this one is plain prose around a message, which is exactly the case the
    rule is for."""
    from backend.email_templates import TEMPLATES
    assert "showcase_member_ask" in TEMPLATES
    body = TEMPLATES["showcase_member_ask"]["body"]
    assert "{{message}}" in body, (
        "the template does not carry the act's own words")
    assert "{{reply_url}}" in body and "{{headcount}}" in body


def test_the_senders_variables_match_what_the_template_declares(world):
    import re
    from backend.email_templates import TEMPLATES
    captured = {}
    import backend.services.venue_pitch as vp
    real = vp._email_member_ask
    try:
        vp._email_member_ask = lambda db, vid, variables, s, b: captured.update(
            variables)
        _ask(world, message="Forty said yes and they all drink.")
    finally:
        vp._email_member_ask = real
    t = TEMPLATES["showcase_member_ask"]
    declared = set(re.findall(r"\{\{[#/]?(\w+)\}\}", t["body"] + t["subject"]))
    assert declared <= set(captured), declared - set(captured)
    assert captured["message"] == "Forty said yes and they all drink.", (
        "the act's message is not passed to the email")


def test_the_decision_screen_shows_the_act_s_message(world):
    """2026-12-01, found on the dive. The reply page never showed the
    pitch body: the COLD path got away with it because the venue had just
    read the message in the email they clicked from, and the member path
    did not, because its notification carries a generated sentence. So an
    artist typed words that reached nobody."""
    from backend.routes import showcases as sc
    _ask(world, message="We can bring forty.")
    row = _pitch(world)
    view = sc._pitch_reply_view(world, dict(row))
    assert view.get("message") == "We can bring forty.", view.get("message")


def test_the_reply_page_renders_that_message():
    """A field nothing draws is a field nobody reads."""
    import pathlib
    html = pathlib.Path(__file__).resolve().parents[1].joinpath(
        "app/showcase-reply.html").read_text()
    assert "function note()" in html
    assert "data.message" in html
    # On BOTH views -- the yes screen and the no screen -- since a venue
    # deciding either way is deciding about what was asked.
    assert html.count("note() + headcount()") == 2, (
        "one of the two decision views does not show the message")
    i = html.index("function note()")
    fn = html[i:i + 700]
    assert "esc(raw)" in fn, "the act's message is injected unescaped"


# ── one ask per venue per night ───────────────────────────────────────────

def test_the_same_venue_cannot_be_asked_twice_about_one_night(world):
    """Found on the dive. The cold path leaves a duplicate to the artist's
    judgement -- `already_pitched` shows them who they have asked, and a
    second email is merely embarrassing. A second MEMBER ask mints a second
    token and a second Activity Center row with its own Approve button, so
    the venue sees the night twice and answering one leaves the other live:
    a dead button on a settled ask."""
    _ask(world)
    with pytest.raises(ValueError) as e:
        _ask(world)
    assert "already asked" in str(e.value)
    assert "The Aztec" in str(e.value)
    rows = world.execute(text(
        "SELECT COUNT(*) FROM showcase_venue_pitches "
        " WHERE showcase_id = 900 AND claimed_venue_id = :v"),
        {"v": VENUE}).scalar()
    assert rows == 1, "a second decision row was created"


def test_a_venue_that_passed_is_told_so_not_asked_again(world):
    _ask(world)
    world.execute(text("""UPDATE showcase_venue_pitches SET reply = 'no'
                           WHERE showcase_id = 900"""))
    world.commit()
    with pytest.raises(ValueError) as e:
        _ask(world)
    assert "passed on this date" in str(e.value)


def test_a_venue_that_said_yes_is_not_asked_again(world):
    _ask(world)
    world.execute(text("""UPDATE showcase_venue_pitches SET reply = 'yes'
                           WHERE showcase_id = 900"""))
    world.commit()
    with pytest.raises(ValueError) as e:
        _ask(world)
    assert "already said yes" in str(e.value)


def test_a_different_venue_is_still_askable(world):
    """The guard is per (night, venue), not per night -- shopping a date
    around is the entire point of the feature."""
    _ask(world)
    world.execute(text("""
        INSERT INTO venues (id, user_id, venue_name, city, state, is_live,
                            is_test)
        VALUES (8231, 812, 'The Other Room', 'Shawnee', 'KS', 1, 0)"""))
    world.commit()
    out = venue_pitch.send_member_ask(world, ARTIST, 900, 8231,
                                      message="Forty said yes.")
    assert out["sent"] is True


# ── what the artist is told when the venue answers ───────────────────────

def test_the_artist_is_not_told_a_member_venue_must_sign_up(world):
    """Found on the dive, and the worst of the three.

    `reply_vars` decided member-or-not by looking the venue up with the
    pitch's EMAIL. A member ask stores no address, so the lookup missed and
    the artist's reply email said *"they are setting their venue up on
    GigsFill now"* about a venue that had been a member all along --
    confidently wrong, which is worse than vague.

    `claimed_venue_id` is the better signal for both paths: a cold venue
    claims the token when it opens the reply page, which happens before any
    answer is recorded.
    """
    _ask(world)
    row = _pitch(world)
    v = venue_pitch.reply_vars(world, dict(row), "yes")
    assert v["venue_on_gigsfill"] == "yes", v
    assert not v["venue_needs_signup"], (
        "the artist is told a member venue is still signing up")


def test_a_cold_pitch_still_reads_as_needing_signup(world):
    """The other half of the same branch -- a stranger really does."""
    row = dict(_pitch(world) or {})
    world.execute(text("""INSERT INTO showcase_venue_pitches
            (artist_id, showcase_id, venue_name, venue_email, sent,
             reply_token, body)
            VALUES (:a, 900, 'The Mint', 'booking@mint.test', 1, 'tok-cold',
                    'hello')"""), {"a": ARTIST})
    world.commit()
    cold = world.execute(text(
        "SELECT * FROM showcase_venue_pitches WHERE reply_token = 'tok-cold'"
    )).mappings().first()
    v = venue_pitch.reply_vars(world, dict(cold), "yes")
    assert v["venue_needs_signup"] == "yes", v
    assert not v["venue_on_gigsfill"]


def test_the_reply_email_prints_no_empty_address(world):
    """The templates printed `{{venue_email}}` raw, leaving a dangling
    "...stays with the gig: ." and an empty `mailto:` whose link text was
    the missing address. Gated on `has_venue_email`, which is empty for a
    member ask by design -- handing an artist a venue person's email is
    the leak `venues.booking_contact` exists to have closed."""
    from backend.email_service import EmailService
    from backend.email_templates import TEMPLATES
    _ask(world)
    row = _pitch(world)
    for reply in ("yes", "no"):
        v = venue_pitch.reply_vars(world, dict(row), reply)
        assert not v["has_venue_email"], v["has_venue_email"]
        key = f"showcase_pitch_reply_{reply}"
        out = EmailService.render_template(
            EmailService, TEMPLATES[key]["body"], v)
        assert "{{" not in out, "an unsubstituted variable survived"
        assert 'mailto:"' not in out and "mailto:<" not in out, (
            "an empty mailto link")
        assert ": .</p>" not in out and "gig: ." not in out, (
            "a dangling sentence where the address should be")


def test_the_address_is_still_printed_for_a_cold_pitch(world):
    """The gate must not hide a real address from the artist who typed
    it."""
    from backend.email_service import EmailService
    from backend.email_templates import TEMPLATES
    world.execute(text("""INSERT INTO showcase_venue_pitches
            (artist_id, showcase_id, venue_name, venue_email, sent,
             reply_token, body)
            VALUES (:a, 900, 'The Mint', 'booking@mint.test', 1, 'tok-c2',
                    'hello')"""), {"a": ARTIST})
    world.commit()
    cold = world.execute(text(
        "SELECT * FROM showcase_venue_pitches WHERE reply_token = 'tok-c2'"
    )).mappings().first()
    v = venue_pitch.reply_vars(world, dict(cold), "no")
    assert v["has_venue_email"] == "yes"
    out = EmailService.render_template(
        EmailService, TEMPLATES["showcase_pitch_reply_no"]["body"], v)
    assert "booking@mint.test" in out


def test_neither_gate_nests_inside_another_section(world):
    """Sections do not nest -- one `re.sub` pass -- so a `{{#tag}}` inside
    another mails as literal text. The new `has_venue_email` wrappers sit
    at the top level, and this fails if somebody moves them inside the
    member/signup fork."""
    import re
    from backend.email_templates import TEMPLATES
    for key in ("showcase_pitch_reply_yes", "showcase_pitch_reply_no"):
        b = TEMPLATES[key]["body"]
        spans = [(m.start(), m.end(), m.group(1)) for m in
                 re.finditer(r"\{\{#(\w+)\}\}.*?\{\{/\1\}\}", b, re.S)]
        for m in re.finditer(r"\{\{#has_venue_email\}\}", b):
            enclosing = [n for (a, z, n) in spans
                         if a < m.start() < z and n != "has_venue_email"]
            assert not enclosing, (
                f"{key}: has_venue_email is nested inside {enclosing}")


def test_a_demo_venue_is_not_askable(world):
    """The autocomplete cannot offer one -- `/api/venues/public` hides
    demo venues from everybody but their own people -- but a crafted
    request could name one, and the owner's rule is *"they should not be
    found anywhere except for me."* Same sentence as the hidden case, so
    the refusal says nothing about why."""
    world.execute(text("UPDATE venues SET is_test = 1 WHERE id = :v"),
                  {"v": VENUE})
    world.commit()
    with pytest.raises(ValueError) as e:
        _ask(world)
    assert "not taking enquiries" in str(e.value)
    assert "demo" not in str(e.value).lower() and "test" not in str(e.value).lower()
    assert _pitch(world) is None


def test_approving_an_ask_is_gated_on_suspension(world):
    """Found on the dive, and the serious one. `venue_pitch_confirm`
    creates the night and offers the slot -- an obligation to pay -- and
    had no gate, so a venue whose card has failed three times could commit
    GigsFill to a payout it had already proved it could not collect.

    The behavioural half lives in `test_a_suspension_that_actually_
    suspends.py`, whose sweep now reads `showcases.py` as well: it had
    parsed `gigs.py` alone, so the rule could not see an endpoint added to
    another file.
    """
    import ast
    import pathlib
    src = pathlib.Path(__file__).resolve().parents[1].joinpath(
        "backend/routes/showcases.py").read_text()
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if (isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name == "venue_pitch_confirm"):
            names = {n.func.id for n in ast.walk(node)
                     if isinstance(n, ast.Call)
                     and isinstance(n.func, ast.Name)}
            assert "block_if_suspended" in names, (
                "approving a showcase ask commits the venue to paying and "
                "is not gated on suspension")
            return
    raise AssertionError("venue_pitch_confirm is gone")


# ── deleting an account must not leave a live reply link ─────────────────

def test_deleting_the_act_takes_its_pitches_with_it(world, monkeypatch):
    """Found on the dive, and the hazard is specific: a
    `showcase_venue_pitches` row carries a LIVE `reply_token`, so a venue
    holding that link could approve the night afterwards and
    `venue_pitch_confirm` would hand `invite_to_slot` an artist that no
    longer exists. `entity_delete` touched none of the three showcase
    tables.
    """
    from backend.services import entity_delete as ed
    _ask(world)
    assert _pitch(world) is not None

    try:
        ed.delete_artist(world, ARTIST, ARTIST_USER.id)
    except Exception as e:
        pytest.skip(f"delete_artist needs more of the schema here: {e}")

    assert _pitch(world) is None, (
        "a live reply token outlived the act it was for")
    left = world.execute(text(
        "SELECT COUNT(*) FROM artist_showcases WHERE artist_id = :a"),
        {"a": ARTIST}).scalar()
    assert left == 0, "the showcase itself is orphaned"


def test_the_cascade_is_declared_for_all_three_showcase_tables():
    """Source-level, because `delete_artist` needs more schema than this
    fixture carries and a skipped behavioural test proves nothing. The
    order matters: pitches, then RSVPs, then the showcase, so nothing is
    left pointing at a row already gone."""
    import pathlib
    src = pathlib.Path(__file__).resolve().parents[1].joinpath(
        "backend/services/entity_delete.py").read_text()
    for table in ("showcase_venue_pitches", "showcase_rsvps",
                  "artist_showcases"):
        assert table in src, f"{table} is not in the delete cascade"
    i = src.index("showcase_venue_pitches WHERE artist_id")
    j = src.index("artist_showcases WHERE artist_id")
    assert i < j, "the showcase is deleted before the pitches that point at it"


def test_deleting_the_venue_unclaims_rather_than_deletes():
    """The row is the ARTIST's record of who they asked, so it survives --
    unclaimed, which is what it was before the venue opened the link, and
    which takes the night off a calendar banner that no longer exists."""
    import pathlib
    src = pathlib.Path(__file__).resolve().parents[1].joinpath(
        "backend/services/entity_delete.py").read_text()
    assert "SET claimed_venue_id = NULL" in src
    assert "DELETE FROM showcase_venue_pitches WHERE claimed_venue_id" not in src, (
        "deleting the venue destroys the artist's record of asking them")


# ── an answered ask takes its buttons down, on every screen ─────────────
#
# Found on the dive, 2026-12-01. Three faults in one place, and the first
# two are the same fault seen from either side: the cleanup lived in the
# browser, keyed on ONE notification row, and the ask has two doors.


def test_the_whole_team_loses_the_buttons_when_the_ask_is_answered(world,
                                                                   monkeypatch):
    """The email door. A member ask is delivered in-app AND by email, and
    the email carries the reply link -- so the venue can answer without
    the Activity Center being involved at all. Nothing used to clear the
    rows on that path.
    """
    from backend.routes import showcases as sc
    from backend.services import venue_pitch as vp
    monkeypatch.setattr(vp, "notify_artist_of_reply", lambda *a, **k: None)

    _ask(world)
    assert len(_notes(world)) == 2, "the fixture's two-person team"

    sc.public_pitch_reply(token=_pitch(world)["reply_token"], request=None,
                          payload={"reply": "no"}, db=world)

    assert _notes(world) == [], (
        "the ask is answered and both venue people still hold Approve and "
        "Not-this-one for it")


def test_the_cleanup_is_scoped_to_the_ask_not_to_a_person(world, monkeypatch):
    """A DELETE scoped to a user, or to one row id, is the shape that left
    the whole venue team holding APPROVE and DENY on a settled
    `preferred_request`. Scope it to the thing decided -- here the token
    -- and check it stops there: another night's ask must survive.
    """
    from backend.routes import showcases as sc
    from backend.services import venue_pitch as vp
    monkeypatch.setattr(vp, "notify_artist_of_reply", lambda *a, **k: None)

    _ask(world)
    answered = _pitch(world)["reply_token"]
    # A second ask, same venue, a different night.
    world.execute(text("""
        INSERT INTO artist_showcases (id, artist_id, slug, target_date,
                                      start_time, end_time, city, state,
                                      status)
        VALUES (901, :a, 'fp-mar-01', '2027-03-01', '20:00', '23:00',
                'Ventura', 'CA', 'open')"""), {"a": ARTIST})
    world.commit()
    venue_pitch.send_member_ask(world, ARTIST, 901, VENUE,
                                message="And this one?")
    assert len(_notes(world)) == 4

    sc.public_pitch_reply(token=answered, request=None,
                          payload={"reply": "no"}, db=world)

    left = _notes(world)
    assert len(left) == 2, "the other night's ask was cleared too"
    assert {r["action_token"] for r in left} == {
        world.execute(text("""SELECT reply_token FROM showcase_venue_pitches
                               WHERE showcase_id = 901""")).scalar()}


def test_every_writer_of_the_reply_clears_the_rows(world):
    """The durable half. There is exactly one writer of
    `showcase_venue_pitches.reply`, and it is the one place the cleanup
    belongs -- so a second door into an answer cannot escape it.
    """
    import ast
    import pathlib
    src = pathlib.Path(__file__).resolve().parents[1].joinpath(
        "backend/routes/showcases.py").read_text()
    tree = ast.parse(src)
    writers = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        body = ast.get_source_segment(src, node) or ""
        if "SET reply = :r" not in body:
            continue
        writers.append(node.name)
        assert "clear_ask_notifications" in body, (
            f"{node.name} records the venue's answer and leaves the ask's "
            f"buttons live on every venue person's Activity Center")
    assert writers, "nothing writes the reply any more -- has it moved?"


def test_the_helper_is_never_fatal(world, monkeypatch):
    """The answer is recorded by the time this runs, and the row is
    cosmetic. A cleanup that raises would lose the answer."""
    def boom(*a, **k):
        raise RuntimeError("no such column")
    monkeypatch.setattr(world, "execute", boom)
    assert venue_pitch.clear_ask_notifications(world, "whatever") == 0


def test_an_empty_token_never_reaches_the_database(world, monkeypatch):
    """A blank token short-circuits BEFORE the DELETE.

    Asserting "nothing was deleted" would pass either way -- SQL `=`
    matches neither `''` nor NULL against a real token, so the guard and
    its absence look identical from the row count. A vacuously-passing
    test is the same mistake as the bug, inverted, so this watches for
    the statement instead: with the guard gone, `execute` is called.
    """
    _ask(world)
    ran = []
    monkeypatch.setattr(world, "execute",
                        lambda *a, **k: ran.append(a) or (_ for _ in ()).throw(
                            AssertionError("a blank token ran a DELETE")))
    assert venue_pitch.clear_ask_notifications(world, "") == 0
    assert venue_pitch.clear_ask_notifications(world, None) == 0
    assert venue_pitch.clear_ask_notifications(world, "   ") == 0
    assert ran == []


# ── a no, once the night exists, is a cancellation ──────────────────────

def test_a_no_after_the_night_is_booked_is_refused(world, monkeypatch):
    """The sharp one. `public_pitch_reply` allows an answer to be CHANGED,
    deliberately -- somebody who clicked the wrong button has no other way
    back to the band. Past the point where the gig exists that stops being
    a correction: the gig, its slot and the live offer to the act would
    all stand while the act was mailed that the venue had passed. Told no
    about a date they are holding an offer for.
    """
    from backend.routes import showcases as sc
    from backend.services import venue_pitch as vp
    told = []
    monkeypatch.setattr(vp, "notify_artist_of_reply",
                        lambda *a, **k: told.append(a))

    _ask(world)
    tok = _pitch(world)["reply_token"]
    world.execute(text("UPDATE artist_showcases SET gig_id = 4242 "
                       "WHERE id = 900"))
    world.commit()

    with pytest.raises(HTTPException) as e:
        sc.public_pitch_reply(token=tok, request=None,
                              payload={"reply": "no"}, db=world)
    assert e.value.status_code == 409
    assert "already on your calendar" in str(e.value.detail)
    assert "Cancel the gig" in str(e.value.detail), (
        "the refusal has to say what to do instead, or it is a wall")
    assert told == [], "the act was told no about a night it is booked for"
    assert (_pitch(world)["reply"] or "") != "no", (
        "the answer was recorded anyway")


def test_a_no_before_the_night_exists_is_still_allowed(world, monkeypatch):
    """The other half, and the one a careless fix breaks: changing a yes
    to a no is the venue's only way back to the act, right up until the
    gig is made."""
    from backend.routes import showcases as sc
    from backend.services import venue_pitch as vp
    monkeypatch.setattr(vp, "notify_artist_of_reply", lambda *a, **k: None)

    _ask(world)
    tok = _pitch(world)["reply_token"]
    world.execute(text("UPDATE showcase_venue_pitches SET reply = 'yes' "
                       "WHERE reply_token = :t"), {"t": tok})
    world.commit()

    sc.public_pitch_reply(token=tok, request=None,
                          payload={"reply": "no"}, db=world)
    assert _pitch(world)["reply"] == "no"


def test_a_yes_is_not_blocked_by_the_booked_check(world, monkeypatch):
    """The guard is on NO only. A repeated yes is harmless -- `confirm`
    409s on an already-booked night with its own sentence -- and blocking
    it here would wall off the venue's way back onto the confirm screen.
    """
    from backend.routes import showcases as sc
    from backend.services import venue_pitch as vp
    monkeypatch.setattr(vp, "notify_artist_of_reply", lambda *a, **k: None)

    _ask(world)
    tok = _pitch(world)["reply_token"]
    world.execute(text("UPDATE artist_showcases SET gig_id = 4242 "
                       "WHERE id = 900"))
    world.commit()

    out = sc.public_pitch_reply(token=tok, request=None,
                               payload={"reply": "yes"}, db=world)
    assert out is not None
    assert _pitch(world)["reply"] == "yes"


# ── the act withdrawing the night ───────────────────────────────────────
#
# Found on the dive, 2026-12-01, and the mirror of a failure this repo
# already knows: `notify_offers_date_removed` exists because a venue could
# take a date away and the act holding an offer was the one party never
# told. The other direction had the same hole. The act could set a
# showcase to `cancelled` and NO venue was told -- including a venue that
# had said yes and agreed a pay figure on the reply page, which kept the
# night on its calendar banner behind a Confirm button that refuses with
# *"The act has cancelled this showcase."*


def _cancel(db, monkeypatch, showcase_id=900):
    """Cancel through the real endpoint, mail intercepted."""
    from backend.routes import showcases as sc
    from backend.services import venue_pitch as vp
    mailed = []
    # `**k` and not a fixed arity: `_email_venue_cancellation` grew an
    # `address=` keyword on 2026-12-03 (the unclaimed-YES arm) and a
    # pinned signature turns that into six TypeErrors in two files.
    monkeypatch.setattr(vp, "_email_venue_cancellation",
                        lambda db_, vid, v, s_, b, **k:
                            mailed.append((vid, v)))
    sc.update_showcase(showcase_id=showcase_id,
                       payload={"status": "cancelled"},
                       user=ARTIST_USER, db=db)
    return mailed


def _banner(db):
    from backend.services import showcase_booking as sb
    return sb.pending_for_venue(db, VENUE)


def test_a_withdrawn_night_leaves_the_calendar_banner(world, monkeypatch):
    """`confirm` refuses a cancelled showcase, so a banner that still
    lists it is a Confirm button that cannot work -- the gate and the
    control asking different questions."""
    from backend.services import venue_pitch as vp
    monkeypatch.setattr(vp, "notify_artist_of_reply", lambda *a, **k: None)
    _ask(world)
    world.execute(text("UPDATE showcase_venue_pitches SET reply = 'yes' "
                       "WHERE showcase_id = 900"))
    world.commit()
    assert len(_banner(world)) == 1, "the fixture's own premise"

    _cancel(world, monkeypatch)
    assert _banner(world) == [], (
        "the banner still offers Confirm for a night the act withdrew")


def test_the_venue_that_said_yes_is_told(world, monkeypatch):
    """It said yes, perhaps agreed a figure, and had the night on its
    banner. Taking it off silently is a night that disappears between one
    login and the next."""
    from backend.services import venue_pitch as vp
    monkeypatch.setattr(vp, "notify_artist_of_reply", lambda *a, **k: None)
    _ask(world)
    world.execute(text("UPDATE showcase_venue_pitches SET reply = 'yes' "
                       "WHERE showcase_id = 900"))
    world.commit()

    mailed = _cancel(world, monkeypatch)
    rows = world.execute(text("""
        SELECT user_id, title, message, artist_id FROM notifications
         WHERE notification_type = 'showcase_cancelled'
         ORDER BY user_id""")).mappings().all()
    assert [r["user_id"] for r in rows] == [VENUE_OWNER, VENUE_MGR], (
        "the whole venue team is one venue")
    assert "Fridays Past" in rows[0]["title"]
    assert all(r["artist_id"] == ARTIST for r in rows), (
        "a user with three bands cannot tell which one cancelled")
    assert "owe nothing" in rows[0]["message"], (
        "a venue that said yes needs telling no money is involved")
    assert [m[0] for m in mailed] == [VENUE], "no email went out"


def test_the_venue_holding_an_unanswered_ask_is_told_differently(world,
                                                                monkeypatch):
    """Two positive flags, one condition: there is no `{{^var}}` pass, so
    an inverted section would mail as literal text."""
    _ask(world)
    mailed = _cancel(world, monkeypatch)
    assert mailed, "nobody was mailed"
    v = mailed[0][1]
    assert v["not_answered"] == "1" and v["said_yes"] == ""
    msg = world.execute(text("""
        SELECT message FROM notifications
         WHERE notification_type = 'showcase_cancelled' LIMIT 1""")).scalar()
    assert "nothing to answer" in msg
    assert "said yes" not in msg, "it never said yes"


def test_the_asks_buttons_go_with_it(world, monkeypatch):
    """Approve on a withdrawn night opens a reply page for a showcase
    `confirm` refuses."""
    _ask(world)
    assert len(_notes(world)) == 2
    _cancel(world, monkeypatch)
    assert _notes(world) == [], (
        "a live Approve pair for a date that no longer exists")


def test_a_cold_pitch_with_no_claim_is_not_mailed_again(world, monkeypatch):
    """An UNANSWERED cold pitch went to an address, not to a venue on
    here. Nobody there agreed to anything or is holding a date, and
    mailing a stranger again about a night they ignored is the pitch
    sending itself twice.

    Narrowed on 2026-12-03 from "unclaimed" to "unclaimed AND
    unanswered", because `claimed_venue_id IS NOT NULL` was also dropping
    the room that said YES through its `reply_token` without signing up
    -- the likeliest shape for a room that has actually agreed, and the
    one the owner reported twice. The row inserted below has no `reply`,
    so this test is unchanged by that and still pins the anti-spam half.
    `tests/test_the_room_that_said_yes_is_told.py` pins the other.

    Called DIRECTLY and asserting the count, not through the route and
    asserting an empty mailbox: the route swallows an exception from this
    notice on purpose, so dropping the `claimed_venue_id` predicate blows
    up on `int(None)` and looks exactly like "nobody was mailed".
    """
    from backend.services import venue_pitch as vp
    mailed = []
    monkeypatch.setattr(vp, "_email_venue_cancellation",
                        lambda db_, vid, v, s_, b, **k: mailed.append(vid))
    _ask(world)             # the member venue, claimed
    world.execute(text("""
        INSERT INTO showcase_venue_pitches
               (artist_id, showcase_id, venue_name, venue_email, subject,
                body, sent, reply_token)
        VALUES (:a, 900, 'Cold Room', 'cold@room.test', 's', 'b', 1,
                'tok-cold')"""), {"a": ARTIST})
    world.commit()

    told = vp.notify_asked_venues_of_cancellation(world, 900)
    assert told == 1, "the cold address was counted as a venue to notify"
    assert mailed == [VENUE], mailed


def test_a_venue_whose_night_is_already_a_gig_is_not_told(world, monkeypatch):
    """The gig is the source of truth from that point and its own cancel
    path sends the notices. Telling this venue the night is off while the
    gig, its slot and the act's booking all stand is the
    accurate-sentence-saying-the-opposite failure -- the same reason
    `notify_offers_date_removed` skips an act already booked.
    """
    _ask(world)
    world.execute(text("UPDATE artist_showcases SET gig_id = 4242 "
                       "WHERE id = 900"))
    world.commit()
    mailed = _cancel(world, monkeypatch)
    assert mailed == []
    assert world.execute(text("""
        SELECT COUNT(*) FROM notifications
         WHERE notification_type = 'showcase_cancelled'""")).scalar() == 0


def test_cancelling_twice_tells_nobody_twice(world, monkeypatch):
    """A second save of an already-cancelled showcase must not mail every
    venue again. The previous status is read BEFORE the update, which is
    the only point it still exists."""
    _ask(world)
    first = _cancel(world, monkeypatch)
    assert len(first) == 1
    second = _cancel(world, monkeypatch)
    assert second == [], "every venue was mailed the cancellation twice"


def test_the_weekly_update_stops_asking_about_a_withdrawn_night(world,
                                                               monkeypatch):
    """The gap list says "waiting on you". A cancelled showcase is waiting
    on nobody, and naming it would be the same confidently-wrong sentence
    that helper exists to stop."""
    from backend.services import venue_digest as vd
    _ask(world)
    conn = world.connection().connection
    before = vd._unanswered_showcase_asks(conn, VENUE, "2027-01-01",
                                          "2027-12-31")
    assert len(before) == 1, "the fixture's own premise"
    world.execute(text("UPDATE artist_showcases SET status = 'cancelled' "
                       "WHERE id = 900"))
    world.commit()
    after = vd._unanswered_showcase_asks(world.connection().connection, VENUE,
                                         "2027-01-01", "2027-12-31")
    assert after == [], "the weekly email asks about a withdrawn night"


def test_the_cancellation_email_is_a_template(world):
    """Every email to a user is one, and its hint must match what the body
    declares -- a hint naming a variable the sender never supplies tells
    admin to use something that mails as literal {{text}}."""
    import pathlib
    import re
    from backend.email_templates import TEMPLATES
    body = TEMPLATES["showcase_cancelled_venue"]["body"]
    subject = TEMPLATES["showcase_cancelled_venue"]["subject"]
    declared = set(re.findall(r"\{\{#?/?(\w+)\}\}", body + subject))

    supplied = {"artist_name", "venue_name", "when", "said_yes",
                "not_answered"}
    assert declared <= supplied, (
        f"the body uses variables the sender never passes: "
        f"{declared - supplied}")

    # REPOINTED 2026-12-16: the hand-written TEMPLATE_VARS map this read
    # is gone -- 25 of its 61 entries named a variable the body does not
    # have -- and the admin guide is DERIVED from the body, so
    # hint == body now holds for all 90 templates by construction. See
    # tests/test_the_admin_hint_is_the_body.py. What is kept here is the
    # per-template fact: this body still gives the guide something to show.
    assert declared, (
        "showcase_cancelled_venue declares no variables, so the admin "
        "variables guide is hidden and the operator is shown none")


def test_the_cancellation_carries_no_link(world):
    """There is no gig and the showcase is withdrawn, so a button here is
    a 404 -- the exact failure the notice exists to end."""
    from backend.email_templates import TEMPLATES
    body = TEMPLATES["showcase_cancelled_venue"]["body"]
    assert "reply_url" not in body
    assert "{{calendar_url}}" not in body
    assert "showcase-reply" not in body


def test_no_inverted_section_in_the_cancellation(world):
    """There is no `{{^var}}` pass -- an inverted section mails as literal
    text -- and sections do not nest."""
    from backend.email_templates import TEMPLATES
    body = TEMPLATES["showcase_cancelled_venue"]["body"]
    assert "{{^" not in body
    depth = 0
    for tag, name in __import__("re").findall(r"\{\{(#|/)(\w+)\}\}", body):
        depth += 1 if tag == "#" else -1
        assert depth in (0, 1), f"sections nest around {name}"
    assert depth == 0, "an unclosed section"


# ── a name is data, in the branch that renders most rows ────────────────

def test_a_venue_name_is_not_a_pattern_under_node():
    """`formatNotificationMessage`'s `default:` branch renders every
    notification_type that has no case of its own -- most rows, the
    showcase ask and this cancellation among them -- and it had neither of
    the two protections the special-cased branches have.

    It did not escape the message, although the row builder's own comment
    claims this function escapes its outputs and the file opens with a May
    2026 audit note naming the exact hazard; and it built
    `new RegExp(name)` from the raw name at four sites while six others
    escaped the metacharacters inline, which is the tell that the rule was
    known and applied where the author was looking. An unclosed `[` in a
    venue name threw and blanked the whole list.

    Behavioral, under the real module, because a source-text assertion
    here would pass on a file that escapes in the wrong order.
    """
    import pathlib
    import shutil
    import subprocess
    if not shutil.which("node"):
        pytest.skip("node not available")
    root = pathlib.Path(__file__).resolve().parents[1]
    res = subprocess.run(
        ["node", "tests/js/a_venue_name_is_not_a_pattern.js"],
        capture_output=True, text=True, timeout=120, cwd=str(root))
    assert res.returncode == 0, res.stdout + res.stderr
    assert "FAIL" not in res.stdout, res.stdout


# ── a yes taken back ────────────────────────────────────────────────────
#
# Found on the dive. `write_pending_gig` writes the venue onto the act's
# own `artist_external_gigs` row the moment the venue says yes, and nothing
# reversed it -- while `public_pitch_reply` allows the answer to be changed
# on purpose. So the act was emailed "they passed" and their own calendar
# went on naming that room for the night. A calendar is what somebody
# drives to.


@pytest.fixture
def pending(world):
    """A showcase anchored on the act's own calendar row, with a venue
    that has said yes and had its name written onto it."""
    create_real_table(world, "artist_external_gigs", constraints=True)
    world.execute(text("""
        INSERT INTO artist_external_gigs (id, artist_id, date, venue_name,
                                          start_time, end_time)
        VALUES (7700, :a, '2027-02-14', '', '20:00', '23:00')"""),
        {"a": ARTIST})
    world.execute(text("UPDATE artist_showcases SET external_gig_id = 7700 "
                       "WHERE id = 900"))
    world.commit()
    _ask(world)
    world.execute(text("""UPDATE showcase_venue_pitches SET reply = 'yes'
                           WHERE showcase_id = 900"""))
    world.execute(text("""UPDATE artist_external_gigs
                             SET venue_name = 'The Aztec' WHERE id = 7700"""))
    world.commit()
    return world


def _ext_venue(db):
    return db.execute(text(
        "SELECT venue_name FROM artist_external_gigs WHERE id = 7700")).scalar()


def test_a_retracted_yes_comes_off_the_acts_calendar(pending, monkeypatch):
    from backend.routes import showcases as sc
    from backend.services import venue_pitch as vp
    monkeypatch.setattr(vp, "notify_artist_of_reply", lambda *a, **k: None)
    assert _ext_venue(pending) == "The Aztec"

    sc.public_pitch_reply(token=_pitch(pending)["reply_token"], request=None,
                          payload={"reply": "no"}, db=pending)
    assert _ext_venue(pending) == "", (
        "the act was told the venue passed and their calendar still names it")


def test_the_times_and_the_row_survive(pending, monkeypatch):
    """Only the name. The act may have edited the times since, and a time
    is not a claim about who is playing; the row is their own calendar
    entry and the showcase's anchor."""
    from backend.routes import showcases as sc
    from backend.services import venue_pitch as vp
    monkeypatch.setattr(vp, "notify_artist_of_reply", lambda *a, **k: None)
    sc.public_pitch_reply(token=_pitch(pending)["reply_token"], request=None,
                          payload={"reply": "no"}, db=pending)
    row = pending.execute(text("""SELECT start_time, end_time, date
                                    FROM artist_external_gigs
                                   WHERE id = 7700""")).mappings().first()
    assert row is not None, "the act's own calendar row was deleted"
    assert row["start_time"] == "20:00" and row["end_time"] == "23:00"
    assert row["date"] == "2027-02-14"


def test_a_name_the_act_has_since_changed_is_left_alone(pending, monkeypatch):
    """Another venue said yes, or the act typed something else. Either way
    this pitch is no longer the authority on that field."""
    from backend.routes import showcases as sc
    from backend.services import venue_pitch as vp
    monkeypatch.setattr(vp, "notify_artist_of_reply", lambda *a, **k: None)
    pending.execute(text("""UPDATE artist_external_gigs
                               SET venue_name = 'The Vault' WHERE id = 7700"""))
    pending.commit()
    sc.public_pitch_reply(token=_pitch(pending)["reply_token"], request=None,
                          payload={"reply": "no"}, db=pending)
    assert _ext_venue(pending) == "The Vault"


def test_a_plain_no_clears_nothing(world, monkeypatch):
    """It only runs on a yes TAKEN BACK. A venue that said no from the
    start never wrote anything to clear, and reaching for the act's
    calendar on every no is a write looking for a reason."""
    from backend.services import venue_pitch as vp
    cleared = []
    monkeypatch.setattr(vp, "clear_pending_gig",
                        lambda db_, p: cleared.append(p["id"]))
    monkeypatch.setattr(vp, "notify_artist_of_reply", lambda *a, **k: None)
    from backend.routes import showcases as sc
    _ask(world)
    sc.public_pitch_reply(token=_pitch(world)["reply_token"], request=None,
                          payload={"reply": "no"}, db=world)
    assert cleared == []


def test_a_showcase_with_no_anchor_row_is_not_an_error(world, monkeypatch):
    """`external_gig_id` is nullable -- a showcase can exist without one --
    and a venue's retraction must not 500 over it."""
    from backend.services import venue_pitch as vp
    _ask(world)
    assert vp.clear_pending_gig(world, dict(_pitch(world))) is False


# ── a suspended venue cannot promise a night ────────────────────────────
#
# Found on the dive. `venue_pitch_confirm` gained its suspension gate the
# same morning, which is what made this visible: the gate is at the LAST
# step, and the yes two steps earlier is where the act gets told. The
# sequence is the realistic one -- the ask goes out while the venue is
# active (`/api/venues/public` already hides a suspended venue from the
# artist's search), the card then fails three times, and the venue presses
# Approve. Yes recorded, act emailed "they said yes", Confirm refuses.


def _suspend_venue(db, venue_id=VENUE):
    db.execute(text("""UPDATE venues
                          SET payment_status = 'suspended',
                              payment_suspension_reason = 'Payment failed: '
                                  || 'card_declined'
                        WHERE id = :v"""), {"v": venue_id})
    db.commit()


def test_a_suspended_venue_cannot_say_yes(world, monkeypatch):
    from backend.routes import showcases as sc
    from backend.services import venue_pitch as vp
    told = []
    monkeypatch.setattr(vp, "notify_artist_of_reply",
                        lambda *a, **k: told.append(a))
    _ask(world)
    tok = _pitch(world)["reply_token"]
    _suspend_venue(world)

    with pytest.raises(HTTPException) as e:
        sc.public_pitch_reply(token=tok, request=None,
                              payload={"reply": "yes"}, db=world)
    assert e.value.status_code == 403
    assert "Payments tab" in str(e.value.detail), (
        "the refusal has to say what to do about it")
    assert told == [], "the act was told yes about a night that cannot exist"
    assert (_pitch(world)["reply"] or "") != "yes"


def test_a_suspended_venue_can_still_say_no(world, monkeypatch):
    """Declining strands nobody; a venue that cannot decline is a venue
    that never answers. The same reasoning that keeps `cancel_gig` and
    `deny_booking` out of the suspension gate."""
    from backend.routes import showcases as sc
    from backend.services import venue_pitch as vp
    monkeypatch.setattr(vp, "notify_artist_of_reply", lambda *a, **k: None)
    _ask(world)
    tok = _pitch(world)["reply_token"]
    _suspend_venue(world)

    sc.public_pitch_reply(token=tok, request=None,
                          payload={"reply": "no"}, db=world)
    assert _pitch(world)["reply"] == "no"


def test_a_cold_pitch_is_not_gated_on_anybody_s_suspension(world,
                                                           monkeypatch):
    """An unclaimed pitch is addressed to an email, and an email is not an
    identity -- there is no venue to ask about."""
    from backend.routes import showcases as sc
    from backend.services import venue_pitch as vp
    monkeypatch.setattr(vp, "notify_artist_of_reply", lambda *a, **k: None)
    world.execute(text("""
        INSERT INTO showcase_venue_pitches
               (artist_id, showcase_id, venue_name, venue_email, subject,
                body, sent, reply_token)
        VALUES (:a, 900, 'Cold Room', 'cold@room.test', 's', 'b', 1,
                'tok-cold2')"""), {"a": ARTIST})
    world.commit()
    _suspend_venue(world)
    out = sc.public_pitch_reply(token="tok-cold2", request=None,
                               payload={"reply": "yes"}, db=world)
    assert out is not None


def test_a_suspended_venue_cannot_be_asked(world):
    """The crafted request, same hole the demo check closes -- and the same
    sentence, because whether a business is behind on a card is not an
    artist's business."""
    _suspend_venue(world)
    with pytest.raises(ValueError) as e:
        _ask(world)
    assert "not taking enquiries right now" in str(e.value)
    assert "suspend" not in str(e.value).lower(), (
        "the refusal tells the artist about the venue's billing")
    assert "payment" not in str(e.value).lower()


def test_the_yes_uses_the_SHARED_gate_not_its_own_check(world):
    """It must be `block_if_suspended`, not a local `payment_status`
    comparison, and the reason is two inherited behaviors a bespoke check
    would not have.

    `suspension_reason` falls OPEN on a lookup error, deliberately -- a
    database hiccup must not lock a venue out of answering. And it exempts
    a venue that owes GigsFill nothing, through
    `billing_mode.card_required`: CLAIMING a demo or free-trial venue is
    suspended would refuse a yes from a venue with nothing to pay.
    CLAUDE.md: *"Exemption is `billing_mode.card_required` -- never a
    bespoke check."*

    A local copy of a gate is correct exactly until the real one is
    tightened, which is the same argument `backend/utils.py` makes about
    the two access gates.
    """
    import ast
    import pathlib
    src = pathlib.Path(__file__).resolve().parents[1].joinpath(
        "backend/routes/showcases.py").read_text()
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if (isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name == "public_pitch_reply"):
            body = ast.get_source_segment(src, node) or ""
            assert "block_if_suspended" in body, (
                "a yes from a suspended venue is a promise GigsFill cannot "
                "keep -- `venue_pitch_confirm` refuses the very next step")
            assert "payment_status" not in body, (
                "a bespoke suspension check does not fall open on a lookup "
                "error and does not exempt a venue with nothing to pay")
            return
    raise AssertionError("public_pitch_reply is gone")


def test_the_ask_uses_the_same_exemption_the_platform_uses(world):
    """`send_member_ask` reads `payment_status` directly, which is correct
    THERE and not in the reply: it is the same shape as its `is_test` and
    `is_live` checks -- a question about whether this venue should appear
    to an artist at all, mirroring `/api/venues/public`'s own predicate,
    which is also a bare `payment_status` comparison. The reply is the
    other question: may this venue take on the obligation. One is
    visibility, the other is capacity.
    """
    import pathlib
    vsrc = pathlib.Path(__file__).resolve().parents[1].joinpath(
        "backend/routes/venues.py").read_text()
    assert "COALESCE(payment_status, 'active') != 'suspended'" in vsrc, (
        "the public venue search no longer hides a suspended venue, so the "
        "ask's own check is now the only thing standing between an artist "
        "and a venue that cannot answer")


# ── a blank address is not a key ────────────────────────────────────────
#
# Found on the dive, and this one is mine. `send_member_ask` stores
# `venue_email = ''` deliberately -- an artist must not be handed a venue
# person's address, and the column is NOT NULL. So EVERY member ask on the
# platform carries the same empty string and a `claimed_venue_id`, and
# `_venue_for_email` asked `WHERE LOWER(venue_email) = LOWER('')` with
# `ORDER BY p.id DESC LIMIT 1`: the newest member ask anywhere, by anybody,
# to anybody.


def _second_venue(db):
    """Another venue, with another member ask, newer than ours."""
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password_hash)
        VALUES (814, 'Other', 'Owner', 'other@room.test', 'h')"""))
    db.execute(text("""
        INSERT INTO venues (id, user_id, venue_name, city, state, is_live,
                            is_test)
        VALUES (899, 814, 'Somebody Elses Room', 'Reno', 'NV', 1, 0)"""))
    db.execute(text("""
        INSERT INTO artist_showcases (id, artist_id, slug, target_date,
                                      start_time, end_time, city, state,
                                      status)
        VALUES (902, :a, 'fp-apr-01', '2027-04-01', '20:00', '23:00',
                'Ventura', 'CA', 'open')"""), {"a": ARTIST})
    db.commit()
    venue_pitch.send_member_ask(db, ARTIST, 902, 899, message="You too?")
    return 899


def test_a_member_asks_reply_screen_resolves_its_OWN_venue(world):
    """The screen drives the next-step URL and prefills the pay field, so
    the wrong venue here means sending the booker to another venue's
    calendar with another venue's rate card in the form."""
    from backend.routes import showcases as sc
    _ask(world)
    ours = _pitch(world)
    other = _second_venue(world)
    assert other == 899

    view = sc._pitch_reply_view(world, ours)
    assert view["venue"] is not None, "a member ask resolves no venue at all"
    assert view["venue"]["id"] == VENUE, (
        f"resolved venue {view['venue']['id']} -- the newest member ask "
        f"anywhere wins when a blank address is used as the key")
    assert view["venue"]["name"] == "The Aztec"


def test_the_newer_ask_resolves_itself_too(world):
    """Both directions, so a fix that merely reverses the order fails."""
    from backend.routes import showcases as sc
    _ask(world)
    _second_venue(world)
    newer = world.execute(text("""
        SELECT * FROM showcase_venue_pitches WHERE showcase_id = 902"""
    )).mappings().first()
    view = sc._pitch_reply_view(world, newer)
    assert view["venue"]["id"] == 899


def test_a_blank_address_matches_no_venue_at_all(world):
    """The guard underneath, asked directly."""
    from backend.routes import showcases as sc
    _ask(world)
    assert sc._venue_for_email(world, "") is None
    assert sc._venue_for_email(world, None) is None
    assert sc._venue_for_email(world, "   ") is None


def test_a_cold_pitch_still_resolves_by_its_address(world):
    """The older question, which is the only one a pitch nobody has
    claimed can be asked."""
    from backend.routes import showcases as sc
    world.execute(text("""
        INSERT INTO showcase_venue_pitches
               (artist_id, showcase_id, venue_name, venue_email, subject,
                body, sent, reply_token, claimed_venue_id)
        VALUES (:a, 900, 'The Aztec', 'owner@room.test', 's', 'b', 1,
                'tok-cold3', :v)"""), {"a": ARTIST, "v": VENUE})
    world.commit()
    # That address IS the venue owner's login, so the FIRST query answers
    # it. The claim table is the second question, for a booking inbox that
    # is not a login address -- which is the case worth pinning here.
    assert sc._venue_for_email(world, "owner@room.test") is not None

    world.execute(text("""UPDATE showcase_venue_pitches
                             SET venue_email = 'bookings@room.test'
                           WHERE reply_token = 'tok-cold3'"""))
    world.commit()
    assert sc._venue_for_email(world, "bookings@room.test") is not None, (
        "a claimed booking inbox no longer resolves to its venue")

    # And unclaimed: the claim is what the JOIN needs, so an unclaimed row
    # resolves nothing, which is the pre-signup state.
    world.execute(text("""UPDATE showcase_venue_pitches
                             SET claimed_venue_id = NULL
                           WHERE reply_token = 'tok-cold3'"""))
    world.commit()
    assert sc._venue_for_email(world, "bookings@room.test") is None


def test_the_pay_prefill_is_this_venues(world, monkeypatch):
    """`_pitch_default_pay` reads the venue's rate card. The wrong venue
    there puts another business's pricing on the form."""
    from backend.routes import showcases as sc
    seen = []
    monkeypatch.setattr(sc, "_pitch_default_pay",
                        lambda db_, venue, aid: seen.append(
                            venue and venue["id"]) or {})
    _ask(world)
    ours = _pitch(world)
    _second_venue(world)
    sc._pitch_reply_view(world, ours)
    assert seen == [VENUE], seen


def test_a_tombstoned_claimed_venue_resolves_to_nothing(world):
    """Same rule as the email path: a deleted venue is nobody's."""
    from backend.routes import showcases as sc
    _ask(world)
    world.execute(text("UPDATE venues SET deleted_at = CURRENT_TIMESTAMP "
                       "WHERE id = :v"), {"v": VENUE})
    world.commit()
    assert sc._pitch_reply_view(world, _pitch(world))["venue"] is None

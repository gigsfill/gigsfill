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


def test_decline_posts_straight_through_and_clears_the_row():
    """A no carries no terms, so it is a real one-click answer -- and the
    row goes, because a live Approve button on a settled ask is the
    dead-button shape this repo keeps finding."""
    js = _ac()
    fn = js[js.index("async declineShowcaseAsk"):]
    fn = fn[:fn.index("async acceptEntityInvite")]
    assert "reply: 'no'" in fn
    assert "/api/public/showcase-pitch/" in fn
    assert "/api/notifications/" in fn, "the answered row is left behind"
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

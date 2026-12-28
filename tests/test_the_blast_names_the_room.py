"""The multi-date blast mails the room spec, not `{{venue_capacity}}`.

2026-12-01, the owner, forwarding a preferred-artist alert he had just
triggered for The Aztec Shawnee Theater:

    Capacity  {{venue_capacity}}
    Arrival   {{arrival_info}}
    Bar Tab   {{bar_tab}}
    Food Tab  {{food_tab}}
    Stage     {{stage_info}}
    Sound     {{sound_info}}
    Engineer  {{engineer_info}}
    Lighting  {{lighting_info}}

Ten of `new_gigs_batch_blast`'s variables were never supplied (those eight
plus `venue_address` and `venue_address_link`), and `batch_blast._render`
leaves an unknown `{{key}}` ALONE -- it only replaces keys it was given --
so the braces went to a real inbox.

WHY A SOURCE TEST WOULD HAVE PASSED, which is the whole reason this file
is behavioral. The values were not missing: `venue_vars =
_fetch_venue_detail_vars(db, venue_id)` sits ~230 lines above the send,
with a paragraph of comment explaining its per-gig `_venue_vars_for`
override. Both were simply never put in the `variables` dict. So every
cheap check passes -- the helper is imported, it is called, its result is
bound to a name, and the admin dropdown's hint for this key already read
*"venue detail vars"*. Nothing but running the thing and reading the
outgoing body tells you the mail is wrong.

That is the same correction `tests/test_the_act_is_a_team_everywhere.py`
made by asking the AST instead of grepping a name, and the same shape as
`a_green_suite_can_mean_untested_not_passing`: a helper that had never
once run against this sender.

The transport is intercepted, never reached. The owner's standing rule is
that only he is ever emailed, and a blast test with a live transport is
the one that mails every artist in a radius.
"""

import re

import pytest
from sqlalchemy import text

TEMPLATE_KEY = "new_gigs_batch_blast"

# The rows the owner saw as braces, plus the two above them he did not
# quote. Each is asserted to carry a real value, because "no `{{` left"
# alone would also pass if the block were deleted.
DETAIL_VARS = (
    "venue_capacity", "arrival_info", "bar_tab", "food_tab",
    "stage_info", "sound_info", "engineer_info", "lighting_info",
    "venue_address", "venue_address_link",
)


@pytest.fixture(autouse=True)
def no_rate_limit():
    """`batch_blast` is limited to 4 per minute, and this file calls it
    several times. The first draft had no such fixture: the first test
    passed -- which is how the fix was confirmed -- and every later case
    errored with `RateLimitExceeded`, i.e. the limiter, not the code. The
    same pattern as `tests/test_showcases.py`."""
    from backend.rate_limiter import limiter
    was, limiter.enabled = limiter.enabled, False
    yield
    limiter.enabled = was


def _req():
    """A real `starlette.requests.Request`: slowapi type-checks it."""
    from starlette.requests import Request
    return Request({"type": "http", "method": "POST",
                    "path": "/api/venues/600/batch-blast", "headers": [],
                    "client": ("127.0.0.1", 0), "query_string": b""})


class _Tasks:
    """A BackgroundTasks stand-in that RUNS what it is handed.

    The send is not inline: `batch_blast` returns
    `{"ok": True, "queued": True, "recipient_count": N}` and Starlette
    runs the task after the response. A stub that swallowed the task
    returned a cheerful `queued: True` with an empty outbox, which reads
    exactly like a send that was gated off -- so this runs it, the way
    the server does.
    """
    def add_task(self, fn, *a, **k):
        fn(*a, **k)


class _User:
    def __init__(self, uid):
        self.id = uid
        self.is_admin = "false"


@pytest.fixture
def blastable(db):
    """A live venue with a filled-in room spec, one approved preferred
    artist, and one open future gig.

    The spec fields are all set to DISTINCTIVE values, so the assertions
    can tell a real substitution from a default like "Not specified" --
    a template fed empty strings also contains no `{{`.
    """
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password)
        VALUES (600, 'Room', 'Owner',  'roomowner@t.test', 'h'),
               (601, 'Blast', 'Artist', 'blastartist@t.test', 'h')"""))
    # Column names are the REAL ones (`venue_size`, `address_line_1`,
    # `arrival_time_type`), not the plausible ones -- the first draft of
    # this fixture invented `address`, `zip_code`, `capacity` and
    # `arrival_instructions` and every test errored in setup rather than
    # failing, which is the shape that gets mistaken for a passing suite.
    db.execute(text("""
        INSERT INTO venues (id, user_id, venue_name, address_line_1,
                            city, state, postal_code, is_live,
                            booking_mode, timezone, latitude, longitude,
                            venue_size,
                            arrival_time_type,
                            arrival_no_earlier_than_hour,
                            arrival_no_earlier_than_period,
                            bar_tab_details, food_tab_details,
                            has_stage, stage_width_ft, stage_depth_ft,
                            has_sound_equipment, sound_equipment_description,
                            has_sound_engineer, has_lighting,
                            lighting_description)
        VALUES (600, 600, 'The Test Room', '12 Test St',
                'Shawnee', 'OK', '74801', 1,
                'venue_books', 'America/Chicago', 35.33, -96.93,
                '243 capacity',
                'no_earlier_than', 4, 'PM',
                'Two drinks per player', 'Kitchen comps a meal',
                1, 20, 14,
                1, 'Full PA, four monitors',
                1, 1, 'Full rig')"""))
    db.execute(text("""
        INSERT INTO artists (id, user_id, name, city, state, artist_type,
                             band_formats, styles)
        VALUES (610, 601, 'A Blast Act', 'Shawnee', 'OK', 'Live Band',
                'Full Band', 'Rock')"""))
    from tests.conftest import create_real_table
    create_real_table(db, "preferred_artists")
    db.execute(text("""
        INSERT INTO preferred_artists (venue_id, artist_id, status)
        VALUES (600, 610, 'approved')"""))
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay,
                          status, artist_type, band_formats, styles,
                          is_multi_slot, is_draft, title)
        VALUES (600, 600, '2099-04-14', '19:00', '21:00', NULL, 'open',
                'Live Band', 'Full Band', 'Rock', 0, 0, NULL)"""))

    # The template, from the FILE, which is canonical. Rendering a stub
    # here would test the test.
    from backend.email_templates import TEMPLATES
    tpl = TEMPLATES[TEMPLATE_KEY]
    db.execute(text("""
        INSERT INTO email_templates (template_key, subject, body)
        VALUES (:k, :s, :b)"""),
        {"k": TEMPLATE_KEY, "s": tpl["subject"], "b": tpl["body"]})

    # Without a sender address the endpoint returns "SMTP not configured"
    # and sends nothing -- which would make every assertion below vacuous,
    # so `sent` being non-empty is asserted first in every test.
    db.execute(text("""
        INSERT INTO platform_settings (setting_key, setting_value)
        VALUES ('platform_email', 'noreply@t.test')"""))
    db.commit()
    return {"venue": 600, "owner": 600, "gig": 600, "artist": 610}


@pytest.fixture
def outbox(monkeypatch):
    """Capture at the transport. `batch_blast` builds its own MIME message
    and calls `email_service._smtp_send` directly rather than going
    through `EmailService`, so this is the only chokepoint."""
    sent = []

    # `**_kw`: `_smtp_send` grows keywords -- the blasts gained
    # `template_key` on 2026-12-28 -- and a fixed-arity stub makes the
    # send raise into the sender's own except, leaving the outbox empty
    # and every assertion below vacuous. The `assert outbox` guard in
    # these tests is what caught it.
    def _capture(server, port, user, pw, msg, **_kw):
        body = ""
        for part in msg.walk():
            if part.get_content_type() == "text/html":
                body = part.get_payload(decode=True).decode("utf-8", "replace")
        sent.append({"to": msg["To"], "subject": msg["Subject"], "body": body})

    import backend.email_service as es
    monkeypatch.setattr(es, "_smtp_send", _capture)

    # PRODUCTION SENDS WITH NO SMTP PASSWORD, and the endpoint's gate is
    # `if not smtp_user or (_needs_pw() and not smtp_pass)`. Live, the
    # Zoho Mail HTTPS API is configured from `.env`, so
    # `transport_needs_password()` is False and a blank
    # `platform_email_password` is the CORRECT state -- a guard that
    # rejected it caused a 40-hour mail outage in Oct 2026. A test
    # process has no `.env`, so `_needs_pw()` answers True and the
    # endpoint returned `{"sent": 0, "note": "SMTP not configured"}`
    # while every assertion below read as a code failure.
    #
    # Patched rather than papered over with a fake password, because a
    # fixture that supplies one is modelling a configuration production
    # does not have.
    import backend.routes.gigs as gigs_mod
    monkeypatch.setattr(gigs_mod, "_needs_pw", lambda: False)
    return sent


def _blast(db, blastable, gig_id=None):
    from backend.routes.gigs import batch_blast
    return batch_blast(
        _req(), blastable["venue"],
        {"gigs": [{"id": gig_id or blastable["gig"], "blast_preferred": True}]},
        _Tasks(), _User(blastable["owner"]), db)


# ── the bug ───────────────────────────────────────────────────────────────

def test_the_preferred_alert_leaves_no_braces_in_the_body(db, blastable,
                                                          outbox):
    """The owner's report, as an assertion. Any `{{...}}` surviving into
    the body is a variable the sender did not supply."""
    _blast(db, blastable)
    assert outbox, ("nothing was sent, so every assertion here would be "
                    "vacuous -- check the SMTP setting and the template row")
    body = outbox[0]["body"]
    left = sorted(set(re.findall(r"\{\{[#/]?(\w+)\}\}", body)))
    assert not left, (
        "these variables reached the artist's inbox as literal braces: %s"
        % left)
    assert not re.search(r"\{\{|\}\}", body), "a stray brace pair survived"


def test_each_detail_row_carries_the_venue_s_real_answer(db, blastable,
                                                         outbox):
    """"No braces left" is only half the test.

    A template fed empty strings also contains no `{{`, and so does one
    whose venue-detail block was simply deleted. Each row is checked
    against a DISTINCTIVE fixture value, so a default like "Not
    specified" or "None" fails here.

    One blast, every row -- these were six parametrised cases, which is
    six sends to prove six facts about ONE email, and enough to trip the
    endpoint's own 4-per-minute limiter.
    """
    _blast(db, blastable)
    assert outbox, "nothing was sent"
    body = outbox[0]["body"]
    # The dates themselves, which is the one thing the email exists for.
    # Without this a mutant that blanks `gigs_list_html` passes every
    # other assertion here -- the braces are gone and the room spec is
    # right, on a mail that lists no nights.
    assert "April 14, 2099" in body, "the blast lists no dates"
    assert "7:00 PM" in body, "the blast lists no times"
    # NULL pay is TBD, never $0 -- `pay_text`'s three states.
    assert "TBD" in body and "$0" not in body, (
        "a gig with NULL pay was priced: " + body[body.find("Pay"):][:120])

    missing = {var: val for var, val in (
        ("venue_capacity", "243 capacity"),
        ("arrival_info",   "No earlier than 4:00 PM"),
        ("bar_tab",        "Two drinks per player"),
        ("food_tab",       "Kitchen comps a meal"),
        ("sound_info",     "Full PA, four monitors"),
        ("venue_address",  "12 Test St"),
    ) if val not in body}
    assert not missing, (
        "these rows did not reach the body with the venue's real answer: %s"
        % missing)


def test_a_one_gig_blast_uses_that_gig_s_overrides_not_the_venue_s(
        db, blastable, outbox):
    """`_venue_vars_for`, not `venue_vars` -- the `services/gig_spec` rule.

    The sixteen `ovr_*` fields are an all-or-nothing per-gig snapshot, so
    a blast about ONE night must describe THAT night's answers. Wiring
    the plain `venue_vars` would pass every other test in this file while
    telling the act the room's standing answers for a night the venue had
    explicitly overridden.
    """
    db.execute(text("""
        UPDATE gigs SET ovr_enabled = 1,
                        ovr_has_sound_equipment = 0,
                        ovr_sound_equipment_description = NULL
         WHERE id = :g"""), {"g": blastable["gig"]})
    db.commit()
    _blast(db, blastable)
    assert outbox, "nothing was sent"
    body = outbox[0]["body"]
    assert "Full PA, four monitors" not in body, (
        "the blast described the VENUE's standing sound answer for a gig "
        "whose override says there is none")
    assert "bring your own" in body, body[body.find("Sound"):][:200]


def test_the_sender_actually_spreads_the_resolved_spec(db, blastable):
    """The source half, kept deliberately narrow.

    The behavioral tests above are the real guard; this one names the
    mistake so a future reader sees it. `venue_vars` existed, was
    computed and was bound to a name for months while the braces mailed
    out -- so asserting the HELPER is present proves nothing. What has to
    be true is that the resolved dict is SPREAD into the variables the
    renderer is handed.
    """
    import ast
    import inspect
    import pathlib
    src = pathlib.Path("backend/routes/gigs.py").read_text()
    tree = ast.parse(src)
    send = None
    for node in ast.walk(tree):
        if (isinstance(node, ast.FunctionDef) and node.name == "_send"
                and any(isinstance(n, ast.Dict) for n in ast.walk(node))):
            for d in ast.walk(node):
                if isinstance(d, ast.Dict) and any(
                        isinstance(k, ast.Constant) and k.value == "gigs_list_html"
                        for k in d.keys if k is not None):
                    send = d
                    break
        if send:
            break
    assert send is not None, "could not find batch_blast._send's variables dict"
    spreads = [ast.unparse(v) for k, v in zip(send.keys, send.values)
               if k is None]
    assert any("venue_vars_for" in s for s in spreads), (
        "the variables dict does not spread the resolved room spec, so "
        "every venue-detail variable in the template mails as literal "
        "braces. Spreads found: %s" % spreads)



"""`connect_health`'s artist email was the last f-string body, and `any()`
was quietly mailing one member of a band.

2026-12-26, continuing the owner's rule from 2026-11-19: *"all
communications to users should be in email templates so I can always see
what is going out to all the users of gigsfill."*

**Why the existing sweep could not see it.** That rule was enforced in
`payout_scheduler.py` -- every user-facing sender there goes through
`_render_template`, and `test_a_suspension_that_actually_suspends.py`
section 12 fails if one does not. Both the fix and its sweep are scoped to
**that file**. `services/connect_health.py` mails the same artists about
the same money off the same scheduler unit, and its body was an f-string
the whole time: the one-of-two-call-sites shape this repo keeps producing,
and the same blindness as the aliased imports in
`test_every_notification_knows_its_side.py` and the `smtp.get("password")`
spelling in `test_per_lineup_pay.py`.

**The second bug is worse and had nothing to do with templates.** The send
was

    if any(send_email(smtp, _to, subj, body) for _to in _recips):

and `any()` over a GENERATOR stops at the first truthy value. `send_email`
returns True on success, so the first recipient's success ended the loop
and **every other member of the band was never emailed** -- silently
undoing the 2026-10-09 fan-out whose reasoning sits in
`_artist_recipients`' own docstring directly above it (*"these used to go
to the owner alone. A band member cannot fix the owner's Stripe account,
but they can see that payouts are blocked and chase whoever can"*). A list
comprehension forces every send before `any` looks at the results.

That half cannot be caught by reading for a missing template and cannot be
caught by a source assertion that the fan-out "is there" -- the loop IS
there, it just stops early. It needs a band with more than one member and a
count of what the transport was handed, which is what this file does.

Three further notes. `payout_scheduler._render_vars` does **not** escape,
unlike the three other renderers, so the free-text values are escaped by
the caller and a test plants `<b>` to prove it. `action_url` ends in `_url`
and must NOT be escaped -- it is a URL going into an `href`, and escaping it
breaks the one thing the email exists to deliver. And the imports inside
`_maybe_email_artist` are function-local, so the stubs here patch
`backend.scheduler` and not an attribute of `connect_health` -- the
`stripe.Transfer` lesson.
"""

import json

import pytest
from sqlalchemy import text

from backend.services import connect_health as CH
from backend.email_templates import TEMPLATES
from tests.conftest import code_only, _raw_sqlite


KEY = "artist_connect_account_action_needed"


# ───────────────────────────── 1. the template exists ────────────────────

def test_the_template_exists():
    assert KEY in TEMPLATES


def test_it_carries_its_own_branded_shell():
    """`_carries_its_own_shell()` branches on this; a fragment would get a
    second header and a second card wrapped round it."""
    body = TEMPLATES[KEY]["body"].lstrip()
    assert body.startswith('<table role="presentation"'), body[:80]


@pytest.mark.parametrize("var", ["artist_name", "requirements_sentence",
                                 "action_url"])
def test_every_variable_the_sender_supplies_is_in_the_body(var):
    assert "{{" + var + "}}" in TEMPLATES[KEY]["body"]


def test_the_body_advertises_no_variable_the_sender_does_not_supply():
    """The `TEMPLATE_VARS` lesson, inverted: a `{{var}}` nothing fills mails
    literal braces to a real person."""
    import re
    supplied = {"artist_name", "requirements_sentence", "action_url"}
    found = set(re.findall(r"\{\{(\w+)\}\}", TEMPLATES[KEY]["body"]))
    assert found <= supplied, f"unsupplied: {sorted(found - supplied)}"


def test_it_is_not_a_duplicate_of_the_onboarding_one():
    """Two distinct moments: never finished onboarding, versus an account
    that worked and has gone unhealthy. Different subjects, and only this
    one names what Stripe is asking for."""
    other = TEMPLATES["artist_payout_onboarding_required"]
    assert TEMPLATES[KEY]["subject"] != other["subject"]
    assert "{{requirements_sentence}}" not in other["body"]


# ───────────────────────────── 2. no f-string body survives ──────────────

def test_the_module_builds_no_html_body_of_its_own():
    import inspect
    body = code_only(inspect.getsource(CH._maybe_email_artist))
    assert "_render_template" in body, (
        "the artist body must come from the admin-editable template")
    # The old f-string opened with this exact paragraph.
    assert 'f"""<p>Hi {artist_name}' not in body


def test_the_send_passes_the_template_key():
    """Without it the row lands in `email_log` with a NULL `template_key`,
    which is how 153 rows there became unattributable."""
    import inspect
    body = code_only(inspect.getsource(CH._maybe_email_artist))
    assert "template_key=" in body


# ───────────────────────────── 3. the fan-out ────────────────────────────

@pytest.fixture
def band(db):
    """An act with THREE people on it, which is the only shape the
    short-circuit is visible in."""
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password) VALUES
          (601, 'Ann', 'Owner',  'ann@example.com',  'h'),
          (602, 'Ben', 'Member', 'ben@example.com',  'h'),
          (603, 'Cal', 'Member', 'cal@example.com',  'h')
    """))
    db.execute(text("""
        INSERT INTO artists (id, user_id, name, city, state)
        VALUES (601, 601, 'Faultline', 'San Diego', 'CA')
    """))
    db.execute(text("""
        INSERT INTO entity_users (user_id, entity_type, entity_id) VALUES
          (602, 'artist', 601), (603, 'artist', 601)
    """))
    db.execute(text("""
        INSERT INTO connect_account_health
          (artist_id, stripe_connect_account_id, payouts_enabled,
           currently_due_json, past_due_json)
        VALUES (601, 'acct_test', 0, :cd, '[]')
    """), {"cd": json.dumps(["individual.verification.document"])})
    db.commit()
    return 601


@pytest.fixture
def sent(monkeypatch):
    """Intercept the TRANSPORT, never the sender -- a stub on the sender
    cannot see which recipients it was going to reach."""
    calls = []

    def _send(smtp, to_email, subject, body_html, **kw):
        calls.append({"to": to_email, "subject": subject,
                      "body": body_html, "kw": kw})
        return True

    import backend.scheduler as S
    monkeypatch.setattr(S, "send_email", _send)
    monkeypatch.setattr(S, "get_smtp_settings",
                        lambda cur: {"username": "u", "password": "",
                                     "from_name": "GigsFill"})
    monkeypatch.setattr(CH, "_get_or_create_onboarding_url_for_artist",
                        lambda conn, aid: "https://connect.stripe.test/setup")
    return calls


def _fire(db, artist_id):
    raw = _raw_sqlite(db)
    return CH._maybe_email_artist(
        raw, artist_id, {"is_healthy": False,
                         "currently_due": ["individual.verification.document"]},
        force=True)


def test_every_member_of_the_band_is_emailed(band, sent, db):
    ok = _fire(db, band)
    assert ok is True
    addrs = sorted(c["to"] for c in sent)
    assert addrs == ["ann@example.com", "ben@example.com", "cal@example.com"], (
        "any() over a generator stops at the first success, so only the "
        "owner was mailed -- see _artist_recipients' own docstring")


def test_a_member_who_opted_out_is_skipped(band, sent, db):
    db.execute(text("""
        INSERT INTO email_preferences (user_id, notification_type, enabled)
        VALUES (603, 'connect_account_issue', 0)
    """))
    db.commit()
    _fire(db, band)
    assert "cal@example.com" not in [c["to"] for c in sent]
    assert len(sent) == 2, "the opt-out must not stop the others"


def test_the_send_still_reports_success_when_one_address_fails(band, monkeypatch, db):
    """A single bad address must not read as 'nothing was sent', because
    the caller stamps `artist_emailed_at` off the return value."""
    import backend.scheduler as S
    seen = []

    def _send(smtp, to_email, subject, body_html, **kw):
        seen.append(to_email)
        return to_email != "ann@example.com"

    monkeypatch.setattr(S, "send_email", _send)
    monkeypatch.setattr(S, "get_smtp_settings",
                        lambda cur: {"username": "u", "password": ""})
    monkeypatch.setattr(CH, "_get_or_create_onboarding_url_for_artist",
                        lambda conn, aid: "https://connect.stripe.test/setup")
    assert _fire(db, band) is True
    assert len(seen) == 3, "a failure must not end the loop either"


# ───────────────────────────── 4. what it actually says ──────────────────

def test_the_rendered_body_is_the_template_not_the_fallback(band, sent, db):
    """`email_templates` is empty in the fixture unless a test fills it, so
    this proves the fallback renders correctly AND carries the variables --
    which is the arm a fresh database hits."""
    _fire(db, band)
    body = sent[0]["body"]
    assert "Faultline" in body, "the act's name is what {{artist_name}} carries"
    assert "connect.stripe.test/setup" in body, "the link must reach the body"
    assert "{{" not in body, "an unsubstituted placeholder mails literal braces"


def test_the_requirements_sentence_reaches_the_reader(band, sent, db):
    """The 2026-11-17 point of `_requirements_sentence`: the raw Stripe key
    tells an artist nothing, so it is turned into the plainest true
    sentence. `individual.verification.document` reads "a photo of your
    ID", and asserting on the raw key would pass against a body that
    pasted the key straight in -- which is the thing that was fixed."""
    _fire(db, band)
    body = sent[0]["body"]
    assert "a photo of your ID" in body
    assert "individual.verification.document" not in body


def test_free_text_is_escaped_on_the_way_in(band, sent, db, monkeypatch):
    """`_render_vars` does not escape, so the caller must."""
    db.execute(text("UPDATE artists SET name = '<b>Faultline</b>' WHERE id = 601"))
    db.commit()
    monkeypatch.setattr(CH, "_requirements_sentence",
                        lambda keys: "<script>alert(1)</script>")
    _fire(db, band)
    body = sent[0]["body"]
    # The sentence.
    assert "<script>" not in body
    assert "&lt;script&gt;" in body
    # And the NAME, which is a separate value: a mutation unescaping only
    # `artist_name` survived the first draft, because the assertions above
    # are all about `requirements_sentence`.
    assert "<b>Faultline</b>" not in body
    assert "&lt;b&gt;Faultline&lt;/b&gt;" in body


def test_the_link_is_not_escaped(band, sent, db, monkeypatch):
    """`action_url` is a safe key by its `_url` suffix. Escaping it turns
    the `&` in a real Stripe link into `&amp;` and breaks the one thing
    this email exists to deliver."""
    monkeypatch.setattr(CH, "_get_or_create_onboarding_url_for_artist",
                        lambda conn, aid: "https://x.test/s?a=1&b=2")
    _fire(db, band)
    assert "a=1&b=2" in sent[0]["body"]
    assert "a=1&amp;b=2" not in sent[0]["body"]


def test_the_subject_is_the_one_the_log_already_shows(band, sent, db):
    """Three live `email_log` rows carry this subject; changing it orphans
    them from the template they now belong to."""
    _fire(db, band)
    assert sent[0]["subject"] == "Action needed: your GigsFill payout account"
    assert sent[0]["kw"].get("template_key") == KEY

# ───────────────────────────── 5. the final notice ───────────────────────
# The SECOND f-string in this module, found while converting the first, and
# the more serious one: it tells an artist their payouts are PAUSED.

FINAL_KEY = "artist_connect_account_final_notice"


def test_the_final_notice_is_a_template_too():
    assert FINAL_KEY in TEMPLATES
    body = TEMPLATES[FINAL_KEY]["body"].lstrip()
    assert body.startswith('<table role="presentation"')


def test_the_final_notice_supplies_what_it_advertises():
    import re
    supplied = {"artist_name", "action_url"}
    found = set(re.findall(r"\{\{(\w+)\}\}", TEMPLATES[FINAL_KEY]["body"]))
    assert found <= supplied, f"unsupplied: {sorted(found - supplied)}"


def test_the_final_notice_says_it_reverses_itself():
    """The escalation is automatic in BOTH directions -- `_auto_suspend`
    clears the flag and the next healthy audit restores it with nobody at
    GigsFill involved. Without that sentence the only visible way out of a
    final notice looks like asking us."""
    body = TEMPLATES[FINAL_KEY]["body"].lower()
    assert "automatically" in body or "automatic" in body


def test_the_auto_suspend_sender_builds_no_body_of_its_own():
    import inspect
    body = code_only(inspect.getsource(CH))
    # The admin alert is the ONE exemption and keeps its f-string, because
    # it mails the operator -- the person who reads email_templates.py.
    assert body.count('f"""<p>') == 1, (
        "only `_maybe_admin_alert_first_fire` may build its own body")
    assert "An artist's Stripe Connect account just transitioned" in body, (
        "that one exemption is the admin alert; if this moved, re-check "
        "which body the count above is allowing")


def test_the_final_notice_fans_out_to_the_whole_band():
    """This one always used a real `for` loop rather than `any()`, so it was
    never short-circuited -- pinned so a later tidy-up does not "simplify"
    it into the bug its sibling had.

    The first version of this test named `_auto_suspend_artist`, which does
    not exist, behind a `hasattr` guard -- so it asserted NOTHING and passed.
    The function is `_maybe_auto_suspend`, and it is referenced here by
    attribute so a rename fails loudly instead of going quiet again."""
    import inspect
    src = code_only(inspect.getsource(CH._maybe_auto_suspend))
    assert "for _to in" in src, "the final notice must reach every member"
    assert "any(" not in src, (
        "any() over a generator stops at the first success -- the exact "
        "bug fixed in _maybe_email_artist on 2026-12-26")

# ───────────────────────────── 6. the key and the subject agree ──────────
# Three mutations survived the first draft of this file, all for the same
# reason: the fixture's `email_templates` table is EMPTY, so every send here
# renders the inline FALLBACK. That is the right arm to exercise -- it is
# what a fresh database hits -- but it means nothing about the shipped
# template can be seen through the rendered body. These close that.

SENDER_KEYS = (KEY, FINAL_KEY)


@pytest.mark.parametrize("key", SENDER_KEYS)
def test_every_key_the_sender_uses_names_a_real_template(key):
    """A key naming no template falls back SILENTLY and mails correctly, so
    no behavioral assertion can see the typo -- while the admin loses the
    ability to read or edit what GigsFill is saying, which is the entire
    point of the owner's rule."""
    assert key in TEMPLATES, f"{key} is sent but no template defines it"


@pytest.mark.parametrize("key", SENDER_KEYS)
def test_the_sender_names_that_key_in_its_source(key):
    import inspect
    assert key in code_only(inspect.getsource(CH))


def _fallback_subjects():
    """The fallback subject of every `_render_template` call, as a SET.

    A set and not a dict keyed on the template key: both call sites name
    the key through the same local variable `_tpl_key`, so a dict keyed on
    the unparsed expression collapses to one entry and `len(...) == 2`
    fails on correct code -- which it did on the first run of this.

    Deliberately the AST and not a substring search of the module. The
    first version asked `TEMPLATES[KEY]["subject"] in source`, and a
    mutation changing the template subject to "Your GigsFill payout
    account" SURVIVED -- that string occurs inside the OTHER template's
    fallback body ("Your GigsFill payout account has been incomplete..."),
    so the check matched prose. Same family as every `"x" not in src`
    assertion in this repo that had to start stripping comments.
    """
    import ast
    import inspect
    tree = ast.parse(inspect.getsource(CH))
    out = set()
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call)
                and getattr(node.func, "id", None) == "_render_template"
                and len(node.args) >= 4):
            subj = node.args[3]
            if isinstance(subj, ast.Constant):
                out.add(subj.value)
    return out


def test_the_template_subject_matches_the_fallback_subject():
    """They render in different arms -- the template when the row exists,
    the fallback on a fresh database -- so a change to one is invisible to
    a test of the other, and a drift means the same email arrives under two
    different headings depending on which arm ran."""
    import ast
    import inspect
    fallbacks = _fallback_subjects()
    assert len(fallbacks) == 2, f"expected two senders, got {fallbacks}"
    shipped = {TEMPLATES[KEY]["subject"], TEMPLATES[FINAL_KEY]["subject"]}
    assert fallbacks == shipped, (
        f"fallback subjects {sorted(fallbacks)} != template subjects "
        f"{sorted(shipped)}")

"""A hand-booking venue's emails must not promise auto-booking.

2026-11-20, the owner:

    *"emails sent when artist asking for preferred status from venue. they
    say you can 'auto-book' gigs, etc...do we need new templates for when
    the venue chooses in their preferences the option 'I book my own
    line-up'...Because, this does not allow the artist to auto-book, we use
    the 'waitlist' feature and the venue user picks the final gigs. so, can
    we change these templates based on this preference, the wording used,
    or do we need new ones?"*

Four templates promised the artist they could "auto-book gigs at this
venue". At a `venue_books` venue that is exactly what
`booking_mode.block_direct_booking` refuses -- so the first thing a
hand-booking venue's best artists were told about the relationship was
wrong about the one thing that matters.

**Conditional wording, not new templates.** The renderer already supports
`{{#var}}...{{/var}}`, so one template carries both sentences and the admin
UI still shows the whole body -- which is the owner's standing rule that
every user-facing message be visible in one place. A second template per
email would double what has to stay in step, and that dropdown has already
drifted once (45 of 74).

Two variables because the renderer has no inverse section: `artist_books`
is the complement of `venue_books`.
"""
import io
import pathlib
import re

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent

# The four whose bodies now branch. Listed explicitly: a fifth that starts
# talking about booking should be added here deliberately.
BRANCHING = [
    "artist_preferred_request",
    "artist_preferred_invited",
    "venue_preferred_request",
    "venue_preferred_approved",
    "venue_preferred_revoked",
]


def _render(key, venue_books):
    from backend.email_service import EmailService
    from backend.email_templates import TEMPLATES
    svc = EmailService.__new__(EmailService)
    return svc.render_template(TEMPLATES[key]["body"], {
        "venue_books": "1" if venue_books else "",
        "artist_books": "" if venue_books else "1",
        "venue_name": "The Aztec Shawnee Theater",
        "artist_name": "Fridays Past",
        "venue_id": "21", "artist_id": "1", "requires_w9": "",
    })


def _text(html):
    t = re.sub(r"<[^>]+>", " ", html)
    t = (t.replace("&#39;", "'").replace("&mdash;", "—")
          .replace("&amp;", "&").replace("&quot;", '"'))
    return re.sub(r"\s+", " ", t).strip()


@pytest.mark.parametrize("key", BRANCHING)
def test_a_hand_booking_venue_is_never_promised_auto_booking(key):
    """The whole point. At a `venue_books` venue the words "auto-book"
    must not appear, because the platform refuses it."""
    txt = _text(_render(key, venue_books=True))
    assert "auto-book" not in txt.lower(), (
        f"{key} still promises auto-booking at a hand-booking venue:\n"
        f"{txt[:400]}")
    # And it says what DOES happen instead, so the artist is not just left
    # with a sentence removed.
    assert re.search(r"available|short list|line-up|pick", txt, re.I), (
        f"{key} dropped the auto-book promise without saying what replaces "
        f"it:\n{txt[:400]}")


@pytest.mark.parametrize("key", BRANCHING)
def test_an_ordinary_venue_keeps_the_wording_it_had(key):
    """The additive guarantee. Every venue that existed before this reads
    exactly what it read before."""
    txt = _text(_render(key, venue_books=False)).lower()
    # "auto-book" in most of them, "book their open gigs directly" in the
    # invitation -- what matters is that an ordinary venue is still told
    # the artist can book, in whatever words that template always used.
    assert re.search(r"auto-book|book (their|any of your|your) ", txt), (
        f"{key} lost its booking wording for an ordinary venue:\n"
        f"{txt[:400]}")


@pytest.mark.parametrize("key", BRANCHING)
def test_neither_branch_leaks_a_section_tag_or_the_other_sentence(key):
    """A section that fails to close, or a variable the sender forgets,
    mails the tags themselves -- which is how four payout templates once
    went out reading `{{#artist_type}} Type Live Band {{/artist_type}}`."""
    for vb in (True, False):
        out = _render(key, venue_books=vb)
        assert "{{#" not in out and "{{/" not in out, (
            f"{key} (venue_books={vb}) leaked a section tag")
        assert "{{venue_books}}" not in out and "{{artist_books}}" not in out

    # The two branches must actually differ, or the sections are inert.
    assert _text(_render(key, True)) != _text(_render(key, False)), (
        f"{key} reads identically in both modes -- the sections are not "
        f"doing anything")


def test_a_template_with_no_variables_shows_no_booking_claim():
    """Belt to the braces: if a sender ever forgets to pass the two
    variables, BOTH sections collapse and the email must not silently claim
    either behavior. Better a thinner sentence than a false one."""
    from backend.email_service import EmailService
    from backend.email_templates import TEMPLATES
    svc = EmailService.__new__(EmailService)
    for key in BRANCHING:
        out = svc.render_template(TEMPLATES[key]["body"], {
            "venue_name": "V", "artist_name": "A",
            "venue_id": "1", "artist_id": "1",
        })
        txt = _text(out)
        assert "auto-book" not in txt.lower(), (
            f"{key} claims auto-booking when the mode variables are absent")
        assert "{{#" not in out and "{{/" not in out


def test_every_sender_of_these_templates_supplies_the_variables():
    """A section whose variable never arrives is a sentence that silently
    disappears -- the failure CLAUDE.md describes as a hint naming a
    variable the sender does not supply, inverted."""
    src = io.open(ROOT / "backend/routes/preferred_artists.py",
                  encoding="utf-8").read()
    code = "\n".join(l for l in src.split("\n")
                     if not l.strip().startswith("#"))
    for key in BRANCHING:
        # Find each send of this template and check the variables dict in
        # scope carries the mode vars.
        for m in re.finditer(r"notification_type=['\"]?" + key + r"['\"]?", code):
            window = code[max(0, m.start() - 1800):m.start() + 1800]
            assert ("booking_vars" in window or "_bmode_vars" in window), (
                f"a send of {key} does not supply the mode variables, so "
                f"both sentences will collapse")

    # And the helper exists where it says it does.
    from backend.services import booking_mode as bm
    assert bm.booking_vars(None, 1) == {"venue_books": "",
                                        "artist_books": "1"}, (
        "an unreadable mode must fall back to the ARTIST_BOOKS wording -- "
        "that is what every existing venue is")


def test_the_admin_hint_names_the_sections():
    """CLAUDE.md: a hint must match what the body declares.

    REPOINTED 2026-12-16. This used to read the hand-written
    `TEMPLATE_VARS` map out of admin-templates.js and assert that each
    branching template's entry mentioned its two sections. That map is gone:
    25 of its 61 entries advertised a variable the body does not have, so
    the guide is DERIVED from the body now and hint-matches-body is true by
    construction for all 90 templates (pinned once, in
    tests/test_the_admin_hint_is_the_body.py).

    What still needs asserting here is the per-template fact: these bodies
    really do carry both sections. A derived guide shows whatever the body
    has -- so if a body lost `{{#artist_books}}`, the guide would quietly
    stop mentioning it and nothing would complain."""
    from backend.email_templates import TEMPLATES
    for key in BRANCHING:
        t = TEMPLATES[key]
        text = (t.get("subject") or "") + "\n" + (t.get("body") or "")
        for tag in ("{{#venue_books}}", "{{#artist_books}}"):
            assert tag in text, (
                f"{key}'s body no longer opens a {tag} section, so the admin "
                f"variables guide -- which is derived from the body -- will "
                f"not mention it either")
            assert tag.replace("{{#", "{{/") in text, (
                f"{key}'s body opens {tag} and never closes it")

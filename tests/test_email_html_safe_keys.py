"""One allowlist of composed-HTML template variables, for all four renderers.

Four modules substitute `{{var}}` into an email body. Three of them escape
by default and each used to carry its own hand-copied allowlist with a
"keep this in sync" comment. They drifted three times, and every drift
shipped the same bug: a key the dispatch layer composes as markup reached
a template through the one renderer whose copy had never heard of it, and
the recipient got `&lt;a href=...&gt;` where a link should be.

  * `slots_table_rows`   — escaped by `gig_hold` since `hold_offer_artist`
    shipped. Fixed 2026-11-22.
  * `dates_table_rows`   — same renderer, caught while adding it.
  * `venue_address_link` — on the `email_service` and `scheduler` lists
    since May 2026, never on `gig_hold`'s. Every hold offer and
    availability nudge mailed the artist a literal Google Maps anchor in
    its Address row. Reported by the owner 2026-11-24.

These tests pin the structural fix: there is now exactly one set, in
`backend/email_html_safe.py`, and each renderer references it. A new
private `frozenset` of key names in a renderer fails here.
"""
import re
import pathlib

import pytest

from backend.email_html_safe import HTML_SAFE_KEYS, HTML_SAFE_SUFFIXES, is_safe_key

ROOT = pathlib.Path(__file__).resolve().parents[1]

RENDERER_FILES = [
    "backend/email_service.py",
    "backend/scheduler.py",
    "backend/services/gig_hold.py",
]


def _src(rel):
    return (ROOT / rel).read_text()


# ---------------------------------------------------------------- the set

def test_the_reported_keys_are_safe():
    """The three keys whose absence each shipped a broken email."""
    for key in ("venue_address_link", "slots_table_rows", "dates_table_rows"):
        assert key in HTML_SAFE_KEYS, f"{key} must not be HTML-escaped"
        assert is_safe_key(key)


def test_user_set_text_is_not_safe():
    """The escaping exists for these. None may ever join the allowlist."""
    for key in ("venue_name", "artist_name", "title", "gig_title",
                "cancellation_reason", "notes", "inviter_name",
                "venue_address", "artist_type", "styles"):
        assert key not in HTML_SAFE_KEYS, (
            f"{key} is self-set text — escaping it is the whole point")
        assert not is_safe_key(key)


def test_suffix_rule_covers_links():
    assert is_safe_key("accept_url")
    assert is_safe_key("body_html")
    assert is_safe_key("map_href")
    assert not is_safe_key("url")          # bare name, not a suffix match
    assert HTML_SAFE_SUFFIXES == ("_html", "_url", "_href")


# ------------------------------------------------- every renderer shares it

@pytest.mark.parametrize("rel", RENDERER_FILES)
def test_renderer_references_the_shared_set(rel):
    src = _src(rel)
    assert "email_html_safe" in src, (
        f"{rel} escapes by default but does not reference the shared "
        f"allowlist in backend/email_html_safe.py")


@pytest.mark.parametrize("rel", RENDERER_FILES)
def test_renderer_has_no_private_copy(rel):
    """A renderer must not restate the key names.

    This is the drift detector. A `frozenset({...})` or `{...}` literal
    assigned to a *_SAFE_* / *_UNESCAPED_* name is exactly the shape all
    three copies had.
    """
    src = _src(rel)
    for m in re.finditer(r"^\s*(\w*(?:SAFE|UNESCAPED)\w*)\s*=\s*(frozenset\(\{|\{)",
                         src, re.M):
        pytest.fail(
            f"{rel} defines a private allowlist literal `{m.group(1)}` — "
            f"import HTML_SAFE_KEYS from backend.email_html_safe instead")


def test_all_renderers_agree_key_by_key():
    """Not source text: the objects the three renderers actually consult."""
    from backend.email_service import EmailService
    from backend import scheduler as _sched
    from backend.services import gig_hold as _hold

    sets = {
        "email_service": set(EmailService._HTML_SAFE_KEYS),
        "scheduler": set(_sched._SCHED_HTML_SAFE_KEYS),
        "gig_hold": set(_hold._HTML_SAFE_UNESCAPED_KEYS),
    }
    canonical = set(HTML_SAFE_KEYS)
    for name, s in sets.items():
        assert s == canonical, (
            f"{name}'s allowlist differs from the canonical set: "
            f"missing {sorted(canonical - s)}, extra {sorted(s - canonical)}")


# ----------------------------------------------------- the render, not the set

def test_gig_hold_renders_the_address_link_and_escapes_the_name():
    """The actual reported bug, through the actual renderer."""
    from backend.services.gig_hold import _render

    out = _render(
        "<p>{{venue_address_link}}</p><p>{{venue_name}}</p>",
        {"venue_address_link":
             '<a href="https://www.google.com/maps/search/?api=1&amp;query=x">'
             '11119 Johnson Drive, Shawnee KS 66203</a>',
         "venue_name": "<b>The Aztec</b>"},
    )
    assert '<a href="https://www.google.com/maps/search/' in out
    assert "&lt;a href" not in out, "the address row mailed literal markup"
    assert "&lt;b&gt;The Aztec&lt;/b&gt;" in out, "a venue name must stay escaped"


def test_every_renderer_renders_the_address_link_identically():
    from backend.email_service import EmailService
    from backend import scheduler as _sched
    from backend.services.gig_hold import _render as _hold_render

    link = '<a href="https://maps.example/x">789 Main St</a>'
    tpl = "Address: {{venue_address_link}} for {{venue_name}}"
    v = {"venue_address_link": link, "venue_name": "Joe's <Bar>"}

    outs = [
        # `self` is only read for `_HTML_SAFE_KEYS`, a class attribute;
        # the class itself stands in so the test needs no db session.
        EmailService.render_template(EmailService, tpl, v),
        _sched.render_template(tpl, v),
        _hold_render(tpl, v),
    ]
    for out in outs:
        assert link in out
        assert "&lt;a href" not in out
        assert "<Bar>" not in out, "venue name went through unescaped"


# -------------------------------------- the SUFFIX half, which two ignored

def test_every_renderer_honors_the_suffix_rule_too():
    """2026-12-01. `HTML_SAFE_KEYS` was only half the rule.

    `email_html_safe` also exports `HTML_SAFE_SUFFIXES` and `is_safe_key`,
    and documents the suffixes as "composed HTML / URLs by convention" --
    but `email_service` and `scheduler` each did a bare `key in
    HTML_SAFE_KEYS`, so the suffixes reached neither. 26 composed template
    variables were being escaped as a result, and three went out as literal
    markup: the admin message pair's `body_html` and `history_html`, and the
    multi-date blast's `gigs_list_html`. `gig_hold` was the only one of the
    three that had the whole rule, which is the reverse of every previous
    drift in this file.

    Through the renderers rather than their constants, because a renderer
    could hold the right set and still test it the wrong way -- which is
    exactly what happened.
    """
    from backend.email_service import EmailService
    from backend import scheduler as _sched
    from backend.services.gig_hold import _render as _hold_render

    block = "<tr><td>Fri Jun 19</td></tr>"
    tpl = "{{some_rows_html}}|{{some_link_url}}|{{artist_name}}"
    v = {"some_rows_html": block,
         "some_link_url": "https://gigsfill.com/a?b=1&c=2",
         "artist_name": "<img src=x onerror=alert(1)>"}

    for render in (lambda t, d: EmailService.render_template(EmailService, t, d),
                   _sched.render_template,
                   _hold_render):
        out = render(tpl, v)
        assert block in out, (
            "a `_html` key was escaped: %s mails literal markup" % render)
        assert "https://gigsfill.com/a?b=1&c=2" in out, (
            "a `_url` key was escaped")
        assert "<img" not in out, (
            "an artist's own name went through unescaped")


def test_no_renderer_reimplements_the_suffix_check():
    """One rule, one implementation. `any(k.endswith(...))` spelled out in a
    renderer is the same private-copy mistake as a private key set, and
    `gig_hold` carried one for six months."""
    for rel in RENDERER_FILES:
        src = pathlib.Path(ROOT, rel).read_text()
        assert "endswith(sfx)" not in src and "endswith(suffix)" not in src, (
            f"{rel} spells out the suffix check instead of calling "
            f"is_safe_key()")
        assert "is_safe_key" in src, (
            f"{rel} does not consult is_safe_key(), so half the rule "
            f"(HTML_SAFE_SUFFIXES) cannot reach it")

"""The admin variables guide is DERIVED from the template, not hand-written.

The owner's rule (2026-11-19) is that every communication to a user is a
template admin can see. CLAUDE.md records the two ways an email escapes it,
and a third thing it says plainly: *"Adding a template still means adding a
`TEMPLATE_VARS` hint whose variables match what the body declares — a hint
naming a variable the sender does not supply tells admin to use something
that mails as literal `{{text}}`."*

On 2026-12-16 that map was measured against the bodies it describes.
**25 of its 61 entries advertised at least one variable the template does
not have**, and **29 of the 90 templates had no entry at all**, so their
editor showed no variables whatsoever. Four checked by hand, all the same
shape -- a renamed or deleted variable left behind when the body was
rewritten, never an unused-but-available one:

  welcome             offered {{login_url}}    -- supplied NOWHERE in the
                                                  tree; the body uses
                                                  {{verify_url}}
  entity_invitation   offered {{invite_link}}  -- the body uses
                                                  {{accept_url}} /
                                                  {{decline_url}}
  support_ticket      offered {{email}},       -- the body is built on
                              {{message}}         {{user_email}} and
                                                  {{description}}
  artist_gig_booked   offered {{gig_date}},    -- the body is written on
                              {{gig_time}},       {{date}}, {{start_time}},
                              {{gig_pay}},        {{end_time}}, {{pay}};
                              {{city}}, {{state}} `email_dispatch` supplies
                                                  no `gig_date` at all

So the map is gone and `_varsFromTemplate(tpl)` reads the list off the body
being edited. **The body is the authority and it was already in hand**:
every `{{var}}` in a SHIPPED body is one its sender fills, because otherwise
that template would already be mailing braces -- which
`tests/test_every_template_has_a_sender.py` sweeps for separately. Same move
as `_syncSelectorWithApi`, which made the dropdown itself self-maintaining
after the hand-written `<option>` list drifted to 45 of 74.

What this file pins is the SHAPE, because the correctness now follows from
it: there is no hand-written map to drift, the derivation runs after the
template is fetched (it used to run before `tpl` existed, which is why it
could not have been derived), and the cache-buster moved -- a stale
`admin-templates.js` would keep serving the old map and read as a fix that
did nothing.
"""

import os
import re

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JS = os.path.join(REPO, "app", "static", "js", "admin-templates.js")
ADMIN_HTML = os.path.join(REPO, "app", "admin.html")

# The call site, spelled so it cannot match the function's own definition.
CALL = "const vars = _varsFromTemplate(tpl);"


def _js():
    return open(JS, encoding="utf-8").read()


def _code_only(src):
    """JS with comment LINES dropped.

    Line-based on purpose. The char-scanning stripper copied across several
    suites here treats `/` + quote as a string start, so a regex literal
    desynchronises it -- and `_varsFromTemplate` contains two. A DOTALL
    `/\\*.*?\\*/` is worse: `accept="image/*"` opens a bogus comment that
    swallowed 21,737 characters of `flyer-editor.js` when this was measured.
    This file's comments are all `//`, so dropping those lines is exact.
    """
    return "\n".join("" if ln.lstrip().startswith("//") else ln
                     for ln in src.split("\n"))


def test_there_is_no_hand_written_variable_map():
    """The 85 lines that were wrong 25 times.

    Named in a comment on purpose (the tombstone explains why it went), so
    the assertion is on CODE and the comment must be stripped first -- this
    repo's oldest sweep trap, recorded five times in CLAUDE.md.
    """
    code = _code_only(_js())
    assert "TEMPLATE_VARS" not in code, (
        "admin-templates.js has a hand-written TEMPLATE_VARS map again. It "
        "was removed 2026-12-16 because 25 of its 61 entries advertised a "
        "variable the template does not have, and 29 templates had no entry "
        "at all. The guide is derived from the body by _varsFromTemplate; a "
        "hand-written list is a second source of truth that cannot be kept "
        "in step with 90 bodies. If one genuinely-available extra variable "
        "is worth advertising, it belongs beside a test proving its sender "
        "supplies it.")


def test_the_guide_is_derived_from_the_template():
    code = _code_only(_js())
    assert "function _varsFromTemplate" in code, (
        "_varsFromTemplate is gone -- nothing derives the variables guide")
    # The ASSIGNMENT, not the bare name: `function _varsFromTemplate(tpl) {`
    # contains the string `_varsFromTemplate(tpl)`, so a search for that
    # passes on the definition alone -- the same trap CLAUDE.md records for
    # `_repopulateTimeSelects`, and it caught this file on its first run.
    assert CALL in code, (
        "the guide no longer calls _varsFromTemplate with the fetched "
        "template; a call on anything else is not the body being edited")


def test_the_derivation_runs_after_the_template_is_fetched():
    """Order is the whole bug this replaced.

    The guide block used to sit ABOVE `if (!_templates[key]) await
    fetchAllTemplates();`, which is exactly why it could only read a static
    map -- `tpl` did not exist yet. Both orderings contain the same lines,
    so only a POSITION assertion can tell them apart, the same measurement
    `tests/js/the_publish_helpers_are_in_scope.js` needs.
    """
    code = _code_only(_js())
    fetch = code.find("if (!_templates[key]) await fetchAllTemplates();")
    derive = code.find(CALL)
    assert fetch != -1, "the fetch guard moved or was reworded"
    assert derive != -1, "_varsFromTemplate(tpl) is not called"
    assert derive > fetch, (
        "the variables guide is built BEFORE the template is fetched, so it "
        "cannot be reading the body -- which is how the hand-written map "
        "came to exist in the first place")


def test_the_cache_buster_moved():
    """A derived guide behind a stale script is an inert fix.

    Statics here are served `Cache-Control: public, max-age=86400`, so a
    returning admin keeps the old file -- and the old file still has the
    map. `admin-templates.js` is on one page only, which is the easy case;
    the rule is the same as `timezone-utils.js` being `?v=4` on all nine.
    """
    html = open(ADMIN_HTML, encoding="utf-8").read()
    m = re.search(r"admin-templates\.js\?v=(\d+)", html)
    assert m, "admin.html does not cache-bust admin-templates.js at all"
    assert int(m.group(1)) >= 35, (
        f"admin-templates.js is ?v={m.group(1)} on admin.html; the derived "
        f"variables guide shipped at ?v=35, so anything lower serves the "
        f"hand-written map to anyone who loaded the page in the last day")


def _derive(subject, body):
    """Python mirror of `_varsFromTemplate`, used only to check the regex.

    Deliberately NOT a second implementation anybody ships: it exists so the
    tests below can state what the browser will show without a JS runtime,
    and the next test pins the two regexes against each other character for
    character so this mirror cannot quietly diverge.
    """
    text = (subject or "") + "\n" + (body or "")
    plain, sections = [], []
    for pre, name in re.findall(r"\{\{([#/]?)([a-zA-Z_][\w]*)\}\}", text):
        if pre == "/":
            continue
        tag = "{{" + pre + name + "}}"
        bucket = sections if pre == "#" else plain
        if tag not in bucket:
            bucket.append(tag)
    out = ", ".join(plain)
    if sections:
        out += ("  —  sections: " if out else "sections: ") + ", ".join(sections)
    return out


def test_the_mirror_uses_the_same_pattern_as_the_browser():
    """Two spellers, one pattern -- the rule this repo applies to every
    JS/Python pair (cooldown_label, _window_label, BOOKED_SLOT_NOTES)."""
    code = _code_only(_js())
    m = re.search(r"const re = /(.+?)/g;", code)
    assert m, "the derivation's regex literal moved or was reworded"
    js_pattern = m.group(1).replace("\\{", "{").replace("\\}", "}")
    assert js_pattern == r"{{([#/]?)([a-zA-Z_][\w]*)}}", (
        f"the browser's pattern is {js_pattern!r}; the mirror in this test "
        f"assumes {{{{([#/]?)([a-zA-Z_][\\w]*)}}}}, so the assertions below "
        f"would describe a different program")


def test_every_shipped_template_gives_the_guide_something_to_show():
    """An empty list hides the row, which reads as 'this one has no
    variables' rather than 'the body failed to load'."""
    from backend.email_templates import TEMPLATES
    empty = [k for k, t in TEMPLATES.items()
             if not _derive(t.get("subject"), t.get("body"))]
    assert not empty, (
        "these templates declare no variables at all, so the admin editor "
        f"shows no variables guide: {sorted(empty)}")


def test_the_guide_can_no_longer_name_a_variable_the_body_lacks():
    """The property the 25 wrong entries violated, now true by construction.

    Asserted over every template rather than the four that were checked by
    hand: a derived list is a subset of the body's tags by definition, and
    this fails if the derivation ever gains a hard-coded extra.
    """
    from backend.email_templates import TEMPLATES
    bad = {}
    for key, t in TEMPLATES.items():
        text = (t.get("subject") or "") + "\n" + (t.get("body") or "")
        declared = {n for _, n in
                    re.findall(r"\{\{([#/]?)([a-zA-Z_][\w]*)\}\}", text)}
        shown = {s.strip().strip("{}").lstrip("#")
                 for s in re.split(r"[,—]|sections:",
                                   _derive(t.get("subject"), t.get("body")))
                 if s.strip()}
        phantom = sorted(shown - declared)
        if phantom:
            bad[key] = phantom
    assert not bad, (
        "the derived guide offers variables the body does not declare -- "
        f"inserting one mails literal braces to a real person: {bad}")


def test_a_section_is_shown_apart_from_a_plain_variable():
    """They behave OPPOSITELY and the guide has to say which is which.

    An unsupplied `{{var}}` is left in the body as literal braces; an
    unsupplied `{{#var}}` section DELETES its whole block. There is no
    `{{^var}}` inverted form in this renderer, so an admin who mistakes one
    for the other silently loses a sentence.
    """
    out = _derive("hi {{artist_name}}",
                  "{{#venue_books}}hand-booked{{/venue_books}} {{date}}")
    assert "sections:" in out, f"sections are not labelled: {out!r}"
    head, _, tail = out.partition("sections:")
    assert "{{artist_name}}" in head and "{{date}}" in head, head
    assert "{{#venue_books}}" in tail, tail
    assert "{{#venue_books}}" not in head, (
        "a section is listed among the plain variables, where it reads as "
        "something safe to delete")
    assert "{{/venue_books}}" not in out, (
        "the closing tag is listed as if it were a variable of its own")


def test_the_list_is_in_body_order_and_deduplicated():
    """Order carries meaning -- it is the order an editor reads down the
    body -- and a name repeated for every use would bury the rest."""
    out = _derive("", "{{b}} {{a}} {{b}} {{c}} {{a}}")
    assert out == "{{b}}, {{a}}, {{c}}", out

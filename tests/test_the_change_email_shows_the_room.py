"""The "your offer's night changed" email carries the same card the
offer itself did, and the pay is on its own line.

2026-12-02, two reports, half an hour apart. First, on a gig whose $400
had just been set back to TBD: *"the artist received update email but the
TBD is stuck at the end of the lineup, it should be its own line Pay
TBD"*. Then, with the hold-offer email pasted beside it: *"let's format
this the same as the other emails... i like the text of the change email
though."*

TWO DEFECTS, ONE OF THEM OLDER THAN IT LOOKS. The pay was appended to
the time row as `9:00 PM - 11:00 PM | Solo, Duo | TBD`, and a figure
survives that only because `$400` carries its own marker. `TBD` is a
WORD at the end of a list of words, so it read as a third line-up value.
The ambiguity was always there; the dollar sign hid it. `gig_hold`'s own
single-slot builder has rendered Time and Pay as two rows since it
shipped, so the two emails about the same night disagreed.

WHAT THIS GUARDS, and why it is worth a file. Widening a template is the
cheapest way on this platform to mail somebody a literal `{{tag}}`: the
renderer leaves an unknown key ALONE, so a body naming a variable the
sender does not supply ships the braces. That exact bug went out this
same morning in the preferred-artist blast, from helpers that were
computed and then never used -- every shallow check passed, because the
helper was imported, called, and bound to a name. So the test that
matters here reads the BODY and the SENDER against each other rather
than trusting either.
"""
import ast
import io
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent
TPL = ROOT / "backend" / "email_templates.py"
VL = ROOT / "backend" / "services" / "venue_lineup.py"
KEY = "venue_offer_night_changed"


def _body():
    from backend.email_templates import TEMPLATES
    return TEMPLATES[KEY]["body"]


def _named(body):
    """Every variable the body interpolates, sections included."""
    return set(re.findall(r"\{\{[#/]?([a-z_0-9]+)\}\}", body))


def _sender_src():
    """`_tell_act_the_offer_moved`, comments and docstrings stripped.

    Stripped because this repo keeps asserting against its own prose:
    a negative check that matches the comment EXPLAINING the old code
    has bitten twice (CLAUDE.md).
    """
    src = VL.read_text(encoding="utf-8")
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if (isinstance(node, ast.FunctionDef)
                and node.name == "_tell_act_the_offer_moved"):
            seg = ast.get_source_segment(src, node)
            assert seg, "could not slice the sender"
            # Drop the docstring and any comment line.
            seg = re.sub(r'"""[\s\S]*?"""', "", seg)
            return re.sub(r"(?m)^\s*#.*$", "", seg)
    raise AssertionError("_tell_act_the_offer_moved is gone")


def test_pay_is_its_own_row_not_the_tail_of_the_lineup():
    """The reported defect, at the builder."""
    src = VL.read_text(encoding="utf-8")
    tree = ast.parse(src)
    fn = next((n for n in ast.walk(tree)
               if isinstance(n, ast.FunctionDef)
               and n.name == "_nudge_slot_rows"), None)
    assert fn, "_nudge_slot_rows is gone"
    seg = ast.get_source_segment(src, fn)
    seg = re.sub(r'"""[\s\S]*?"""', "", seg)
    seg = re.sub(r"(?m)^\s*#.*$", "", seg)

    assert '_cell(\n                "Pay"' in seg or '_cell("Pay"' in seg, (
        "the pay is not emitted as its own labelled row -- it was "
        "appended to the time row, where `TBD` reads as another line-up "
        "value because, unlike `$400`, it carries no marker of its own")
    # And it must NOT be concatenated onto the slot row's body again.
    assert not re.search(r"body\s*\+=.*_money", seg), (
        "the pay is being appended to the slot row's body again")


def test_the_lineup_is_not_said_twice():
    """The table now has its own `Lineup` row, so the slot row must not
    repeat it -- the same fact two rows apart reads as two facts.

    `venue_availability_nudge` has NO Lineup row of its own, which is
    why this is a parameter and not a removal: strip it there and the
    act is never told what line-up the night wants.
    """
    # COMMENTS AND DOCSTRINGS STRIPPED FIRST. `_nudge_slot_rows`'s own
    # docstring explains the `with_lineup=False` parameter, so a bare
    # `in src` was satisfied by the PROSE and passed against a call site
    # that had been flipped back to True -- caught by mutation. The same
    # trap CLAUDE.md records twice for `date('now')`.
    src = VL.read_text(encoding="utf-8")
    tree = ast.parse(src)
    spans = []
    for node in ast.walk(tree):
        if (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
                and isinstance(node.value.value, str)):
            spans.append((node.value.lineno, node.value.end_lineno))
    lines = src.splitlines()
    for a, b in spans:
        for ln in range(a - 1, b):
            lines[ln] = ""
    code = "\n".join(re.sub(r"#.*$", "", ln) for ln in lines)

    assert "with_lineup=False" in code, (
        "the offer-changed email no longer suppresses the duplicate "
        "line-up, so the act is told it twice")
    body = _body()
    assert "{{band_formats}}" in body, (
        "the table lost its Lineup row, so suppressing the slot row's "
        "copy now loses the line-up entirely")

    nudge_body = __import__(
        "backend.email_templates", fromlist=["TEMPLATES"]
    ).TEMPLATES["venue_availability_nudge"]["body"]
    assert "{{band_formats}}" not in nudge_body, (
        "venue_availability_nudge gained a Lineup row; its slot rows "
        "still carry one, so it now says the line-up twice")


def test_the_card_matches_the_offer_it_is_about():
    """*"let's format this the same as the other emails."*

    Compared against `hold_offer_artist` rather than against a hardcoded
    list, so the two cannot drift: if the offer email gains a row, this
    one is expected to have it too.
    """
    from backend.email_templates import TEMPLATES
    offer = TEMPLATES["hold_offer_artist"]["body"]
    body = _body()
    for label in ("Venue", "Address", "Title", "Date", "Type", "Lineup",
                  "Repertoire", "Capacity", "Arrival", "Bar Tab",
                  "Food Tab", "Stage", "Sound", "Engineer", "Lighting"):
        assert ">%s<" % label in offer, (
            "`%s` is not in the offer email either; this test's "
            "reference has moved" % label)
        assert ">%s<" % label in body, (
            "the change email is missing the `%s` row the offer it is "
            "about carried" % label)
    assert "{{slots_table_rows}}" in body, "the slot rows are gone"


def test_the_text_of_the_change_email_is_untouched():
    """*"i like the text of the change email though."* The card changed;
    the words did not."""
    body = _body()
    for phrase in ("has changed since you were offered it",
                   "has an offer out to you for this date",
                   "Nothing has been booked and your offer is still open",
                   "Accept this date", "Decline",
                   "would rather know now than have you turn down a night"):
        assert phrase in body, (
            "the change email lost its own wording: %r" % phrase)


def test_every_variable_the_body_names_is_supplied():
    """The literal-`{{tag}}` guard, and the reason this file exists.

    The renderer leaves an unknown key ALONE, so a body naming a
    variable nothing supplies mails the braces to an artist. Read off
    the sender's source rather than by sending, because the two helpers
    that fill most of this -- `email_lineup_vars` and
    `_fetch_venue_detail_vars` -- return dicts whose keys are not
    visible here; those are asserted by their call, and the test that
    actually renders is `test_the_sender_renders_with_no_braces_left`.
    """
    body = _body()
    named = _named(body)
    src = _sender_src()

    # Keys the sender sets by name.
    explicit = set(re.findall(r'variables\[\s*"([a-z_0-9]+)"\s*\]', src))
    explicit |= set(re.findall(r'"([a-z_0-9]+)"\s*:', src))

    # Keys that arrive as a whole dict from a helper, named by its call.
    from_helpers = set()
    if "email_lineup_vars" in src:
        from_helpers |= {"artist_type", "band_formats", "repertoire"}
    if "_fetch_venue_detail_vars" in src:
        from_helpers |= {"venue_address_link", "venue_capacity",
                         "arrival_info", "bar_tab", "food_tab",
                         "stage_info", "sound_info", "engineer_info",
                         "lighting_info", "notes_to_artist"}

    missing = sorted(named - explicit - from_helpers)
    assert not missing, (
        "the body names %d variable(s) the sender never supplies, so "
        "they mail to the artist as literal {{braces}}: %s"
        % (len(missing), missing))


def test_the_room_is_described_per_gig_not_per_venue():
    """`gig_id=` is load-bearing (CLAUDE.md).

    Without it the helper returns the venue's standing defaults and
    silently ignores the gig's `ovr_*` snapshot -- so a night with its
    own PA is described with the room's. This email exists BECAUSE the
    night was just edited, which is the worst moment to quote a stale
    spec.
    """
    src = _sender_src()
    i = src.find("_fetch_venue_detail_vars(")
    assert i >= 0, "the change email no longer fetches the room at all"
    # PAREN-MATCHED, not `\(.*?\)`. A non-greedy slice stops at the first
    # `)` it meets, which here is `gig.get("notes")`'s -- so it read the
    # call as ending before its own `gig_id=` and reported correct code
    # as broken. Same shape as the fixed-window slicing CLAUDE.md warns
    # about; use the braces.
    j = src.index("(", i)
    depth, k = 0, j
    while k < len(src):
        if src[k] == "(":
            depth += 1
        elif src[k] == ")":
            depth -= 1
            if depth == 0:
                break
        k += 1
    call = src[j:k + 1]
    assert "gig_id=" in call, (
        "`_fetch_venue_detail_vars` is called without `gig_id`, so the "
        "gig's own room overrides are ignored: %s" % call)


def test_the_admin_hint_matches_the_body():
    """A hint naming a variable the sender does not supply tells admin to
    use something that mails as literal `{{text}}` (CLAUDE.md)."""
    js = (ROOT / "app" / "static" / "js"
          / "admin-templates.js").read_text(encoding="utf-8")
    m = re.search(r"%s:\s*'([^']*)'" % KEY, js)
    assert m, "the template has no hint in the admin dropdown"
    hinted = set(re.findall(r"\{\{([a-z_0-9]+)\}\}", m.group(1)))
    named = _named(_body())
    missing = sorted(named - hinted)
    assert not missing, (
        "the body uses %s but the admin hint does not list them, so an "
        "operator editing this template cannot see what is available"
        % missing)
    extra = sorted(hinted - named)
    assert not extra, (
        "the hint offers %s, which the body does not use -- an operator "
        "who pastes one in gets literal braces in a real artist's inbox"
        % extra)


def test_the_sender_renders_with_no_braces_left(db, seed_users):
    """The behavioral half, because every source check above can pass
    against an email that still mails `{{venue_capacity}}`.

    That is not hypothetical: the preferred-artist blast did exactly
    that the same morning, from helpers that were imported, called and
    bound to a name -- so it satisfied every cheap check there is. The
    only thing that settles it is rendering the body with the variables
    the sender actually built and looking for braces.
    """
    import backend.services.gig_hold as GH
    from backend.services import venue_lineup as vl
    from backend.email_templates import TEMPLATES
    from sqlalchemy import text

    db.execute(text(
        "INSERT INTO venues (id, user_id, venue_name, city, state) "
        "VALUES (900, 1, 'The Test Room', 'Shawnee', 'KS')"))
    db.execute(text(
        "INSERT INTO artists (id, user_id, name, artist_type, band_formats) "
        "VALUES (900, 1, 'Test Act', 'Live Band', 'Solo,Duo')"))
    # `pay` EXPLICITLY NULL on both rows, because that is the state the
    # owner reported -- a figure taken back to TBD. Leaving the column
    # out instead lets the schema default decide, and this schema
    # defaults it to 0, which is a DIFFERENT state: NULL is "to be
    # confirmed" and 0 is a charity night the venue really is paying
    # nothing for. The first draft of this fixture omitted it and
    # rendered `Pay  $0.00`, which would have pinned the wrong answer.
    db.execute(text(
        "INSERT INTO gigs (id, venue_id, date, start_time, end_time, "
        "status, title, artist_type, band_formats, pay) "
        "VALUES (900, 900, '2026-12-04', '19:00', '21:00', 'open', "
        "'A Night', 'Live Band', 'Solo,Duo', NULL)"))
    db.execute(text(
        "INSERT INTO gig_slots (id, gig_id, slot_number, start_time, "
        "end_time, artist_type, band_formats, pay) "
        "VALUES (900, 900, 1, '19:00', '21:00', 'Live Band', "
        "'Solo,Duo', NULL)"))
    db.commit()

    gig = dict(db.execute(text(
        "SELECT g.id, g.venue_id, g.date, g.status, g.title, g.notes, "
        "COALESCE(g.is_draft,0) AS is_draft, v.venue_name "
        "FROM gigs g JOIN venues v ON v.id=g.venue_id "
        "WHERE g.id=900")).mappings().first())
    slot = dict(db.execute(text(
        "SELECT * FROM gig_slots WHERE id=900")).mappings().first())

    captured = {}
    real = GH._dispatch_template
    # `**k`: a `venue_id=` keyword arrived on 2026-12-04.
    GH._dispatch_template = (
        lambda db_, **k:
        captured.update(key=k.get("template_key"), vars=k.get("vars")))
    try:
        vl._tell_act_the_offer_moved(
            db, gig, 900, "Test Act",
            "the pay is now to be confirmed", "tok900", slot)
    finally:
        GH._dispatch_template = real

    assert captured.get("vars"), "the sender dispatched nothing"
    html = GH._render(TEMPLATES[KEY]["body"], captured["vars"])

    left = re.findall(r"\{\{[^}]+\}\}", html)
    assert not left, (
        "%d variable(s) mailed as literal braces to the artist: %s"
        % (len(left), sorted(set(left))))

    # The pay, on its own row, as a figure-less night must read.
    assert ">Pay<" in html, (
        "the pay has no labelled row of its own -- the exact report, "
        "where `TBD` sat at the end of the line-up instead")
    assert re.search(r">Pay<[\s\S]{0,300}?TBD", html), (
        "the Pay row exists but does not read TBD for a night with no "
        "figure: %s" % html[html.index(">Pay<"):html.index(">Pay<") + 300])
    # And it must not ALSO be hanging off the time row.
    assert not re.search(r">Time<[\s\S]{0,200}?TBD", html), (
        "the pay is still appended to the Time row as well")
    assert "&lt;a href" not in html and "&lt;tr" not in html, (
        "composed HTML was escaped, so the artist gets literal markup; "
        "check `email_html_safe` (CLAUDE.md: it has drifted four times)")

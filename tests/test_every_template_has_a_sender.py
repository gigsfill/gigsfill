"""The admin dropdown must be what GOES OUT, in both directions.

The owner's rule (2026-11-19) is *"all communications to users should be in
email templates so I can always see what is going out to all the users of
gigsfill."* CLAUDE.md records the two ways an email ESCAPES that -- not a
template at all, or a template the dropdown cannot select -- and both have
their own tests. This file pins the INVERSE, which nothing covered: a template
sitting in the dropdown that **nothing sends**. Admin reads that list as the
set of live communications, so a dead entry is a message somebody can word
carefully and nobody will ever receive.

Found 2026-12-16 and RESOLVED the same day: three such entries, all orphaned
by deliberate sender removals. `hold_accept_venue` -- `_notify_venue_accept`
went on 2026-12-01 because one acceptance gave the venue two emails and two
Activity Center rows, the owner on both: *"Only need 1. don't need this one,
the hold email ... the actual booked email is good"*.
`venue_unfinalized_picks` -- `payout_scheduler.remind_unfinalized_picks`,
deleted 2026-12-06 once the weekly venue digest turned out to carry the same
fact. `venue_ach_processing` -- removed 2026-11-21, *"venue got two emails,
only need the final payment processed one"*.

Deleting one properly takes BOTH ends, and the loop closes the wrong way
round: `_populate_email_templates` only ever INSERTs and UPDATEs, so a
template cut from the file keeps its runtime row for ever, while
`_export_email_templates_to_disk` rewrites the file from EVERY DB row on the
next admin template PUT -- which would promote a surviving row straight back
into the canonical file. So the file entry went first and the production row
second, and `TOMBSTONED` below fails if any of the three comes back by either
door.

The second half here is sharper than it looks. `EmailService.render_template`
replaces a placeholder only for keys PRESENT in `variables`, so an unsupplied
`{{var}}` is left LITERALLY in the sent body -- braces and all, in a real
inbox. A `{{#var}}` SECTION behaves oppositely: an absent var deletes the
whole block, which is the documented "a missing var deletes the sentence".
So the variable worth sweeping is the BARE one.
"""

import ast
import os
import re

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BACKEND = os.path.join(REPO, "backend")
TEMPLATES_FILE = os.path.join(BACKEND, "email_templates.py")

# ── exemptions, each with the decision behind it ─────────────────────────────
NO_SENDER = {}
# Deliberately EMPTY. The one entry this file shipped with
# (`hold_accept_venue`) was an exemption only because deleting a template
# needs the owner's say-so on the copy; he gave it on 2026-12-16 and the
# template went. An entry here must name a template that is in the dropdown,
# is sent by nothing, and is MEANT to stay -- a narrow case, since the whole
# point of the dropdown is that it lists what goes out. Anything else is a
# deletion waiting to happen, and leaving it here instead reads to the next
# person as a decision already taken.

# Removed templates that must not come back. Each had its file entry and its
# production row deleted on 2026-12-16; this set is what fails if a row
# survives somewhere and `_export_email_templates_to_disk` writes it back into
# the canonical file on the next admin PUT. That is the ONE door a test in
# this repo can watch, the production DB being out of reach from here.
TOMBSTONED = {
    "hold_accept_venue":
        "sender _notify_venue_accept removed 2026-12-01; a successful "
        "acceptance is a BOOKING, so notify_gig_booked + send_booking_emails "
        "cover it -- see the docstring on gig_hold.respond_to_hold_offer. Its "
        "body also carried two BARE vars nothing supplies "
        "(remaining_slots_note, slot_info_phrase), so a sender wired from the "
        "dropdown would have mailed literal braces.",
    "venue_unfinalized_picks":
        "sender payout_scheduler.remind_unfinalized_picks removed 2026-12-06 "
        "-- the weekly venue digest's gap list renders the same fact off the "
        "same predicate, and a per-entity claim key that MOVES is not a rate "
        "limit. See tests/test_a_pick_nobody_sent.py.",
    "venue_ach_processing":
        "sender removed 2026-11-21, the owner: \"venue got two emails, only "
        "need the final payment processed one... erase 1, so it doesn't "
        "send.\" The settlement email that follows says everything it said, "
        "with the per-act breakdown and the review ask besides.",
}

# A bare {{var}} nothing supplies would mail literal braces. These are the ones
# a reader of this file must not 'tidy up': they ARE supplied, by a key this
# sweep's literal-key scan cannot see.
_COMPUTED_KEY_NOTE = (
    "If one of these is in fact supplied by a key composed at runtime -- the\n"
    "shape billing_mode.disclosure_vars uses, f\"{prefix}_label\" -- this sweep\n"
    "cannot see it. Check before widening anything; see _suppliable_names."
)


def _templates():
    """{key: subject + body} for every real template in the file."""
    src = open(TEMPLATES_FILE, encoding="utf-8").read()
    out = {}
    for node in ast.walk(ast.parse(src)):
        if not isinstance(node, ast.Dict):
            continue
        for k, v in zip(node.keys, node.values):
            if not (isinstance(k, ast.Constant) and isinstance(k.value, str)
                    and isinstance(v, ast.Dict)):
                continue
            inner = {x.value for x in v.keys if isinstance(x, ast.Constant)}
            if not ({"subject", "body"} & inner):
                continue
            text = ""
            for kk, vv in zip(v.keys, v.values):
                if (isinstance(kk, ast.Constant) and kk.value in ("subject", "body")
                        and isinstance(vv, ast.Constant)):
                    text += vv.value + "\n"
            out[k.value] = text
    return out


def _code_only(path):
    """Source with comments and docstrings blanked, line count preserved.

    Load-bearing for the sender check, not a nicety: `venue_ach_processing`
    is named SEVEN times across payout_scheduler, sms_service and
    stripe_connect and every one is prose -- its sender was removed and the
    comments explaining the removal survive. A raw-text scan reports that
    template as sent. This repo's oldest sweep trap, recorded five times in
    CLAUDE.md.
    """
    src = open(path, encoding="utf-8", errors="replace").read()
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return src
    lines = src.split("\n")
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef,
                             ast.AsyncFunctionDef, ast.ClassDef)):
            body = getattr(node, "body", None)
            if (body and isinstance(body[0], ast.Expr)
                    and isinstance(body[0].value, ast.Constant)
                    and isinstance(body[0].value.value, str)):
                for i in range(body[0].lineno - 1, body[0].end_lineno):
                    lines[i] = ""
    out = []
    for line in lines:
        stripped = line.lstrip()
        out.append("" if stripped.startswith("#")
                   else re.sub(r"\s+#\s.*$", "", line))
    return "\n".join(out)


def _backend_sources():
    for root, dirs, files in os.walk(BACKEND):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for fn in sorted(files):
            if fn.endswith(".py"):
                path = os.path.join(root, fn)
                if path == TEMPLATES_FILE:
                    continue
                yield path, _code_only(path)


@pytest.fixture(scope="module")
def templates():
    t = _templates()
    assert len(t) >= 85, f"only {len(t)} templates parsed out of email_templates.py"
    return t


def test_every_template_is_sent_by_something(templates):
    """Presence half is the count assertion in the fixture.

    A key is 'sent' if any module under backend/ names it IN CODE -- lists of
    keys, MANDATORY_NOTIFICATIONS and ALWAYS_LIVE all count, because a key in
    one of those is reachable by a sender even when the call site composes it.
    Deliberately generous about WHERE, strict about comments: the point is to
    catch a template nothing mentions, not to audit each send path.

    WHAT THIS CANNOT REACH -- the production database. The file is canonical
    and the DB is runtime, but `_populate_email_templates` only ever INSERTs
    and UPDATEs, so a template deleted from the file keeps its DB row for
    ever, and the admin dropdown is built from `GET /api/email-templates`,
    i.e. the DB. On 2026-12-16 production carried 93 rows against this file's
    91: `venue_unfinalized_picks` and `venue_ach_processing` were rows with no
    file entry at all, so this sweep could not see either, and both sat in the
    dropdown. They were deleted at both ends that day and the counts agree
    again (90 and 90). The asymmetry remains, though, so the shape is worth
    keeping in mind: a key MISSING from the file is invisible here and a key
    missing from the DB is harmless, which means this test can only ever be
    half the check. `TOMBSTONED` watches the one door it can -- the file --
    because `_export_email_templates_to_disk` rewrites it from every DB row on
    the next admin PUT, so a surviving row reappears here rather than staying
    hidden. Deleting a template properly means the file AND the row.
    """
    sources = list(_backend_sources())
    orphans = []
    for key in sorted(templates):
        if any(key in code for _, code in sources):
            continue
        if key in NO_SENDER:
            continue
        orphans.append(key)
    assert not orphans, (
        "these templates are in the admin dropdown and nothing sends them:\n"
        + "\n".join(f"  {k}" for k in orphans)
        + "\n\nEither wire a sender, or delete the template AND its runtime DB "
          "row (_populate_email_templates never prunes; and delete the file "
          "entry FIRST, or an admin PUT re-exports the row into it), or add "
          "it to NO_SENDER with the decision behind it.")


def test_a_removed_template_stays_removed(templates):
    """The tombstones, and the only door this suite can watch.

    Each of the three was deleted from the file and from the production
    `email_templates` row on 2026-12-16. A row that survived somewhere -- a
    second database, a restored backup, a hand INSERT -- would be written
    straight back into this file by `_export_email_templates_to_disk` on the
    next admin template PUT, and it would arrive with a sender still absent,
    which is exactly the state this whole file exists to catch. So the
    assertion is on the FILE and not on a sender: by the time one of these
    reappears, the orphan test above would catch it too, and this one says
    which it is and why it went.
    """
    back = sorted(k for k in TOMBSTONED if k in templates)
    assert not back, (
        "these templates were deleted on purpose and are in the file again:\n"
        + "\n".join(f"  {k}\n      {TOMBSTONED[k]}" for k in back)
        + "\n\nMost likely a runtime DB row outlived the deletion and an admin "
          "template edit re-exported it. Delete the row, then the file entry.")


def test_the_tombstones_are_not_stale(templates):
    """A tombstone for a key somebody has since wired up is a lie.

    The reverse risk of the set above: if a sender is written for one of these
    names, the recorded reason stops being true and the name silently stops
    meaning 'deliberately gone'. Reusing one of these keys for a NEW template
    is fine -- it just has to fail here first, so the decision is re-made
    rather than inherited.
    """
    sources = list(_backend_sources())
    for key, why in TOMBSTONED.items():
        senders = [os.path.relpath(p, REPO) for p, code in sources if key in code]
        assert not senders, (
            f"'{key}' is tombstoned but named in code by {senders}. Either that "
            f"is a new sender -- in which case restore the template and drop "
            f"the tombstone -- or it is prose that slipped past the comment "
            f"stripper. Recorded reason it went: {why}")


def test_the_exemptions_are_still_unsent(templates):
    """An exemption must keep earning its place.

    NO_SENDER is empty today, so this is a tripwire rather than a check: it
    fails the moment somebody adds an entry naming a template that is in fact
    sent, or one that is no longer a template at all. Either is how an
    exemption list stops being read.
    """
    sources = list(_backend_sources())
    for key, why in NO_SENDER.items():
        assert key in templates, (
            f"NO_SENDER names '{key}', which is no longer a template -- delete "
            f"the exemption. Recorded reason: {why}")
        senders = [os.path.relpath(p, REPO) for p, code in sources if key in code]
        assert not senders, (
            f"'{key}' IS sent now, by {senders} -- remove it from NO_SENDER. "
            f"Recorded reason it was exempt: {why}")


def _suppliable_names():
    """Every variable name anything under backend/ could put in a vars dict.

    Deliberately broad -- literal dict keys, item assignment, any keyword
    argument -- because the assertion it feeds is an ABSENCE and a narrow
    scan would manufacture orphans.

    KNOWN BLIND SPOT, stated rather than defended against: a key COMPOSED at
    runtime is invisible here. `billing_mode.disclosure_vars` builds
    f"{prefix}_label" with prefix='pays', so pays_label / pays_artist /
    pays_venue appear as a literal key nowhere in the tree. A resolver for
    that shape was written and then DELETED, because it turned out to catch
    nothing: those three live inside their own {{#pays_artist}} sections and
    the section-stripping below already removes them, so the resolver was
    unexercised code reading as the thing keeping this sweep correct -- which
    is worse than not having it. If a future BARE variable is supplied by a
    composed key, this sweep will report it as an orphan and the right
    response is to look, not to widen the net. Same family as the aliased
    `create_notification as _cn` imports and smtp.get("password").
    """
    names = set()
    key_lit = re.compile(r"""['"]([a-zA-Z_]\w*)['"]\s*:""")
    item_set = re.compile(r"""\[\s*['"]([a-zA-Z_]\w*)['"]\s*\]\s*=""")
    kwarg = re.compile(r"""\b([a-zA-Z_]\w*)\s*=""")
    for path, code in _backend_sources():
        names |= set(key_lit.findall(code))
        names |= set(item_set.findall(code))
        names |= set(kwarg.findall(code))
    return names


def test_no_bare_template_variable_is_supplied_by_nothing(templates):
    """A bare {{var}} nothing supplies mails LITERAL BRACES to a real inbox.

    Only bare ones: render_template leaves an unsupplied placeholder in place,
    while an unsupplied {{#var}} section deletes its whole block instead. So a
    variable that appears only inside its own section is safe by construction
    -- email_verification's {{intro_note}} is exactly that shape and is not a
    finding.

    WHAT THIS DOES NOT CHECK, and the gap is real: it asks whether ANYTHING
    under backend/ could supply the name, not whether THIS template's own
    sender does. There are four renderers in this tree (email_service,
    scheduler.render_template, gig_hold._render, payout_scheduler._render_vars)
    and a variable supplied by one is invisible to the others -- so a template
    naming {{unsubscribe_url}} and sent through `scheduler.render_template`
    would pass here while mailing braces, because email_service supplies that
    key. Mapping template -> sender -> variables statically is the thing this
    cannot do. The behavioral half for the case that prompted it is
    tests/test_the_opt_out_link_is_a_link.py, which renders the real body.
    """
    suppliable = _suppliable_names()
    assert len(suppliable) >= 2000, (
        f"only {len(suppliable)} suppliable names found -- the scanner is "
        "broken and this assertion is vacuous")

    var = re.compile(r"\{\{\s*([a-zA-Z_]\w*)\s*\}\}")
    section = re.compile(r"\{\{#(\w+)\}\}(.*?)\{\{/\1\}\}", re.DOTALL)

    orphans = {}
    total_bare = 0
    for key, text in templates.items():
        if key in NO_SENDER:
            # Nothing sends it, so nothing can mail its braces. Its two bare
            # vars (remaining_slots_note, slot_info_phrase) went with the
            # sender; they are a consequence of the exemption above, not a
            # second finding, and would become one the moment it is wired.
            continue
        # Strip each section's BODY, so a var used only INSIDE its own
        # section is not bare. Deliberately not "is this name ever a section
        # in this template", which would also excuse a second, bare use of it
        # outside the block -- and that one really would mail braces.
        stripped = section.sub("", text)
        for m in var.finditer(stripped):
            name = m.group(1)
            total_bare += 1
            if name in suppliable:
                continue
            orphans.setdefault(name, set()).add(key)

    assert total_bare >= 200, (
        f"only {total_bare} bare template variables seen -- check the regex")
    assert not orphans, (
        "a bare {{variable}} that nothing under backend/ can supply; "
        "render_template leaves it in the body as literal braces:\n"
        + "\n".join(f"  {{{{{n}}}}}  in: {', '.join(sorted(ks))}"
                    for n, ks in sorted(orphans.items()))
        + "\n\n" + _COMPUTED_KEY_NOTE)

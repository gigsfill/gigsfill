"""One email when the money moves, and the review ask where it belongs.

2026-11-21, the owner, after a real payment went through:

    *"payment happened! venue got two emails, only need the final payment
    processed one... erase 1, so it doesn't send. 2, let's remove the Rate
    Fridays Past button, and instead put the Rate Fridays Past in the Slot
    area. Slot 1 Fridays Past Rate Artist 7:00 PM – 9:00 PM $5.00...keep
    this simple.....then, on the artist emails saying payment is on the
    way, let's add the Rate Venue button in here too!"*

Three changes, and the first one removes something that was there for a
reason -- so the reason is recorded here rather than lost: an ACH debit
takes several business days, and the venue now hears nothing by email in
that gap. `_record_ach_processing_activity` keeps the in-app row, which is
what remains of it. If a venue ever asks why their bank payment seems to
have vanished, that gap is the answer.

The second change is better than what it replaced, not just simpler: the
footer block rendered one stacked "Rate <name>" button per act, so a
two-act night gave the venue two buttons to match back to the slots above
them. In the row, the ask sits beside the act it rates.

The third needs the "asked once" rule to hold, which is the only subtle
part: an artist at a bank-paying venue now has TWO emails that could carry
the ask (the payout-pending notice and the later payment-sent one), and
`pending_artist_review` is what keeps it to one.
"""
import pathlib
import re

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCHED = ROOT / "backend/payout_scheduler.py"
TMPL = ROOT / "backend/email_templates.py"


def _calls_in(func_name, module=None):
    """The set of function names called inside one function, via `ast`.

    Three text-based versions of these checks failed before this one, each
    instructively: a `#`-only filter matched
    `_record_ach_processing_activity`'s own docstring ("This was
    `_send_venue_ach_processing_email`") and reported the deleted sender
    alive; `ast.unparse` normalized every quote so string literals stopped
    matching; and the shared `_code_only` blanks string literals, which is
    right for its purpose and wrong for assertions about them.

    "Does this function call that one" is a question about the tree, not
    the text. Asking the tree cannot be fooled by prose.
    """
    import ast
    import inspect
    mod = module or __import__("backend.payout_scheduler",
                               fromlist=["payout_scheduler"])
    tree = ast.parse(inspect.getsource(getattr(mod, func_name)))
    out = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Call):
            f = n.func
            if isinstance(f, ast.Name):
                out.add(f.id)
            elif isinstance(f, ast.Attribute):
                out.add(f.attr)
    return out


def _raw():
    """The scheduler's source as written.

    Used only for patterns that are code-shaped enough that they cannot
    appear in a comment by accident -- `foo(` with the paren, or an
    assignment with its subscript. Each assertion below says why its
    pattern is safe.
    """
    return SCHED.read_text()


# ── 1. the "Bank payment started" email is gone ────────────────────────
def test_the_ach_processing_email_no_longer_exists():
    from backend.email_templates import TEMPLATES
    assert "venue_ach_processing" not in TEMPLATES, (
        "the venue's second email is back; the owner asked for only the "
        "settlement one")


def test_nothing_sends_it():
    """Asked of the module, not of its text: the function is gone, so it
    cannot be called."""
    from backend import payout_scheduler as ps
    assert not hasattr(ps, "_send_venue_ach_processing_email"), (
        "the sender is back")
    from backend.sms_service import SMS_TEMPLATES as SMS
    assert "venue_ach_processing" not in SMS, (
        "the text message went with the email -- a venue should not get an "
        "SMS for an email that no longer exists")


def test_the_in_app_row_survives():
    """Deliberately kept. An activity row is the record of what happened to
    this venue's money, not a message they subscribed to -- and it is now
    the only thing in the days-long gap while an ACH debit clears."""
    from backend import payout_scheduler as ps
    assert hasattr(ps, "_record_ach_processing_activity")
    calls = _calls_in("_record_ach_processing_activity")
    assert "_cn" in calls or "create_notification" in calls, (
        "the activity row is no longer written")
    assert "_send_html_email" not in calls, "it is mailing again"
    assert "_sms_notify" not in calls and "notify_entity" not in calls, (
        "it is texting again")

    # And it is wired into the ACH branch of the sweep, exactly once. The
    # call text carries its arguments, so it cannot match a comment.
    raw = _raw()
    hits = [l for l in raw.split("\n")
            if "_record_ach_processing_activity(conn, txn, venue_id)" in l
            and not l.strip().startswith("def ")]
    assert len(hits) == 1, f"expected one call site, found {hits}"


def test_the_settlement_email_still_says_everything_the_removed_one_did():
    """The justification for removing it: the email that follows carries
    the same facts and more."""
    from backend.email_templates import TEMPLATES
    body = TEMPLATES["venue_payment_charged"]["body"]
    for needed in ("{{total_charged}}", "{{date}}", "{{venue_name}}",
                   "{{artists_block}}"):
        assert needed in body, needed


# ── 2. the Rate Artist link moved into the slot row ────────────────────
def test_the_footer_review_block_is_gone_from_the_settlement_email():
    from backend.email_templates import TEMPLATES
    body = TEMPLATES["venue_payment_charged"]["body"]
    assert "{{review_buttons}}" not in body, (
        "the stacked footer buttons are back")


def test_the_slot_row_can_carry_a_rate_link():
    from backend.services.gig_artists import artists_block
    slots = [
        {"slot_number": 1, "artist_id": 1, "artist_name": "Fridays Past",
         "start_time": "19:00", "end_time": "21:00", "status": "booked",
         "note_text": "$5.00", "rate_url": "https://gigsfill.com/r/abc"},
        {"slot_number": 2, "artist_id": 3, "artist_name": "Fifty Proof",
         "start_time": "21:00", "end_time": "23:00", "status": "booked",
         "note_text": "$10.00"},
    ]
    html = artists_block(slots, heading="Who played, and what each was paid")
    assert html.count("Rate Artist") == 1, (
        "one link per slot that has a URL, and none for a slot without")
    assert "https://gigsfill.com/r/abc" in html
    # The order the owner asked for: Slot | Act [Rate] | Time | Pay.
    flat = re.sub(r"<[^>]+>", " ", html)
    flat = re.sub(r"\s+", " ", flat)
    assert re.search(
        r"Slot 1 Fridays Past .{0,12}Rate Artist 7:00 PM . 9:00 PM \$5\.00",
        flat), flat


def test_a_rate_url_is_escaped_into_the_href():
    """The URL carries a signed token; it is attacker-influenced only
    through the artist's name elsewhere, but an unescaped href is the kind
    of thing that is wrong once and wrong everywhere."""
    from backend.services.gig_artists import artists_block
    slots = [
        {"slot_number": 1, "artist_id": 1, "artist_name": "A",
         "start_time": "19:00", "end_time": "21:00", "status": "booked",
         "rate_url": 'https://x/r?t=a"onmouseover="alert(1)'},
        {"slot_number": 2, "artist_id": 2, "artist_name": "B",
         "start_time": "21:00", "end_time": "23:00", "status": "booked"},
    ]
    html = artists_block(slots)
    assert 'onmouseover="alert' not in html, html
    assert "&quot;" in html


def test_a_slot_with_no_rate_url_renders_no_link():
    """Already rated, already asked, or an open slot. The ask is per slot
    precisely so these render nothing."""
    from backend.services.gig_artists import artists_block
    slots = [
        {"slot_number": 1, "artist_id": 1, "artist_name": "A",
         "start_time": "19:00", "end_time": "21:00", "status": "booked"},
        {"slot_number": 2, "is_open": True, "start_time": "21:00",
         "end_time": "23:00"},
    ]
    html = artists_block(slots)
    assert "Rate Artist" not in html


def test_the_sender_maps_each_url_to_its_own_slot():
    """The link has to open on the RIGHT artist, which means mapping by
    artist_id rather than by position. `pending_venue_reviews` keys each
    entry `venue_review_request:<artist_id>`, and the sender parses that.

    Raw source here, on two patterns that carry their own syntax and so
    cannot be matched by a sentence about them."""
    raw = _raw()
    assert '_vs["rate_url"] = _ru' in raw, (
        "the url is never put on the slot")
    assert 'rsplit(":", 1)' in raw, (
        "the artist id is no longer parsed out of the log key")
    # Computed BEFORE the block that renders it, or every row renders
    # without a link.
    assert raw.index("_rv_urls = {}") < raw.index(
        "_artists_block = _ga.artists_block"), (
        "the review ask is computed after the block that needs it")


# ── 3. the artist's payout notice asks about the venue ─────────────────
def test_the_payout_pending_email_carries_the_rate_venue_ask():
    from backend.email_templates import TEMPLATES
    body = TEMPLATES["artist_payout_pending_settlement"]["body"]
    assert "{{review_buttons}}" in body, (
        "the artist is paid days before the settlement email at a "
        "bank-paying venue and was never asked here")


def test_the_payout_pending_sender_supplies_it():
    """A `{{var}}` the sender omits reaches the inbox as literal text --
    the failure recorded in the 2026-11-18g changelog entry."""
    calls = _calls_in("_notify_artists_payout_pending")
    assert "pending_artist_review" in calls, (
        "the sender never asks review_links for a token, so the template's "
        "review block will render empty or as literal braces")
    assert "rate_buttons_html" in calls
    raw = _raw()
    i = raw.index('conn, "artist_payout_pending_settlement"')
    assert 'variables["review_buttons"]' in raw[max(0, i - 3000):i], (
        "the variable is not set before the render")


def test_the_ask_cannot_go_out_twice():
    """Two emails can now carry it. `pending_artist_review` skips a key
    already in `gig_email_log`, so whichever goes first carries the ask --
    and both senders must go through it rather than minting their own
    token. `review_links` is the only token minter (CLAUDE.md).

    Counted with the paren, which no comment in this module uses."""
    raw = _raw()
    n = raw.count("pending_artist_review(")
    assert n == 2, (
        f"expected the two artist-facing senders to share the gate; found {n}")
    assert "/review?" not in raw and "review_token" not in raw, (
        "a sender is minting its own review link instead of asking "
        "review_links for one")


def test_the_admin_hints_name_what_the_senders_actually_supply():
    """CLAUDE.md: a hint naming a variable the sender does not supply tells
    admin to use something that mails as literal `{{text}}`.
    `venue_payment_charged`'s hint named `{{gig_date}}` and `{{amount}}`,
    neither of which exists."""
    # REPOINTED 2026-12-16. This read the hand-written TEMPLATE_VARS map and
    # asserted that these two entries no longer named `gig_date` or `amount`,
    # which somebody had fixed by hand. The map is GONE: measured against the
    # bodies it describes, 25 of its 61 entries still named a variable the
    # template does not have, so the guide is derived from the body now and
    # cannot name one at all. This test's own finding was an instance of that
    # class, fixed one template at a time -- which is why the class survived.
    # The property that still needs asserting is on the TEMPLATE: these two
    # bodies name `date` and not the two phantoms.
    from backend.email_templates import TEMPLATES
    for key in ("venue_payment_charged", "artist_payout_pending_settlement"):
        t = TEMPLATES[key]
        text = (t.get("subject") or "") + "\n" + (t.get("body") or "")
        declared = set(re.findall(r"\{\{[#/]?(\w+)\}\}", text))
        assert "gig_date" not in declared and "amount" not in declared, (
            f"{key}'s body names a variable no sender supplies: "
            f"{sorted(declared & {'gig_date', 'amount'})}")
        assert "date" in declared, f"{key} no longer names date: {sorted(declared)}"

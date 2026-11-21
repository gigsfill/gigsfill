"""Two notifications for one thing, in the Activity Center.

2026-11-21, the owner, with a screenshot: *"Payment Processing — Venue
Demo's bank payment of $25.00 for the Wednesday, November 18, 2026 gig has
started"* sitting directly above *"Payment Charged — Venue Demo's card was
charged $25.00 for the Wednesday, November 18, 2026 gig"*, and separately
*"the activity center is showing duplicates or similar notifications...on
preferred status approvals"*.

Two different causes, and only the first is a bug in the usual sense.

**1. The settlement notice fired before anything had settled.**
`process_payouts_now` called `_send_venue_charged_email` immediately after
`PaymentIntent.create` returned without raising -- ~70 lines BEFORE it
classified the intent as a settled card charge or an in-flight ACH debit. So
an ACH payment produced "your card was charged" (the default wording, since
`via_ach` defaults False) and then, correctly, "your bank payment has
started". 0.86s apart on gig 760 in production.

Worse than a cosmetic duplicate: that function sends the venue's settlement
EMAIL, which carries the fee breakdown and the review ask. Both went out
against money the platform had not received and might never receive -- an
ACH debit can still fail days later.

**2. A dual-role user got both halves of their own action.**
The preferred approve / deny / revoke routes each write two rows on purpose:
one telling the artist what happened to them, one telling the venue what it
did. A GigsFill user can own a venue AND an act (`entity_users` is built for
it; the owner's own account holds venue 1 and artist 3). Then both land in
one Activity Center -- and the revoke pair carries the IDENTICAL title on
both sides.
"""
import os
import re

import pytest
from sqlalchemy import text

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# ── 1. nothing says "charged" before the charge is classified ─────────────

def _code_only_py(path):
    """Source with comments and docstrings stripped, so a check cannot match
    its own prose -- which in this file is long and quotes both sentences."""
    import tokenize
    out, prev = [], None
    with open(path, "rb") as fh:
        for tok in tokenize.tokenize(fh.readline):
            if tok.type in (tokenize.COMMENT, tokenize.NL):
                continue
            if tok.type == tokenize.STRING and prev in (None, tokenize.INDENT,
                                                        tokenize.NEWLINE,
                                                        tokenize.DEDENT):
                prev = tok.type
                continue
            out.append(tok.string)
            prev = tok.type
    return " ".join(out)


SCHED = os.path.join(ROOT, "backend", "payout_scheduler.py")


def test_the_settlement_notice_is_sent_once_from_the_sweep():
    code = _code_only_py(SCHED)
    n = code.count("_send_venue_charged_email ( conn , txn , venue_id )")
    assert n == 1, (
        "the sweep calls the settlement notifier %d times; two call sites is "
        "how an ACH payment got a card-worded 'Payment Charged' AND a "
        "'Payment Processing' 0.86s apart" % n)


def test_the_settlement_notice_comes_after_the_intent_is_classified():
    """The whole bug in one assertion: it must not run before the code knows
    whether the money moved."""
    src = open(SCHED, encoding="utf-8").read()
    body = src[src.index("def process_payouts_now"):]
    body = body[:body.index("\ndef ", 10)]

    classify = body.index("_pi_state = ach.classify_intent_status")
    send = body.index("_send_venue_charged_email(conn, txn, venue_id)")
    assert send > classify, (
        "the settlement notice is sent before the PaymentIntent is "
        "classified, so an in-flight ACH debit is announced as a charged card")

    # And after the row is actually marked charged, so no notice can precede
    # the fact it reports.
    marked = body.index("UPDATE transactions SET status = 'charged'")
    assert send > marked, (
        "the notice is sent before the transaction is marked charged")


def test_the_ach_branch_sends_only_its_own_notice():
    """The ACH path `continue`s, so the card settlement cannot also run for
    it. Its real settlement comes from the `payment_intent.succeeded`
    webhook with `via_ach=True`."""
    src = open(SCHED, encoding="utf-8").read()
    body = src[src.index("def process_payouts_now"):]
    body = body[:body.index("\ndef ", 10)]
    ach_start = body.index('if _pi_state == "processing":')
    ach_block = body[ach_start:body.index("if _pi_state !=", ach_start)]
    assert "_record_ach_processing_activity" in ach_block, ach_block[-300:]
    assert "_send_venue_charged_email" not in ach_block, (
        "the ACH branch sends the card settlement too")
    assert "continue" in ach_block, (
        "the ACH branch no longer stops, so it falls into the charged path")


def test_the_webhook_is_still_the_ach_settlement_call_site():
    """Moving the card call must not have taken the ACH one with it -- that
    silence is the 2026-11-18 incident this doc already records."""
    src = open(os.path.join(ROOT, "backend", "routes", "stripe_connect.py"),
               encoding="utf-8").read()
    assert "_send_venue_charged_email as _ach_settled_email" in src, (
        "the payment_intent.succeeded webhook no longer settles the venue, "
        "so an ACH payment would clear in silence again")
    assert "via_ach=True" in src, "the webhook no longer marks itself as ACH"


# ── 2. one person, one notification ───────────────────────────────────────

PREF = os.path.join(ROOT, "backend", "routes", "preferred_artists.py")


def test_every_venue_side_echo_is_guarded():
    """Approve, deny and revoke each write an artist row and a venue row.
    All three must skip the venue row when it would land on the same user."""
    src = open(PREF, encoding="utf-8").read()
    sites = [m.start() for m in re.finditer(r"# Notify venue", src)]
    assert len(sites) == 3, "expected approve/deny/revoke, found %d" % len(sites)
    for at in sites:
        window = src[at:at + 2000]
        assert 'request_info["venue_user_id"] != request_info["artist_user_id"]' in window, (
            "a venue-side notification at offset %d has no same-user guard, "
            "so a user who owns both sides gets told twice" % at)


def test_the_guard_reads_a_field_the_query_actually_selects():
    """`.get()`-shaped bugs are this repo's recurring trap: a filter reading
    a column its own query never selected looks correct and does nothing."""
    src = open(PREF, encoding="utf-8").read()
    assert src.count("a.user_id as artist_user_id") == 3, (
        "one of the three routes stopped selecting artist_user_id, so its "
        "guard compares against a missing key")


@pytest.mark.parametrize("route,other_title", [
    ("approve_preferred_artist", "Preferred Artist Approved"),
    ("deny_preferred_artist", "Preferred Artist Denied"),
    ("revoke_preferred_artist", "Preferred Status Revoked"),
])
def test_the_artist_side_copy_is_never_the_one_dropped(route, other_title):
    """The venue-side row is the echo; the artist-side row is the news. A
    guard on the wrong one would silently stop telling artists anything."""
    src = open(PREF, encoding="utf-8").read()
    body = src[src.index("def %s(" % route):]
    body = body[:body.index("\ndef ", 10)] if "\ndef " in body[10:] else body
    guard = body.find('request_info["venue_user_id"] != request_info["artist_user_id"]')
    artist_row = body.find('"user_id": request_info["artist_user_id"]')
    assert artist_row != -1, "%s no longer notifies the artist at all" % route
    assert guard > artist_row, (
        "%s guards the ARTIST's notification instead of the venue's echo"
        % route)


# ── 3. a venue reading the notice knows when its account is debited ───────
# 2026-11-21, the owner, after checking his statement for a $25 debit our own
# notification had called already charged: *"change wording so venue user
# knows its in process, funds removed from account in 2-4 days or whatever"*.
#
# The old sentence said bank payments "take a few business days to clear",
# which answers when the ARTIST is paid. It never said when the VENUE's own
# account is debited, so there was no way to tell whether to expect the money
# gone today or next week.

def test_the_window_is_stated_once():
    from backend.services import ach
    assert ach.SETTLEMENT_WINDOW, "the settlement window has no single home"
    assert "business days" in ach.SETTLEMENT_WINDOW, ach.SETTLEMENT_WINDOW


def test_the_venue_sentence_answers_all_three_questions():
    """In process, nothing taken yet, and when -- in that order, because
    that is the order a person asks them."""
    from backend.services import ach
    s = ach.debit_timing_sentence("$25.00")
    assert "$25.00" in s, s
    assert "in process" in s.lower(), s
    assert "not left your account" in s.lower(), (
        "the sentence does not say the money is still there: %s" % s)
    assert ach.SETTLEMENT_WINDOW in s, s
    assert s.lower().index("in process") < s.lower().index("not left"), s
    # And it works without an amount, which is how a caller with no figure
    # to hand must still be able to use it.
    bare = ach.debit_timing_sentence()
    assert "bank payment is in process" in bare, bare
    assert ach.SETTLEMENT_WINDOW in bare, bare


def test_the_activity_row_is_built_from_the_helper():
    """Not from its own copy of the sentence -- that is how this came to be
    written four different ways."""
    code = _code_only_py(SCHED)
    assert "debit_timing_sentence" in code, (
        "the venue's in-process activity row no longer uses the shared "
        "sentence, so its window can drift from services/ach")
    src = open(SCHED, encoding="utf-8").read()
    at = src.index("def _record_ach_processing_activity")
    body = src[at:src.index("\ndef ", at + 10)]
    assert "Bank payment in process" in body, (
        "the title no longer says the payment is in PROCESS")
    assert "has started" not in body, (
        "the old 'has started' wording is back; it never said when the "
        "venue's account is debited")


def test_no_venue_facing_surface_states_its_own_window():
    """Both venue surfaces -- the activity row and the bank-verified email --
    must take the figure from the constant. The artist-facing copy is
    deliberately left vague: an artist's wait is clearing PLUS the transfer,
    a longer and different thing.
    """
    import re
    sched = _code_only_py(SCHED)
    sc = open(os.path.join(ROOT, "backend", "routes", "stripe_connect.py"),
              encoding="utf-8").read()
    at = sc.index("Bank account verified")
    email = sc[at:at + 1200]
    assert "SETTLEMENT_WINDOW" in email, (
        "the bank-verified email hardcodes its own timing: %s" % email[:300])

    # And no venue-facing file states a bare day range of its own.
    for name, blob in (("payout_scheduler", sched),):
        bad = re.findall(r"\d-\d business days", blob)
        assert not bad, ("%s states its own window %s instead of using "
                         "ach.SETTLEMENT_WINDOW" % (name, bad))

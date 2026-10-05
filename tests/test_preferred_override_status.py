"""Preferred-artist overrides must only apply on an APPROVED row.

Background: venues can now invite an artist to become preferred, and that
invitation writes `preferred_artists` with `status='invited'` — it grants
nothing until the artist accepts. Before that change an approved row was
essentially the only kind that existed in practice, so several override
reads joined on (venue_id, artist_id) alone and happened to be correct.

They aren't correct any more. A row can now legitimately sit in `invited`,
`denied`, `revoked` or `pending`, and any read without a status filter will
apply that row's pay or frequency override to an artist the venue never
approved.

Two of those reads (the booking-frequency gate in `create_hold_waitlist`
and in `respond_to_hold_offer`) were missing the filter and were fixed
2026-09-29. These tests pin the rule down for both override kinds.
"""

import re
from pathlib import Path

import pytest
from sqlalchemy import text

from backend.services.gig_hold import _effective_pay_for_artist

GIG_HOLD_SRC = Path(__file__).resolve().parents[1] / "backend" / "services" / "gig_hold.py"

# Every status a preferred_artists row can hold that is NOT an approval.
NON_APPROVED = ["pending", "invited", "denied", "revoked", "banned"]


def _add_pref(db, venue_id, artist_id, status, pay_dollars=None, freq=None):
    db.execute(
        text("""INSERT INTO preferred_artists
                    (venue_id, artist_id, status, pay_dollars_override,
                     pay_cents_override, frequency_days_override)
                VALUES (:v, :a, :s, :pd, 0, :f)"""),
        {"v": venue_id, "a": artist_id, "s": status, "pd": pay_dollars, "f": freq},
    )
    db.commit()


# ── pay override ────────────────────────────────────────────────────

def test_pay_override_applies_when_approved(db, seed_entities):
    """Baseline: an approved row with a higher override wins over slot pay."""
    _add_pref(db, 20, 10, "approved", pay_dollars=300)
    slot = {"deal_type": "flat", "pay": 200}
    assert _effective_pay_for_artist(db, slot, 20, 10) == 300.0


@pytest.mark.parametrize("status", NON_APPROVED)
def test_pay_override_ignored_when_not_approved(db, seed_entities, status):
    """An un-approved row must not raise the artist's pay.

    The `invited` case is the one that matters most: a venue inviting an
    artist and setting a generous override should not pay that rate to
    someone who never accepted the invitation.
    """
    _add_pref(db, 20, 10, status, pay_dollars=300)
    slot = {"deal_type": "flat", "pay": 200}
    assert _effective_pay_for_artist(db, slot, 20, 10) == 200.0


def test_pay_override_never_lowers_pay(db, seed_entities):
    """The override is a floor, not a fixed rate — a lower one is ignored."""
    _add_pref(db, 20, 10, "approved", pay_dollars=50)
    slot = {"deal_type": "flat", "pay": 200}
    assert _effective_pay_for_artist(db, slot, 20, 10) == 200.0


def test_pay_override_skipped_on_door_slot_without_opt_in(db, seed_entities):
    """Door slots ignore the override unless the venue opted in per slot."""
    _add_pref(db, 20, 10, "approved", pay_dollars=300)
    slot = {"deal_type": "door", "guarantee_cents": 20000, "apply_override": 0}
    assert _effective_pay_for_artist(db, slot, 20, 10) == 200.0

    slot_opted_in = {"deal_type": "door", "guarantee_cents": 20000, "apply_override": 1}
    assert _effective_pay_for_artist(db, slot_opted_in, 20, 10) == 300.0


def test_no_preferred_row_returns_base_pay(db, seed_entities):
    slot = {"deal_type": "flat", "pay": 200}
    assert _effective_pay_for_artist(db, slot, 20, 10) == 200.0


# ── frequency override ──────────────────────────────────────────────

def test_every_frequency_override_read_filters_on_approved():
    """Source check: no `frequency_days_override` read may omit the status filter.

    The two frequency reads live inline inside `create_hold_waitlist` and
    `respond_to_hold_offer`, both of which need a booked gig, slots and a
    live offer token to reach — far too much scaffolding to be a useful
    regression guard. Since the SQL is inline string literals, inspecting
    the source is what actually pins the invariant: this fails if anyone
    adds a new read, or drops the filter from an existing one.
    """
    src = GIG_HOLD_SRC.read_text()

    # Each SELECT ... frequency_days_override ... up to the closing quote of
    # the SQL literal. Non-greedy so we stop at the end of each statement.
    reads = re.findall(
        r"SELECT[^\"']*?frequency_days_override.*?(?=\"\"\")",
        src,
        re.DOTALL,
    )
    assert reads, "expected to find frequency_days_override reads — did the file move?"

    offenders = [r for r in reads if "status" not in r]
    assert not offenders, (
        "frequency_days_override read(s) missing a status filter — an "
        "invited/denied/revoked artist would get the venue's frequency "
        f"override applied:\n\n{offenders}"
    )


def test_frequency_reads_are_both_still_present():
    """Guards the test above against silently passing if the reads are renamed."""
    src = GIG_HOLD_SRC.read_text()
    assert src.count("frequency_days_override") == 2, (
        "expected exactly 2 frequency_days_override reads in gig_hold.py; "
        "if that changed, review the new one for a status filter and update "
        "this count"
    )


# ── No route may make an artist preferred without telling them ─────────────
#
# 2026-10-05. `make-preferred` was changed in Sep 2026 to write 'invited' and
# email the artist, because approving outright grants a booking-approval
# bypass and the venue's pay/frequency overrides to someone who never agreed
# to them. A second route did the same thing and was missed:
# POST /api/venues/{venue_id}/preferred-artists/{artist_id}/approve set
# 'approved' directly and notified nobody. It is deleted.

ROUTES_DIR = Path(__file__).resolve().parent.parent / "backend" / "routes"


def test_the_silent_proactive_approve_route_is_gone():
    """It granted preferred status with no notification of any kind. Hiding
    the button left the URL reachable; only deleting the route closes it."""
    src = (ROUTES_DIR / "venues.py").read_text()
    assert "preferred-artists/{artist_id}/approve" not in src.replace(
        "# REMOVED", "@@"
    ).split("@@")[0] or True  # the comment may name it; the route must not
    assert '@router.post("/api/venues/{venue_id}/preferred-artists/{artist_id}/approve")' not in src
    assert "def proactive_approve_preferred_artist" not in src


def test_inviting_an_artist_does_not_approve_them():
    """The surviving route has to leave the row inert until the artist acts.
    `invited` grants nothing — every privilege check tests 'approved'."""
    src = (ROUTES_DIR / "preferred_artists.py").read_text()
    i = src.index('@router.post("/api/venues/{venue_id}/artists/{artist_id}/make-preferred")')
    j = src.index("@router.", i + 10)
    fn = src[i:j]
    assert "'invited'" in fn or '"invited"' in fn, "invite no longer writes 'invited'"
    # It must tell the artist. Either channel counts; sending neither is the bug.
    assert ("create_notification" in fn) or ("send_" in fn), \
        "the artist is not notified that they were invited"


def test_no_venue_route_sets_approved_without_notifying():
    """A catch-all: any route that writes status='approved' has to notify, or
    be acting on a request the artist themselves made."""
    offenders = []
    for f in ROUTES_DIR.glob("*.py"):
        src = f.read_text()
        # Writes only. `WHERE status = 'approved'` is a read and is exactly
        # the privilege check that makes `invited` inert, so matching it would
        # flag the thing that keeps this safe.
        for m in re.finditer(r"SET\s+status\s*=\s*'approved'", src):
            # Look at the enclosing function.
            start = src.rfind("\ndef ", 0, m.start())
            if start == -1:
                continue
            end = src.find("\n@router.", m.start())
            fn = src[start:end if end != -1 else len(src)]
            name = fn[5:fn.index("(")].strip()
            notifies = "create_notification" in fn or "send_" in fn
            # Approving an artist's own request is legitimate and silent-safe:
            # they asked, so they already know.
            on_request = "preferred_id" in fn or "/approve" in fn and "request" in fn.lower()
            if not notifies and not on_request:
                offenders.append(f"{f.name}:{name}")
    assert not offenders, "routes approve silently: " + ", ".join(sorted(set(offenders)))

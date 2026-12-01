"""Paying the band: the manager's own ledger.

2026-11-17, the owner, about gigs where the VENUE pays the artist directly
(free trial or Venue Pays): *"Status should be user assignable so they can
keep track if the venue paid them or not"*, and then the splits tool: *"i
think this could be a useful function for managers... give the band manager an
easy way to calculate and track payments to band members after payment has
been made. None of this is required, just a tool for them."*

**No money moves through any of this.** GigsFill neither sends these payments
nor verifies them. That is why the rows hold payment *handles* -- a Venmo
@name is a public identifier, the thing you hand a stranger so they can pay
you -- and never a bank account, card or credential. It is a notebook, and the
UI says so out loud so nobody believes marking a line Paid moved a dollar.

Three pieces:

* **Payment status** (`artist_gig_payment_status`) -- did the venue pay us?
  Only meaningful where GigsFill is NOT the payer. For a full-service gig the
  transaction row is the truth, and `set_payment_status` refuses to pretend
  otherwise rather than letting someone write a contradiction into their own
  ledger.
* **The roster** (`artist_band_members`) -- who is in the band and where their
  money goes, typed once. Seeded from `entity_users`, which already is the
  band (the availability calendar reads it the same way), but copied rather
  than joined: a hired sideman has no GigsFill account, and a member who
  leaves the account must not vanish from last month's splits.
* **The splits** (`gig_band_splits`) -- what each person is owed for ONE gig,
  snapshotting name, method and handle, because changing a handle today must
  not rewrite what was paid in March.

Authorization is `check_artist_access`: every band member can read and keep
the ledger, because it is the band's own record and co-managers are exactly
who it is for. That is deliberately NOT the owner-only rule that guards the
payout account (`check_artist_payout_owner`) -- that one decides where real
money lands.
"""
import logging
from datetime import date as _date

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text

from backend.db import get_db
from backend.routes.auth import get_current_user
from backend.utils import check_artist_access, utcnow_naive

logger = logging.getLogger("gigsfill.band_splits")

router = APIRouter()

METHODS = ("venmo", "paypal", "cashapp", "other")
METHOD_LABELS = {"venmo": "Venmo", "paypal": "PayPal", "cashapp": "Cash App",
                 "other": "Other"}


# ── helpers ──────────────────────────────────────────────────────────────────

def _clean_method(value):
    v = str(value or "").strip().lower().replace(" ", "")
    if v in ("cash", "cashapp"):
        return "cashapp"
    return v if v in METHODS else "venmo"


def _s(value, limit=120):
    """A short, stripped string. Trimmed rather than rejected: this is a
    notebook, and a name is whatever the manager calls someone."""
    return str(value or "").strip()[:limit]


def _gig_for_artist(db, artist_id: int, gig_id: int):
    """The gig, if this act is actually on it. 404 otherwise, so the ledger
    cannot be used to read another band's gig."""
    row = db.execute(
        text("""SELECT g.id, g.date, g.venue_id, g.title,
                       COALESCE(g.pay, 0) AS gig_pay
                  FROM gigs g
                 WHERE g.id = :gid
                   AND (g.artist_id = :aid
                        OR EXISTS (SELECT 1 FROM gig_slots gs
                                    WHERE gs.gig_id = g.id
                                      AND gs.artist_id = :aid))"""),
        {"gid": gig_id, "aid": artist_id}
    ).mappings().first()
    if not row:
        raise HTTPException(404, "That gig isn't one of this act's.")
    return row


def _gig_pay_cents(db, artist_id: int, gig_id: int) -> int:
    """What this act is paid for this gig, in cents, as the server sees it.

    Never taken from the browser -- the splits are divided from this number.
    The transaction row is preferred because it is what Earnings History
    shows, including a door deal that settled higher than the booked figure;
    `gig_pay.settled_pay_cents` is the fallback for a gig with no row yet.
    """
    row = db.execute(
        text("""SELECT COALESCE(artist_payout_cents, 0) AS payout,
                       COALESCE(amount_cents, 0) AS amount
                  FROM transactions
                 WHERE artist_id = :aid AND gig_id = :gid
                   AND transaction_type IN ('artist_payout', 'single',
                                            'free_trial', 'self_pay_fee')
                 ORDER BY id DESC LIMIT 1"""),
        {"aid": artist_id, "gid": gig_id}).mappings().first()
    if row and int(row["payout"] or 0) > 0:
        return int(row["payout"])
    if row and int(row["amount"] or 0) > 0:
        return int(row["amount"])
    try:
        from backend.services import gig_pay as gp
        gig = db.execute(text("SELECT * FROM gigs WHERE id = :g"),
                         {"g": gig_id}).mappings().first()
        slot = db.execute(
            text("""SELECT * FROM gig_slots
                     WHERE gig_id = :g AND artist_id = :a
                     ORDER BY slot_number LIMIT 1"""),
            {"g": gig_id, "a": artist_id}).mappings().first()
        if gig is not None:
            # `booked_lineup` -- `gig_slots` has no column called `lineup`
            # (2026-11-20). The query is `SELECT *`, so the key was simply
            # absent and `.get` returned None: CLAUDE.md's named trap, a
            # filter reading a column its query never selected.
            # `settled_pay_cents` then fell through to the gig's published
            # base, so the band ledger divided the GIG's $300 instead of
            # the $400 the artist was actually booked at -- any time before
            # a `transactions` row existed.
            lineup = (slot or {}).get("booked_lineup") if slot else None
            return int(gp.settled_pay_cents(db, gig, lineup, slot,
                                            gig["venue_id"], artist_id) or 0)
    except Exception as e:                                  # pragma: no cover
        logger.warning("[SPLITS] pay lookup fell back to 0 for artist %s "
                       "gig %s: %s", artist_id, gig_id, e)
    return 0


TIPS_CAP_CENTS = 10_000_00          # $100,000 a night, which no bar is.


def _tips_cents(db, artist_id: int, gig_id: int) -> int:
    """Tips the band took that night, as they typed them.

    2026-11-17, the owner: *"Users need another field next to Total Paid for
    Tips... make this line have it all: $5.00 + [Tips] = $5.00 Total
    Payout"*. Money GigsFill has never seen, so it is typed rather than
    derived -- and it is divided along with the gig pay, because a band
    splits the tip jar the same way it splits the fee.
    """
    try:
        return int(db.execute(
            text("""SELECT COALESCE(tips_cents, 0)
                      FROM artist_gig_payment_status
                     WHERE artist_id = :aid AND gig_id = :gid"""),
            {"aid": artist_id, "gid": gig_id}).scalar() or 0)
    except Exception as e:
        # The column arrives with the next schema run; until then a night's
        # tips simply read as none, which is their default.
        logger.warning("[SPLITS] tips unreadable for artist %s gig %s: %s",
                       artist_id, gig_id, e)
        return 0


def _save_tips(db, artist_id: int, gig_id: int, tips_cents: int):
    """Upsert the tips WITHOUT touching the payment status.

    They live on the same row because both are the act's own notes about one
    gig's money, but they are independent: tips apply to every gig, while a
    status only means anything where the venue is the payer.
    """
    now = utcnow_naive()
    updated = db.execute(
        text("""UPDATE artist_gig_payment_status
                   SET tips_cents = :tips, updated_at = :now
                 WHERE artist_id = :aid AND gig_id = :gid"""),
        {"tips": tips_cents, "now": now, "aid": artist_id,
         "gid": gig_id}).rowcount
    if not updated:
        db.execute(
            text("""INSERT INTO artist_gig_payment_status
                        (artist_id, gig_id, status, tips_cents, created_at,
                         updated_at)
                    VALUES (:aid, :gid, 'pending', :tips, :now, :now)"""),
            {"aid": artist_id, "gid": gig_id, "tips": tips_cents, "now": now})


def _clean_tips(value) -> int:
    try:
        return max(0, min(TIPS_CAP_CENTS, int(value or 0)))
    except (TypeError, ValueError):
        return 0


def _even_split(total_cents: int, n: int):
    """n shares that add up to exactly `total_cents`.

    The remainder goes to the first lines, a cent each, rather than being
    dropped: three ways of $100 is 33.34 / 33.33 / 33.33, and the dollars on
    screen have to total the gig pay or the tool is lying.
    """
    if n <= 0:
        return []
    base, rem = divmod(max(0, int(total_cents)), n)
    return [base + (1 if i < rem else 0) for i in range(n)]


def _roster(db, artist_id: int):
    return db.execute(
        text("""SELECT id, user_id, name, payment_method,
                       payment_method_other, payment_handle, sort_order
                  FROM artist_band_members
                 WHERE artist_id = :aid AND COALESCE(is_active, 1) = 1
                 ORDER BY sort_order, id"""),
        {"aid": artist_id}).mappings().all()


def _seed_roster_from_team(db, artist_id: int):
    """First read of an act's roster: copy the people already on the account.

    Idempotent by `user_id` so running twice adds nobody twice, and silent
    when the act has no team rows -- a solo act's roster starts empty and they
    add whoever they pay.
    """
    rows = db.execute(
        text("""SELECT u.id AS user_id,
                       TRIM(COALESCE(u.first_name, '') || ' '
                            || COALESCE(u.last_name, '')) AS name,
                       u.email
                  FROM artists a
                  JOIN users u ON u.id = a.user_id
                 WHERE a.id = :aid
                UNION
                SELECT u.id AS user_id,
                       TRIM(COALESCE(u.first_name, '') || ' '
                            || COALESCE(u.last_name, '')) AS name,
                       u.email
                  FROM entity_users eu
                  JOIN users u ON u.id = eu.user_id
                 WHERE eu.entity_type = 'artist' AND eu.entity_id = :aid"""),
        {"aid": artist_id}).mappings().all()
    added = 0
    for i, r in enumerate(rows):
        exists = db.execute(
            text("""SELECT 1 FROM artist_band_members
                     WHERE artist_id = :aid AND user_id = :uid"""),
            {"aid": artist_id, "uid": r["user_id"]}).first()
        if exists:
            continue
        db.execute(
            text("""INSERT INTO artist_band_members
                        (artist_id, user_id, name, payment_method,
                         sort_order, is_active, created_at)
                    VALUES (:aid, :uid, :name, 'venmo', :ord, 1, :now)"""),
            {"aid": artist_id, "uid": r["user_id"],
             "name": _s(r["name"]) or _s(r["email"]) or "Band member",
             "ord": i, "now": utcnow_naive()})
        added += 1
    if added:
        db.commit()
        logger.info("[SPLITS] seeded %s roster lines for artist %s from the "
                    "account's own team", added, artist_id)
    return added


# ── payment status: did the venue pay us? ────────────────────────────────────

@router.get("/api/artists/{artist_id}/payment-status")
def get_payment_statuses(artist_id: int, user=Depends(get_current_user),
                         db=Depends(get_db)):
    """Every gig this act has given its own status, as {gig_id: status}.

    One call for the whole Earnings History rather than one per row.
    """
    check_artist_access(db, artist_id, user.id)
    rows = db.execute(
        text("""SELECT gig_id, status FROM artist_gig_payment_status
                 WHERE artist_id = :aid"""), {"aid": artist_id}).mappings().all()
    return {"statuses": {str(r["gig_id"]): r["status"] for r in rows}}


@router.put("/api/artists/{artist_id}/gigs/{gig_id}/payment-status")
def set_payment_status(artist_id: int, gig_id: int, data: dict,
                       user=Depends(get_current_user), db=Depends(get_db)):
    """Record whether a self-paying venue has paid this act.

    Refused where GIGSFILL is the payer. There the transaction row says what
    happened, and a status the act can type over it would be a contradiction
    inside their own records -- the one thing a ledger must not contain.
    """
    check_artist_access(db, artist_id, user.id)
    _gig_for_artist(db, artist_id, gig_id)
    status = str((data or {}).get("status") or "").strip().lower()
    if status not in ("pending", "paid"):
        raise HTTPException(400, "Status has to be pending or paid.")

    if gigsfill_is_paying(db, gig_id, artist_id):
        raise HTTPException(
            409,
            "GigsFill pays you for this gig, so its status comes from the "
            "payment itself. This is only for gigs the venue pays directly.")

    now = utcnow_naive()
    # Update first, insert only if nothing was there. Keyed on (artist, gig)
    # rather than on a row id read back beforehand: one statement fewer, and
    # it cannot race itself into a second row for the same gig.
    updated = db.execute(
        text("""UPDATE artist_gig_payment_status
                   SET status = :st, marked_at = :now,
                       marked_by_user_id = :uid, updated_at = :now
                 WHERE artist_id = :aid AND gig_id = :gid"""),
        {"st": status, "now": now, "uid": user.id,
         "aid": artist_id, "gid": gig_id}).rowcount
    if not updated:
        db.execute(
            text("""INSERT INTO artist_gig_payment_status
                        (artist_id, gig_id, status, marked_at,
                         marked_by_user_id, created_at, updated_at)
                    VALUES (:aid, :gid, :st, :now, :uid, :now, :now)"""),
            {"aid": artist_id, "gid": gig_id, "st": status, "now": now,
             "uid": user.id})
    db.commit()
    return {"ok": True, "status": status}


def gigsfill_is_paying(db, gig_id: int, artist_id: int = None) -> bool:
    """Is GigsFill the one paying this artist for this gig?

    **The transaction row is asked first, because it is the same thing the
    Payments tab asks.** The dropdown this gate guards is drawn when
    `transaction_type` is `self_pay_fee` or `free_trial`
    (`stripe_connect._attach_self_pay_status`), and until 2026-12-01 the gate
    asked a different question -- `mode_for_gig` alone -- so the two could
    and did disagree. The owner, on a free-trial night from 11-17: *"the gig
    says 'Venue Pays you' under the dropdown 'pending' or 'Mark as Paid'
    ...so this is wrong."* It was: a trial leaves no row in
    `venue_billing_mode_history`, so once it ended `mode_at` called that
    night full service, and the act got a 409 on the one status the page had
    just offered it. A refusal the UI contradicts reads as a broken button,
    and this one came with a sentence denying what the same row had said two
    inches away.

    `mode_for_gig` stays the fallback for a gig with nothing recorded, where
    the arrangement is the only answer there is.

    Fails CLOSED (True) either way, because the harm runs one way: refusing
    an editable status on a gig GigsFill pays costs a manager nothing, while
    allowing one invites a ledger that disagrees with the money.
    """
    try:
        from backend.services.billing_mode import (
            FULL_SERVICE, mode_for_gig, recorded_payer)
        recorded = recorded_payer(db, gig_id, artist_id)
        if recorded is not None:
            return recorded == FULL_SERVICE
        return mode_for_gig(db, gig_id) == FULL_SERVICE
    except Exception as e:                                  # pragma: no cover
        logger.warning("[SPLITS] billing mode for gig %s: %s -- treating it "
                       "as GigsFill-paid", gig_id, e)
        return True


def splits_states(db, artist_id: int):
    """{gig_id: 'pending'|'paid'} for every gig this act has split lines on.

    2026-11-17, the owner: *"below the Band Splits button, show the Pending
    or Paid, defaults to Pending, but if user clicks the Paid button on all
    the band members lines, then this gig has been paid out, so the Band
    Split column would change to Paid."*

    So **paid means every line is ticked** -- one unpaid member and the gig is
    still pending, which is the honest reading: somebody is still owed.
    Computed in one query for the whole Earnings History rather than per row.
    """
    try:
        rows = db.execute(
            text("""SELECT gig_id, COUNT(*) AS lines,
                           SUM(CASE WHEN COALESCE(paid, 0) = 1 THEN 1 ELSE 0 END)
                               AS paid_lines
                      FROM gig_band_splits
                     WHERE artist_id = :aid
                     GROUP BY gig_id"""),
            {"aid": artist_id}).mappings().all()
    except Exception as e:
        # The table arrives with the next schema run; until then every gig
        # simply reads Pending, which is its default anyway.
        logger.warning("[SPLITS] states unreadable for artist %s: %s",
                       artist_id, e)
        return {}
    out = {}
    for r in rows:
        lines = int(r["lines"] or 0)
        if not lines:
            continue
        out[int(r["gig_id"])] = ("paid" if int(r["paid_lines"] or 0) == lines
                                 else "pending")
    return out


# ── the roster ───────────────────────────────────────────────────────────────

@router.get("/api/artists/{artist_id}/band-members")
def list_band_members(artist_id: int, user=Depends(get_current_user),
                      db=Depends(get_db)):
    """The act's pay roster, seeding itself from the account's team once."""
    check_artist_access(db, artist_id, user.id)
    if not _roster(db, artist_id):
        _seed_roster_from_team(db, artist_id)
    return {"members": [dict(r) for r in _roster(db, artist_id)],
            "methods": [{"value": m, "label": METHOD_LABELS[m]}
                        for m in METHODS]}


@router.delete("/api/artists/{artist_id}/band-members/{member_id}")
def remove_band_member(artist_id: int, member_id: int,
                       user=Depends(get_current_user), db=Depends(get_db)):
    """Take somebody off the roster.

    Deactivated, not deleted: past gigs' split lines point at this row, and
    the band's record of who was paid in March has to survive a line-up
    change.
    """
    check_artist_access(db, artist_id, user.id)
    res = db.execute(
        text("""UPDATE artist_band_members
                   SET is_active = 0, updated_at = :now
                 WHERE id = :id AND artist_id = :aid"""),
        {"id": member_id, "aid": artist_id, "now": utcnow_naive()})
    if not res.rowcount:
        raise HTTPException(404, "No such band member.")
    db.commit()
    return {"ok": True, "members": [dict(r) for r in _roster(db, artist_id)]}


# ── the splits for one gig ───────────────────────────────────────────────────

def _splits(db, artist_id: int, gig_id: int):
    return db.execute(
        text("""SELECT id, member_id, name, payment_method,
                       payment_method_other, payment_handle, percent,
                       amount_cents, paid, paid_date, sort_order
                  FROM gig_band_splits
                 WHERE artist_id = :aid AND gig_id = :gid
                 ORDER BY sort_order, id"""),
        {"aid": artist_id, "gid": gig_id}).mappings().all()


def _fill_blank_handles(db, artist_id: int, rows):
    """Fill an EMPTY handle from the roster. Never overwrite a stored one.

    2026-11-19, the owner: *"if I choose Venmo and enter a handle for a band
    member, this should carry over to all the other gigs and prefill... it
    looks like it works on some gigs but not all? not sure why. gig on 8-23
    doesn't autofill John Carta, but the gig on 7-13 and ones before it do"*.

    Two halves were already built and working: `start_splits` prefills a NEW
    gig's lines from the roster, and `save_splits` writes a handle typed on a
    gig line back to the roster (last non-empty write wins, which is the
    "most recent entry takes precedence" the owner asked for). What neither
    did was reach a gig whose lines had ALREADY been laid out before the
    handle was ever typed: those rows hold `payment_handle = NULL`, nothing
    ever revisits them, and the box is blank every time the gig is opened.

    The reported pattern was chronological and the data was not. On this
    database the handle was missing on the 2026-05-11 gig and the 2026-08-23
    one, and present on 05-20, 06-17, 07-01, 07-13 and 11-17 — the
    discriminator is each row's `updated_at`, i.e. whether that gig was
    saved before or after the handle existed, not where it sits in the year.

    **Filling a blank is not rewriting a snapshot.** The invariant that
    `gig_band_splits` freezes name/method/handle exists so that changing a
    handle today cannot rewrite what was paid in March; a NULL is not a
    record of anything, it is the gap this creates. A stored value — even an
    old one that no longer matches the roster — is left exactly as it is.

    Read-time only, so no migration: the next save of that gig persists
    whatever the page was showing.
    """
    if not rows:
        return rows
    if not any(not (r.get("payment_handle") or "").strip() for r in rows):
        return rows
    by_id, by_name = {}, {}
    for m in _roster(db, artist_id):
        by_id[m["id"]] = m
        by_name.setdefault((m["name"] or "").strip().lower(), m)
    for r in rows:
        if (r.get("payment_handle") or "").strip():
            continue
        # member_id is the authoritative link; the name is the fallback for a
        # line typed before it was matched to anybody.
        m = by_id.get(r.get("member_id")) \
            or by_name.get((r.get("name") or "").strip().lower())
        if not m:
            continue
        if (m["payment_handle"] or "").strip():
            r["payment_handle"] = m["payment_handle"]
            # The method travels with the handle it belongs to: a Venmo
            # @name under a "Cash App" label is worse than a blank.
            r["payment_method"] = m["payment_method"] or r.get("payment_method")
            if not (r.get("payment_method_other") or "").strip():
                r["payment_method_other"] = m["payment_method_other"]
    return rows


def _payload(db, artist_id: int, gig_id: int, pay_cents: int,
             tips_cents: int = None):
    rows = _fill_blank_handles(
        db, artist_id, [dict(r) for r in _splits(db, artist_id, gig_id)])
    tips = _tips_cents(db, artist_id, gig_id) if tips_cents is None \
        else int(tips_cents)
    return {
        "gig_pay_cents": pay_cents,
        "tips_cents": tips,
        # What the percentages apply to: the fee plus the tip jar.
        "divide_cents": pay_cents + tips,
        "rows": rows,
        # Totals come from the server so the page and the saved rows cannot
        # disagree about whether the split is finished.
        "total_percent": round(sum(float(r["percent"] or 0) for r in rows), 4),
        "total_cents": sum(int(r["amount_cents"] or 0) for r in rows),
        "methods": [{"value": m, "label": METHOD_LABELS[m]} for m in METHODS],
    }


@router.get("/api/artists/{artist_id}/gigs/{gig_id}/splits")
def get_splits(artist_id: int, gig_id: int, user=Depends(get_current_user),
               db=Depends(get_db)):
    """What is already recorded for this gig. Read-only: no rows are created
    here, so opening a gig to look at it writes nothing."""
    check_artist_access(db, artist_id, user.id)
    _gig_for_artist(db, artist_id, gig_id)
    return _payload(db, artist_id, gig_id, _gig_pay_cents(db, artist_id, gig_id))


@router.post("/api/artists/{artist_id}/gigs/{gig_id}/splits/start")
def start_splits(artist_id: int, gig_id: int,
                 user=Depends(get_current_user), db=Depends(get_db)):
    """Lay out an even split across the roster, once.

    Deliberately a POST and deliberately not idempotent-by-overwrite: if rows
    already exist they are returned untouched, because they may carry paid
    dates somebody entered by hand.
    """
    check_artist_access(db, artist_id, user.id)
    _gig_for_artist(db, artist_id, gig_id)
    pay = _gig_pay_cents(db, artist_id, gig_id)
    divide = pay + _tips_cents(db, artist_id, gig_id)
    if _splits(db, artist_id, gig_id):
        return _payload(db, artist_id, gig_id, pay)

    if not _roster(db, artist_id):
        _seed_roster_from_team(db, artist_id)
    members = _roster(db, artist_id)
    if not members:
        # Nothing to split between yet -- the page offers an empty line to
        # fill in rather than an error.
        return _payload(db, artist_id, gig_id, pay)

    shares = _even_split(divide, len(members))
    pct = round(100.0 / len(members), 4)
    now = utcnow_naive()
    for i, (m, cents) in enumerate(zip(members, shares)):
        db.execute(
            text("""INSERT INTO gig_band_splits
                        (artist_id, gig_id, member_id, name, payment_method,
                         payment_method_other, payment_handle, percent,
                         amount_cents, paid, sort_order, created_at, updated_at)
                    VALUES (:aid, :gid, :mid, :name, :pm, :pmo, :handle,
                            :pct, :cents, 0, :ord, :now, :now)"""),
            {"aid": artist_id, "gid": gig_id, "mid": m["id"],
             "name": m["name"], "pm": m["payment_method"] or "venmo",
             "pmo": m["payment_method_other"],
             "handle": m["payment_handle"], "pct": pct, "cents": cents,
             "ord": i, "now": now})
    db.commit()
    logger.info("[SPLITS] laid out %s lines for artist %s gig %s",
                len(members), artist_id, gig_id)
    return _payload(db, artist_id, gig_id, pay)


@router.put("/api/artists/{artist_id}/gigs/{gig_id}/splits")
def save_splits(artist_id: int, gig_id: int, data: dict,
                user=Depends(get_current_user), db=Depends(get_db)):
    """Replace this gig's split lines with what the page is holding.

    **Percentages that do not reach 100 are saved anyway.** This is a working
    scratchpad -- a manager halfway through entering a night's splits has to
    be able to walk away -- so the mismatch is reported back in
    `total_percent` / `total_cents` for the page to show, and never blocks the
    save. What IS enforced: the dollars come from the server's own idea of the
    gig pay, a percentage is 0-100, and nothing lands on another act's gig.
    """
    check_artist_access(db, artist_id, user.id)
    _gig_for_artist(db, artist_id, gig_id)
    pay = _gig_pay_cents(db, artist_id, gig_id)
    # Tips are the band's own figure, so they are accepted here (clamped) --
    # unlike the gig pay, which the browser can only round. Left alone when
    # the payload does not mention them, so saving a split never clears a
    # tip total somebody entered.
    if (data or {}).get("tips_cents") is not None:
        _save_tips(db, artist_id, gig_id, _clean_tips(data.get("tips_cents")))
    tips = _tips_cents(db, artist_id, gig_id)
    divide = pay + tips
    rows = (data or {}).get("rows")
    if not isinstance(rows, list):
        raise HTTPException(400, "Send the split lines.")
    if len(rows) > 40:
        raise HTTPException(400, "That is more lines than a band needs.")

    cleaned = []
    for i, r in enumerate(rows if isinstance(rows, list) else []):
        if not isinstance(r, dict):
            continue
        try:
            pct = float(r.get("percent") or 0)
        except (TypeError, ValueError):
            pct = 0.0
        pct = max(0.0, min(100.0, round(pct, 4)))
        # The amount is derived from the server's pay figure, not accepted
        # from the browser: the page can round, but it cannot invent money.
        if r.get("amount_cents") is not None:
            try:
                cents = max(0, min(int(divide),
                                   int(r.get("amount_cents") or 0)))
            except (TypeError, ValueError):
                cents = int(round(divide * pct / 100.0))
        else:
            cents = int(round(divide * pct / 100.0))
        paid_date = _s(r.get("paid_date"), 10) or None
        member_id = r.get("member_id")
        try:
            member_id = int(member_id) if member_id else None
        except (TypeError, ValueError):
            member_id = None
        cleaned.append({
            "member_id": member_id,
            "name": _s(r.get("name")) or "Band member",
            "pm": _clean_method(r.get("payment_method")),
            "pmo": _s(r.get("payment_method_other"), 60) or None,
            "handle": _s(r.get("payment_handle"), 120) or None,
            "pct": pct,
            "cents": cents,
            "paid": 1 if r.get("paid") else 0,
            "paid_date": paid_date,
            "ord": i,
        })

    now = utcnow_naive()
    db.execute(text("""DELETE FROM gig_band_splits
                        WHERE artist_id = :aid AND gig_id = :gid"""),
               {"aid": artist_id, "gid": gig_id})
    for c in cleaned:
        db.execute(
            text("""INSERT INTO gig_band_splits
                        (artist_id, gig_id, member_id, name, payment_method,
                         payment_method_other, payment_handle, percent,
                         amount_cents, paid, paid_date, sort_order,
                         created_at, updated_at)
                    VALUES (:aid, :gid, :mid, :name, :pm, :pmo, :handle,
                            :pct, :cents, :paid, :pdate, :ord, :now, :now)"""),
            {"aid": artist_id, "gid": gig_id, "mid": c["member_id"],
             "name": c["name"], "pm": c["pm"], "pmo": c["pmo"],
             "handle": c["handle"], "pct": c["pct"], "cents": c["cents"],
             "paid": c["paid"], "pdate": c["paid_date"], "ord": c["ord"],
             "now": now})

    # A line typed for one night joins the band list, so next time they are
    # already there -- *"User needs ability to add other band members too,
    # either initially or depending on gig"*. Matched on name first, because
    # the same sub added twice should be one person, not two.
    for c in cleaned:
        if c["member_id"] or not c["name"] or c["name"] == "Band member":
            continue
        existing = db.execute(
            text("""SELECT id FROM artist_band_members
                     WHERE artist_id = :aid
                       AND LOWER(TRIM(name)) = LOWER(TRIM(:name))
                       AND COALESCE(is_active, 1) = 1
                     ORDER BY id LIMIT 1"""),
            {"aid": artist_id, "name": c["name"]}).scalar()
        if existing:
            c["member_id"] = int(existing)
        else:
            nxt = db.execute(
                text("""SELECT COALESCE(MAX(sort_order), -1) + 1
                          FROM artist_band_members WHERE artist_id = :aid"""),
                {"aid": artist_id}).scalar() or 0
            db.execute(
                text("""INSERT INTO artist_band_members
                            (artist_id, name, payment_method,
                             payment_method_other, payment_handle, sort_order,
                             is_active, created_at)
                        VALUES (:aid, :name, :pm, :pmo, :handle, :ord, 1,
                                :now)"""),
                {"aid": artist_id, "name": c["name"], "pm": c["pm"],
                 "pmo": c["pmo"], "handle": c["handle"], "ord": nxt,
                 "now": now})
            c["member_id"] = int(db.execute(
                text("""SELECT id FROM artist_band_members
                         WHERE artist_id = :aid
                           AND LOWER(TRIM(name)) = LOWER(TRIM(:name))
                         ORDER BY id DESC LIMIT 1"""),
                {"aid": artist_id, "name": c["name"]}).scalar() or 0) or None
            logger.info("[SPLITS] %s added to artist %s's band list from a "
                        "gig line", c["name"], artist_id)
        # The split row was written before this, so point it at the member it
        # now has.
        if c["member_id"]:
            db.execute(
                text("""UPDATE gig_band_splits SET member_id = :mid
                         WHERE artist_id = :aid AND gig_id = :gid
                           AND sort_order = :ord"""),
                {"mid": c["member_id"], "aid": artist_id, "gid": gig_id,
                 "ord": c["ord"]})

    # A handle typed on a gig line is worth keeping for next time -- that is
    # the whole point of the roster. Only filled values overwrite, so clearing
    # a line for one night does not wipe what the band knows.
    for c in cleaned:
        if c["member_id"] and (c["handle"] or c["pmo"]):
            db.execute(
                text("""UPDATE artist_band_members
                           SET payment_method = :pm,
                               payment_method_other =
                                   COALESCE(:pmo, payment_method_other),
                               payment_handle =
                                   COALESCE(:handle, payment_handle),
                               updated_at = :now
                         WHERE id = :mid AND artist_id = :aid"""),
                {"pm": c["pm"], "pmo": c["pmo"], "handle": c["handle"],
                 "now": now, "mid": c["member_id"], "aid": artist_id})
    db.commit()
    return _payload(db, artist_id, gig_id, pay, tips)

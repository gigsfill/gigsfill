"""Turning a venue's YES on a showcase pitch into a real night.

2026-11-24, the owner, after the pitch email learned to carry YES / NO:

    *"If YES, take the venue user to their gigsfill page, if they have
    one. if they don't, take them to the create venue page and get them
    signed up... If the Venue is existing on gigsfill, easy, link it up,
    create the gig on their calendar automatically, link the artist to
    it, etc, close the loop"*

and, on how far to take a venue that is not on GigsFill yet:

    *"Probably full sign up, because we can't allow a booked gig with the
    venue not fully signed up with payment setup, etc...so, yes slower
    but we need to be thorough."*

WHY THIS IS AN OFFER AND NOT A BOOKING
    The venue clicked YES, so the NIGHT is agreed. The PAY is not: the
    pitch email carries no figure and the venue sets it here for the first
    time. Booking the act at a number they have never seen commits them to
    terms they did not agree. The owner set this precedent himself on Send
    Offers -- *"i guess this let's the artist have the date if they
    respond? don't like that"* -- and chose to keep the accept step.

    So this creates the night and hands it to `venue_lineup.invite_to_slot`,
    which is pick-then-finalize: the expiry window, the Accept and Decline
    links, the rotation on a decline and every notification come from code
    that already exists and is tested. Its own docstring warns that a
    second sender would drift from the first.

WHY THE ACT IS ADDED TO THE ROSTER
    `invite_to_slot` is scoped, through `_reachable`, to the venue's
    APPROVED preferred roster, and deliberately so: *"A cold invite is a
    different feature with different consent."* An act that pitched a cold
    room is not on that roster. Rather than widen a scope whose docstring
    says widening is the wrong way round, this approves them -- which is
    what the venue just did by clicking YES on their pitch.

WHY THE NIGHT DOES NOT BLAST
    This gig was agreed with one act before it existed. At an
    `artist_books` venue, posting it normally emails the whole roster, and
    a regular could book it out from under the act who brought the venue
    in. So it is created with `skip_blast`, beside the `skip_catchup` that
    recurring children already use.

THE THIRD PREREQUISITE
    The owner named payment setup. There are three, because a new venue is
    created with `is_live = 0` -- `models.Venue.is_live` defaults to 0 so
    new venues start hidden -- and the 2026-11-24 hidden-venue gate refuses
    to mail an act about a hidden venue's night. A venue that completed
    payments and tax and never flipped the switch would press Confirm and
    be told no by a gate three files away, so readiness is reported up
    front, as a list, with the switch in it.
"""
import logging

from sqlalchemy import text

logger = logging.getLogger("gigsfill.showcase_booking")


class ConfirmRefused(Exception):
    """A refusal with a sentence for the venue, and a status."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def _pitch(db, token):
    """The pitch behind a reply token, or a refusal the venue can read.

    Shares `venue_pitch.pitch_by_token` with the reply page. The
    `orphaned` arm is the load-bearing one: `confirm` below reads the
    showcase as `{}` when it is gone and every one of its guards passes,
    so a venue typing a date into the YES form would have created a real
    gig -- charge, contract and the act booked -- for a night the act had
    deleted.
    """
    from backend.services import venue_pitch as _vp
    row, problem = _vp.pitch_by_token(db, token)
    if problem == "orphaned":
        raise ConfirmRefused(410, _vp.ORPHANED_PITCH_MESSAGE)
    if problem:
        raise ConfirmRefused(404, "That link has expired or was never sent.")
    return row


def readiness(db, venue_id):
    """The three things that must be true before an act can be offered this.

    Each one is read from the service that owns it, never restated: a copy
    of a gate is correct exactly until the real one is tightened.
    """
    out = []

    # 1. Payments. The same check the mandatory onboarding task uses, so
    #    the checklist and this screen cannot disagree about a card.
    try:
        from backend.routes.onboarding import _check_venue_mandatory
        pay_ok = bool(_check_venue_mandatory(db, venue_id, "payments"))
    except Exception as err:
        logger.warning("payments readiness unknown for venue %s: %s",
                       venue_id, err)
        pay_ok = False
    out.append({
        "key": "payments", "done": pay_ok, "title": "Payments",
        "why": "GigsFill charges this card after the night and pays the act "
               "the next day.",
        "url": "/app/venue-create-gigs.html?venue_id=%d&tab=payments" % venue_id,
    })

    # 2. Tax settings -- whether a W-9 is required of the act. Answering it
    #    either way is what completes it.
    try:
        from backend.routes.onboarding import _check_venue_mandatory
        tax_ok = bool(_check_venue_mandatory(db, venue_id, "tax_settings"))
    except Exception as err:
        logger.warning("tax readiness unknown for venue %s: %s", venue_id, err)
        tax_ok = False
    out.append({
        "key": "tax_settings", "done": tax_ok, "title": "Tax Settings",
        "why": "Say whether you need a W-9 from the acts you book.",
        # `taxes`, not `tax`: the panel is `#taxes-tab` and `switchTab`
        # returns silently on a name it cannot resolve, so this readiness
        # link left the venue on whatever tab was already open
        # (2026-12-05). `lineup` is the one name that is an alias rather
        # than a panel id, and it is translated inside `switchTab`.
        "url": "/app/venue-create-gigs.html?venue_id=%d&tab=taxes" % venue_id,
    })

    # 3. Live. Not a formality: nothing about a hidden venue reaches an
    #    artist, so the offer itself would be refused.
    try:
        from backend.services.gig_visibility import venue_is_live
        live_ok = bool(venue_is_live(db, venue_id))
    except Exception as err:
        logger.warning("live readiness unknown for venue %s: %s", venue_id, err)
        live_ok = True          # falls OPEN, like the gate itself
    out.append({
        "key": "is_live", "done": live_ok, "title": "Make my venue live",
        "why": "While your venue is hidden, nothing about this night can be "
               "sent to the act.",
        "url": "/app/venue-edit.html?venue_id=%d" % venue_id,
    })
    return out


def proposal(db, venue_id, token, user_id=None):
    """What the confirm screen shows: the night as the act proposed it.

    Times and pay come from **what the venue already agreed** on the
    reply page, when they agreed anything (2026-11-24). Before that
    screen collected terms, pay was always blank here and the times were
    the act's ask; both are still the fallback, because a pitch answered
    before this existed has no agreed figures and must not be refused.

    The act's own type, line-up and repertoire ride along so the venue
    knows what it just agreed to -- with the line-up they actually PICKED
    taking precedence over the act's full list.
    """
    from backend.services import gig_pay as _gp

    pitch = _pitch(db, token)
    sc = db.execute(text("SELECT * FROM artist_showcases WHERE id = :i"),
                    {"i": pitch["showcase_id"]}).mappings().first()
    sc = dict(sc) if sc else {}
    act = db.execute(text("SELECT id, name, city, state FROM artists WHERE id = :a"),
                     {"a": pitch["artist_id"]}).mappings().first()
    if not act:
        raise ConfirmRefused(409, "That act's profile is no longer on GigsFill.")

    # The venue that opened this pitch now OWNS the route back to it.
    #
    # 2026-11-24, the owner: *"i chose Venue Demo, it took me to the
    # calendar and that's it. so, i don't see the gig, or anything."* A
    # pitch is addressed to an email, so until Confirm nothing tied the
    # agreed night to a venue and the `?pitch=` link was the only way in
    # -- one dismissed dialog and the night was unreachable. Recorded
    # here, on the first successful open, so `pending_for_venue` can put
    # it on that venue's calendar afterwards.
    _claim_for_venue(db, pitch, venue_id)

    ready = readiness(db, venue_id)
    return {
        "token": token,
        "venue_id": venue_id,
        "artist_id": act["id"],
        "artist_name": act["name"],
        "artist_town": ", ".join(x for x in (act["city"], act["state"]) if x),
        "showcase_id": pitch["showcase_id"],
        "date": (sc.get("target_date") or "")[:10],
        "window_text": sc.get("window_text") or "",
        # The agreed time wins over the asked-for time. `or` is right
        # here and not COALESCE-on-blank: `agree_terms` stores NULL when
        # the venue cleared the field, which means "as asked".
        "start_time": (pitch["agreed_start_time"]
                       or sc.get("start_time") or ""),
        "end_time": (pitch["agreed_end_time"] or sc.get("end_time") or ""),
        # What the venue typed on the reply page, so the Confirm screen
        # does not ask the same question twice. NULL stays NULL -- pay has
        # three states and a blank is not a zero.
        "agreed_pay": pitch["agreed_pay"],
        "agreed_at": str(pitch["agreed_at"] or "") or None,
        "agreed_band_formats": pitch["agreed_band_formats"] or "",
        "town": ", ".join(x for x in (sc.get("city"), sc.get("state")) if x),
        "yes_count": pitch["yes_count"] or 0,
        "reply": pitch["reply"] or None,
        "reply_note": pitch["reply_note"] or "",
        # Already dealt with? Then the screen says so rather than offering
        # to create a second night for the same pitch.
        "gig_id": sc.get("gig_id") or None,
        "lineup": _lineup_for(db, act["id"], pitch["agreed_band_formats"]),
        "ready": ready,
        "all_ready": all(r["done"] for r in ready),
    }


def _claim_for_venue(db, pitch, venue_id):
    """Record which venue opened this pitch. First one wins.

    First-wins rather than last: two venues cannot both be sent the same
    token (it is minted per pitch, and a pitch has one address), so a
    second claim means the same account opened it from somewhere else --
    and overwriting would move the night off the calendar the venue has
    already been using for it.
    """
    if pitch.get("claimed_venue_id"):
        return
    try:
        db.execute(
            text("""UPDATE showcase_venue_pitches
                       SET claimed_venue_id = :v
                     WHERE id = :i AND claimed_venue_id IS NULL"""),
            {"v": int(venue_id), "i": pitch["id"]})
        db.commit()
    except Exception as err:
        # Never fatal: this is a convenience route back, and failing it
        # must not stop the venue confirming the night in front of them.
        logger.warning("[Showcase] could not claim pitch %s for venue %s: %s",
                       pitch.get("id"), venue_id, err)


def pending_for_venue(db, venue_id):
    """Nights this venue said yes to and has not put on the calendar yet.

    What the calendar banner reads. Scoped to `claimed_venue_id`, so it
    lists only pitches this venue has actually opened -- a pitch is
    addressed to an email and an email is not an identity.

    A CANCELLED showcase is excluded, 2026-12-01. `confirm` refuses one
    with *"The act has cancelled this showcase"*, so without this the
    banner kept offering a Confirm button for a night the act had
    withdrawn -- the gate and the control asking different questions,
    which is this repo's dead-button shape. The venue is also told now
    (`venue_pitch.notify_asked_venues_of_cancellation`), rather than
    finding out by pressing a button that refuses.
    """
    rows = db.execute(
        text("""SELECT p.id, p.reply_token, p.agreed_pay, p.agreed_at,
                       p.venue_name, p.replied_at,
                       s.id AS showcase_id, s.target_date, s.start_time,
                       s.end_time, s.city, s.state, s.gig_id,
                       a.name AS artist_name, a.id AS artist_id
                  FROM showcase_venue_pitches p
                  JOIN artist_showcases s ON s.id = p.showcase_id
                  JOIN artists a ON a.id = p.artist_id
                 WHERE p.claimed_venue_id = :v
                   AND p.reply = 'yes'
                   AND s.gig_id IS NULL
                   AND COALESCE(s.status, '') != 'cancelled'
                   AND a.deleted_at IS NULL
                 ORDER BY s.target_date ASC, p.id ASC"""),
        {"v": int(venue_id)}).mappings().all()
    out = []
    for r in rows:
        out.append({
            "token": r["reply_token"],
            "artist_name": r["artist_name"],
            "artist_id": r["artist_id"],
            "showcase_id": r["showcase_id"],
            "date": (r["target_date"] or "")[:10],
            "start_time": r["start_time"] or "",
            "end_time": r["end_time"] or "",
            "town": ", ".join(x for x in (r["city"], r["state"]) if x),
            "agreed_pay": r["agreed_pay"],
            "url": ("/app/venue-create-gigs.html?venue_id=%d&pitch=%s"
                    % (int(venue_id), r["reply_token"])),
        })
    return out


def _lineup_for(db, artist_id, agreed_band_formats):
    """The act's own answers, narrowed to the line-up the venue picked.

    `artist_lineup_vars` returns everything the act offers -- Solo, Duo,
    Full Band. Once a venue has chosen one, showing all three on the
    Confirm screen (and writing all three onto the slot) would offer the
    act a night it did not agree to and would make the slot match any
    line-up in the blast's overlap filter.
    """
    from backend.services import gig_pay as _gp
    out = dict(_gp.artist_lineup_vars(db, artist_id))
    if agreed_band_formats:
        out["band_formats"] = agreed_band_formats
    return out


def _approve_on_roster(db, venue_id, artist_id):
    """The venue said YES to this act's pitch, which is an approval.

    Upsert rather than insert: an act that had asked before, and been left
    pending or even denied, has now been said yes to -- and a UNIQUE
    constraint would otherwise turn that into a 500.
    """
    row = db.execute(text(
        "SELECT id, status FROM preferred_artists "
        " WHERE venue_id = :v AND artist_id = :a"),
        {"v": venue_id, "a": artist_id}).mappings().first()
    if row:
        if (row["status"] or "") != "approved":
            db.execute(text("UPDATE preferred_artists SET status = 'approved' "
                            " WHERE id = :i"), {"i": row["id"]})
        return False
    db.execute(text("INSERT INTO preferred_artists (venue_id, artist_id, status) "
                    "VALUES (:v, :a, 'approved')"),
               {"v": venue_id, "a": artist_id})
    return True


def confirm(db, venue_id, token, user, pay=None, start_time=None,
            end_time=None, date=None):
    """Create the night and offer it to the act. One click, from the venue.

    Order matters and each step is deliberate:

      1. refuse unless the venue is ready -- the three prerequisites, up
         front, so nothing half-exists;
      2. approve the act on the roster, because `invite_to_slot` is scoped
         to it and the venue has just said yes;
      3. create the night with `skip_blast`, so a roster regular cannot
         book it out from under the act who brought the venue in;
      4. offer the slot through `invite_to_slot`, the tested
         pick-then-finalize path, which is where the act agrees the pay;
      5. link the showcase to the real gig, so "We Got A Venue" has
         something to announce and the artist's own calendar row stops
         saying TBD.

    Raises ConfirmRefused with a sentence the venue can act on.
    """
    from backend.routes.gigs import create_gig as _create_gig
    from backend.services import gig_pay as _gp
    from backend.services import venue_lineup as _vl
    from backend.services.venue_suspension import block_if_suspended

    pitch = _pitch(db, token)
    if (pitch["reply"] or "") != "yes":
        raise ConfirmRefused(
            409, "This pitch has not been accepted, so there is nothing to "
                 "put on the calendar yet.")

    sc = db.execute(text("SELECT * FROM artist_showcases WHERE id = :i"),
                    {"i": pitch["showcase_id"]}).mappings().first()
    sc = dict(sc) if sc else {}
    if sc.get("gig_id"):
        raise ConfirmRefused(
            409, "This night is already on your calendar.")
    if (sc.get("status") or "") == "cancelled":
        raise ConfirmRefused(409, "The act has cancelled this showcase.")

    # Suspension first, and through the real gate: a venue that cannot
    # post a gig cannot post this one either.
    block_if_suspended(db, venue_id, "put this night on your calendar")

    not_ready = [r["title"] for r in readiness(db, venue_id) if not r["done"]]
    if not_ready:
        raise ConfirmRefused(
            409, "Finish these first and the act can be offered the night: "
                 + ", ".join(not_ready) + ".")

    # `create_gig` defaults a slot's pay to 0, and 0 is not "unset":
    # NULL is TBD, 0 is a charity night, a figure is a figure. A blank
    # here would quietly create an unpaid gig and offer it to the act as
    # one. An explicit 0 is allowed -- a benefit night is real -- it just
    # has to be typed.
    # What the venue already agreed on the reply page stands in for a pay
    # they do not retype (2026-11-24). They answered this question once;
    # asking again, and refusing the screen until they answer it twice, is
    # the "just adds steps" the owner objected to. An explicit value still
    # wins, because the Confirm screen is where it can be changed.
    if (pay is None or str(pay).strip() == "") \
            and pitch["agreed_at"] and pitch["agreed_pay"] is not None:
        pay = pitch["agreed_pay"]
    if pay is None or str(pay).strip() == "":
        raise ConfirmRefused(
            400, "Say what the night pays before the act is offered it. "
                 "Enter 0 if it is unpaid.")
    try:
        pay = float(pay)
    except (TypeError, ValueError):
        raise ConfirmRefused(400, "That pay figure is not a number.")
    if pay < 0:
        raise ConfirmRefused(400, "Pay cannot be negative.")

    the_date = (date or sc.get("target_date") or "")[:10]
    if not the_date:
        raise ConfirmRefused(
            400, "This showcase has no date on it, so say which night you "
                 "mean.")
    st = start_time or sc.get("start_time") or "19:00"
    en = end_time or sc.get("end_time") or "22:00"

    artist_id = int(pitch["artist_id"])
    # Narrowed to the line-up the venue PICKED on the reply page, so the
    # slot carries what was agreed rather than everything the act offers.
    # Writing all three would offer the act a night it did not agree to,
    # and would make the slot match any line-up in the blast's overlap
    # filter (`_cb_slot_matches`).
    lineup = _lineup_for(db, artist_id, pitch["agreed_band_formats"])

    # Can this act be offered the slot this is about to create? Asked
    # with the canonical matcher, against the slot as it will be, BEFORE
    # anything is written -- otherwise the night is created and the offer
    # then refused, leaving a stray gig on the venue's calendar. That is
    # exactly what happened when the real `invite_to_slot` first ran
    # through here.
    #
    # The usual cause is an act with no `artist_type`: the matcher needs
    # it on BOTH sides, so copying an empty one onto the slot does not
    # help. Nothing here can answer that question for the act.
    planned_slot = {
        "artist_type": lineup.get("artist_type") or "",
        "band_formats": lineup.get("band_formats") or "",
        "styles": "",                  # no style filter on a pitched night
        "requires_equipment": None,
    }
    try:
        from backend.services.gig_hold import _artist_matches_slot
        act_row = db.execute(text(
            "SELECT artist_type, band_formats, styles, has_own_equipment "
            "  FROM artists WHERE id = :a"), {"a": artist_id}).mappings().first()
        fits = bool(act_row) and _artist_matches_slot(dict(act_row), planned_slot)
    except Exception as err:
        # Falls CLOSED, which is the opposite of the gates elsewhere in
        # this codebase -- and deliberately. A visibility gate that fails
        # open shows one stale row; this one failing open creates a night
        # on a venue's calendar and then cannot offer it to anybody, which
        # is the exact outcome the check exists to prevent. Nothing is
        # lost by refusing: the pitch link keeps working.
        logger.warning("[ShowcaseBooking] match check failed for artist %s: "
                       "%s", artist_id, err)
        fits = False
    if not fits:
        raise ConfirmRefused(
            409,
            "%s has not said what kind of act they are, so GigsFill cannot "
            "send them an offer yet. Ask them to finish their profile and "
            "this link will still work." % (
                db.execute(text("SELECT name FROM artists WHERE id = :a"),
                           {"a": artist_id}).scalar() or "That act"))

    _approve_on_roster(db, venue_id, artist_id)
    db.commit()

    # One slot, because a pitch is one act. `create_gig` owns every write
    # site a new gig needs -- there are about fifteen -- so this hands it
    # the data rather than writing its own INSERT.
    payload = {
        "date": the_date,
        "start_time": st,
        "end_time": en,
        "title": sc.get("title") or "",
        "is_multi_slot": True,
        "skip_blast": True,
        "slots": [{
            "start_time": st,
            "end_time": en,
            "pay": pay,
            "artist_type": lineup.get("artist_type") or "",
            "band_formats": lineup.get("band_formats") or "",
            "repertoire": lineup.get("repertoire") or "",
        }],
    }
    try:
        made = _create_gig(venue_id=venue_id, data=payload, user=user, db=db)
    except Exception as err:
        logger.warning("[ShowcaseBooking] could not create the night for "
                       "pitch %s: %s", pitch["id"], err)
        raise ConfirmRefused(
            500, "The night could not be created. Nothing was sent to the "
                 "act; try again.")
    gig_id = (made or {}).get("id") or (made or {}).get("gig_id")
    if not gig_id:
        raise ConfirmRefused(
            500, "The night could not be created. Nothing was sent to the act.")

    slot = db.execute(text(
        "SELECT id FROM gig_slots WHERE gig_id = :g ORDER BY id ASC LIMIT 1"),
        {"g": gig_id}).mappings().first()
    if not slot:
        raise ConfirmRefused(
            500, "The night was created without a slot, so there is nothing "
                 "to offer. Check your calendar before trying again.")

    try:
        _vl.invite_to_slot(db, venue_id, gig_id, artist_id, slot["id"])
    except Exception as err:
        # The night exists and is on the venue's calendar; only the offer
        # failed. Say exactly that, because "try again" would otherwise
        # create a second night.
        logger.warning("[ShowcaseBooking] night %s created but the offer to "
                       "artist %s failed: %s", gig_id, artist_id, err)
        _link_showcase(db, pitch, gig_id, venue_id)
        raise ConfirmRefused(
            409, "The night is on your calendar, but the offer to the act "
                 "did not send. Open the date and use Offer Slot.")

    _link_showcase(db, pitch, gig_id, venue_id)
    logger.info("[ShowcaseBooking] pitch %s -> venue %s gig %s, offered to "
                "artist %s", pitch["id"], venue_id, gig_id, artist_id)
    return {"ok": True, "gig_id": gig_id, "slot_id": slot["id"],
            "artist_id": artist_id, "date": the_date}


def _link_showcase(db, pitch, gig_id, venue_id):
    """Point the showcase at the real night.

    `artist_showcases.gig_id` and `venue_id` have existed since the table
    did; nothing filled them, because until now a showcase never became a
    GigsFill gig. "We Got A Venue" reads the venue name, and the artist's
    own calendar row stops saying TBD.
    """
    name = db.execute(text("SELECT venue_name FROM venues WHERE id = :v"),
                      {"v": venue_id}).scalar() or ""
    db.execute(text("""UPDATE artist_showcases
                          SET gig_id = :g, venue_id = :v,
                              venue_name = COALESCE(NULLIF(venue_name, ''), :n),
                              updated_at = CURRENT_TIMESTAMP
                        WHERE id = :i"""),
               {"g": gig_id, "v": venue_id, "n": name, "i": pitch["showcase_id"]})
    db.commit()

"""Venue-fired reminders for one open gig, and the artist's way out.

Three endpoints:

  GET  /api/venues/{vid}/gigs/{gid}/reminder-preview
        What the dialog needs before anything is sent — how many artists
        each audience would reach, whether each is off cooldown, the
        suggested note, and how many artists have already said no.

  POST /api/venues/{vid}/gigs/{gid}/remind
        Sends it. Refuses an audience that is still cooling down.

  GET|POST /api/gig-response/{token}
        The Can't-play-this-one link. GET renders a confirmation page;
        only POST records anything, because mail clients fetch every link
        in a message before a human sees it — the waitlist decline learnt
        this the hard way (routes/waitlist.py).

  GET|POST /api/availability-response/{token}
        The ask-dates email's two answers — "I'm Available" and "Can't
        Play" — with no login, same split for the same reason. Neither
        branch writes anything itself: `yes` calls `join_waitlist` and
        `no` calls `mark_unavailable`, so every gate those doors apply
        applies here too.
"""

import html
import logging

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel
from sqlalchemy import text

from backend.db import get_db
from backend.rate_limiter import limiter
from backend.routes.auth import get_current_user
from backend.services import gig_reminders as GR
from backend.utils import check_venue_access

logger = logging.getLogger("gigsfill.gig_reminders")
router = APIRouter()


def _gig_or_404(db, venue_id: int, gig_id: int) -> dict:
    row = db.execute(text("""
        SELECT g.id, g.venue_id, g.date, g.start_time, g.end_time, g.pay,
               g.title, g.artist_type, g.band_formats, g.styles, g.status,
               COALESCE(g.is_multi_slot, 0) AS is_multi_slot,
               v.venue_name, v.city, v.state,
               v.address_line_1, v.address_line_2, v.postal_code,
               g.radius_blast_token,
               v.latitude AS v_lat, v.longitude AS v_lon,
               COALESCE(ven.blast_all_radius, 20) AS blast_radius
        FROM gigs g
        JOIN venues v ON v.id = g.venue_id
        LEFT JOIN venue_email_notifications ven ON ven.venue_id = v.id
        WHERE g.id = :gid AND g.venue_id = :vid
    """), {"gid": gig_id, "vid": venue_id}).mappings().first()
    if not row:
        raise HTTPException(404, "Gig not found")
    return dict(row)


def _is_past(db, gig: dict) -> bool:
    """Has the gig's date already gone, in the venue's own timezone?

    A never-filled gig sits at `status='open'` until the scheduler's
    prune removes it two days after the date, so "open" on its own is not
    enough to decide anything can still be sent about it. Venue-local
    rather than platform-local for the same reason the cancellation blast
    is (gigs.py): a Hawaii venue near local midnight would otherwise be
    told its gig is yesterday's while it is still tonight's.

    Date-level, not time-level: a gig that starts in three hours is still
    very much worth filling.
    """
    from datetime import date as _date, datetime as _dt
    if not gig.get("date"):
        return False
    try:
        gig_day = _dt.strptime(str(gig["date"])[:10], "%Y-%m-%d").date()
    except ValueError:
        return False
    try:
        import pytz
        from backend.utils import get_venue_timezone_str
        today = _dt.now(pytz.timezone(get_venue_timezone_str(db, int(gig["venue_id"])))).date()
    except Exception:
        today = _date.today()
    return gig_day < today


def _open_slot_count(db, gig_id: int) -> int:
    r = db.execute(text("SELECT COUNT(*) FROM gig_slots "
                        "WHERE gig_id = :g AND status = 'open'"),
                   {"g": gig_id}).fetchone()
    return int(r[0]) if r else 0


def _date_label(gig: dict) -> str:
    """"Friday, October 16, 2026" — the same form the email and the
    decline page use. A raw ISO date in a dialog reads like a database
    row, and this one is asking someone to commit to sending mail."""
    try:
        from backend.services.email_dispatch import format_email_date
        return format_email_date(gig.get("date")) or str(gig.get("date") or "")
    except Exception:
        return str(gig.get("date") or "")


def _suggested_note(gig: dict) -> str:
    """A note the venue can send as-is. Deliberately plain: this arrives as
    a message from a room to a musician, and marketing voice in that slot
    reads as a mailshot, which is what we are trying not to be."""
    from backend.services.email_dispatch import format_email_date
    when = format_email_date(gig.get("date")) or gig.get("date") or ""
    name = gig.get("venue_name") or "We"
    pay = gig.get("pay")
    line = f"{name} still has {when} open and we'd love to fill it."
    if pay:
        try:
            line += f" It pays ${int(float(pay))}."
        except (TypeError, ValueError):
            pass
    return line + " If you're free, the details are below."


@router.get("/api/venues/{venue_id}/gigs/{gig_id}/reminder-preview")
def reminder_preview(venue_id: int, gig_id: int, light: bool = False,
                     user=Depends(get_current_user), db=Depends(get_db)):
    """`light=1` skips building the recipient list.

    The gig modal calls this on every open just to put the decline count
    on the button, and `build_recipients` is several queries per artist —
    availability, entity users, a preference row each. At nine artists
    that is 23ms and invisible; at three hundred it is a few hundred
    milliseconds on every click, to compute two numbers nobody has asked
    for yet. The dialog asks for the full version when it opens.
    """
    check_venue_access(db, venue_id, user.id)
    gig = _gig_or_404(db, venue_id, gig_id)
    if light:
        return {"gig_id": gig_id, "date": gig.get("date"),
                "date_label": _date_label(gig),
                "is_past": _is_past(db, gig),
                "declined_count": GR.decline_count(db, gig_id),
                "cooldown": GR.cooldown_state(db, gig_id)}
    past = _is_past(db, gig)
    # Preview the preferred-only case: no token stamped, so the venue's
    # frequency limit still applies and some artists are excluded by it.
    # Choosing the radius audience stamps a token, which booking treats as
    # a frequency waiver — so the dialog has to say so before they click.
    rec = ({"preferred": [], "radius": [], "frequency_blocked": 0} if past else
           GR.build_recipients(db, gig, want_preferred=True, want_radius=True))

    # Count acts, not inboxes. A four-piece whose bookings are handled by
    # three different people is four recipients but one artist, and a
    # venue reading "4 artists" when one act will hear about it is being
    # told something untrue about their reach.
    def _acts(bucket):
        return len({r["artist_id"] for r in rec[bucket]})

    # Counts, not names. A venue with thirty artists in range would get a
    # wall of text, and the thing that actually made the bare number
    # ambiguous was the missing *reason*, not the missing identities.
    def _excluded_counts():
        ex = rec.get("excluded") or {}
        return {k: len(ex.get(k) or []) for k in ("frequency", "unavailable")}
    return {
        "gig_id": gig_id,
        "date": gig.get("date"),
        "date_label": _date_label(gig),
        "is_past": past,
        "open_slots": _open_slot_count(db, gig_id),
        "suggested_note": _suggested_note(gig),
        "counts": {"preferred": _acts("preferred"), "radius": _acts("radius")},
        "excluded": _excluded_counts(),
        "frequency_days": GR.frequency_days(db, gig, 0),
        "frequency_blocked": rec.get("frequency_blocked", 0),
        "frequency_already_waived": bool(gig.get("frequency_exempt")
                                         or gig.get("radius_blast_token")),
        # The venue's own notice window for this lead time. The reminder
        # follows whatever it says about waiving the frequency limit, so
        # the dialog can describe what will happen in their own terms
        # rather than announcing a rule nobody configured.
        "window": GR.owning_window(db, gig),
        "emails": {"preferred": len(rec["preferred"]),
                   "radius": len(rec["radius"])},
        "radius_miles": int(gig.get("blast_radius") or 20),
        "cooldown": GR.cooldown_state(db, gig_id),
        "declined_count": GR.decline_count(db, gig_id),
    }


PAGE_SIZE = 20


@router.get("/api/venues/{venue_id}/gigs/{gig_id}/reminder-recipients")
def reminder_recipients(venue_id: int, gig_id: int, audience: str = "both",
                        page: int = 1, per_page: int = PAGE_SIZE,
                        user=Depends(get_current_user), db=Depends(get_db)):
    """Exactly who would be emailed, by name, a page at a time.

    2026-11-12, the owner: *"it would be great to click on '2 artists' and
    bring up another popup that lists them all... and, a step further
    would be a way for the user to uncheck an artist... so venue user sees
    everything that is going out to artists."*

    Acts, not inboxes. A four-piece whose bookings are handled by three
    people is one artist and three addresses; the venue is deciding about
    the act, so that is the unit shown and the unit unticked. The extra
    addresses are reported as a count on the row, because a venue reading
    "2 artists" and seeing five messages leave deserves to know why.

    The list is honest even for a demo venue -- it names the real artists
    in range. What a demo venue cannot do is deliver to them; that is
    redirected to the admin at the send (services/demo_mail.py), which
    this endpoint reports as `delivery_redirected_to` so the dialog can
    say so rather than implying mail is on its way to these people.
    """
    check_venue_access(db, venue_id, user.id)
    gig = _gig_or_404(db, venue_id, gig_id)
    want = (audience or "both").strip().lower()
    rec = GR.build_recipients(db, gig,
                              want_preferred=want in ("both", "preferred"),
                              want_radius=want in ("both", "radius"))

    acts = {}
    for bucket in ("preferred", "radius"):
        for r in rec[bucket]:
            aid = int(r["artist_id"])
            row = acts.setdefault(aid, {
                "artist_id": aid, "name": r.get("name") or "",
                "audience": bucket, "artist_type": r.get("artist_type") or "",
                "emails": [], "recipient_count": 0,
            })
            row["recipient_count"] += 1
            if r.get("email") and len(row["emails"]) < 3:
                row["emails"].append(r["email"])

    ordered = sorted(acts.values(),
                     key=lambda a: (a["audience"] != "preferred",
                                    a["name"].lower()))
    per_page = max(1, min(int(per_page or PAGE_SIZE), 100))
    page = max(1, int(page or 1))
    start = (page - 1) * per_page
    from backend.services import demo_mail
    redirect = demo_mail.redirect_for_venue(db, venue_id)
    return {
        "gig_id": gig_id,
        "audience": want,
        "page": page,
        "per_page": per_page,
        "total_acts": len(ordered),
        "total_recipients": sum(a["recipient_count"] for a in ordered),
        "pages": max(1, (len(ordered) + per_page - 1) // per_page),
        "artists": ordered[start:start + per_page],
        # None = delivered to the artists named. A string = this is a demo
        # venue and everything goes there instead. False = demo venue with
        # no admin address, so nothing would be sent at all.
        "delivery_redirected_to": redirect,
    }


class RemindBody(BaseModel):
    preferred: bool = True
    radius: bool = False
    note: str = ""
    # Acts the venue unticked in the recipient list.
    exclude_artist_ids: list[int] = []


@router.post("/api/venues/{venue_id}/gigs/{gig_id}/remind")
@limiter.limit("6/minute")
async def send_reminder(venue_id: int, gig_id: int, body: RemindBody,
                        request: Request, background_tasks: BackgroundTasks,
                        user=Depends(get_current_user), db=Depends(get_db)):
    """Queue the reminder.

    The slowapi limit above is a flood guard only — it keys on remote IP,
    so it cannot express "this venue, this gig, this week". The real
    frequency cap is the cooldown, checked here against gig_reminder_log.

    Sending happens in the background, as the batch blast already does.
    Each message is an HTTPS call to Zoho; fifty of them inside the
    request would hold it open for the better part of a minute and then
    time out with the mail half sent and the venue told it failed.
    """
    check_venue_access(db, venue_id, user.id)
    gig = _gig_or_404(db, venue_id, gig_id)

    if not (body.preferred or body.radius):
        raise HTTPException(400, "Pick at least one group to remind.")
    # A never-filled gig stays 'open' until the prune clears it two days
    # later, so without this a venue could email every artist in town
    # asking them to play a date that has already been and gone.
    if _is_past(db, gig):
        raise HTTPException(400, "That date has already passed — there's nothing left to fill.")
    if str(gig.get("status") or "").lower() not in ("open", "pending", ""):
        raise HTTPException(400, "This gig isn't open any more.")
    # 2026-11-20: and not an unpublished one. A draft is `status='open'`
    # on purpose -- that is what lets the booking flow apply unchanged
    # once it is published -- so the status check above lets one straight
    # through, and this would email every artist in range about a gig
    # none of them can see or book. The button is hidden client-side too;
    # this is the half that is actually enforced.
    from backend.services.gig_visibility import is_draft_gig
    if is_draft_gig(db, gig_id):
        raise HTTPException(
            400, "This gig is still a draft, so artists cannot see or book "
                 "it yet. Publish it first and the reminder will reach them.")
    # 2026-11-21, the owner: *"Since this venue is using the different
    # process, these blasts should not be sent out, they should not be on
    # the gig modals, etc."* The reminder's text is "this date is still
    # open -- book it", which at a hand-booking venue is an instruction
    # the platform then refuses: `block_direct_booking` returns 409.
    #
    # `gig-reminder.js` returns early on `gig.venue_books` so the button
    # never appears, but a hidden button is not a gate -- same split as
    # the draft check directly above, where the comment says so. This is
    # the enforced half.
    from backend.services import booking_mode as _bm_remind
    if _bm_remind.venue_books(db, venue_id):
        raise HTTPException(
            400, "You book your own line-up, so artists cannot book this "
                 "date — there is nothing for a reminder to ask them to "
                 "do. Open the gig to see who has told you they are "
                 "available, and pick from there.")
    # No `and is_multi_slot` qualifier: every gig has slot rows post-
    # backfill (verified — zero gigs without them), so a gig with nothing
    # open has nothing to advertise whatever shape it is. The qualifier
    # only let a single-slot gig through.
    if _open_slot_count(db, gig_id) == 0:
        raise HTTPException(400, "Every slot on this gig is filled.")

    cool = GR.cooldown_state(db, gig_id)
    for aud, wanted in (("preferred", body.preferred), ("radius", body.radius)):
        if wanted and not cool[aud]["allowed"]:
            # Name what actually went out. When the recent mail was a
            # cancellation blast, "you already reminded them" is simply
            # untrue and leaves the venue thinking the button is broken.
            cancelled = cool[aud].get("last_source") == "cancellation"
            who = ("your preferred artists" if aud == "preferred"
                   else "every artist in range")
            if cancelled:
                raise HTTPException(429,
                    f"A slot opened up on this gig recently and {who} were already "
                    f"emailed about it. Give them a little time before nudging again.")
            raise HTTPException(429, {
                "preferred": "You reminded your preferred artists about this gig recently. "
                             "You can send another in a couple of days.",
                "radius": "You've already reminded every artist in range about this gig this week. "
                          "If nobody's biting, changing the pay or the date will do more than "
                          "another email.",
            }[aud])

    note = (body.note or "").strip() or _suggested_note(gig)
    if len(note) > 1200:
        note = note[:1200]

    # Reminding artists in radius means nothing unless they can act on it.
    #
    # `book_slot` / `book_gig` let a non-preferred artist through only on
    # a blast token — either one matching `gigs.radius_blast_token` in the
    # query string, or simply that column being non-NULL. Every existing
    # blast stamps it and puts `&blast_token=` in the CTA. This one did
    # neither, so a radius recipient could open the gig, try to book, and
    # be refused — which is the whole point of that checkbox gone.
    #
    # Only when radius is actually selected: stamping the token opens the
    # gig to everyone, and a venue nudging their own preferred list has
    # not asked for that.
    blast_token = gig.get("radius_blast_token")
    if body.radius and not blast_token:
        import secrets as _secrets
        blast_token = _secrets.token_urlsafe(32)
        db.execute(text("UPDATE gigs SET radius_blast_token = :t WHERE id = :g"),
                   {"t": blast_token, "g": gig_id})
        db.commit()
        logger.info(f"[REMIND] stamped radius_blast_token on gig {gig_id}")
    gig["radius_blast_token"] = blast_token

    # Stamping the token above waived the limit for this gig, so the
    # preferred artists it was excluding can now book and should be told.
    rec = GR.build_recipients(db, gig,
                              want_preferred=body.preferred,
                              want_radius=body.radius,
                              waive_frequency=bool(blast_token),
                              exclude_artist_ids=body.exclude_artist_ids)
    recipients = rec["preferred"] + rec["radius"]
    # Unticking everybody is not "send to everybody". Without this the
    # exclusion list would empty the recipients, the send would reach
    # nobody, and `undo_last_send` would quietly roll the cooldown back as
    # though the transport had failed.
    if not recipients:
        raise HTTPException(400, "Nobody is left to remind — you've unticked "
                                 "everyone on the list.")
    acts = len({r["artist_id"] for r in recipients})
    audience = ("both" if (body.preferred and body.radius)
                else ("preferred" if body.preferred else "radius"))

    # Log BEFORE dispatching, not after. Two things depend on it: the
    # cooldown has to close the moment the send is accepted, or a second
    # click a second later passes the same check and everyone is emailed
    # twice; and the background task cannot write it, because by then the
    # request's session is gone.
    GR.log_send(db, gig_id, venue_id, user.id, audience, len(recipients))

    def _dispatch():
        from backend.db import SessionLocal
        bg = SessionLocal()
        try:
            sent = GR.send_reminder_emails(bg, gig, rec, note)
            logger.info(f"[REMIND] gig={gig_id} venue={venue_id} "
                        f"audience={audience} sent={sent}/{len(recipients)}")
            if sent == 0 and recipients:
                # Nothing went out at all — almost always SMTP being
                # unreachable. Leaving the log row would hold the venue
                # off for two days over an outage that was ours.
                GR.undo_last_send(bg, gig_id)
                logger.warning(f"[REMIND] gig={gig_id} sent nothing — cooldown rolled back")
        except Exception as e:
            logger.error(f"[REMIND] background send failed for gig {gig_id}: {e}")
        finally:
            bg.close()

    if recipients:
        background_tasks.add_task(_dispatch)
    else:
        GR.undo_last_send(db, gig_id)

    return {"ok": True, "queued": bool(recipients), "emails": len(recipients),
            "artists": acts, "cooldown": GR.cooldown_state(db, gig_id)}


# ── the artist's side ──────────────────────────────────────────────────

_PAGE = """<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>GigsFill</title></head>
<body style="margin:0;background:#f8f9fa;font-family:system-ui,-apple-system,Segoe UI,sans-serif;">
<div style="max-width:460px;margin:60px auto;background:#fff;border-radius:10px;
            box-shadow:0 1px 3px rgba(0,0,0,.08);padding:32px;">
%s
</div></body></html>"""


@router.get("/api/gig-response/{token}", response_class=HTMLResponse)
def gig_response_page(token: str, db=Depends(get_db)):
    """Confirmation page. Deliberately does not record anything.

    Mail clients and link scanners fetch every URL in a message before the
    recipient has seen it, so a GET that recorded the decline would mark
    artists unavailable who never clicked. routes/waitlist.py made exactly
    this decision for the same reason.
    """
    try:
        payload = GR.read_response_token(token)
    except Exception:
        return HTMLResponse(_PAGE % (
            '<h2 style="margin:0 0 10px;font-size:19px;color:#111827;">Link expired</h2>'
            '<p style="margin:0;color:#6b7280;font-size:15px;line-height:1.6;">'
            'This link is no longer valid. You can still find the gig by signing in.</p>'
        ), status_code=400)

    gig = db.execute(text("""
        SELECT g.id, g.date, v.venue_name FROM gigs g
        JOIN venues v ON v.id = g.venue_id WHERE g.id = :g
    """), {"g": payload["g"]}).mappings().first()
    venue = html.escape(gig["venue_name"]) if gig else "the venue"
    # "Friday, October 16, 2026", the same form the email used. An ISO
    # date here reads like a database row and makes a page an artist only
    # ever sees once feel like an error screen.
    when = ""
    if gig:
        try:
            from backend.services.email_dispatch import format_email_date
            when = html.escape(format_email_date(gig["date"]) or str(gig["date"]))
        except Exception:
            when = html.escape(str(gig["date"]))
    already = GR.has_declined(db, payload["g"], payload["a"])

    if already:
        return HTMLResponse(_PAGE % (
            f'<h2 style="margin:0 0 10px;font-size:19px;color:#111827;">Already noted</h2>'
            f'<p style="margin:0 0 20px;color:#6b7280;font-size:15px;line-height:1.6;">'
            f'We\'ve got you down as unavailable for {venue} on {when}, and you won\'t '
            f'hear about this one again.</p>'
            f'<form method="post" action="/api/gig-response/{html.escape(token)}">'
            f'<input type="hidden" name="action" value="undo">'
            f'<button type="submit" style="background:none;border:0;padding:0;'
            f'color:#8b5cf6;font-size:14px;text-decoration:underline;cursor:pointer;">'
            f'Actually, keep me posted</button></form>'
        ))

    return HTMLResponse(_PAGE % (
        f'<h2 style="margin:0 0 10px;font-size:19px;color:#111827;">Can\'t play this one?</h2>'
        f'<p style="margin:0 0 22px;color:#6b7280;font-size:15px;line-height:1.6;">'
        f'{venue} on {when}. Confirm and we\'ll stop emailing you about this date — '
        f'every other gig carries on as normal.</p>'
        f'<form method="post" action="/api/gig-response/{html.escape(token)}">'
        f'<input type="hidden" name="action" value="decline">'
        f'<button type="submit" style="background:#111827;color:#fff;border:0;'
        f'border-radius:6px;padding:12px 22px;font-size:15px;font-weight:600;'
        f'cursor:pointer;">Yes, I\'m not available</button></form>'
    ))


@router.post("/api/gig-response/{token}", response_class=HTMLResponse)
@limiter.limit("20/minute")
async def gig_response_submit(token: str, request: Request, db=Depends(get_db)):
    try:
        payload = GR.read_response_token(token)
    except Exception:
        raise HTTPException(400, "This link is no longer valid.")
    form = await request.form()
    action = (form.get("action") or "decline").strip()

    if action == "undo":
        GR.clear_decline(db, payload["g"], payload["a"])
        msg = ("You're back on the list for this one.", "")
    else:
        GR.record_decline(db, payload["g"], payload["a"], payload.get("u"))
        msg = ("Thanks — noted.",
               "You won't get any more email about this date. Other gigs are unaffected.")
    return HTMLResponse(_PAGE % (
        f'<h2 style="margin:0 0 10px;font-size:19px;color:#111827;">{html.escape(msg[0])}</h2>'
        f'<p style="margin:0;color:#6b7280;font-size:15px;line-height:1.6;">'
        f'{html.escape(msg[1])}</p>'
    ))


# ── answering a venue's ask from the email, with no login ──────────────
#
# 2026-12-04, the owner, reading the ask-dates email: *"we have a button
# 'I can play this date', but not a 'Can't Play' button. Make these two
# buttons the same as the website 'I'm Available' and 'Can't Play', I'm
# assuming these buttons record the response without making user login to
# site? have a splash page that shows their response was registered."*
#
# WHY IT IS TWO REQUESTS, not one. A GET that recorded would answer for
# every artist whose mail client or security scanner fetched the links
# before they read the message -- and the *no* answer is the expensive one
# to get wrong, because the venue reads it as "this act cannot play" and
# stops asking. `/api/gig-response/{token}` above made exactly this
# decision for exactly this reason, and `routes/waitlist.py` made it
# first. So the email's two buttons land on a page that SHOWS the answer
# it is about to give and takes one press to give it. That page is also
# the splash the owner asked for: after the POST it says what was
# recorded, and offers the other answer.
#
# ONE SET OF GATES. Neither branch re-implements anything: `yes` calls
# `join_waitlist` and `no` calls `mark_unavailable`, the same two route
# functions the website's buttons call, so the draft check, the suspended
# venue, the ban, the roster rule, the past-date refusal, the booked-slot
# refusal and the mutual exclusion between the two answers all apply here
# without a second copy that could drift. A real `users` row is loaded for
# the token's `u` and handed in as `user`, which is what makes
# `check_artist_access` the real gate rather than a bypassed one.

_ANSWER_YES = "yes"
_ANSWER_NO = "no"


def _answer_user(db, user_id: int):
    """The real account the token was signed for, or None.

    A fabricated object with just an `.id` would satisfy both handlers
    today, and would quietly stop being a check the moment either of them
    reads another field. Loading the row also means a deleted user's old
    link stops working, which is the behaviour a session cookie has.
    """
    from backend.models import User
    try:
        return db.query(User).filter(User.id == int(user_id)).first()
    except Exception:
        return None


def _answer_context(db, token: str):
    """(payload, gig, venue, when) for the token, or None if unreadable."""
    payload = GR.read_response_token(token)
    gig = db.execute(text("""
        SELECT g.id, g.date, g.title, g.venue_id, v.venue_name
          FROM gigs g JOIN venues v ON v.id = g.venue_id
         WHERE g.id = :g
    """), {"g": payload["g"]}).mappings().first()
    when = ""
    if gig:
        try:
            from backend.services.email_dispatch import format_email_date
            when = format_email_date(gig["date"]) or str(gig["date"])
        except Exception:
            when = str(gig["date"])
    return payload, gig, (gig["venue_name"] if gig else "the venue"), when


def _answer_shell(body: str, status: int = 200) -> HTMLResponse:
    return HTMLResponse(_PAGE % body, status_code=status)


def _expired_page():
    return _answer_shell(
        '<h2 style="margin:0 0 10px;font-size:19px;color:#111827;">'
        'Link expired</h2>'
        '<p style="margin:0;color:#6b7280;font-size:15px;line-height:1.6;">'
        'This link is no longer valid. You can still answer from your '
        'calendar after signing in.</p>', status=400)


# The website's own two colours for these answers, and the text colour
# each one takes. CLAUDE.md: `#10b981` carries BLACK and `#ef4444` carries
# WHITE -- the calendar's pair, copied rather than chosen again, because
# black on a dark red is unreadable and light text on this green washes
# out. `venue_lineup` holds the same four for the email, and
# `tests/test_the_email_answers_without_a_login.py` pins the two together.
_BTN = ("display:inline-block;padding:12px 22px;border-radius:6px;"
        "font-size:15px;font-weight:700;border:0;cursor:pointer;")


def _answer_form(token: str, answer: str, label: str,
                 bg: str, fg: str) -> str:
    return (
        f'<form method="post" style="display:inline-block;margin:0 8px 0 0;" '
        f'action="/api/availability-response/{html.escape(token)}">'
        f'<input type="hidden" name="a" value="{html.escape(answer)}">'
        f'<button type="submit" style="{_BTN}background:{bg};color:{fg};">'
        f'{label}</button></form>')


@router.get("/api/availability-response/{token}", response_class=HTMLResponse)
def availability_response_page(token: str, a: str = "", db=Depends(get_db)):
    """Confirm. Records NOTHING -- see the note above this block."""
    try:
        payload, gig, venue, when = _answer_context(db, token)
    except Exception:
        return _expired_page()
    if not gig:
        return _expired_page()

    from backend.services import venue_lineup as VL
    want = (a or "").strip().lower()
    vname = html.escape(str(venue))
    swhen = html.escape(str(when))
    title = (' &middot; ' + html.escape(str(gig["title"]))) if gig["title"] else ''

    # What the act has already said, so the page is not a blank question
    # about a night it answered yesterday.
    said_no = GR.has_declined(db, payload["g"], payload["a"])
    said_yes = bool(db.execute(text("""
        SELECT 1 FROM gig_waitlist
         WHERE gig_id = :g AND artist_id = :a
           AND (offer_declined = 0 OR offer_declined IS NULL)
    """), {"g": payload["g"], "a": payload["a"]}).fetchone())

    standing = ''
    if said_yes:
        standing = ('<p style="margin:0 0 18px;color:#059669;font-size:14px;'
                    'font-weight:600;">You have told them you are available '
                    'for this date.</p>')
    elif said_no:
        standing = ('<p style="margin:0 0 18px;color:#b91c1c;font-size:14px;'
                    'font-weight:600;">You have told them you cannot play '
                    'this date.</p>')

    # Both buttons, always -- changing the answer is the point of coming
    # back, and the one the act already gave is the one they are most
    # likely to be here to undo. The button matching `?a=` is simply the
    # one the email pressed; it gets no special treatment beyond order.
    yes_btn = _answer_form(token, _ANSWER_YES, VL.ANSWER_YES_LABEL,
                           VL.ANSWER_YES, VL.ON_YES)
    no_btn = _answer_form(token, _ANSWER_NO, VL.ANSWER_NO_LABEL,
                          VL.ANSWER_NO, VL.ON_NO)
    buttons = (no_btn + yes_btn) if want == _ANSWER_NO else (yes_btn + no_btn)

    return _answer_shell(
        f'<h2 style="margin:0 0 10px;font-size:19px;color:#111827;">'
        f'{vname}</h2>'
        f'<p style="margin:0 0 4px;color:#111827;font-size:16px;'
        f'font-weight:600;">{swhen}{title}</p>'
        f'<p style="margin:0 0 20px;color:#6b7280;font-size:14px;'
        f'line-height:1.6;">Nothing is recorded until you press one of '
        f'these. Saying you are available holds nothing and commits you '
        f'to nothing — the venue picks who plays each night.</p>'
        + standing + buttons)


@router.post("/api/availability-response/{token}", response_class=HTMLResponse)
@limiter.limit("20/minute")
async def availability_response_submit(token: str, request: Request,
                                       db=Depends(get_db)):
    try:
        payload, gig, venue, when = _answer_context(db, token)
    except Exception:
        return _expired_page()
    if not gig:
        return _expired_page()

    form = await request.form()
    want = (form.get("a") or "").strip().lower()
    if want not in (_ANSWER_YES, _ANSWER_NO):
        return _expired_page()

    user = _answer_user(db, payload.get("u"))
    if user is None:
        return _answer_shell(
            '<h2 style="margin:0 0 10px;font-size:19px;color:#111827;">'
            'Please sign in</h2>'
            '<p style="margin:0;color:#6b7280;font-size:15px;line-height:1.6;">'
            'We could not match this link to your account. Open your '
            'calendar and mark the date there.</p>', status=400)

    vname = html.escape(str(venue))
    swhen = html.escape(str(when))

    try:
        if want == _ANSWER_YES:
            from backend.routes.waitlist import join_waitlist
            join_waitlist(gig_id=int(payload["g"]),
                          artist_id=int(payload["a"]), user=user, db=db)
            head = "You’re down as available"
            msg = (f"{vname} can see that you can play {swhen}. They pick "
                   f"who plays each night, so nothing is booked yet — "
                   f"you will hear from us if they offer you the night.")
        else:
            from backend.routes.waitlist import mark_unavailable
            mark_unavailable(gig_id=int(payload["g"]),
                             artist_id=int(payload["a"]), user=user, db=db)
            head = "Thanks — noted"
            msg = (f"{vname} can see that you cannot play {swhen}. Every "
                   f"other date carries on as normal.")
    except HTTPException as he:
        # The refusal an artist can actually hit here is a real one -- the
        # night filled, the date passed, the venue was suspended -- and it
        # is worth printing, because "nothing happened" on a page reached
        # from an email reads as a broken link.
        return _answer_shell(
            '<h2 style="margin:0 0 10px;font-size:19px;color:#111827;">'
            'We could not record that</h2>'
            '<p style="margin:0;color:#6b7280;font-size:15px;line-height:1.6;">'
            + html.escape(str(getattr(he, "detail", he) or "")) + '</p>',
            status=409)
    except Exception as e:                       # pragma: no cover
        logger.warning("availability-response failed token gig=%s artist=%s: %s",
                       payload.get("g"), payload.get("a"), e)
        return _answer_shell(
            '<h2 style="margin:0 0 10px;font-size:19px;color:#111827;">'
            'Something went wrong</h2>'
            '<p style="margin:0;color:#6b7280;font-size:15px;line-height:1.6;">'
            'Please open your calendar and mark the date there.</p>',
            status=500)

    logger.info("[AVAIL] email answer %s gig=%s artist=%s user=%s",
                want, payload["g"], payload["a"], user.id)

    # The other answer stays on the page. An act that pressed the wrong
    # button in an inbox has no other way back without signing in, and the
    # two answers are mutually exclusive on the server, so offering it is
    # one press rather than a trip to the site.
    from backend.services import venue_lineup as VL
    other = (_answer_form(token, _ANSWER_NO, VL.ANSWER_NO_LABEL,
                          VL.ANSWER_NO, VL.ON_NO)
             if want == _ANSWER_YES
             else _answer_form(token, _ANSWER_YES, VL.ANSWER_YES_LABEL,
                               VL.ANSWER_YES, VL.ON_YES))
    return _answer_shell(
        f'<h2 style="margin:0 0 10px;font-size:19px;color:#111827;">'
        f'{head}</h2>'
        f'<p style="margin:0 0 22px;color:#6b7280;font-size:15px;'
        f'line-height:1.6;">{msg}</p>'
        f'<p style="margin:0 0 10px;color:#9ca3af;font-size:13px;">'
        f'Changed your mind?</p>' + other)

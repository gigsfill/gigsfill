"""Emailing a venue's booker with a showcase's headcount.

The whole point of a showcase: the artist gathers named yes / no / maybe
answers from their own people, then goes to a room and says "forty people
have put their name down for the 27th". This sends that, so the artist
does not have to retype the numbers or go looking for them.

WHY IT MATTERS THAT THIS EXISTS AT ALL
    GigsFill has artists and almost no venues. A venue that has never
    heard of the platform will not sign up to read a message — so this
    goes to the booker's own inbox, reads like the band wrote it, and
    carries one link the venue can open without an account. If the venue
    later signs up, nothing here changes.

THE NUMBER IS NEVER A PROMISE
    "24 said yes" and never "24 are coming". A free RSVP converts to a
    body perhaps a third to a half of the time. A venue told 40 that sees
    15 never trusts the number again — and it is GigsFill's name on the
    email. The template says so in the artist's own words, and
    `headcount_line` is the only place the figures are phrased.

WHAT STOPS IT BEING A SPAM CANNON
    A pitch goes only to an address the artist typed, one showcase at a
    time, capped per day, and recorded so the artist can see who they
    have already asked. There is no list, no import, and no way to pitch
    an address the artist did not enter by hand.
"""
import logging
import secrets as _secrets
import re
from datetime import timedelta

from sqlalchemy import text

from backend.utils import utcnow_naive

logger = logging.getLogger("gigsfill.venue_pitch")

# Per artist per day, across all showcases. A working act chasing a month
# of dates sends a handful; a hundred is somebody pasting a scraped list.
MAX_PITCHES_PER_DAY = 25

_EMAIL = re.compile(r"^[A-Za-z0-9._%+\-']+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,24}$")


def _esc(v):
    return (str(v if v is not None else "")
            .replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def sent_today(db, artist_id):
    return int(db.execute(
        text("SELECT COUNT(*) FROM showcase_venue_pitches "
             "WHERE artist_id = :a AND sent = 1 AND created_at >= :since"),
        {"a": artist_id,
         "since": (utcnow_naive() - timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")}
    ).scalar() or 0)


def pitch_by_token(db, token):
    """The one reader of a pitch by its public reply token.

    Returns `(row, problem)`. `problem` is None when the row is usable,
    `"missing"` when no pitch carries that token, and `"orphaned"` when
    the pitch is there but the showcase it belongs to is NOT -- the act
    deleted the night out from under a live link. It answers rather than
    refusing because its two callers raise different exception types
    (`HTTPException` on the reply page, `ConfirmRefused` on the way to a
    gig), and a copy of the query in each is how the orphan case reached
    both of them.

    `showcase_cleanup` removes the pitches with the showcase as of
    2026-12-01, so `orphaned` should now only be reachable by rows that
    predate that fix -- which is exactly why the check stays. Both
    callers used to read the showcase with
    `sc = dict(sc) if sc else {}` and carry on, so an orphan rendered a
    reply page with a blank date and would have let a YES create a real
    gig for a show nobody is playing.
    """
    row = db.execute(text(
        "SELECT * FROM showcase_venue_pitches WHERE reply_token = :t"),
        {"t": (token or "").strip()[:80]}).mappings().first()
    if not row or not row["reply_token"]:
        return None, "missing"
    live = db.execute(
        text("SELECT 1 FROM artist_showcases WHERE id = :i"),
        {"i": row["showcase_id"]}).scalar()
    return (row, None) if live else (row, "orphaned")


#: What a venue is told when its link outlives the showcase. Not "that
#: link has expired": the link works, the night is gone, and the act may
#: well ask them about another one.
ORPHANED_PITCH_MESSAGE = ("The act has removed this showcase, so there is "
                          "nothing to reply to. They can ask you about "
                          "another night at any time.")


def already_pitched(db, showcase_id):
    """Who this showcase has already gone to. The fastest way to look
    unprofessional is to pitch the same booker twice without knowing."""
    return [dict(r) for r in db.execute(
        text("""SELECT venue_name, venue_email, contact_name, sent, created_at
                  FROM showcase_venue_pitches
                 WHERE showcase_id = :s
                 ORDER BY id DESC"""),
        {"s": showcase_id}).mappings().all()]


def headcount_line(tally):
    """The sentence the numbers go in, written once.

    Deliberately "said yes", never "are coming". Everything downstream
    quotes this rather than assembling its own wording.
    """
    yes = (tally.get("yes") or {}).get("replies", 0)
    heads = (tally.get("yes") or {}).get("heads", 0)
    maybe = (tally.get("maybe") or {}).get("replies", 0)
    if not yes and not maybe:
        return "We're gathering replies now."
    bits = []
    if yes:
        bits.append(f"<strong>{yes}</strong> " +
                    ("person has" if yes == 1 else "people have") + " said yes" +
                    (f" (<strong>{heads}</strong> counting the people they're "
                     "bringing)" if heads > yes else ""))
    if maybe:
        bits.append(f"<strong>{maybe}</strong> said maybe")
    return " and ".join(bits) + "."


def _pretty_date(iso):
    """"Thursday, December 3, 2026" -- %-d, not %d.

    The zero-padded form reads as a form field rather than as a date, and
    more to the point artist_blast.py and the JS that mirrors these
    drafts both print it unpadded. A draft that differed from the server
    default by one character meant "December 03" went out whenever the
    artist did not touch the box."""
    from datetime import datetime
    for fmt in ("%Y-%m-%d",):
        try:
            return datetime.strptime(str(iso)[:10], fmt).strftime("%A, %B %-d, %Y")
        except (TypeError, ValueError):
            pass
    return str(iso or "")


def _time12(hhmm):
    m = re.match(r"^(\d{1,2}):(\d{2})", str(hhmm or ""))
    if not m:
        return ""
    h = int(m.group(1))
    ap = "PM" if h >= 12 else "AM"
    h = h % 12 or 12
    return f"{h}:{m.group(2)} {ap}"


def time_range(showcase):
    a = _time12(showcase.get("start_time"))
    b = _time12(showcase.get("end_time"))
    return f"{a} – {b}" if a and b else (a or "")


def artist_contact(db, artist_id):
    """Who the venue should ring, from the logged-in artist's own account.

    A cold email to a booker that does not say who sent it or how to
    reach them is a dead end: the booker will not create an account to
    reply, and Reply-To alone is invisible until they hit reply. So the
    name, the phone and the address go in the body where a booker can
    see them, copy them, or print them.

    The user row is authoritative because it is structured. `booking_contact`
    on the artist is a single free-text field in the shape "John Carta -
    john@example.com - (805) 231-0046", so it is only the fallback -- it
    cannot be split reliably and may be years out of date.
    """
    row = db.execute(
        text("""SELECT u.first_name, u.last_name, u.email, u.phone,
                       a.name AS band, a.booking_contact
                  FROM artists a JOIN users u ON u.id = a.user_id
                 WHERE a.id = :a"""), {"a": artist_id}).mappings().first()
    if not row:
        return {"name": "", "email": "", "phone": "", "band": "",
                "fallback": ""}
    person = " ".join(x for x in ((row["first_name"] or "").strip(),
                                  (row["last_name"] or "").strip()) if x)
    return {
        "name": person,
        "email": (row["email"] or "").strip(),
        "phone": (row["phone"] or "").strip(),
        "band": (row["band"] or "").strip(),
        # Only shown when the structured fields give us nothing at all.
        "fallback": (row["booking_contact"] or "").strip(),
    }


def default_message(artist_name, showcase, tally, venue_name="",
                    contact_name=""):
    """What the artist sees in the box, and can rewrite before sending.

    The venue and the booker's name are woven IN when the artist has
    typed them, and left out entirely when they have not -- a draft that
    says "Hi there, we'd like to play your venue" is an honest cold
    email, where one that says "Hi , we'd like to play " is a mistake
    the artist has to notice and clean up.
    """
    when = _pretty_date(showcase.get("target_date")) or \
        (showcase.get("window_text") or "a date that suits you")
    times = time_range(showcase)
    town = (showcase.get("city") or "").strip()
    venue_name = str(venue_name or "").strip()
    first = str(contact_name or "").strip().split(" ")[0] if contact_name else ""

    opener = (f"Hi {first}, we're {artist_name}" if first
              else f"We're {artist_name}")
    where = (f" at {venue_name}" if venue_name
             else (f" in {town}" if town else ""))
    return (
        f"{opener} and we'd like to play{where} {when}"
        + (f", {times}" if times else "") + ".\n\n"
        "We've already asked our own mailing list who would come, and the "
        "replies are below. Everyone who said yes gave their name and email "
        "— they're our people, not a guess.\n\n"
        "If the night works for you, tell us what you need and we'll sort "
        "out the details."
    )


def default_confirmation(showcase, venue_name, address=""):
    """What the artist sees in "Anything to add?", and can rewrite.

    They already typed the venue and the address into the form directly
    above the box; asking them to type it again in prose is how a feature
    stops being used. The facts also appear in the email's own details
    block, so this line is the band's voice and the block is the record.
    """
    when = _pretty_date(showcase.get("target_date")) or \
        (showcase.get("window_text") or "the date we asked you about")
    times = time_range(showcase)
    where = ", ".join(x for x in (address,
                                  showcase.get("city"),
                                  showcase.get("state")) if x)
    return (
        "Great news! We booked a venue, so the gig on "
        + when + (f", {times}" if times else "")
        + f", is happening at {venue_name}"
        + (f", {where}" if where else "") + ".\n\n"
        "Let us know below if you can still make it \u2014 even if you "
        "already told us, it helps to know for sure now there's a room "
        "and a time."
    )


def _signature(artist_name, contact):
    """Name, phone, email, in the body where a booker can read them.

    Reply-To alone is invisible until somebody hits reply, and a booker
    deciding whether to ring a band should not have to. Each line is
    omitted when we do not have it, so the block never shows a label
    with nothing after it.
    """
    contact = contact or {}
    lines = [f'<strong style="color:#111827;">{_esc(artist_name)}</strong>']
    if contact.get("name"):
        lines.append(_esc(contact["name"]))
    if contact.get("phone"):
        # tel: so it is tappable on a phone, which is how a booker who
        # has decided to ring actually rings.
        lines.append(f'<a href="tel:{_esc(contact["phone"])}" '
                     f'style="color:#6b21a8;text-decoration:none;">'
                     f'{_esc(contact["phone"])}</a>')
    if contact.get("email"):
        lines.append(f'<a href="mailto:{_esc(contact["email"])}" '
                     f'style="color:#6b21a8;text-decoration:none;">'
                     f'{_esc(contact["email"])}</a>')
    if len(lines) == 1 and contact.get("fallback"):
        lines.append(_esc(contact["fallback"]))
    return "<br>".join(lines)


# The font stack every button and label in this email shares. Named once
# because a button that falls back to Times while the paragraph above it
# renders in system sans is most of what makes an email look homemade.
_FONT = ("-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,"
         "Helvetica,Arial,sans-serif")


def reply_buttons(reply_url):
    """YES / NO, stacked full width, in an email-client-safe table.

    2026-11-24, the owner: *"the buttons suck on this email, let's make
    them look nicer."* They were two cells side by side with an 8px
    spacer, which on a phone squeezed two `white-space:nowrap` labels
    into one line and, in the owner's own client, put a visible gap
    between them that read as a layout accident.

    Stacked instead, one row each, full width, with the YES carrying the
    visual weight: it is the answer the email is asking for, and a
    decline needs to be available rather than equally loud. Full-width
    rows are also the only arrangement that behaves the same in Outlook,
    Gmail and on a phone -- no `white-space:nowrap`, so a long act name
    wraps inside the button instead of forcing a horizontal scroll.

    Email-client rules this obeys: the colour is on the `<td>` (Outlook
    ignores a background on an inline `<a>`), the padding is on the `<a>`
    with `display:block` so the whole cell is the hit target, and the
    spacer row has `font-size:0;line-height:0` so clients that collapse
    empty cells do not eat it.

    Both are plain links to a PAGE. Neither records anything, because a
    link scanner that prefetches a GET would otherwise answer on the
    venue's behalf -- and a decline has a note box to fill in anyway.
    """
    sep = "&" if "?" in str(reply_url or "") else "?"
    href_yes = f"{_esc(reply_url)}{sep}r=yes"
    href_no = f"{_esc(reply_url)}{sep}r=no"
    return (
        '<table role="presentation" cellspacing="0" cellpadding="0" border="0" '
        'width="100%" style="margin:0 0 12px 0;"><tbody>'

        # YES -- the answer being asked for.
        '<tr><td bgcolor="#059669" align="center" '
        'style="background:#059669;border-radius:8px;">'
        f'<a href="{href_yes}" target="_blank" '
        'style="display:block;padding:16px 22px;color:#ffffff;'
        'text-decoration:none;font-size:17px;font-weight:700;'
        f'font-family:{_FONT};letter-spacing:0.01em;">'
        'YES &mdash; Let&rsquo;s Book It</a></td></tr>'

        '<tr><td height="10" style="height:10px;font-size:0;line-height:0;">'
        '&nbsp;</td></tr>'

        # NO -- available, not equally loud.
        '<tr><td bgcolor="#ffffff" align="center" '
        'style="background:#ffffff;border-radius:8px;'
        'border:1px solid #d1d5db;">'
        f'<a href="{href_no}" target="_blank" '
        'style="display:block;padding:14px 22px;color:#4b5563;'
        'text-decoration:none;font-size:15px;font-weight:600;'
        f'font-family:{_FONT};">'
        'No, Sorry, Not This Time</a></td></tr>'

        '</tbody></table>'
        '<p style="margin:0 0 4px 0;font-size:13px;line-height:1.6;'
        f'color:#6b7280;font-family:{_FONT};">'
        'Either answer goes straight back to the band. Nothing is booked '
        'until you have agreed on the details.</p>')


def render_pitch(artist_name, showcase, tally, message, reply_url,
                 contact_name="", artist_url=None, contact=None):
    when = _pretty_date(showcase.get("target_date")) or \
        (showcase.get("window_text") or "")
    times = time_range(showcase)
    town = ", ".join(x for x in (showcase.get("city"), showcase.get("state")) if x)
    greeting = f"Hi {_esc(contact_name.split()[0])}," if contact_name.strip() else "Hi,"

    body = "".join(
        f'<p style="margin:0 0 14px 0;font-size:15px;line-height:1.65;color:#374151;">{_esc(p)}</p>'
        for p in str(message or "").strip().split("\n") if p.strip())

    facts = []
    if when:
        facts.append(f"<strong>{_esc(when)}</strong>")
    if times:
        facts.append(_esc(times))
    if town:
        facts.append(_esc(town))

    return f"""<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color:#f8f9fa;">
<tbody><tr><td style="padding:36px 18px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width:560px;margin:0 auto;background:#ffffff;border-radius:8px;box-shadow:0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr><td style="padding:30px 36px 22px 36px;">
<p style="margin:0 0 16px 0;font-size:15px;line-height:1.65;color:#374151;">{greeting}</p>
{body}
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background:#f8f9fa;border-radius:6px;margin:4px 0 18px 0;">
<tbody><tr><td style="padding:14px 18px;font-size:15px;line-height:1.8;color:#111827;">
{"<br>".join(facts) if facts else "Date to suit you"}
</td></tr></tbody></table>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background:#f3f0ff;border-left:3px solid #8b5cf6;border-radius:0 6px 6px 0;margin:0 0 18px 0;">
<tbody><tr><td style="padding:14px 18px;font-size:15px;line-height:1.7;color:#4c1d95;">
{headcount_line(tally)}
<span style="display:block;margin-top:6px;font-size:13px;color:#6b21a8;">(These are replies, not ticket sales &mdash; people telling us they intend to come.)</span>
</td></tr></tbody></table>
{reply_buttons(reply_url)}
<p style="margin:22px 0 0 0;font-size:14px;line-height:1.7;color:#4b5563;">
Thanks,<br>{_signature(artist_name, contact)}</p>
</td></tr>
<tr><td style="padding:18px 36px 22px 36px;background:#f8f9fa;border-top:1px solid #eee;">
<p style="margin:0 0 6px 0;color:#6b7280;font-size:12px;line-height:1.6;text-align:center;">
Use the buttons above and {_esc(artist_name)} hears straight away.</p>
<p style="margin:0;color:#9ca3af;font-size:11px;text-align:center;">
Sent through <a href="https://gigsfill.com" style="color:#9ca3af;text-decoration:none;">GigsFill</a>, where venues post open nights and artists book them.
No account needed to reply.</p>
</td></tr>
</tbody></table>
</td></tr></tbody></table>"""


def send_pitch(db, artist_id, showcase_id, venue_email, message,
               venue_name="", contact_name="", subject=None,
               base_url="https://gigsfill.com", sender=None, tally=None):
    """Send one pitch to one venue. Raises ValueError with a human sentence."""
    showcase = db.execute(
        text("SELECT * FROM artist_showcases WHERE id = :i AND artist_id = :a"),
        {"i": showcase_id, "a": artist_id}).mappings().first()
    if not showcase:
        raise ValueError("No such showcase")

    venue_email = str(venue_email or "").strip().lower()
    if not _EMAIL.match(venue_email):
        raise ValueError("That doesn't look like an email address")
    if not str(message or "").strip():
        raise ValueError("Write a line or two first")
    if sent_today(db, artist_id) >= MAX_PITCHES_PER_DAY:
        raise ValueError(f"You've emailed {MAX_PITCHES_PER_DAY} venues in the "
                         "last 24 hours. Give it a day.")

    artist_name = db.execute(
        text("SELECT name FROM artists WHERE id = :a"), {"a": artist_id}
    ).scalar() or "A band"

    if tally is None:
        tally = {}
    yes = (tally.get("yes") or {}).get("replies", 0)
    maybe = (tally.get("maybe") or {}).get("replies", 0)

    subject = (str(subject or "").strip() or
               f"{artist_name} — available {showcase['target_date'] or 'soon'}"
               )[:160]
    # Minted before the body renders, because the YES / NO buttons carry
    # it. Stored with the row below, so a pitch that failed to send has no
    # answerable token -- which is right: nobody received it.
    reply_token = _secrets.token_urlsafe(32)
    reply_url = f"{base_url}/app/showcase-reply.html?t={reply_token}"
    html = render_pitch(artist_name, dict(showcase), tally, message,
                        reply_url,
                        contact_name=contact_name,
                        contact=artist_contact(db, artist_id))

    if sender is None:
        from backend.scheduler import send_email as _send, smtp_config_from_settings
        settings = {r[0]: r[1] for r in db.execute(
            text("SELECT setting_key, setting_value FROM platform_settings")
        ).fetchall()}
        cfg = dict(smtp_config_from_settings(settings),
                   from_name=f"{artist_name} (via GigsFill)")
        reply_to = db.execute(
            text("""SELECT u.email FROM artists a JOIN users u ON u.id = a.user_id
                     WHERE a.id = :a"""), {"a": artist_id}).scalar()

        def sender(to_email, subj, body_html):          # noqa: F811
            # The pitch an artist sends a VENUE — the output this whole
            # feature exists to produce. Labelled for the admin Email Log.
            return _send(cfg, to_email, subj, body_html, reply_to=reply_to,
                         template_key="showcase_venue_pitch")

    ok, reason = False, None
    try:
        ok = bool(sender(venue_email, subject, html))
    except Exception as e:
        reason = str(e)[:300]
        logger.warning("[VenuePitch] artist %s -> %s failed: %s",
                       artist_id, venue_email, e)

    db.execute(
        text("""INSERT INTO showcase_venue_pitches
                   (artist_id, showcase_id, venue_name, venue_email,
                    contact_name, subject, body, yes_count, maybe_count,
                    sent, failure_reason, reply_token)
                VALUES (:a, :s, :vn, :ve, :cn, :subj, :body, :y, :m, :ok, :why,
                        :tok)"""),
        {"a": artist_id, "s": showcase_id, "vn": (venue_name or "")[:160] or None,
         "ve": venue_email, "cn": (contact_name or "")[:120] or None,
         "subj": subject, "body": str(message)[:4000], "y": yes, "m": maybe,
         "ok": 1 if ok else 0, "why": reason,
         # Only a pitch that actually went out can be answered.
         "tok": reply_token if ok else None})
    db.commit()

    if not ok:
        raise ValueError(reason or "That didn't send. Check the address and try again.")
    logger.info("[VenuePitch] artist %s pitched %s for showcase %s (%d yes)",
                artist_id, venue_email, showcase_id, yes)
    return {"sent": True, "venue_email": venue_email, "subject": subject,
            "yes_count": yes, "maybe_count": maybe,
            "reply_token": reply_token}


# ──────────────────────────────────────────────────────────────────────
# The same ask, to a venue that is already here
# ──────────────────────────────────────────────────────────────────────
#
# 2026-12-01, the owner: *"so now artist pitches a venue, but if venue is
# member of gigsfill it asks them for a gig, but non member venue does what
# we currently do, sends them an email asks them to signup etc"*, and then:
# *"venue getting showcase notified thru messages, they should have approve
# button etc so user can make decision immediately and it follows same path
# as we currently have to book the gig"*.
#
# WHAT IS NEW HERE IS DELIVERY, AND ONLY DELIVERY
#     The YES-to-a-night path already exists end to end --
#     `services/showcase_booking.py`, built on the owner's own 11-24 words
#     *"If the Venue is existing on gigsfill, easy, link it up, create the
#     gig on their calendar automatically"*. It claims the venue, puts the
#     night on the calendar banner through `pending_for_venue`, takes the
#     venue to the Confirm screen for the pay, creates the gig with
#     `skip_blast` and hands it to `venue_lineup.invite_to_slot` for
#     pick-then-finalize. None of that is touched. This function mints the
#     same pitch row with the same `reply_token` and delivers it INSIDE the
#     platform instead of to a cold inbox.
#
# WHY `claimed_venue_id` IS SET UP FRONT
#     A cold pitch is addressed to an email, and an email is not an
#     identity -- so `_claim_for_venue` has to wait and see which venue
#     opens the token. Here the artist picked the venue out of our own
#     search, so the claim is known before anything is sent. That function
#     is first-wins and a no-op on an already-claimed row, so the YES path
#     runs unchanged over the top of it.
#
# WHY NO ADDRESS IS STORED
#     `already_pitched` returns `venue_email` to the ARTIST. Writing a
#     member venue's address there would hand an artist a venue person's
#     email, which is the one leak `venues.booking_contact` exists to have
#     closed. A member ask stores the venue NAME and an EMPTY address --
#     empty rather than null because the column is NOT NULL and rebuilding
#     the table to relax that is a migration this does not need. Empty is
#     also the honest value: there is no address, and the Emails Sent list
#     reads `venue_name || venue_email`, so the name is what shows.
#
# WHY IT STILL COUNTS AGAINST THE DAILY CAP
#     `MAX_PITCHES_PER_DAY` is there because a shared sending domain and
#     "ask whoever you like" do not mix. An in-app ask sends email too (the
#     venue's team is notified), and a cap that a second door walks around
#     is not a cap.


def send_member_ask(db, artist_id, showcase_id, venue_id, message,
                    tally=None, base_url="https://gigsfill.com"):
    """Ask a venue that is ON GigsFill for the night, in-platform.

    Raises ValueError with a human sentence, like `send_pitch`.
    """
    showcase = db.execute(
        text("SELECT * FROM artist_showcases WHERE id = :i AND artist_id = :a"),
        {"i": showcase_id, "a": artist_id}).mappings().first()
    if not showcase:
        raise ValueError("No such showcase")
    if not str(message or "").strip():
        raise ValueError("Write a line or two first")
    if sent_today(db, artist_id) >= MAX_PITCHES_PER_DAY:
        raise ValueError(f"You've asked {MAX_PITCHES_PER_DAY} venues in the "
                         "last 24 hours. Give it a day.")

    venue = db.execute(text("""
        SELECT id, venue_name, COALESCE(is_live, 1) AS is_live,
               COALESCE(is_test, 0) AS is_test,
               COALESCE(payment_status, 'active') AS payment_status
          FROM venues WHERE id = :v AND deleted_at IS NULL"""),
        {"v": int(venue_id)}).mappings().first()
    if not venue:
        raise ValueError("That venue is no longer on GigsFill.")
    # A hidden venue is nobody else's to see, and that takes no exceptions
    # -- an ask it cannot be told about is worse than no button.
    if not venue["is_live"]:
        raise ValueError("That venue is not taking enquiries right now.")
    # The autocomplete cannot offer a demo venue -- `/api/venues/public`
    # hides them from everybody but their own people -- but a crafted
    # request could name one, and the owner's rule is *"they should not be
    # found anywhere except for me."* Same sentence as the hidden case, so
    # the refusal says nothing about why.
    if venue["is_test"]:
        raise ValueError("That venue is not taking enquiries right now.")
    # A suspended venue cannot create the night the ask is for --
    # `venue_pitch_confirm` refuses it -- so an ask it could only answer
    # with a promise GigsFill cannot keep is worse than no button.
    # `/api/venues/public` already hides one from the artist's search, so
    # this closes the crafted request, the same hole the `is_test` check
    # above closes. The sentence is deliberately the same as both: whether
    # a business is behind on a card is not an artist's business.
    if str(venue["payment_status"] or "") == "suspended":
        raise ValueError("That venue is not taking enquiries right now.")

    # One ask per venue per night. The cold path leaves a duplicate to the
    # artist's judgement -- `already_pitched` exists so they can see who
    # they have asked, and a second email is merely embarrassing. A second
    # MEMBER ask is worse: it mints a second token and a second Activity
    # Center row with its own Approve button, so the venue sees the same
    # night twice and answering one leaves the other live -- a dead button
    # on a settled ask, which is the shape this repo keeps finding.
    prior = db.execute(text("""
        SELECT reply FROM showcase_venue_pitches
         WHERE showcase_id = :s AND claimed_venue_id = :v
         ORDER BY id DESC LIMIT 1"""),
        {"s": showcase_id, "v": int(venue_id)}).mappings().first()
    if prior:
        name = db.execute(text("SELECT venue_name FROM venues WHERE id = :v"),
                          {"v": int(venue_id)}).scalar() or "That venue"
        if (prior["reply"] or "") == "no":
            raise ValueError(f"{name} has already passed on this date. Try "
                             f"them for another night.")
        if (prior["reply"] or "") == "yes":
            raise ValueError(f"{name} already said yes to this one \u2014 "
                             f"check your calendar.")
        raise ValueError(f"You've already asked {name} about this night. It "
                         f"is waiting in their Activity Center.")

    from backend.services.venue_bans import is_banned
    if is_banned(db, int(venue_id), int(artist_id)):
        # The same sentence the pre-booking thread gives, for the same
        # reason: a ban exists so the act cannot reach the venue, and
        # naming it would tell them they were banned.
        raise ValueError("That venue isn't taking enquiries from you.")

    artist_name = db.execute(
        text("SELECT name FROM artists WHERE id = :a"), {"a": artist_id}
    ).scalar() or "A band"

    tally = tally or {}
    yes = (tally.get("yes") or {}).get("replies", 0)
    maybe = (tally.get("maybe") or {}).get("replies", 0)

    reply_token = _secrets.token_urlsafe(32)
    when = _pretty_date(showcase["target_date"]) or "a date soon"
    subject = f"{artist_name} is asking about {when}"[:160]

    db.execute(
        text("""INSERT INTO showcase_venue_pitches
                   (artist_id, showcase_id, venue_name, venue_email,
                    contact_name, subject, body, yes_count, maybe_count,
                    sent, failure_reason, reply_token, claimed_venue_id)
                VALUES (:a, :s, :vn, '', NULL, :subj, :body, :y, :m, 1,
                        NULL, :tok, :vid)"""),
        {"a": artist_id, "s": showcase_id,
         "vn": (venue["venue_name"] or "")[:160] or None,
         "subj": subject, "body": str(message)[:4000], "y": yes, "m": maybe,
         "tok": reply_token, "vid": int(venue_id)})
    db.commit()

    reply_url = f"{base_url}/app/showcase-reply.html?t={reply_token}"
    line = headcount_line(tally)
    body = (f"{artist_name} is asking about {when}"
            + (f" \u2014 {line}" if line else "")
            + ". Approve it and you can set the pay and put it on your "
              "calendar.")

    from backend.services import notification_service as _ns
    try:
        _ns.notify_venue_team(
            db, int(venue_id), "showcase_ask",
            f"{artist_name} is asking about {when}", body,
            artist_id=int(artist_id),
            # The token the Approve button acts on. One token, every member
            # of the team -- it authorises the decision, not the person.
            action_token=reply_token)
        db.commit()
    except Exception as err:
        # The row is written and answerable; a notification that failed
        # must not lose the ask.
        logger.warning("[VenuePitch] member ask %s -> venue %s: in-app "
                       "notify failed: %s", artist_id, venue_id, err)

    _email_member_ask(db, venue_id, {
        "artist_name": artist_name,
        "venue_name": venue["venue_name"] or "there",
        "when": when,
        "headcount": line or "",
        # The act's own words, which is the whole reason this is a
        # template: the in-app row carries a generated sentence, so
        # without this the artist types a message nobody reads.
        "message": str(message or "").strip(),
        "reply_url": reply_url,
    }, subject, body)

    logger.info("[VenuePitch] artist %s asked member venue %s for showcase "
                "%s (%d yes)", artist_id, venue_id, showcase_id, yes)
    return {"sent": True, "venue_id": int(venue_id),
            "venue_name": venue["venue_name"], "subject": subject,
            "yes_count": yes, "maybe_count": maybe,
            "reply_token": reply_token, "in_app": True}


def notify_asked_venues_of_cancellation(db, showcase_id):
    """Tell every venue the act asked that the act has withdrawn the night.

    The mirror of `notify_offers_date_removed`, and the same oversight on
    the other side: the act could set a showcase to `cancelled` and no
    venue was told. A venue that had said YES -- and may have agreed a pay
    figure on the reply page -- kept the night on its calendar banner with
    a Confirm button, and learned the act had gone by pressing it and
    reading a refusal. A venue holding an unanswered ask kept a live
    Approve pair for a date that no longer existed.

    Four constraints, borrowed from the notice this mirrors:

    WHO IS TOLD
        Any venue that has CLAIMED a pitch for this showcase -- and, since
        2026-12-03, **any venue that said YES without claiming one**.

        That second arm is the bug this notice was written to prevent,
        surviving inside the fix. A cold pitch is answered through
        `reply_token`, which needs no account, so the ROOM THAT AGREED is
        the likeliest one to have no `claimed_venue_id` at all: it read
        the email, pressed YES, perhaps settled a pay figure on the reply
        page, and was the one party the withdrawal never reached. The
        artist's own dialog promised otherwise (*"We will email them to
        say the night is off"*), which is the shape of failure that reads
        as a broken send rather than a policy.

        There is no venue row and therefore no in-app row to write: the
        notice is the EMAIL, addressed to `p.venue_email`, the address
        the artist typed and the one the ask itself went to.

    WHO IS NOT
        A venue whose night is already a real gig (`s.gig_id`). The gig is
        the source of truth from that point and its own cancel path sends
        the notices; telling this venue the night is off while the gig,
        its slot and the act's booking all stand is the
        accurate-sentence-saying-the-opposite failure. Same reason
        `notify_offers_date_removed` skips an act already booked.

        An UNANSWERED cold ask, still. Nobody there has agreed to
        anything, nobody is holding a date, and mailing a stranger a
        second time about a night they ignored is the pitch sending itself
        twice -- the anti-spam rule this whole module is built around. So
        `GET /delete-impact` stops promising for those: it returns them as
        `silent` and the dialog tells the artist to say so themselves.

    NO LINK
        There is no gig to point at and the showcase is withdrawn, so a
        button here is a 404 -- the exact failure the notice exists to
        end.

    THE ASK'S BUTTONS GO WITH IT
        Approve on a withdrawn night leads to a reply page for a showcase
        `confirm` refuses. Cleared by token, so the whole venue team loses
        them, not whoever happens to read the row.

    Returns the number of venues told. Never raises: the cancellation is
    already recorded and must not be lost to a notification.
    """
    try:
        rows = db.execute(text("""
            SELECT p.id, p.reply, p.reply_token, p.claimed_venue_id,
                   p.agreed_pay, p.venue_email, p.venue_name,
                   s.target_date, a.id AS artist_pk, a.name AS artist_name
              FROM showcase_venue_pitches p
              JOIN artist_showcases s ON s.id = p.showcase_id
              JOIN artists a ON a.id = p.artist_id
             WHERE p.showcase_id = :s
               AND s.gig_id IS NULL
               AND (p.claimed_venue_id IS NOT NULL
                    OR LOWER(COALESCE(p.reply, '')) = 'yes')
             ORDER BY p.id ASC"""), {"s": int(showcase_id)}).mappings().all()
    except Exception as err:
        logger.warning("[VenuePitch] cancellation notice: could not read the "
                       "pitches for showcase %s: %s", showcase_id, err)
        return 0

    if not rows:
        return 0

    from backend.services import notification_service as _ns
    told = 0
    seen = set()
    for r in rows:
        vid = int(r["claimed_venue_id"]) if r["claimed_venue_id"] else None
        cold_addr = ("" if vid else
                     str(r["venue_email"] or "").strip().lower())
        if vid is None and not cold_addr:
            # A member ask stores an EMPTY address by design, so an
            # unclaimed row with no address is one of those before the
            # venue ever opened it -- there is nowhere to send and no
            # account to notify.
            continue
        # One notice per venue, not one per pitch: an act who asked the
        # same room about the night twice has still only cancelled once.
        # Keyed by venue id where there is one and by ADDRESS where there
        # is not, so two cold asks to the same inbox are also one notice.
        key = ("v", vid) if vid else ("e", cold_addr)
        if key in seen:
            clear_ask_notifications(db, r["reply_token"])
            continue
        seen.add(key)
        when = _pretty_date(r["target_date"]) or "a date soon"
        act = r["artist_name"] or "The act"
        # Lower-cased, matching the WHERE clause above: a row stored
        # 'Yes' is SELECTED by the query and would otherwise be told
        # *"there is nothing to answer"* about a night it committed to.
        # The same case trap `booking_mode.normalize` exists for.
        said_yes = str(r["reply"] or "").strip().lower() == "yes"
        if said_yes:
            body = (f"{act} has cancelled the {when} showcase you said yes "
                    f"to, so there is nothing to put on your calendar for "
                    f"it. Nothing was booked and you owe nothing. They can "
                    f"ask you about another night, and you can book them "
                    f"any time.")
        else:
            body = (f"{act} has cancelled the {when} showcase they asked you "
                    f"about, so there is nothing to answer. They can ask you "
                    f"about another night, and you can book them any time.")
        if vid:
            try:
                _ns.notify_venue_team(
                    db, vid, "showcase_cancelled",
                    f"{act} cancelled {when}", body,
                    # The act is named in the title because the title is
                    # rendered with no substitution, and carried as a
                    # column too so `/api/notifications` can hyperlink it
                    # -- a user with three bands otherwise cannot tell
                    # which cancelled.
                    artist_id=int(r["artist_pk"]))
                db.commit()
                told += 1
            except Exception as err:
                logger.warning("[VenuePitch] cancellation notice to venue %s "
                               "failed: %s", vid, err)
        else:
            # No account, so no Activity Center row to write -- the email
            # IS the notice, and it is the only one this venue can get.
            told += 1
        # Email as well, and not as a nicety: the fix above takes the
        # night OFF the calendar banner, so in-app alone would be a night
        # that silently disappeared between one login and the next.
        _email_venue_cancellation(db, vid, {
            "artist_name": act,
            "venue_name": (_venue_display_name(db, vid) if vid
                           else (str(r["venue_name"] or "").strip()
                                 or "there")),
            "when": when,
            "said_yes": "1" if said_yes else "",
            "not_answered": "" if said_yes else "1",
        }, f"{act} cancelled {when}", body, address=cold_addr or None)
        clear_ask_notifications(db, r["reply_token"])

    logger.info("[VenuePitch] showcase %s cancelled; %d venue(s) told",
                showcase_id, told)
    return told


def _venue_display_name(db, venue_id):
    try:
        return db.execute(text("SELECT venue_name FROM venues WHERE id = :v"),
                          {"v": int(venue_id)}).scalar() or "there"
    except Exception:
        return "there"


def _email_venue_cancellation(db, venue_id, variables, fallback_subject,
                              fallback_body, address=None):
    """Mail the venue that the act withdrew the night.

    Two kinds of recipient, one template. With a `venue_id` it goes to
    that venue's WHOLE TEAM, because a venue team is one venue and the
    person who read the ask is not necessarily the one who opens this.
    With `address` instead -- a venue that answered the cold pitch
    through its `reply_token` and never signed up -- it goes to that one
    address, the same one the ask itself went to. There is no team to
    find and no in-app row to pair it with, so this send is the entire
    notice.

    A template, like everything else that reaches a user. `said_yes` and
    `not_answered` are TWO POSITIVE flags from one condition, because
    there is no `{{^var}}` pass -- an inverted section mails as literal
    text -- and template sections do not nest.

    Carries no link: the showcase is withdrawn and there is no gig, so a
    button here is a 404.

    Never fatal: the cancellation is recorded and the in-app row is
    already written.
    """
    if venue_id:
        try:
            from backend.utils import get_all_entity_users
            people = get_all_entity_users(db, "venue", int(venue_id)) or []
        except Exception as err:
            logger.warning("[VenuePitch] cancellation: no recipients for "
                           "venue %s: %s", venue_id, err)
            return
    else:
        addr = str(address or "").strip()
        if not addr:
            return
        people = [{"email": addr}]
    if not people:
        return
    try:
        from backend.scheduler import send_email as _send, smtp_config_from_settings
        settings = {r[0]: r[1] for r in db.execute(
            text("SELECT setting_key, setting_value FROM platform_settings")
        ).fetchall()}
        cfg = smtp_config_from_settings(settings)
        from backend.payout_scheduler import _render_template
        subject, html = _render_template(
            db, "showcase_cancelled_venue", variables,
            fallback_subject, f"<p>{_esc(fallback_body)}</p>")
        for person in people:
            addr = (person or {}).get("email")
            if not addr:
                continue
            _send(cfg, addr, subject, html,
                  template_key="showcase_cancelled_venue")
    except Exception as err:
        logger.warning("[VenuePitch] cancellation: email to venue %s failed: "
                       "%s", venue_id, err)


def clear_ask_notifications(db, reply_token):
    """Take the ask's Approve / Not-this-one buttons off every venue
    person's Activity Center, the ask having been answered.

    Scoped to the TOKEN, which is the thing decided. Two traps this
    closes, both found on the 2026-12-01 dive:

    A DELETE scoped to one notification id is scoped to one person.
    `notify_venue_team` writes a row per member, so the client deleting
    "the row I am looking at" left every colleague a live pair of buttons
    on a settled ask -- the same shape as `preferred_artists`' pending
    row, which was scoped `WHERE user_id` and left the whole venue team
    holding APPROVE and DENY for a decision already made. CLAUDE.md's
    rule: scope such a DELETE to the thing decided, not to a user.

    And a member ask has TWO doors -- the in-app button and the
    `reply_url` in the email -- so the cleanup cannot live in either one.
    Answering from the inbox left the in-app buttons live, and "Not this
    one" pressed afterwards records a NO on a night that may by then be
    booked.

    Never fatal: the answer is recorded and the row is cosmetic.
    """
    tok = (reply_token or "").strip()
    if not tok:
        return 0
    try:
        res = db.execute(
            text("""DELETE FROM notifications
                     WHERE notification_type = 'showcase_ask'
                       AND action_token = :t"""), {"t": tok})
        db.commit()
        return int(getattr(res, "rowcount", 0) or 0)
    except Exception as err:
        logger.warning("[VenuePitch] could not clear the ask's in-app rows "
                       "for token ...%s: %s", tok[-6:], err)
        try:
            db.rollback()
        except Exception:
            pass
        return 0


def _email_member_ask(db, venue_id, variables, fallback_subject,
                      fallback_body):
    """Mail the venue's whole team, each at their own address.

    Rendered from the `showcase_member_ask` template, so the operator can
    read and edit what goes out -- the owner's standing rule. The inline
    body is the fresh-database fallback only, same contract as every sender
    in `payout_scheduler`.

    Never fatal: the ask is already recorded and answerable in-app, and an
    SMTP problem must not lose it.
    """
    try:
        from backend.utils import get_all_entity_users
        people = get_all_entity_users(db, "venue", int(venue_id)) or []
    except Exception as err:
        logger.warning("[VenuePitch] member ask: no recipients for venue "
                       "%s: %s", venue_id, err)
        return
    if not people:
        return
    try:
        from backend.scheduler import send_email as _send, smtp_config_from_settings
        settings = {r[0]: r[1] for r in db.execute(
            text("SELECT setting_key, setting_value FROM platform_settings")
        ).fetchall()}
        cfg = smtp_config_from_settings(settings)
        from backend.payout_scheduler import _render_template
        subject, html = _render_template(
            db, "showcase_member_ask", variables,
            fallback_subject,
            f"<p>{_esc(fallback_body)}</p>"
            f'<p><a href="{_esc(variables.get("reply_url", ""))}">'
            f"Open the request</a></p>")
        for person in people:
            addr = (person or {}).get("email")
            if not addr:
                continue
            _send(cfg, addr, subject, html,
                  template_key="showcase_member_ask")
    except Exception as err:
        logger.warning("[VenuePitch] member ask: email to venue %s failed: "
                       "%s", venue_id, err)


# ──────────────────────────────────────────────────────────────────────
# Telling the artist what the room said
# ──────────────────────────────────────────────────────────────────────

def _artist_user(db, artist_id):
    return db.execute(text("""
        SELECT u.id, u.email FROM artists a JOIN users u ON u.id = a.user_id
         WHERE a.id = :a"""), {"a": artist_id}).mappings().first()


# ──────────────────────────────────────────────────────────────────────
# The terms a venue agrees to on its way to saying yes
# ──────────────────────────────────────────────────────────────────────

class TermsRefused(Exception):
    """A gig form answered in a way that cannot become a gig."""


def _clean_time(v):
    """"20:00" or "" -- never a half-parsed string that reaches a gig row.

    `gigs.start_time` and `end_time` are venue-local naive strings
    (CLAUDE.md, "Three clocks"), so this validates the SHAPE and nothing
    about timezones, which is correct: the venue types their own clock.
    """
    t = str(v or "").strip()
    if not t:
        return ""
    import re as _re
    m = _re.match(r"^([01]?\d|2[0-3]):([0-5]\d)$", t)
    if not m:
        raise TermsRefused("Give the times as HH:MM, like 20:00.")
    return "%02d:%s" % (int(m.group(1)), m.group(2))


def agree_terms(db, pitch, pay=None, start_time=None, end_time=None,
                band_formats=None):
    """What the venue filled in on the YES screen, validated and stored.

    2026-11-24, the owner: *"have the full gig creation fields here so the
    venue user fills in pay, can edit the times if they want, choose the
    lineup they want (present the lineups the artist has only), make this
    complete so when Yes is clicked, the gig is actually created on the
    site."*

    **Pay is required and 0 is a real answer.** NULL means nobody has
    said, 0 means a charity night, a figure is a figure -- so a blank is
    refused rather than defaulted, which would offer the act an unpaid
    gig it never agreed to. (`pay_has_three_states`.)

    **The lineup is checked against the ARTIST's own.** A venue cannot
    agree to a Full Band for a solo act: the dropdown is built from
    `artists.band_formats` and this re-checks it, because the dropdown is
    a claim the client makes.
    """
    from backend.services import gig_pay as _gp

    if pay is None or str(pay).strip() == "":
        raise TermsRefused("Say what the night pays. Enter 0 if it is unpaid.")
    try:
        pay = float(pay)
    except (TypeError, ValueError):
        raise TermsRefused("That pay figure is not a number.")
    if pay < 0:
        raise TermsRefused("Pay cannot be negative.")

    start_time = _clean_time(start_time)
    end_time = _clean_time(end_time)

    artist = db.execute(
        text("SELECT artist_type, band_formats FROM artists WHERE id = :a"),
        {"a": pitch["artist_id"]}).mappings().first() or {}
    theirs = [x.strip() for x in
              str(artist.get("band_formats") or "").split(",") if x.strip()]
    want = [x.strip() for x in str(band_formats or "").split(",") if x.strip()]
    for w in want:
        if w not in theirs:
            raise TermsRefused(
                "%s is not a line-up this act offers." % w)
    # Nothing picked is allowed: the act may not have said, and an empty
    # line-up on a slot means "no preference" everywhere else in the app.
    if not want and len(theirs) == 1:
        want = theirs

    db.execute(
        text("""UPDATE showcase_venue_pitches
                   SET agreed_pay = :p,
                       agreed_start_time = NULLIF(:st, ''),
                       agreed_end_time = NULLIF(:et, ''),
                       agreed_band_formats = NULLIF(:bf, ''),
                       agreed_artist_type = NULLIF(:at, ''),
                       agreed_at = CURRENT_TIMESTAMP
                 WHERE id = :i"""),
        {"p": pay, "st": start_time, "et": end_time,
         "bf": ",".join(want), "at": (artist.get("artist_type") or ""),
         "i": pitch["id"]})
    db.commit()
    return {"pay": pay, "start_time": start_time, "end_time": end_time,
            "band_formats": ",".join(want),
            "artist_type": artist.get("artist_type") or ""}


def write_pending_gig(db, pitch, terms):
    """The agreed night, onto the artist's own calendar, straight away.

    This is the "pending state" the owner asked for, and it lives in
    `artist_external_gigs` -- the table that exists for a gig not booked
    through GigsFill -- because a `gigs` row needs a venue with an owner
    and the venue that just said yes has no account yet. Inventing an
    unclaimed `venues` row instead would hand `check_venue_access`, the
    thirteen suspension gates, the directory and the payout guard an
    entity state they all assume cannot exist.

    So: the artist's TBD calendar row stops saying TBD and carries the
    venue, the agreed times and the line-up, from the moment the venue
    says yes. When their account exists, the `?pitch=` Confirm screen
    turns it into a real gig with these same terms prefilled.

    Times are written only when the venue gave them, via COALESCE on
    NULLIF -- overwriting an agreed time with a blank is how a gig loses
    its clock.
    """
    sc = db.execute(
        text("SELECT external_gig_id FROM artist_showcases WHERE id = :i"),
        {"i": pitch["showcase_id"]}).mappings().first()
    gid = (sc or {}).get("external_gig_id")
    if not gid:
        return None
    db.execute(
        text("""UPDATE artist_external_gigs
                   SET venue_name = :v,
                       start_time = COALESCE(NULLIF(:st, ''), start_time),
                       end_time   = COALESCE(NULLIF(:et, ''), end_time),
                       artist_type = COALESCE(NULLIF(:at, ''), artist_type),
                       updated_at = CURRENT_TIMESTAMP
                 WHERE id = :g AND artist_id = :a"""),
        {"v": pitch["venue_name"] or "", "st": terms.get("start_time") or "",
         "et": terms.get("end_time") or "",
         "at": terms.get("artist_type") or "",
         "g": gid, "a": pitch["artist_id"]})
    db.commit()
    return gid


def clear_pending_gig(db, pitch):
    """Take a retracted venue's name back off the act's own calendar.

    `write_pending_gig` puts the venue onto `artist_external_gigs` the
    moment the venue says yes -- that is the "pending state" the owner
    asked for. Nothing reversed it, and `public_pitch_reply` allows the
    answer to be CHANGED on purpose: *"somebody who clicked the wrong
    button has no other way back to the band."* So a venue that took its
    yes back left its name on the act's calendar for that night, while the
    same endpoint emailed the act that it had passed. The email and the
    calendar disagreeing about who is playing is the worse half -- a
    calendar is what somebody drives to.

    Only the NAME, and only while it is still this venue's:

    - the times and the town stay. The act may have edited them since, and
      a time is not a claim about who is playing. Overwriting an agreed
      time with a blank is how a gig loses its clock
      (`write_pending_gig`'s own COALESCE exists for that).
    - the row itself stays. It is the act's own calendar entry and the
      showcase's anchor; deleting it would take the night off their
      calendar because a venue changed its mind.
    - a name that no longer matches is left alone: the act has typed
      something else, or another venue has since said yes, and in both
      cases this pitch is not the authority on it any more.

    Never fatal: the answer is already recorded.
    """
    try:
        sc = db.execute(
            text("SELECT external_gig_id FROM artist_showcases WHERE id = :i"),
            {"i": pitch["showcase_id"]}).mappings().first()
        gid = (sc or {}).get("external_gig_id")
        if not gid:
            return False
        name = pitch["venue_name"] or ""
        if not name:
            return False
        res = db.execute(
            text("""UPDATE artist_external_gigs
                       SET venue_name = '', updated_at = CURRENT_TIMESTAMP
                     WHERE id = :g AND artist_id = :a
                       AND venue_name = :v"""),
            {"g": gid, "a": pitch["artist_id"], "v": name})
        db.commit()
        return bool(getattr(res, "rowcount", 0) or 0)
    except Exception as err:
        logger.warning("[VenuePitch] pitch %s retracted but the act's "
                       "calendar still names the venue: %s",
                       pitch.get("id"), err)
        try:
            db.rollback()
        except Exception:
            pass
        return False


def reply_vars(db, pitch, reply, note=""):
    """What both reply templates say. One builder, so they cannot drift."""
    showcase = db.execute(
        text("SELECT * FROM artist_showcases WHERE id = :i"),
        {"i": pitch["showcase_id"]}).mappings().first()
    sc = dict(showcase) if showcase else {}
    artist_name = db.execute(
        text("SELECT name FROM artists WHERE id = :a"),
        {"a": pitch["artist_id"]}).scalar() or "there"
    # The label the artist typed in the dialog where they know who they
    # pitched; the raw address is the fallback, never nothing.
    who = (pitch.get("venue_name") or "").strip() or pitch["venue_email"]
    # The act's own answers, because a showcase has no gig to read them
    # off -- see `gig_pay.artist_lineup_vars`. Merged LAST so a key it
    # could not answer stays absent and its row does not render.
    from backend.services import gig_pay as _gp
    out = {
        "artist_name": artist_name,
        "venue_name": who,
        "venue_email": pitch["venue_email"],
        "contact_name": (pitch.get("contact_name") or "").strip(),
        "date": _pretty_date(sc.get("target_date")) or (sc.get("window_text") or ""),
        "slot_times": time_range(sc),
        "town": ", ".join(x for x in (sc.get("city"), sc.get("state")) if x),
        "yes_count": str(pitch.get("yes_count") or 0),
        # Empty string, not None: `{{#note}}` has to evaluate falsy and
        # leave nothing behind when the venue wrote nothing.
        "note": str(note or "").strip(),
        # STAMPED WITH THE ACT, 2026-12-01. This was the one link to
        # that page in the whole tree carrying no `artist_id` -- and it
        # is the worst place for the omission, because this email goes
        # to the ARTIST ("Open my showcases" / "Email another venue")
        # and is ABOUT one specific act. `artist-showcases.html` is a
        # redirect to the calendar's Showcases tab now, and its bare
        # path falls back to `/api/me` -> `artists[0]`, i.e. the
        # account's LOWEST artist id: the `_artist_for_user` trap. So a
        # user with three bands, told by mail that a room had replied
        # about one of them, could land on another one's list. The id is
        # known right here, so there is nothing to guess.
        "showcases_url": (
            "https://gigsfill.com/app/artist-showcases.html?artist_id=%s"
            % pitch["artist_id"]),
    }
    out.update(_gp.artist_lineup_vars(db, pitch["artist_id"]))

    # ── what the venue agreed, and what happens next ─────────────────
    #
    # 2026-11-24, the owner: *"email artist receives sating venue agreed
    # to the night. need to tell the artist what is happening, that the
    # venue now needs to setup account and fill in gig details etc. now,
    # artist is in limbo and will probably email the venue directly. the
    # more we keep this on the site the better."*
    #
    # So the mail says the FIGURE, and says whose move it is. `{{#pay}}`
    # guards the block, and 0 has to render -- a charity night is an
    # answer, not a blank -- so the string is built here rather than left
    # to a template truthiness test on the number.
    if pitch.get("agreed_at"):
        p = pitch.get("agreed_pay")
        out["pay"] = ("$%s" % ("%.2f" % float(p)).rstrip("0").rstrip(".")
                      if p not in (None, "") else "")
        if float(p or 0) == 0 and p is not None:
            out["pay"] = "$0 (unpaid)"
        st, et = (pitch.get("agreed_start_time") or ""), \
                 (pitch.get("agreed_end_time") or "")
        if st:
            out["slot_times"] = _fmt_range(st, et)
        if pitch.get("agreed_band_formats"):
            out["band_formats"] = pitch["agreed_band_formats"]

    # Whose move it is. A venue that already has a GigsFill account is one
    # click from posting the night; one that does not has an account to
    # make first, and the artist needs to know WHICH -- otherwise "nothing
    # is booked yet" reads as "go and chase them", which is the off-site
    # email this exists to prevent.
    #
    # TWO positive flags, not one and its inverse: `EmailService` has a
    # `{{#var}}` pass and no `{{^var}}` pass, so an inverted section mails
    # as literal `{{^...}}` text. Set from one condition here so they
    # cannot both be on.
    # 2026-12-01, found on the dive. This asked `_venue_exists_for` with
    # the pitch's EMAIL, and an in-platform member ask stores no address --
    # so the artist was told *"they are setting their venue up on GigsFill
    # now"* about a venue that had been a member all along. Confidently
    # wrong, which is worse than vague.
    #
    # `claimed_venue_id` is the better signal for BOTH paths: the cold
    # path's venue claims the token when it opens the reply page, which
    # happens before any answer is recorded, so by the time this runs the
    # id is set there too. The email lookup stays as the fallback for a
    # pitch answered before claiming existed.
    _on = bool(pitch.get("claimed_venue_id")) or _venue_exists_for(
        db, pitch["venue_email"])
    out["venue_on_gigsfill"] = "yes" if _on else ""
    out["venue_needs_signup"] = "" if _on else "yes"
    # Whether there is an address to print at all. A member ask has none by
    # design -- handing an artist a venue person's email is the leak
    # `venues.booking_contact` exists to have closed -- and the templates
    # printed it raw, leaving a dangling "...stays with the gig: ." and an
    # empty `mailto:` whose link text was the missing address.
    out["has_venue_email"] = "yes" if (pitch["venue_email"] or "").strip() else ""
    return out


def _fmt_range(start, end):
    a, b = _t12(start), _t12(end)
    return (a + " \u2013 " + b) if (a and b) else (a or b or "")


def _t12(t):
    t = str(t or "").strip()
    if not t or ":" not in t:
        return ""
    try:
        h, m = int(t.split(":")[0]), t.split(":")[1][:2]
    except (ValueError, IndexError):
        return ""
    ap = "AM" if h < 12 else "PM"
    h12 = h % 12 or 12
    return "%d:%s %s" % (h12, m, ap) if m != "00" else "%d %s" % (h12, ap)


def _venue_exists_for(db, email):
    """Whether this address already reaches a GigsFill venue.

    The same question `routes/showcases._venue_for_email` asks, kept to a
    boolean here so this module does not import a route. It is only ever
    used to choose which sentence the artist reads.
    """
    from backend.services import artist_contacts as _ac
    e = _ac.normalise_email(email)
    if not e:
        return False
    return bool(db.execute(
        text("""SELECT 1 FROM venues v
                 JOIN users u ON u.id = v.user_id
                WHERE v.deleted_at IS NULL AND LOWER(u.email) = :e
                UNION
               SELECT 1 FROM venues v
                 JOIN entity_users eu ON eu.entity_id = v.id
                                     AND eu.entity_type = 'venue'
                 JOIN users u2 ON u2.id = eu.user_id
                WHERE v.deleted_at IS NULL AND LOWER(u2.email) = :e
                LIMIT 1"""), {"e": e}).first())


def notify_artist_of_reply(db, pitch, reply, note=""):
    """Mail the artist the answer. Returns True if it went."""
    user = _artist_user(db, pitch["artist_id"])
    if not user or not user["email"]:
        logger.warning("[VenuePitch] pitch %s answered but the artist has no "
                       "email on file", pitch.get("id"))
        return False
    key = "showcase_pitch_reply_yes" if reply == "yes" else "showcase_pitch_reply_no"
    from backend.email_service import EmailService
    ok = EmailService(db).send_notification_email(
        user["email"], user["id"], key, reply_vars(db, pitch, reply, note))
    logger.info("[VenuePitch] pitch %s answered %s; artist mailed=%s",
                pitch.get("id"), reply, bool(ok))
    return bool(ok)


# ──────────────────────────────────────────────────────────────────────
# Telling the people who said yes that it is happening
# ──────────────────────────────────────────────────────────────────────

def render_confirmation(artist_name, showcase, message, rsvp_url,
                        recipient_name="", rsvp_token=None):
    when = _pretty_date(showcase.get("target_date")) or \
        (showcase.get("window_text") or "")
    times = time_range(showcase)
    where = ", ".join(x for x in (showcase.get("city"), showcase.get("state")) if x)
    street = (showcase.get("venue_address") or "").strip()
    venue = showcase.get("venue_name") or ""
    greeting = f"Hi {_esc(recipient_name.split()[0])}," if recipient_name.strip() else "Hi,"

    body = "".join(
        f'<p style="margin:0 0 14px 0;font-size:15px;line-height:1.65;color:#374151;">{_esc(p)}</p>'
        for p in str(message or "").strip().split("\n") if p.strip())

    facts = []
    if venue:
        facts.append(f"<strong>{_esc(venue)}</strong>")
    if when:
        facts.append(_esc(when))
    if times:
        facts.append(_esc(times))
    if street:
        facts.append(_esc(street))
    if where:
        facts.append(_esc(where))

    # Ask again, with buttons. Someone who said yes to "somewhere in
    # Ventura" has not agreed to this Tuesday across town, and someone
    # who said no may well come now there is a venue and a time. This is
    # the one moment the artist gets a second, better answer.
    if rsvp_token:
        from backend.services.showcase_rsvp_links import answer_buttons
        answer_block = answer_buttons(
            rsvp_url, rsvp_token,
            intro="Now you know where and when \u2014 are you in?")
    else:
        answer_block = (
            f'<a href="{_esc(rsvp_url)}" target="_blank" '
            'style="display:inline-block;background:#8b5cf6;color:#ffffff;'
            'padding:13px 28px;border-radius:6px;text-decoration:none;'
            'font-size:15px;font-weight:600;">See the details &rarr;</a>')

    return f"""<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color:#f8f9fa;">
<tbody><tr><td style="padding:36px 18px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width:540px;margin:0 auto;background:#ffffff;border-radius:8px;box-shadow:0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr><td style="padding:30px 36px 22px 36px;">
<p style="margin:0 0 6px 0;font-size:13px;letter-spacing:0.08em;text-transform:uppercase;color:#8b5cf6;font-weight:700;">It's happening</p>
<p style="margin:0 0 16px 0;font-size:15px;line-height:1.65;color:#374151;">{greeting}</p>
{body}
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background:#f3f0ff;border-left:3px solid #8b5cf6;border-radius:0 6px 6px 0;margin:4px 0 18px 0;">
<tbody><tr><td style="padding:15px 18px;font-size:16px;line-height:1.8;color:#111827;">
{"<br>".join(facts) if facts else "Details to come"}
</td></tr></tbody></table>
{answer_block}
<p style="margin:20px 0 0 0;font-size:13px;line-height:1.6;color:#6b7280;">
See you there,<br>{_esc(artist_name)}</p>
</td></tr>
<tr><td style="padding:18px 36px 22px 36px;background:#f8f9fa;border-top:1px solid #eee;">
<p style="margin:0;color:#9ca3af;font-size:11px;text-align:center;">
You replied about this night, which is why you are getting this.
Sent with <a href="https://gigsfill.com" style="color:#9ca3af;text-decoration:none;">GigsFill</a>.</p>
</td></tr>
</tbody></table>
</td></tr></tbody></table>"""


# ──────────────────────────────────────────────────────────────────────
# Who the announcement reaches
# ──────────────────────────────────────────────────────────────────────

ANNOUNCE_AUDIENCES = ("replied", "everyone")


def announce_recipients(db, artist_id, showcase_id, audience="replied"):
    """Everyone this announcement would reach, and everyone it must not.

    2026-11-24, the owner: *"we got a venu button, who does this message
    go out to? we need to be clear, i think we should list all the people
    that responded and will receive this message...but, at the same time,
    the artist is announcing a gig, so wouldnt they want everyone to be
    told? so we should have the option for them to choose everyone on the
    list not just yes and maybe reaponses"*

    Two pools, because an **announcement** is not a repeated ask:

      ``replied``   -- said yes or maybe. What this always did.
      ``everyone``  -- every address this artist has in connection with
                       this showcase: the whole email list plus anyone
                       who replied, including a no.

    Returned WHOLE, suppressed people included and flagged, never
    silently dropped -- the owner's rule from the ask dialog (2026-11-23):
    *"Show the non-matching acts, greyed and unticked, with the reason...
    That way 'everyone is here' is literally true, and you learn why
    someone can't be asked rather than wondering where they went."*
    Callers mail ``[p for p in ... if not p["blocked"]]``.

    **The suppression check is the bug fix.** This path used to read
    `showcase_rsvps` alone, and the unsubscribe flag lives on
    `artist_contacts`, so somebody who said yes and then used the
    unsubscribe link still got this email -- after a page that told them
    *"You won't hear from this artist again."*

    Built as a UNION rather than from `artist_contacts` alone, because an
    RSVP with no contact row exists in the data (one, from before
    `upsert_from_rsvp` was wired in). Reading contacts only would have
    quietly shrunk the audience this already had.
    """
    audience = audience if audience in ANNOUNCE_AUDIENCES else "replied"
    from backend.services import artist_contacts as _ac

    people = {}      # normalised email -> row

    def put(email, name, **kw):
        key = _ac.normalise_email(email)
        if not key:
            return None
        row = people.setdefault(key, {
            "email": key, "name": "", "answer": "", "blocked": "",
            "on_list": False})
        if name and not row["name"]:
            row["name"] = str(name).strip()
        row.update(kw)
        return row

    for r in db.execute(
            text("""SELECT email, name FROM artist_contacts
                     WHERE artist_id = :a AND deleted_at IS NULL
                       AND email IS NOT NULL AND email != ''
                     ORDER BY id"""), {"a": artist_id}).mappings():
        put(r["email"], r["name"], on_list=True)

    for r in db.execute(
            text("""SELECT email, name, answer FROM showcase_rsvps
                     WHERE showcase_id = :s
                       AND email IS NOT NULL AND email != ''
                     ORDER BY id"""), {"s": showcase_id}).mappings():
        put(r["email"], r["name"], answer=(r["answer"] or ""))

    # Why each one cannot be mailed, read from the contact row -- the only
    # place an opt-out is recorded.
    for r in db.execute(
            text("""SELECT email, unsubscribed_at, bounced FROM artist_contacts
                     WHERE artist_id = :a"""), {"a": artist_id}).mappings():
        row = people.get(_ac.normalise_email(r["email"]))
        if not row:
            continue
        if r["unsubscribed_at"]:
            row["blocked"] = "unsubscribed"
        elif r["bounced"]:
            row["blocked"] = "bounced"

    out = list(people.values())
    if audience == "replied":
        out = [p for p in out if p["answer"] in ("yes", "maybe")]
    # Answered first, then the rest -- the people who put their hand up
    # are the ones the artist is looking for in this list.
    rank = {"yes": 0, "maybe": 1, "no": 2, "": 3}
    out.sort(key=lambda p: (rank.get(p["answer"], 3),
                            (p["name"] or p["email"]).lower()))
    return out


def announce_mailable(people):
    return [p for p in people if not p["blocked"]]


def check_announce_allowed(db, artist_id, count):
    """Returns a refusal string, or None.

    The per-send and per-day caps, because `everyone` can now mean the
    whole list where this was once bounded by however many people had
    replied. Deliberately NOT `artist_blast.check_allowed`: that one also
    refuses a send within ten minutes of the last, and ten minutes after
    asking the list is exactly when a venue says yes. Throttling the one
    email the artist most needs to send, to prevent a double-send of a
    thing that can only be announced once, is the wrong trade.
    """
    from backend.services import artist_blast as _ab
    if count <= 0:
        return ("Nobody to tell. Everyone who could hear about this has "
                "unsubscribed, or nobody has replied yet.")
    if count > _ab.MAX_PER_SEND:
        return f"That's more than {_ab.MAX_PER_SEND:,} people in one send."
    already = _ab.sent_today(db, artist_id)
    if already + count > _ab.MAX_PER_DAY:
        return (f"You've emailed {already:,} people in the last 24 hours. "
                f"The daily limit is {_ab.MAX_PER_DAY:,}.")
    return None


def announce_venue(db, artist_id, showcase_id, venue_name, message=None,
                   address=None, city=None, state=None,
                   base_url="https://gigsfill.com", sender=None,
                   audience="replied", emails=None):
    """Lock in the room and tell the people the artist chose.

    `audience` is `"replied"` (said yes or maybe -- the default, and what
    this always did) or `"everyone"` (the whole email list plus anyone who
    replied). `emails` narrows that pool to the ones still ticked in the
    dialog; it is INTERSECTED with the resolved pool and never trusted as
    the list itself, or a posted address would borrow the artist's From.

    Whoever has unsubscribed or bounced is dropped on both paths. That is
    a fix, not a refinement: this read `showcase_rsvps` alone and the
    unsubscribe flag lives on `artist_contacts`, so somebody who said yes
    and then used the unsubscribe link still got this email.

    The venue, street, town and state are WRITTEN to the showcase row
    before the emails render, so the details block in the mail and the
    public page can never disagree with each other -- rendering from the
    arguments while the row said something else was the obvious way to
    get that wrong.
    """
    showcase = db.execute(
        text("SELECT * FROM artist_showcases WHERE id = :i AND artist_id = :a"),
        {"i": showcase_id, "a": artist_id}).mappings().first()
    if not showcase:
        raise ValueError("No such showcase")
    venue_name = str(venue_name or "").strip()[:160]
    if not venue_name:
        raise ValueError("Which venue?")
    address = str(address or "").strip()[:300]
    if not address:
        # Mandatory, like the name. "It's at The Mint" is not an answer
        # to "where do I go on Friday", and the people being emailed
        # cannot ask a follow-up question of a send-only mailbox.
        raise ValueError("We need the address so your people know where to go")
    city = str(city or "").strip()[:120]
    state = str(state or "").strip().upper()[:2]

    db.execute(
        text("""UPDATE artist_showcases
                   SET venue_name = :v,
                       venue_address = :addr,
                       city  = COALESCE(NULLIF(:city, ''), city),
                       state = COALESCE(NULLIF(:st, ''), state),
                       status = 'confirmed',
                       confirmed_at = COALESCE(confirmed_at, CURRENT_TIMESTAMP),
                       updated_at = CURRENT_TIMESTAMP
                 WHERE id = :i AND artist_id = :a"""),
        {"v": venue_name, "addr": address, "city": city, "st": state,
         "i": showcase_id, "a": artist_id})
    db.commit()
    showcase = db.execute(
        text("SELECT * FROM artist_showcases WHERE id = :i"),
        {"i": showcase_id}).mappings().first()

    pool = announce_recipients(db, artist_id, showcase_id, audience)
    people = announce_mailable(pool)
    if emails is not None:
        from backend.services import artist_contacts as _ac
        want = {_ac.normalise_email(e) for e in emails if e}
        people = [p for p in people if p["email"] in want]

    refusal = check_announce_allowed(db, artist_id, len(people))
    if refusal:
        raise ValueError(refusal)

    artist_name = db.execute(
        text("SELECT name FROM artists WHERE id = :a"), {"a": artist_id}
    ).scalar() or "The band"

    if not str(message or "").strip():
        message = default_confirmation(dict(showcase), venue_name, address)

    if sender is None:
        from backend.scheduler import send_email as _send, smtp_config_from_settings
        settings = {r[0]: r[1] for r in db.execute(
            text("SELECT setting_key, setting_value FROM platform_settings")
        ).fetchall()}
        cfg = dict(smtp_config_from_settings(settings),
                   from_name=f"{artist_name} (via GigsFill)")
        reply_to = db.execute(
            text("""SELECT u.email FROM artists a JOIN users u ON u.id = a.user_id
                     WHERE a.id = :a"""), {"a": artist_id}).scalar()

        def sender(to_email, subj, body_html):          # noqa: F811
            # "It's confirmed, here is the room" — sent to the people who
            # replied, once a venue says yes.
            return _send(cfg, to_email, subj, body_html, reply_to=reply_to,
                         template_key="showcase_venue_confirmed")

    from backend.routes.showcases import share_url as _share
    _share_url = _share(db, artist_id, showcase["slug"], base_url)
    from backend.services.showcase_rsvp_links import rsvp_token
    subject = f"It's on — {artist_name} at {venue_name}"[:160]
    sent = failed = 0
    for person in people:
        try:
            html = render_confirmation(
                artist_name, dict(showcase), message, _share_url,
                recipient_name=person["name"] or "",
                rsvp_token=rsvp_token(showcase_id, person["email"],
                                      person["name"] or ""))
            if sender(person["email"], subject, html):
                sent += 1
            else:
                failed += 1
        except Exception as e:
            failed += 1
            logger.warning("[VenuePitch] confirmation to %s failed: %s",
                           person["email"], e)

    logger.info("[VenuePitch] showcase %s confirmed at %s — told %d of %d",
                showcase_id, venue_name, sent, len(people))
    return {"venue_name": venue_name, "address": address,
            "city": city or (showcase["city"] or ""),
            "state": state or (showcase["state"] or ""),
            "notified": sent, "failed": failed, "recipients": len(people)}

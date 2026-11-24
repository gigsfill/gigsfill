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


def reply_buttons(reply_url):
    """YES / NO, in an email-client-safe table.

    One <td> per button, with a fixed-width spacer cell between them, for
    the reason `showcase_rsvp_links.answer_buttons` gives: Outlook eats
    the whitespace between inline-blocks and the buttons end up touching.

    Both are plain links to a PAGE. Neither records anything, because a
    link scanner that prefetches a GET would otherwise answer on the
    venue's behalf -- and a decline has a note box to fill in anyway.
    """
    sep = "&" if "?" in str(reply_url or "") else "?"
    cells = []
    for i, (answer, label, color) in enumerate(
            (("yes", "YES &mdash; Let&rsquo;s Book It", "#059669"),
             ("no", "No, Sorry, Not This Time", "#6b7280"))):
        if i:
            cells.append('<td style="width:8px;font-size:0;line-height:0;">&nbsp;</td>')
        cells.append(
            f'<td style="background:{color};border-radius:6px;" align="center">'
            f'<a href="{_esc(reply_url)}{sep}r={answer}" target="_blank" '
            f'style="display:block;padding:13px 16px;color:#ffffff;'
            f'text-decoration:none;font-size:14px;font-weight:600;'
            f"font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Arial,sans-serif;"
            f'white-space:nowrap;">{label}</a></td>')
    return (
        '<table role="presentation" cellspacing="0" cellpadding="0" border="0" '
        'style="margin:0 0 10px 0;"><tbody><tr>' + "".join(cells) +
        '</tr></tbody></table>'
        '<p style="margin:0 0 4px 0;font-size:13px;line-height:1.6;color:#6b7280;">'
        'Either answer goes straight back to the band. Nothing is booked until '
        'you have agreed the details.</p>')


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
<span style="display:block;margin-top:6px;font-size:13px;color:#6b21a8;">These are replies, not ticket sales &mdash; people telling us they intend to come.</span>
</td></tr></tbody></table>
{reply_buttons(reply_url)}
<p style="margin:22px 0 0 0;font-size:14px;line-height:1.7;color:#4b5563;">
Thanks,<br>{_signature(artist_name, contact)}</p>
</td></tr>
<tr><td style="padding:18px 36px 22px 36px;background:#f8f9fa;border-top:1px solid #eee;">
<p style="margin:0 0 6px 0;color:#6b7280;font-size:12px;line-height:1.6;text-align:center;">
Reply to this email to reach {_esc(artist_name)} directly.</p>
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
# Telling the artist what the room said
# ──────────────────────────────────────────────────────────────────────

def _artist_user(db, artist_id):
    return db.execute(text("""
        SELECT u.id, u.email FROM artists a JOIN users u ON u.id = a.user_id
         WHERE a.id = :a"""), {"a": artist_id}).mappings().first()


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
        "showcases_url": "https://gigsfill.com/app/artist-showcases.html",
    }
    out.update(_gp.artist_lineup_vars(db, pitch["artist_id"]))
    return out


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

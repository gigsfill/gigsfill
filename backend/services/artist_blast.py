"""Sending an artist's own list the "are you coming?" email.

The artist writes a line or two, presses send, and everyone on their list
gets a branded email with the date, the town and one link to the RSVP
page. The replies come back as showcase RSVPs, so the headcount they take
to a venue builds itself.

THE RISK, STATED PLAINLY
    This mail leaves GigsFill's domain. That is the same domain that
    carries contracts, verification links and payout notices, and its
    reputation is a shared resource the whole platform depends on. The
    people receiving it never signed up with GigsFill and will not
    recognize the sender, so a list of strangers would earn spam
    complaints against everyone.

    Hence, in order of importance:
      * Every email carries a working one-click unsubscribe, signed so it
        cannot be used to unsubscribe somebody else out of spite.
      * An unsubscribe is permanent and survives the artist re-importing
        the same list.
      * There is a daily cap per artist and a cap per send.
      * The From is the platform address with the ARTIST's name in front
        of it, and the reply goes to the artist. Someone who gets this
        should know in the first glance who it is from.
      * A send past ALERT_OVER raises an operator alert naming the
        artist and the count.

    None of this makes a bought list safe. It makes an honest list
    deliverable and a dishonest one visible.
"""
import json
import logging
from datetime import timedelta

from datetime import datetime

from backend.utils import utcnow_naive

_strptime = datetime.strptime

from itsdangerous import BadSignature, URLSafeTimedSerializer
from sqlalchemy import text

from backend.services import artist_contacts as contacts
from backend.services.showcase_rsvp_links import rsvp_token as _rsvp_token

logger = logging.getLogger("gigsfill.artist_blast")

# A local act's list. Both are generous for the real case and small
# enough that a bought list hits them immediately.
MAX_PER_SEND = 1000
MAX_PER_DAY = 2000
MIN_MINUTES_BETWEEN = 10

# A send this big gets an admin alert. Not a block: a genuinely popular
# act has a list this size and should not be stopped. But it is far past
# what a local band pastes from their phone, so it is worth an operator
# glancing at it. This replaced a "these are my own contacts" checkbox,
# which asked an honest artist to click something and asked a dishonest
# one nothing at all.
ALERT_OVER = 200

UNSUB_SALT = "artist-contact-unsubscribe"


def _serializer():
    from backend.routes.auth import _SECRET_KEY
    return URLSafeTimedSerializer(_SECRET_KEY, salt=UNSUB_SALT)


def unsubscribe_token(artist_id, email):
    return _serializer().dumps({"a": int(artist_id),
                                "e": contacts.normalise_email(email)})


def read_unsubscribe_token(token):
    """Returns (artist_id, email) or (None, None).

    No max_age: an unsubscribe link has to work whenever someone finds the
    email, including two years later. An expired opt-out link is a
    complaint instead of an opt-out.
    """
    try:
        data = _serializer().loads(token)
        return int(data["a"]), contacts.normalise_email(data["e"])
    except (BadSignature, KeyError, TypeError, ValueError):
        return None, None


def unsubscribe_url(artist_id, email, base="https://gigsfill.com"):
    return f"{base}/api/public/showcase-unsubscribe?t={unsubscribe_token(artist_id, email)}"


# ──────────────────────────────────────────────────────────────────────
# Limits
# ──────────────────────────────────────────────────────────────────────

def sent_today(db, artist_id):
    return int(db.execute(
        text("""SELECT COALESCE(SUM(sent_count), 0) FROM artist_blasts
                 WHERE artist_id = :a AND created_at >= :since"""),
        {"a": artist_id,
         "since": (utcnow_naive() - timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")}
    ).scalar() or 0)


def last_blast_at(db, artist_id):
    return db.execute(
        text("SELECT MAX(created_at) FROM artist_blasts WHERE artist_id = :a"),
        {"a": artist_id}).scalar()


# The one thing in the way that the artist can clear without leaving the
# dialog: there is a paste box in there. Named, rather than re-decided in
# the preview endpoint, so that "is this block fixable from here?" is
# answered by comparing the string to itself and cannot drift from the
# branch that produced it.
EMPTY_LIST = ("Nobody to send to. Add contacts, or everyone on your list "
              "has unsubscribed.")


def check_allowed(db, artist_id, recipient_count):
    """Returns an error string, or None when the send may go ahead."""
    if recipient_count <= 0:
        return EMPTY_LIST
    if recipient_count > MAX_PER_SEND:
        return f"That's more than {MAX_PER_SEND:,} people in one send."
    already = sent_today(db, artist_id)
    if already + recipient_count > MAX_PER_DAY:
        return (f"You've emailed {already:,} people in the last 24 hours. "
                f"The daily limit is {MAX_PER_DAY:,}.")
    last = last_blast_at(db, artist_id)
    if last:
        try:
            when = _strptime(str(last)[:19], "%Y-%m-%d %H:%M:%S")
            if utcnow_naive() - when < timedelta(minutes=MIN_MINUTES_BETWEEN):
                return (f"You sent one a moment ago. Give it "
                        f"{MIN_MINUTES_BETWEEN} minutes — a double send is "
                        f"the fastest way to get marked as spam.")
        except ValueError:
            pass
    return None


# ──────────────────────────────────────────────────────────────────────
# The email
# ──────────────────────────────────────────────────────────────────────

def _esc(s):
    return (str(s if s is not None else "")
            .replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def _pretty_date(iso):
    if not iso:
        return ""
    try:
        return _strptime(str(iso)[:10], "%Y-%m-%d").strftime("%A, %B %-d, %Y")
    except ValueError:
        return str(iso)


def default_subject(artist_name):
    """What goes out when the artist does not type one.

    The band's name first: it is the only word in the inbox list the
    recipient recognizes. The question last, so it is what survives being
    truncated on a phone.
    """
    return f"{artist_name} New Gig - Can You Make It?"


def render_blast(artist_name, showcase, message, rsvp_url, unsub_url,
                 recipient_name="", rsvp_token=None):
    """One email. Deliberately plain: a wall of design reads as marketing,
    and this is supposed to read as the band asking."""
    when = (_pretty_date(showcase.get("target_date"))
            or showcase.get("window_text") or "")
    where = ", ".join(x for x in (showcase.get("city"), showcase.get("state")) if x)
    venue = showcase.get("venue_name")
    greeting = f"Hi {_esc(recipient_name.split()[0])}," if recipient_name else "Hi,"

    body_lines = "".join(
        f'<p style="margin:0 0 14px 0;font-size:15px;line-height:1.65;color:#374151;">{_esc(p)}</p>'
        for p in str(message or "").strip().split("\n") if p.strip())

    # Three one-tap buttons when we know who we are writing to, and the
    # old single link when we do not (a preview, or a caller without a
    # token). See services/showcase_rsvp_links.py for why a click lands on
    # the page instead of recording the answer by itself.
    if rsvp_token:
        from backend.services.showcase_rsvp_links import answer_buttons
        answer_block = answer_buttons(
            rsvp_url, rsvp_token,
            intro="Can you make it? Nothing to pay, and no account needed.")
    else:
        answer_block = (
            '<p style="margin:0 0 18px 0;font-size:15px;line-height:1.65;'
            'color:#374151;">Let us know if you can make it &mdash; it takes '
            'one tap, there&#39;s nothing to pay and you don&#39;t need an '
            'account.</p>\n'
            f'<a href="{_esc(rsvp_url)}" target="_blank" '
            'style="display:inline-block;background:#8b5cf6;color:#ffffff;'
            'padding:13px 28px;border-radius:6px;text-decoration:none;'
            'font-size:15px;font-weight:600;">Yes, no or maybe &rarr;</a>')

    detail = []
    if when:
        detail.append(f"<strong>{_esc(when)}</strong>")
    if where:
        detail.append(_esc(where))
    if venue:
        detail.append(_esc(venue))

    return f"""<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color:#f8f9fa;">
<tbody><tr><td style="padding:36px 18px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width:540px;margin:0 auto;background:#ffffff;border-radius:8px;box-shadow:0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr><td style="padding:30px 36px 22px 36px;">
<p style="margin:0 0 16px 0;font-size:15px;line-height:1.65;color:#374151;">{greeting}</p>
{body_lines}
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background:#f8f9fa;border-radius:6px;margin:4px 0 22px 0;">
<tbody><tr><td style="padding:14px 18px;font-size:15px;line-height:1.8;color:#111827;">
{"<br>".join(detail) if detail else "Details to come"}
</td></tr></tbody></table>
{answer_block}
<p style="margin:20px 0 0 0;font-size:13px;line-height:1.6;color:#6b7280;">
&mdash; {_esc(artist_name)}</p>
</td></tr>
<tr><td style="padding:18px 36px 22px 36px;background:#f8f9fa;border-top:1px solid #eee;">
<p style="margin:0 0 6px 0;color:#6b7280;font-size:12px;line-height:1.6;text-align:center;">
You&#39;re getting this because {_esc(artist_name)} has you on their list.
<a href="{_esc(unsub_url)}" style="color:#6b7280;">Unsubscribe</a> and they won&#39;t email you again.</p>
<p style="margin:0;color:#9ca3af;font-size:11px;text-align:center;">
Sent with <a href="https://gigsfill.com" style="color:#9ca3af;text-decoration:none;">GigsFill</a>
on behalf of {_esc(artist_name)}.</p>
</td></tr>
</tbody></table>
</td></tr></tbody></table>"""


# ──────────────────────────────────────────────────────────────────────
# Sending
# ──────────────────────────────────────────────────────────────────────

def _alert_admin_large_send(db, artist_id, artist_name, n, subject, blast_id):
    """Tell the operator, don't stop the artist.

    Best-effort and wrapped: a failed alert must never cost an artist
    their send.
    """
    try:
        from backend.services.system_alerts import record_alert, SEVERITY_WARNING
        total = sent_today(db, artist_id)
        record_alert(
            db.connection().connection,
            alert_type="artist_blast_large",
            severity=SEVERITY_WARNING,
            message=(f"{artist_name} (artist {artist_id}) is emailing {n:,} "
                     f"people in one send"),
            details=(f"blast #{blast_id}, subject: {subject!r}. "
                     f"{total:,} already sent by this artist in the last 24h. "
                     f"Mail leaves GigsFill's domain, so a bought list here "
                     f"costs the whole platform its deliverability."),
        )
        logger.warning("[ArtistBlast] LARGE SEND: artist %s -> %d recipients",
                       artist_id, n)
    except Exception as e:
        logger.warning("[ArtistBlast] large-send alert failed: %s", e)


def send_blast(db, artist_id, showcase_id, message, subject=None,
               base_url="https://gigsfill.com", sender=None, contact_ids=None):
    """Send one showcase's ask to the artist's mailable contacts.

    `contact_ids` narrows it to a chosen few. The chosen set is always
    INTERSECTED with the mailable list rather than used in its place: an
    id that has since unsubscribed or bounced must not be mailable again
    by being named explicitly, and an id belonging to another artist must
    not resolve at all.

    `sender` is injected by the tests so nothing can reach a real mailbox.
    Returns a summary; raises ValueError with a human sentence when a
    limit or a precondition says no.
    """
    showcase = db.execute(
        text("SELECT * FROM artist_showcases WHERE id = :i AND artist_id = :a"),
        {"i": showcase_id, "a": artist_id}).mappings().first()
    if not showcase:
        raise ValueError("No such showcase")
    if showcase["status"] in ("cancelled", "past"):
        raise ValueError("That show isn't taking replies any more")
    if not str(message or "").strip():
        raise ValueError("Write a line or two first — an empty email from a "
                         "band nobody is expecting reads as spam")

    people = contacts.mailable_contacts(db, artist_id)
    if contact_ids is not None:
        wanted = {int(c) for c in contact_ids if str(c).strip().isdigit()}
        people = [p for p in people if p["id"] in wanted]
    problem = check_allowed(db, artist_id, len(people))
    if problem:
        raise ValueError(problem)

    artist_name = db.execute(
        text("SELECT name FROM artists WHERE id = :a"), {"a": artist_id}
    ).scalar() or "Your band"

    if sender is None:
        from backend.scheduler import send_email as _send, smtp_config_from_settings
        settings = {r[0]: r[1] for r in db.execute(
            text("SELECT setting_key, setting_value FROM platform_settings")
        ).fetchall()}
        cfg = smtp_config_from_settings(settings)
        # The From carries the ARTIST's name over the platform address.
        # Someone on a local band's list has never heard of GigsFill, and a
        # bare platform From is the difference between "oh, the band" and
        # "who is this".
        cfg = dict(cfg, from_name=f"{artist_name} (via GigsFill)")
        reply_to = db.execute(
            text("""SELECT u.email FROM artists a JOIN users u ON u.id = a.user_id
                     WHERE a.id = :a"""), {"a": artist_id}).scalar()

        def sender(to_email, subj, html):          # noqa: F811
            # Labelled so these are findable in the admin Email Log. Blast
            # deliverability is the part of this feature most worth
            # watching, and "which of these went out, to whom, and did any
            # fail" is the question — unlabelled they are indistinguishable
            # from every other hand-built message.
            return _send(cfg, to_email, subj, html, reply_to=reply_to,
                         template_key="artist_showcase_blast")

    # The link with the band's name on it, falling back to /s/.
    from backend.routes.showcases import share_url as _share
    rsvp_url = _share(db, artist_id, showcase["slug"], base_url)
    subject = (str(subject or "").strip()
               or default_subject(artist_name))[:160]

    # WHO was picked, so the next send can offer the same people back
    # rather than making the artist tick fourteen boxes again. NULL, not
    # an array of everyone: a list that has grown since must come back as
    # "everyone" and not as yesterday's everyone.
    picked = (json.dumps(sorted(p["id"] for p in people))
              if contact_ids is not None else None)
    row = db.execute(
        text("""INSERT INTO artist_blasts
                   (artist_id, showcase_id, subject, body, recipient_count,
                    recipient_ids)
                VALUES (:a, :s, :subj, :body, :n, :ids)"""),
        {"a": artist_id, "s": showcase_id, "subj": subject,
         "body": str(message)[:4000], "n": len(people), "ids": picked})
    db.commit()
    blast_id = db.execute(
        text("SELECT id FROM artist_blasts WHERE artist_id = :a "
             "ORDER BY id DESC LIMIT 1"), {"a": artist_id}).scalar()

    if len(people) >= ALERT_OVER:
        _alert_admin_large_send(db, artist_id, artist_name, len(people),
                                subject, blast_id)

    sent = failed = 0
    for person in people:
        try:
            html = render_blast(
                artist_name, dict(showcase), message, rsvp_url,
                unsubscribe_url(artist_id, person["email"], base_url),
                recipient_name=person.get("name") or "",
                rsvp_token=_rsvp_token(showcase_id, person["email"],
                                       person.get("name") or ""))
            if sender(person["email"], subject, html):
                sent += 1
                db.execute(
                    text("UPDATE artist_contacts SET last_emailed_at = CURRENT_TIMESTAMP "
                         "WHERE id = :i"), {"i": person["id"]})
            else:
                failed += 1
        except Exception as e:
            failed += 1
            logger.warning("[ArtistBlast] artist %s -> %s failed: %s",
                           artist_id, person["email"], e)

    db.execute(
        text("UPDATE artist_blasts SET sent_count = :s, failed_count = :f, "
             "sent_at = CURRENT_TIMESTAMP WHERE id = :i"),
        {"s": sent, "f": failed, "i": blast_id})
    db.commit()

    logger.info("[ArtistBlast] artist %s showcase %s: %d sent, %d failed",
                artist_id, showcase_id, sent, failed)
    return {"blast_id": blast_id, "recipients": len(people),
            "sent": sent, "failed": failed, "subject": subject,
            "rsvp_url": rsvp_url}

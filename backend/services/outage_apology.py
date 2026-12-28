"""Who is owed an apology for the 2026-10-14 mail outage, and the sender.

The outage (changelog 2026-10-14f) dropped four signup verification
emails to real people. That entry fixed the CAUSE and never remediated
the victims: nobody re-sent, and two of the four were still unverified
two and a half months later -- one of them having reset their password
and logged in since, without ever being told why their account was
half-finished.

**This module exists because the audience rule has to live in CODE.** It
was first applied from a shell, which is fine for one send and useless
afterwards: the rule is subtle, it is the whole of what makes the email
honest, and `tests/test_every_template_has_a_sender.py` is right that a
template in the admin dropdown with no sender anywhere is a loose end.

**The rule, and why it is narrower than the incident.** A recipient must
be BOTH inside the outage window AND still unverified:

  * Two of the four named in that changelog entry have since verified on
    their own. Telling them "we never sent it" would be the
    accurate-sounding sentence saying the opposite of the truth, which is
    this repo's recurring failure shape.
  * One other account is unverified and is NOT a victim: it was created
    three days BEFORE the outage began, when mail was healthy, so the
    welcome email almost certainly arrived and was not acted on. "We
    never sent it" would be a guess dressed as a fact. That person wants
    the ordinary `email_verification` re-send, which is a different
    message, and the owner's call on 2026-12-27 was to leave them alone.

So the window is the discriminator, and it is applied at SEND time
against the live rows rather than trusted from a list written earlier --
a list and a database drift between writing an email and sending it.

**Nothing calls `send()` automatically, and nothing should.** This is a
one-off apology for a closed incident. A scheduler job that mails an
apology on a timer is how one person receives it four times, and it would
reach the people the rule above deliberately excludes.
`tests/test_the_apology_names_the_right_people.py` fails if any scheduler
or route wires it up.
"""

import datetime
import logging

from sqlalchemy import text

logger = logging.getLogger("gigsfill.outage_apology")

TEMPLATE_KEY = "account_verification_missed"

#: The 40-hour window from changelog 2026-10-14f. `created_at` is naive
#: UTC on `users`, which is what these bounds are.
OUTAGE_START = "2026-10-13 02:15:17"
OUTAGE_END = "2026-10-14 17:49:00"


def recipients(db):
    """Rows for everyone still owed the apology. Empty once they verify.

    Returns mappings with `id`, `email`, `first_name`, `last_name`,
    `created_at`.
    """
    return db.execute(text("""
        SELECT id, email, first_name, last_name, created_at
          FROM users
         WHERE COALESCE(email_verified, 0) = 0
           AND created_at BETWEEN :lo AND :hi
         ORDER BY id"""),
        {"lo": OUTAGE_START, "hi": OUTAGE_END}).mappings().all()


def variables_for(db, row, site_url=None):
    """The template's four variables for one recipient.

    The verify token is minted HERE rather than reused, because the link
    lasts `VERIFY_TOKEN_MAX_AGE` from the moment it is signed; a token
    carried over from the original October send would have expired twice
    over. `link_window` comes from the derived constant so the sentence
    cannot disagree with the expiry it describes.
    """
    from backend.routes.auth import (_verify_serializer, _get_base_url,
                                     VERIFY_TOKEN_MAX_AGE_HUMAN)
    base = site_url or _get_base_url(db)
    token = _verify_serializer.dumps({"uid": row["id"], "email": row["email"]})
    name = f"{row['first_name'] or ''} {row['last_name'] or ''}".strip() or "there"
    try:
        signed = datetime.datetime.fromisoformat(
            row["created_at"]).strftime("%B %-d, %Y")
    except Exception:
        signed = str(row["created_at"])[:10]
    return {
        "user_name": name,
        "signup_date": signed,
        "verify_url": f"{base}/api/verify-email?token={token}",
        "link_window": VERIFY_TOKEN_MAX_AGE_HUMAN,
    }


def send(db, dry_run=True, site_url=None):
    """Send the apology. **`dry_run=True` by default, deliberately.**

    A function that mails real people on its default arguments is one
    tab-completion away from mailing them by accident, and this one is
    invoked by hand from a shell -- the only way it is ever invoked.
    Returns the list of `(user_id, sent)` it acted on, so a dry run shows
    exactly who would receive it.
    """
    from backend.services.gig_hold import _render
    from backend.db import get_db_connection
    from backend.scheduler import get_smtp_settings, send_email

    people = recipients(db)
    row = db.execute(text(
        "SELECT subject, body FROM email_templates WHERE template_key = :k"),
        {"k": TEMPLATE_KEY}).mappings().first()
    if not row:
        logger.error("template %s is missing; nothing sent", TEMPLATE_KEY)
        return []

    out = []
    smtp = None
    if not dry_run:
        conn = get_db_connection()
        try:
            smtp = get_smtp_settings(conn.cursor())
        finally:
            conn.close()

    for p in people:
        v = variables_for(db, p, site_url=site_url)
        subject = _render(row["subject"], v)
        body = _render(row["body"], v)
        if dry_run:
            logger.info("[APOLOGY] would send to user %s (%s)",
                        p["id"], subject)
            out.append((p["id"], None))
            continue
        ok = send_email(smtp, p["email"], subject, body,
                        template_key=TEMPLATE_KEY)
        logger.info("[APOLOGY] user %s sent=%s", p["id"], ok)
        out.append((p["id"], bool(ok)))
    return out

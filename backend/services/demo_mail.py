"""Where mail for a demo venue actually goes.

2026-11-12. Every venue on the platform is a demo (`venues.is_test = 1`,
set from Admin → Directory, where the column reads **Test?**), while 18
of 26 artists are real musicians who signed up. So any outreach a demo
venue generates is aimed at real people, about gigs that do not exist.

The first fix filtered the recipient query down to `is_test` artists. It
was safe and it was useless: the eight demo artists are display-only
records — `(Fake Artist)` in the name, `user_id` NULL, no account, no
address — so a demo venue reached **nobody**, the dialog read "0
artists", and the feature could not be shown or filmed.

The owner's rule is better, and it is the one here:

    "Making a Demo setting in the admin Directory/Venues page, so admin
     can turn a new venue into a demo venue if wants to? Then, only admin
     user gets emails from these sites? this makes the most sense"

So recipient resolution stays **honest** — the venue sees the real two
artists within twenty miles, the counts mean something, the list is worth
reviewing — and **delivery** is redirected to the platform admin, with
the intended recipient named in the subject. Nothing reaches a real
artist, and the owner can read exactly what would have gone out.

This is the transport-interception rule the owner has asked for before,
made a property of the venue rather than of a test run.
"""
import logging

from sqlalchemy import text

logger = logging.getLogger("gigsfill.demo_mail")


def is_demo_venue(db, venue_id) -> bool:
    if not venue_id:
        return False
    row = db.execute(text("SELECT COALESCE(is_test, 0) AS t FROM venues WHERE id = :v"),
                     {"v": int(venue_id)}).mappings().first()
    return bool(row and row["t"])


def admin_address(db):
    """The platform admin's address, or None.

    `is_admin` is TEXT ('true'/'false') in this schema, never boolean —
    `WHERE is_admin` would match the literal string 'false'.
    """
    row = db.execute(text(
        "SELECT email FROM users "
        " WHERE LOWER(CAST(is_admin AS TEXT)) IN ('true', '1') "
        "   AND email IS NOT NULL AND email <> '' "
        " ORDER BY id LIMIT 1")).mappings().first()
    return row["email"] if row else None


def redirect_for_venue(db, venue_id):
    """Where this venue's artist-facing mail should actually be delivered.

    None means "send normally". A string means "send everything here
    instead". A demo venue with NO admin address returns the sentinel
    False, which callers must treat as "send nothing at all" — failing
    closed, because the alternative is mailing real musicians about a
    gig that does not exist.
    """
    if not is_demo_venue(db, venue_id):
        return None
    addr = admin_address(db)
    if not addr:
        logger.error("venue %s is a demo and there is no admin address to "
                     "redirect its mail to — sending nothing", venue_id)
        return False
    return addr


def label(name, email):
    """Subject prefix naming who the message was really for."""
    who = (name or "").strip() or "artist"
    addr = (email or "").strip()
    return f"[DEMO → {who}{' <' + addr + '>' if addr else ''}] "


# ── mail addressed TO a demo account ──────────────────────────────────────
#
# 2026-11-13. The redirect above covers mail a demo venue sends to
# artists. It does not cover mail sent TO the demo account itself, and the
# day-of payment reminder is exactly that: it mails the venue. Both demo
# venues are on `@demo.gigsfill.com`, a domain with no DNS record at all,
# so two reminders went out at 09:01 and both came back
#
#     550 - 5.4.4 DNS error:NXDOMAIN. Domain not found : demo.gigsfill.com
#
# Bounces are not free -- a stream of NXDOMAIN rejections from one sender
# is what a reputation score is built out of -- and the address will never
# work, so retrying is pointless.
#
# The rule stays the one the owner set: a demo account's mail goes to the
# admin. Applied at the transport, so it covers every path rather than the
# one that happened to surface it.

DEFAULT_DEMO_DOMAINS = "demo.gigsfill.com"
_CACHE_TTL = 60.0
_cache = {"at": 0.0, "domains": None, "admin": None}


def demo_domains(db):
    """Domains whose mail can never be delivered, as a set.

    A platform setting rather than a constant, so another placeholder
    domain can be added without a deploy; `demo.gigsfill.com` is the
    default because it is the one in use and it has no DNS record.
    """
    raw = None
    try:
        raw = db.execute(text(
            "SELECT setting_value FROM platform_settings "
            " WHERE setting_key = 'demo_email_domains'")).scalar()
    except Exception:
        pass
    raw = (raw or DEFAULT_DEMO_DOMAINS)
    return {d.strip().lower().lstrip("@") for d in raw.split(",") if d.strip()}


def _refresh(db):
    import time
    now = time.monotonic()
    if _cache["domains"] is None or now - _cache["at"] > _CACHE_TTL:
        _cache["domains"] = demo_domains(db)
        _cache["admin"] = admin_address(db)
        _cache["at"] = now
    return _cache["domains"], _cache["admin"]


def is_demo_address(email, domains):
    addr = (email or "").strip().lower()
    if "@" not in addr:
        return False
    # Take the domain out of "Name <a@b>" as well as a bare address.
    dom = addr.rsplit("@", 1)[1].strip(" >")
    return dom in domains


def redirect_for_address(email):
    """Where mail for this recipient should actually go, or None.

    Cached for a minute: this is consulted once per outbound message, and
    the answer changes about once a year.
    """
    try:
        from backend.db import SessionLocal
        db = SessionLocal()
        try:
            domains, admin = _refresh(db)
        finally:
            db.close()
        if not is_demo_address(email, domains):
            return None
        if not admin:
            logger.error("mail addressed to demo account %s and no admin "
                         "address to send it to", email)
            return False
        return admin
    except Exception as err:
        # Never block a send on this check.
        logger.warning("demo-address check failed for %s: %s", email, err)
        return None


def reset_cache():
    _cache["domains"] = None
    _cache["at"] = 0.0

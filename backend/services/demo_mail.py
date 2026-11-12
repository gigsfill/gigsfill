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

"""An artist's own mailing list: parsing a pasted blob, and storing it.

An artist arrives with their people already somewhere — a phone's contacts
app, a Mailchimp export, a column in a spreadsheet, the "To:" line of an
old email. The one thing they will reliably do is select it and paste it.
So the import takes a blob of text and gets on with it, rather than asking
anyone to produce a CSV with the right headers.

WHOSE LIST THIS IS
    The contacts belong to the artist, not to GigsFill. They are never
    merged into any platform list, never mailed by any scheduler, and never
    visible to another artist or to a venue. The only thing that sends to
    them is that artist pressing send. Treat `artist_id` as a hard wall on
    every query in this module.

THE RISK THIS MODULE CARRIES
    Mail to these addresses leaves GigsFill's domain — the same domain that
    carries contracts and payout notices. People on this list never signed
    up with GigsFill and will not recognize the sender, so a pasted list of
    strangers would earn spam complaints against the whole platform. Hence:
    every contact can unsubscribe, every unsubscribe is permanent, a bounce
    retires an address, and the import refuses sizes no local act plausibly
    has. See `services/artist_blast.py` for the sending side.
"""
import logging
import re
import unicodedata

from sqlalchemy import text

logger = logging.getLogger("gigsfill.artist_contacts")

# No local act is pasting more than this from their own phone. The cap is
# not a performance limit -- it is the line between "my people" and a list
# someone bought, and it is deliberately low enough to be annoying to
# anyone doing the latter.
MAX_IMPORT = 2000

# RFC 5322 in full is not worth it here; this is the shape every real
# address takes, and the mail server is the actual judge.
_EMAIL = re.compile(r"[A-Za-z0-9._%+\-']+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,24}")

# "Jo Blog <jo@x.com>", "Jo Blog, jo@x.com", "jo@x.com (Jo Blog)" and the
# bare address all have to work, because all four turn up in one paste.
_ANGLE = re.compile(r"^\s*(?P<name>[^<]*?)\s*<\s*(?P<email>[^>]+?)\s*>\s*$")
_PARENS = re.compile(r"^\s*(?P<email>\S+@\S+?)\s*[(\[]\s*(?P<name>[^)\]]+?)\s*[)\]]\s*$")

# Within one entry a tab or a comma separates FIELDS (a spreadsheet row);
# between entries it is a newline, a semicolon, or a comma at the TOP
# level. Tab is never an entry separator: "Jo Blog<TAB>jo@x.com" is one
# contact, and splitting on it turns a named contact into one nameless
# address plus one junk line.
_LINES = re.compile(r"[\n\r]+")

# Plainly not a name, once the address has been taken out.
_PHONEISH = re.compile(r"^[\s()+\-.\d]+$")

_HEADER_WORDS = {"name", "email", "e-mail", "phone", "first", "last",
                 "first name", "last name", "full name", "mobile", "cell"}


def normalise_email(raw):
    """Lowercase, trimmed, with the stray punctuation a paste carries.

    Deliberately does NOT strip +tags or gmail dots: two addresses that
    deliver to the same inbox are still two things the person typed, and
    silently merging them loses a contact the artist meant to keep.
    """
    if not raw:
        return ""
    s = unicodedata.normalize("NFKC", str(raw)).strip()
    s = s.strip("​﻿")                 # zero-width junk from Docs
    s = s.strip(" \t\"'<>,.;:()[]")
    s = s.replace("mailto:", "", 1) if s.lower().startswith("mailto:") else s
    return s.lower()


def clean_name(raw):
    if not raw:
        return ""
    s = unicodedata.normalize("NFKC", str(raw)).strip()
    s = s.strip(" \t\"'<>,;:")
    # "Blog, Jo" -> "Jo Blog", but only for the shape a person's name
    # actually takes: one comma, two single words, no digits, no full
    # stop. "Acme, Inc." keeps its comma (the stop) and so does
    # "Suite 2, 14 High St" (the digits). Getting this wrong RENAMES a
    # real contact, which is worse than leaving a surname first.
    if (s.count(",") == 1 and "." not in s
            and not any(c.isdigit() for c in s)):
        last, first = (p.strip() for p in s.split(","))
        if last and first and " " not in first and " " not in last:
            s = f"{first} {last}"
    return re.sub(r"\s+", " ", s)[:120]


def _split_entries(line):
    """Split one line into entries on TOP-LEVEL commas and semicolons.

    A comma inside "Blog, Jo" or inside <...> is not a separator, so this
    tracks quotes and angle brackets rather than calling str.split. That
    distinction is the whole difficulty of a pasted To: line.
    """
    out, buf, quote, angle = [], [], False, 0
    for ch in line:
        if ch in '"\u201c\u201d':
            quote = not quote
            continue
        if ch == "<":
            angle += 1
        elif ch == ">":
            angle = max(0, angle - 1)
        if ch in ",;" and not quote and angle == 0:
            out.append("".join(buf))
            buf = []
            continue
        buf.append(ch)
    out.append("".join(buf))
    return [p.strip() for p in out if p.strip()]


def _entries(blob):
    """One string per contact.

    A line holding several addresses is split; a line holding one is left
    WHOLE, so its other comma- or tab-separated fields stay available as a
    possible name.
    """
    for line in _LINES.split(str(blob or "")):
        line = line.strip()
        if not line:
            continue
        if len(_EMAIL.findall(line)) > 1 or ";" in line:
            for part in _split_entries(line):
                yield part
        else:
            yield line


def _name_from_fields(entry, email_text):
    """The best candidate for a name in what is left of a row.

    The first field that has letters and is not the address, a phone
    number or a header word -- which is how "Jo Blog,jo@x.com,555-1234"
    and the header row "Name,Email,Phone" both come out right.
    """
    rest = entry.replace(email_text, " ")
    fields = [f.strip() for f in re.split(r"[\t,]", rest) if f.strip()]
    for f in fields:
        if _PHONEISH.match(f):
            continue
        if f.strip('"\u201c\u201d ').lower() in _HEADER_WORDS:
            continue
        if any(c.isalpha() for c in f):
            return clean_name(f)
    return clean_name(rest) if any(c.isalpha() for c in rest) else ""


def parse_contacts(blob):
    """Pull (name, email) pairs out of pasted text.

    Returns {"contacts": [...], "skipped": [...], "duplicates": n}. Nothing
    raises: a paste is a human action and the answer to a malformed line is
    to report it, not to reject the other 300 good ones.
    """
    seen, contacts, skipped = set(), [], []
    for entry in _entries(blob):
        name, email = "", ""

        m = _ANGLE.match(entry) or _PARENS.match(entry)
        if m:
            name, email = clean_name(m.group("name")), normalise_email(m.group("email"))
        else:
            found = _EMAIL.findall(entry)
            if found:
                email = normalise_email(found[0])
                name = _name_from_fields(entry, found[0])

        if not email or not _EMAIL.fullmatch(email):
            if entry.strip():
                skipped.append(entry.strip()[:120])
            continue
        if email in seen:
            continue
        seen.add(email)
        contacts.append({"name": name, "email": email})

    return {
        "contacts": contacts,
        "skipped": skipped,
        # What the artist pasted minus what we kept, so "412 pasted, 389
        # added" is explainable rather than mysterious.
        "duplicates": max(0, len(list(_entries(blob))) - len(contacts) - len(skipped)),
    }


# ──────────────────────────────────────────────────────────────────────
# Storage
# ──────────────────────────────────────────────────────────────────────

def import_contacts(db, artist_id, blob, source="paste"):
    """Parse and store, returning what happened in the artist's terms."""
    parsed = parse_contacts(blob)
    rows = parsed["contacts"][:MAX_IMPORT]
    over = max(0, len(parsed["contacts"]) - MAX_IMPORT)

    added = updated = restored = 0
    for row in rows:
        # No deleted_at filter: the row still occupies the unique index on
        # (artist_id, email), so a soft-deleted contact HAS to be found
        # here or the insert below hits a constraint error.
        existing = db.execute(
            text("SELECT id, name, unsubscribed_at, deleted_at "
                 "FROM artist_contacts WHERE artist_id = :a AND email = :e"),
            {"a": artist_id, "e": row["email"]},
        ).mappings().first()

        if existing:
            # Re-importing must never resurrect an UNSUBSCRIBE. Someone who
            # opted out stays out even if the artist pastes the old list
            # again, which they will. That is the recipient's decision.
            #
            # A DELETE is the artist's own tidying, and pasting the address
            # back is them undoing it. Before this, the row was found,
            # skipped, and stayed invisible -- the artist got "0 added, 0
            # updated" and no way to work out where their contact went.
            if existing["deleted_at"]:
                db.execute(
                    text("UPDATE artist_contacts SET deleted_at = NULL, "
                         "updated_at = CURRENT_TIMESTAMP WHERE id = :i"),
                    {"i": existing["id"]})
                restored += 1
            if row["name"] and not existing["name"]:
                db.execute(
                    text("UPDATE artist_contacts SET name = :n, updated_at = CURRENT_TIMESTAMP "
                         "WHERE id = :i"),
                    {"n": row["name"], "i": existing["id"]})
                updated += 1
            continue

        db.execute(
            text("""INSERT INTO artist_contacts (artist_id, email, name, source)
                    VALUES (:a, :e, :n, :s)"""),
            {"a": artist_id, "e": row["email"], "n": row["name"], "s": source})
        added += 1

    db.commit()
    logger.info("[ArtistContacts] artist %s imported %d new, %d updated, "
                "%d restored, %d skipped, %d over cap", artist_id, added,
                updated, restored, len(parsed["skipped"]), over)
    # The ids of everyone in THIS paste -- new, restored, or already
    # there. The showcase form pastes addresses and picks people in the
    # same breath, and someone typed into the box on purpose has plainly
    # been chosen; without this they were saved to the list and left out
    # of the send. Unsubscribes are excluded: pasting an address back
    # does not undo somebody's opt-out, so it must not reappear as a
    # ticked recipient either.
    ids = []
    if rows:
        found = db.execute(
            text("SELECT id, email FROM artist_contacts "
                 "WHERE artist_id = :a AND deleted_at IS NULL "
                 "AND unsubscribed_at IS NULL"),
            {"a": artist_id}).mappings().all()
        wanted = {r["email"] for r in rows}
        ids = [int(f["id"]) for f in found if f["email"] in wanted]
    return {"added": added, "updated": updated, "restored": restored,
            "skipped": parsed["skipped"], "ids": ids,
            "duplicates": parsed["duplicates"], "over_cap": over,
            "total": count_contacts(db, artist_id)}


def count_contacts(db, artist_id, mailable_only=False, query=None):
    sql = ("SELECT COUNT(*) FROM artist_contacts WHERE artist_id = :a "
           "AND deleted_at IS NULL")
    params = {"a": artist_id}
    if mailable_only:
        sql += " AND unsubscribed_at IS NULL AND COALESCE(bounced, 0) = 0"
    if query:
        # Same predicate as list_contacts, so "showing 50 of 312" and the
        # rows underneath can never disagree about what matched.
        sql += " AND (LOWER(email) LIKE :q OR LOWER(COALESCE(name,'')) LIKE :q)"
        params["q"] = f"%{str(query).strip().lower()}%"
    return int(db.execute(text(sql), params).scalar() or 0)


def list_contacts(db, artist_id, limit=500, offset=0, query=None):
    sql = ("SELECT * FROM artist_contacts WHERE artist_id = :a "
           "AND deleted_at IS NULL")
    params = {"a": artist_id, "lim": limit, "off": offset}
    if query:
        sql += " AND (LOWER(email) LIKE :q OR LOWER(COALESCE(name,'')) LIKE :q)"
        params["q"] = f"%{str(query).strip().lower()}%"
    # A nameless contact sorts by its address rather than ahead of
    # everyone -- an empty string beats every real name.
    sql += " ORDER BY COALESCE(NULLIF(name, ''), email) LIMIT :lim OFFSET :off"
    return [dict(r) for r in db.execute(text(sql), params).mappings().all()]


def mailable_contacts(db, artist_id):
    """Who a blast may actually go to.

    One place, so no caller can forget the unsubscribe or the bounce.
    """
    return [dict(r) for r in db.execute(
        text("""SELECT id, email, name FROM artist_contacts
                 WHERE artist_id = :a
                   AND deleted_at IS NULL
                   AND unsubscribed_at IS NULL
                   AND COALESCE(bounced, 0) = 0
                   AND email IS NOT NULL AND email != ''
                 ORDER BY id"""),
        {"a": artist_id}).mappings().all()]


def delete_contact(db, artist_id, contact_id):
    """Soft delete — scoped to the artist, so an id from another artist's
    list does nothing rather than deleting their contact."""
    db.execute(
        text("UPDATE artist_contacts SET deleted_at = CURRENT_TIMESTAMP "
             "WHERE id = :i AND artist_id = :a"),
        {"i": contact_id, "a": artist_id})
    db.commit()


def unsubscribe(db, artist_id, email, reason="link"):
    """Permanent, and idempotent. Called from the public unsubscribe link,
    so it must never reveal whether the address was on the list.

    It also RECORDS the opt-out when there is no row to flag (2026-11-24).
    An UPDATE alone matched nothing for an address that had replied to a
    showcase without ever being added to the list -- one such row exists
    in production, from before `upsert_from_rsvp` was wired in -- so the
    opt-out was accepted, answered *"You won't hear from this artist
    again"*, and stored nowhere. A suppression row is the only way to keep
    that promise for an address the artist does not otherwise have.
    """
    email = normalise_email(email)
    if not email:
        return
    res = db.execute(
        text("""UPDATE artist_contacts
                   SET unsubscribed_at = COALESCE(unsubscribed_at, CURRENT_TIMESTAMP),
                       unsubscribe_reason = COALESCE(unsubscribe_reason, :r)
                 WHERE artist_id = :a AND LOWER(email) = :e"""),
        {"a": artist_id, "e": email, "r": reason})
    if not (res.rowcount or 0):
        db.execute(
            text("""INSERT INTO artist_contacts
                       (artist_id, email, source, unsubscribed_at,
                        unsubscribe_reason)
                    VALUES (:a, :e, 'unsubscribe', CURRENT_TIMESTAMP, :r)"""),
            {"a": artist_id, "e": email, "r": reason})
    db.commit()


def mark_bounced(db, artist_id, email):
    db.execute(
        text("UPDATE artist_contacts SET bounced = 1 "
             "WHERE artist_id = :a AND LOWER(email) = :e"),
        {"a": artist_id, "e": normalise_email(email)})
    db.commit()


def upsert_from_rsvp(db, artist_id, email, name=None, city=None, state=None):
    """Someone who RSVPs is, by that act, a contact of this artist.

    They came to the artist's own page and typed their address in to say
    they were coming, which is the clearest opt-in there is. An existing
    unsubscribe still wins.
    """
    email = normalise_email(email)
    if not email:
        return None
    existing = db.execute(
        text("SELECT id FROM artist_contacts WHERE artist_id = :a AND email = :e"),
        {"a": artist_id, "e": email}).mappings().first()
    if existing:
        db.execute(
            text("""UPDATE artist_contacts
                       SET name  = COALESCE(NULLIF(:n, ''), name),
                           city  = COALESCE(NULLIF(:c, ''), city),
                           state = COALESCE(NULLIF(:s, ''), state),
                           deleted_at = NULL,
                           updated_at = CURRENT_TIMESTAMP
                     WHERE id = :i"""),
            {"n": clean_name(name), "c": (city or "").strip(),
             "s": (state or "").strip(), "i": existing["id"]})
        db.commit()
        return existing["id"]
    db.execute(
        text("""INSERT INTO artist_contacts (artist_id, email, name, city, state, source)
                VALUES (:a, :e, :n, :c, :s, 'rsvp')"""),
        {"a": artist_id, "e": email, "n": clean_name(name),
         "c": (city or "").strip(), "s": (state or "").strip()})
    db.commit()
    return db.execute(
        text("SELECT id FROM artist_contacts WHERE artist_id = :a AND email = :e"),
        {"a": artist_id, "e": email}).scalar()

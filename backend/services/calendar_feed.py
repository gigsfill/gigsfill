"""Signed URLs for subscribable calendar feeds.

The .ics endpoints already existed, but only as an authenticated one-time
download: you exported a file and it never changed again. A calendar app
polls a URL on its own schedule with no cookies, so a feed it can actually
subscribe to has to carry its own credential.

Deliberately **untimed**. `loads_rotating` in backend/utils.py is for tokens
with a TTL; a subscription that silently expires is worse than no
subscription, because the calendar quietly stops updating and the artist
keeps trusting it. Revocation is explicit instead: the token carries the
entity's `calendar_feed_rev`, and bumping that column invalidates every link
previously handed out.

That revision matters because the feed is not public data — the description
line carries pay, including door-split terms. Anyone holding the URL can read
the schedule and the money, so "reset my link" has to be a real operation,
not a password change that leaves old URLs working.
"""

from itsdangerous import BadSignature, URLSafeSerializer

from backend.utils import signing_keys

SALT = "calendar-feed"

# The entity kinds a feed can be issued for, mapped to the table that holds
# the revision counter. Anything not in here is rejected before a query.
KINDS = {"artist": "artists", "venue": "venues"}


class FeedTokenError(ValueError):
    """Token was forged, malformed, or issued for something we don't serve."""


def make_token(kind, entity_id, rev):
    """Sign a feed credential. Always signed with the current key."""
    if kind not in KINDS:
        raise FeedTokenError(f"Unknown feed kind: {kind}")
    keys = signing_keys()
    if not keys:
        raise FeedTokenError("No signing key configured")
    return URLSafeSerializer(keys[0], salt=SALT).dumps(
        {"k": kind, "id": int(entity_id), "r": int(rev or 0)}
    )


def parse_token(token):
    """Return {kind, id, rev} for a valid token.

    Accepts the previous signing key as well, for the same reason
    `signing_keys()` exists: a rotation shouldn't silently break every
    calendar subscription already sitting in someone's phone.
    """
    if not token:
        raise FeedTokenError("Missing token")
    last = None
    for key in signing_keys():
        try:
            data = URLSafeSerializer(key, salt=SALT).loads(token)
            break
        except BadSignature as e:
            last = e
    else:
        raise FeedTokenError(str(last) if last else "No signing key configured")

    kind = data.get("k")
    if kind not in KINDS:
        raise FeedTokenError(f"Unknown feed kind: {kind}")
    return {"kind": kind, "id": int(data["id"]), "rev": int(data.get("r") or 0)}


def current_rev(db, kind, entity_id):
    """The entity's live revision. Missing row reads as revoked."""
    from sqlalchemy import text

    table = KINDS.get(kind)
    if not table:
        raise FeedTokenError(f"Unknown feed kind: {kind}")
    row = db.execute(
        text(f"SELECT COALESCE(calendar_feed_rev, 0) AS rev FROM {table} WHERE id = :id"),
        {"id": entity_id},
    ).mappings().first()
    return None if row is None else int(row["rev"])


def authorize(db, kind, entity_id, token):
    """True when `token` is a live feed credential for this exact entity.

    Checks the entity too: a valid token for artist 7 must not serve
    artist 8's calendar just because the path says 8.
    """
    try:
        data = parse_token(token)
    except FeedTokenError:
        return False
    if data["kind"] != kind or data["id"] != int(entity_id):
        return False
    rev = current_rev(db, kind, entity_id)
    return rev is not None and rev == data["rev"]

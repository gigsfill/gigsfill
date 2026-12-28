from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Response
from backend.db import get_db
from backend.routes.auth import get_current_user, get_optional_user
from backend.services import booking_contact
from backend.utils import to_admin_bool
from backend.models import Artist
from backend.us_cities import find_city
from backend.services import tip_jar
from backend.services.venue_clock import earliest_us_today as _earliest_us_today
from backend.services.venue_clock import VenueClock as _VenueClock
from sqlalchemy import text
import os, shutil

import logging

logger = logging.getLogger("gigsfill.artists")

router = APIRouter()


def _default_booking_contact(db, user_id: int) -> str:
    """"First Last - email - phone", the string `signup` writes.

    Spelled the same way here so an act created from the profile page's
    "add another" modal reads identically to one created at signup -- the
    venue-side UI prints this field verbatim.
    """
    row = db.execute(text(
        "SELECT first_name, last_name, email, phone FROM users WHERE id = :uid"
    ), {"uid": user_id}).mappings().first()
    if not row:
        return ""
    name = f"{row['first_name'] or ''} {row['last_name'] or ''}".strip()
    return f"{name} - {row['email'] or ''} - {row['phone'] or ''}"


def _resolve_booking_contact(db, artist_id: int, value):
    """Turn the editor's user_id into the stored "Name - email - phone" string.

    The Booking Contact dropdown's `<option value>` is a USER ID -- that is
    how a band names a bandmate or agent, and the delegation only started
    working in Oct 2026 (before that the list silently fell back to the owner
    alone). But `artists.booking_contact` is read VERBATIM on both sides:
    `artist-profile-v2.js` prints it on the PUBLIC profile (this said
    `artist-profile-init.js` until 2026-12-28 -- that file is loaded by NO
    page, and naming it here sent a reader to edit dead code; the same
    stale claim was in CLAUDE.md), and the venue-side UI prints the field
    as-is. Since 2026-12-26 the public half goes through
    `services/booking_contact.for_viewer`, which publishes the NAME and
    holds the email and phone behind a session. Storing the raw id therefore
    publishes "Booking: 7" and loses the contact entirely. Nothing downstream
    resolves it, and production holds zero numeric values precisely because
    the dropdown could not write one until that Oct fix -- the defect has
    simply never been reachable.

    Spelled exactly like `_default_booking_contact` so signup, the profile
    page's "add another" modal and this path all produce the same string.

    Fails CLOSED. The resolved value becomes somebody's name, email and phone
    on a public page, so a user who is not on this act is REFUSED rather than
    looked up -- otherwise any id could be used to publish a stranger's
    details. Membership in `entity_users` is itself the grant (there is no
    status column; a pending invite lives in `entity_invitations`).
    """
    if value is None:
        return None
    raw = str(value).strip()
    if not raw or not raw.isdigit():
        return value          # already a formatted string, or a clear ("")
    row = db.execute(text("""
        SELECT u.first_name, u.last_name, u.email, u.phone
          FROM users u
         WHERE u.id = :uid
           AND (EXISTS (SELECT 1 FROM artists a
                         WHERE a.id = :aid AND a.user_id = u.id)
                OR EXISTS (SELECT 1 FROM entity_users eu
                            WHERE eu.entity_type = 'artist'
                              AND eu.entity_id = :aid
                              AND eu.user_id = u.id))
    """), {"uid": int(raw), "aid": artist_id}).mappings().first()
    if not row:
        raise HTTPException(400, "That booking contact is not on this artist.")
    name = f"{row['first_name'] or ''} {row['last_name'] or ''}".strip()
    return f"{name} - {row['email'] or ''} - {row['phone'] or ''}"


# -----------------------------
# CREATE (WITH ARTIST TYPE)
# -----------------------------
def _clean_repertoire(repertoire, tribute_to,
                     current_repertoire=None, current_tribute_to=None):
    """Normalize a repertoire payload to `(repertoire, tribute_to)`.

    Four jobs. It canonicalises against `gig_pay.REPERTOIRE_OPTIONS`, so
    a stray value cannot be stored and then silently fail to match on the
    other side of the blast filter. It returns `None` for "not supplied"
    and `""` for "deliberately cleared", because the UPDATE uses
    `COALESCE(:x, x)` and those two have to stay distinguishable. It
    drops `tribute_to` unless `Tribute` is actually selected -- otherwise
    an act that ticks Tribute, names somebody, then unticks it keeps a
    tribute credit on their public profile for a show they do not do.

    And **Tribute requires a name.** 2026-11-20, the owner: *"make sure
    where the artist chooses Tribute as a Repertoire, the text box that
    opens, make sure we force them to put an entry in here. Everywhere."*
    The reason it has to be here rather than only in the three editors:
    this is the value the VENUE side reads back. A gig tagged Tribute
    fills its tribute line from the booked act's `tribute_to`, so an
    artist who ticked Tribute and typed nothing becomes a tribute act to
    nobody -- a blank on a flyer, in an email and on a contract, with no
    one left to ask.

    `current_*` are the stored row, needed because the editors autosave
    one field at a time: `repertoire` can arrive with Tribute in it while
    `tribute_to` is absent because it was already set, and `tribute_to`
    can be cleared on its own while the stored repertoire still says
    Tribute. Both are the same error and both are refused.
    """
    from backend.services.gig_pay import REPERTOIRE_TRIBUTE, repertoire_list

    if repertoire is None:
        # Not supplied. A tribute name on its own is still worth honouring
        # for the artist who is only editing that box.
        rep_out = None
        picked = None
    else:
        picked = repertoire_list(repertoire)
        rep_out = ",".join(picked)

    if tribute_to is None:
        trib_out = None
    else:
        trib_out = (str(tribute_to).strip() or "")[:120]

    # Only clear the name when we were told the repertoire and Tribute is
    # not in it. If repertoire was not supplied we cannot know.
    if picked is not None and REPERTOIRE_TRIBUTE not in picked:
        trib_out = ""
        return rep_out, trib_out

    # Tribute needs a name. Resolved against the stored row for whichever
    # half of the pair this request did not send.
    eff_picked = picked if picked is not None else repertoire_list(
        current_repertoire or "")
    eff_trib = (trib_out if trib_out is not None
                else str(current_tribute_to or "").strip())
    if REPERTOIRE_TRIBUTE in eff_picked and not eff_trib:
        raise HTTPException(
            400, "Who is the tribute to? Tribute acts need a name "
                 "(for example \"Tom Petty\") — it goes on the gigs you "
                 "get booked for.")
    return rep_out, trib_out


@router.post("/api/artists")
def create_artist(data: dict, user=Depends(get_current_user), db=Depends(get_db)):
    # Validate artist_type is provided
    artist_type = data.get("artist_type")
    if not artist_type:
        raise HTTPException(400, "Artist type is required")
    
    # Validate band_formats if Live Band
    band_formats = data.get("band_formats")
    styles = data.get("styles")
    if artist_type == "Live Band":
        if not band_formats:
            raise HTTPException(400, "Lineup selection required for Live Band artists.")
        if not styles:
            raise HTTPException(400, "At least one style is required for Live Band artists.")
    # Jul 1 2026: MC-type artists get an equipment opt-in. Coerce the
    # signup payload to a bool. Non-MC types can send it too — it's
    # stored but doesn't gate matching unless a venue sets
    # requires_equipment on a slot.
    _has_equip_in = data.get("has_own_equipment")
    has_own_equipment = bool(_has_equip_in) if _has_equip_in is not None else False
    
    # v91: Geocode city to get coordinates
    city = data.get("city")
    state = data.get("state")
    latitude = None
    longitude = None
    if city and state:
        city_data = find_city(city, state)
        if city_data:
            latitude = city_data["lat"]
            longitude = city_data["lon"]
        else:
            raise HTTPException(400, "This city is either misspelled or too small for our system. Please enter the closest big city to yours.")
    
    # Server-side duplicate guard: same name + city + state = duplicate.
    #
    # 2026-11-18 audit: there were TWO of these, back to back, with the same
    # query and two different closing sentences -- "request access from your
    # profile page" and "request access from the profile owner". The first
    # only ran when name, city AND state were all truthy, so which wording a
    # user saw depended on whether they had filled in a city. The same
    # duplicated pair was removed from `signup` in May 2026 for the same
    # reason; this is the copy that was left behind. One guard, one sentence.
    artist_name = (data.get("name") or "").strip()
    dup = db.execute(text("""
        SELECT a.id, a.name, a.city, a.state
        FROM artists a
        WHERE LOWER(a.name) = LOWER(:n) AND LOWER(a.city) = LOWER(:c) AND UPPER(a.state) = UPPER(:s)
        LIMIT 1
    """), {"n": artist_name, "c": city or "", "s": state or ""}).mappings().first()
    if dup:
        raise HTTPException(409, f"An artist named '{dup['name']}' already exists in {dup['city']}, {dup['state']}. If this is your artist, request access from the profile owner.")

    # 2026-11-19: repertoire is OPTIONAL, deliberately. The editor locks
    # the page until `styles` and `band_formats` are set; adding a third
    # requirement would lock every artist who already has a profile out of
    # it until they filled in a field they have never seen.
    _rep, _trib = _clean_repertoire(data.get("repertoire"), data.get("tribute_to"))

    artist = Artist(
        user_id=user.id,
        name=artist_name,
        artist_type=artist_type,
        band_formats=band_formats,
        styles=styles,
        repertoire=_rep,
        tribute_to=_trib,
        has_own_equipment=has_own_equipment,
        city=city,
        state=state,
        latitude=latitude,
        longitude=longitude,
        bio=data.get("bio"),
        # 2026-11-18 audit: fall back to the same string `signup` builds, so
        # an act created from the profile page's "add another" modal cannot
        # end up with no way for a venue to reach it. The modal does send
        # one (the selected contact's full text), but a caller that omits it
        # used to get NULL, and the artist profile then shows no contact at
        # all -- on an act that is otherwise ready to be booked.
        booking_contact=(data.get("booking_contact")
                         or _default_booking_contact(db, user.id))
    )
    db.add(artist)
    db.commit()
    db.refresh(artist)
    
    # Add creator as owner in entity_users
    db.execute(
        text("""
            INSERT INTO entity_users (entity_type, entity_id, user_id, role, added_by_user_id, created_at)
            VALUES ('artist', :entity_id, :user_id, 'owner', :user_id, CURRENT_TIMESTAMP)
        """),
        {"entity_id": artist.id, "user_id": user.id}
    )
    db.commit()
    
    return {"id": artist.id}

# -----------------------------
# LIST (PROFILE PAGE) - MOVED TO me.py (supports display_order and entity_users)
# -----------------------------
# @router.get("/api/my/artists")
# def my_artists(user=Depends(get_current_user), db=Depends(get_db)):
#     rows = db.execute(
#         text("SELECT id, name FROM artists WHERE user_id=:uid ORDER BY id DESC"),
#         {"uid": user.id}
#     ).mappings().all()
#     return rows

# v90: SEARCH ALL ARTISTS (for venue search)
@router.get("/api/artists/search")
def search_artists(user=Depends(get_current_user), db=Depends(get_db)):
    """Search all artists — returns artist data for venue-side filtering.

    2026-09-29: added `get_current_user`. This returns every artist on the
    platform with city, state and lat/long, and was previously reachable
    without any authentication. That was low-exposure while the only
    caller was inside the venue calendar, but it now backs the Find
    Artists browse page, so it should at minimum require a login.

    Deliberately NOT restricted to venue users: artists legitimately hit
    the same shape of data elsewhere, and narrowing it would break the
    existing gig-creation flow for multi-entity accounts.
    """
    try:
        # Jul 2026: exclude tombstoned artists — historical joins still see
        # them under the "[Deleted]" name, but they don't show up in venue
        # search / preferred-artist add flows since they can't be booked.
        rows = db.execute(
            text("""
                SELECT
                    id,
                    name,
                    COALESCE(city, '') as city,
                    COALESCE(state, '') as state,
                    latitude,
                    longitude,
                    COALESCE(artist_type, '') as artist_type,
                    COALESCE(band_formats, '') as band_formats,
                    COALESCE(styles, '') as styles,
                    COALESCE(repertoire, '') as repertoire,
                    COALESCE(tribute_to, '') as tribute_to
                FROM artists
                WHERE deleted_at IS NULL
                  -- Placeholder bands on a demo venue's calendar are real rows
                  -- (the calendar reads the name from a join), so they must be
                  -- kept out of the directory real venues browse. Same flag and
                  -- same reasoning as venues.is_test. 2026-10-14.
                  AND COALESCE(is_test, 0) = 0
                ORDER BY name ASC
            """)
        ).mappings().all()
        return rows
    except Exception as e:
        raise HTTPException(500, "Database error. Please try again.")

# -----------------------------
# GET SINGLE (EDIT PAGE)
# -----------------------------
@router.get("/artists/{artist_id}")
def get_artist(artist_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    # v97: Check ownership OR entity_users access
    row = db.execute(
        text("""
            SELECT
                a.id,
                a.user_id,
                a.name,
                a.city,
                a.state,
                a.bio,
                a.artist_type,
                a.band_formats,
                a.styles,
                a.repertoire,
                a.tribute_to,
                a.booking_contact,
                a.spotify_url,
                a.instagram_url,
                a.facebook_url,
                a.youtube_url,
                a.twitter_url,
                a.tiktok_url,
                a.website_url,
                COALESCE(a.website_public, 0) as website_public,
                COALESCE(a.youtube_autoimport, 0) as youtube_autoimport,
                a.youtube_channel_id,
                a.youtube_synced_at,
                a.venmo_handle,
                a.paypal_handle,
                COALESCE(a.tips_public, 0) as tips_public,
                a.social_order,
                a.latitude,
                a.longitude,
                COALESCE(a.has_own_equipment, 0) as has_own_equipment,
                -- 2026-10-01: the edit page reads these to mark the saved
                -- cover photo and open the framer at the stored position.
                -- They were added to the PUBLIC /api/artists/{id} select but
                -- missed here, so on reload the edit page had no idea which
                -- picture was the cover and the marker never appeared.
                a.hero_media_id,
                a.hero_focal_x,
                a.hero_focal_y,
                a.hero_zoom,
                a.hero_ratio,
                a.hero_logo_overlay,
                a.hero_logo_opacity,
                a.hero_logo_scale,
                a.hero_logo_x,
                a.hero_logo_y,
                COALESCE(a.hero_motion, 0) AS hero_motion
            FROM artists a
            WHERE a.id = :id
              AND (
                a.user_id = :uid
                OR EXISTS (
                  SELECT 1 FROM entity_users eu
                  WHERE eu.entity_type = 'artist'
                  AND eu.entity_id = a.id
                  AND eu.user_id = :uid
                )
              )
        """),
        {"id": artist_id, "uid": user.id}
    ).mappings().first()

    if not row:
        raise HTTPException(404)

    return dict(row)

# -----------------------------
# ACCESS CHECK (for frontend — returns 200 if caller owns this artist, 403 if not)
# -----------------------------
@router.get("/api/artists/{artist_id}/access-check")
def artist_access_check(artist_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    """Returns 200 if the logged-in user owns (or has entity_users access to) this artist.
    Returns 403 otherwise. Used by the frontend to gate artist-specific pages.

    2026-11-18 audit: renamed off `check_artist_access`, which is also the
    name of `backend.utils.check_artist_access(db, artist_id, user_id)` --
    the raising gate three functions in this very module import, one at a
    time, inside their own bodies. That function-local import was the only
    thing keeping the two apart: a module-level `from backend.utils import
    check_artist_access` would have been shadowed by this endpoint, and a
    call written in the utils order would have passed a Session where this
    one reads `artist_id`. The route path is unchanged -- it is what the
    frontend calls; only the Python name moved.

    `deleted_at IS NULL` matches utils (added 2026-12-21). The frontend uses
    this probe to decide whether to show the edit UI for an act, so a
    tombstoned one answering 200 offers controls the real gates refuse.
    """
    from sqlalchemy import text as _t
    row = db.execute(
        _t("""
            SELECT 1 FROM artists a
            WHERE a.id = :id
              AND a.deleted_at IS NULL
              AND (
                a.user_id = :uid
                OR EXISTS (
                  SELECT 1 FROM entity_users eu
                  WHERE eu.entity_type = 'artist'
                  AND eu.entity_id = a.id
                  AND eu.user_id = :uid
                )
              )
        """),
        {"id": artist_id, "uid": user.id}
    ).first()
    if not row:
        raise HTTPException(status_code=403, detail="Access denied")
    return {"ok": True}


# GET SINGLE - PUBLIC (for viewing profiles)
# -----------------------------
@router.get("/api/artists/{artist_id}")
def get_artist_public(artist_id: int, user=Depends(get_optional_user),
                      db=Depends(get_db)):
    """Public endpoint to view any artist profile.

    2026-12-26: `booking_contact` is now resolved through
    `services/booking_contact.for_viewer` rather than returned as stored.
    An anonymous caller gets the NAME and a `booking_contact_private` flag;
    a signed-in one gets the column. See that module for the harvesting this
    answers and for why the gate is "any session" rather than "a venue".

    `get_optional_user` is wrapped in `except Exception: return None` and
    cannot raise, which is what makes it safe on a route every public
    profile page depends on.

    Audit fix (Jun 2026): `user_id` was exposed in the response,
    letting an attacker enumerate artist→user mappings from
    public traffic. Owner-only client code uses /api/artists/{id}
    via authed routes (line 134) which still returns user_id —
    only the public endpoint drops it.
    """
    row = db.execute(
        text("""
            SELECT
                id,
                name,
                city,
                state,
                bio,
                artist_type,
                band_formats,
                styles,
                repertoire,
                tribute_to,
                booking_contact,
                spotify_url,
                instagram_url,
                facebook_url,
                youtube_url,
                twitter_url,
                tiktok_url,
                website_url,
                COALESCE(website_public, 0) as website_public,
                venmo_handle,
                paypal_handle,
                COALESCE(tips_public, 0) as tips_public,
                social_order,
                hero_media_id,
                hero_focal_x,
                hero_focal_y,
                hero_zoom,
                hero_ratio,
                hero_logo_overlay,
                hero_video_path,
                hero_video_poster,
                COALESCE(hero_motion, 0) AS hero_motion,
                hero_logo_opacity,
                hero_logo_scale,
                hero_logo_x,
                hero_logo_y
            FROM artists
            WHERE id=:id
              AND deleted_at IS NULL
        """),
        {"id": artist_id}
    ).mappings().first()

    if not row:
        raise HTTPException(404)

    out = dict(row)

    # Tip handles are opt-in. An artist may save one to put on a flyer
    # without wanting it listed on their public profile, so strip the fields
    # entirely rather than returning them empty -- a null here is the same
    # signal to the frontend as "never set one", which is what we want.
    if not int(out.get("tips_public") or 0):
        out["venmo_handle"] = None
        out["paypal_handle"] = None
    out["tip_links"] = {
        provider: tip_jar.tip_url(provider, out.get(provider + "_handle"))
        for provider in ("venmo", "paypal")
        if out.get(provider + "_handle")
    }

    # The booking contact is a name in public and the whole string to a
    # session. This is the ONLY place it is decided -- the browser must not
    # branch on it, because a value withheld by the renderer is still in the
    # JSON the scraper reads.
    out["booking_contact"], out["booking_contact_private"] = \
        booking_contact.for_viewer(out.get("booking_contact"), user is not None)
    return out

# -----------------------------
# YOUTUBE AUTO-IMPORT
# -----------------------------
def run_youtube_autoimport(cursor) -> int:
    """Daily refresh for artists who switched it on. Returns videos added.

    Self-gating per artist on `youtube_synced_at` rather than a global
    last-run setting, so one artist failing (a deleted channel, a network
    blip) never blocks the rest, and a newly-enabled artist syncs on the
    next tick instead of waiting for a shared daily window.
    """
    from backend.db import SessionLocal
    from backend.services import youtube_import
    try:
        cursor.execute("""
            SELECT id FROM artists
             WHERE COALESCE(youtube_autoimport, 0) = 1
               AND deleted_at IS NULL
               AND (youtube_synced_at IS NULL
                    OR youtube_synced_at < datetime('now', '-20 hours'))
        """)
        ids = [r[0] for r in cursor.fetchall()]
    except Exception as e:
        logger.warning(f"youtube autoimport scan failed: {e}")
        return 0
    if not ids:
        return 0

    added = 0
    db = SessionLocal()
    try:
        for aid in ids:
            try:
                res = youtube_import.sync_artist(db, aid)
                added += res.get("added", 0)
                if res.get("added"):
                    logger.info(f"[YOUTUBE] artist {aid}: added {res['added']}")
            except Exception as e:
                # One bad channel must not stop the rest. Stamp the attempt so
                # a permanently broken link is retried daily, not every tick.
                logger.warning(f"[YOUTUBE] artist {aid} sync failed: {e}")
                try:
                    db.execute(text("UPDATE artists SET youtube_synced_at = "
                                    "CURRENT_TIMESTAMP WHERE id = :id"), {"id": aid})
                    db.commit()
                except Exception:
                    db.rollback()
    finally:
        db.close()
    return added



@router.post("/api/artists/{artist_id}/youtube-import/sync")
def youtube_sync(artist_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    """Pull this artist's recent YouTube videos in. Add-only.

    Also used as the "Import now" button, so it works whether or not the
    daily refresh is switched on — someone should be able to try it once
    before committing to it running forever.
    """
    from backend.utils import check_artist_access
    from backend.services import youtube_import
    check_artist_access(db, artist_id, user.id)
    try:
        return {"ok": True, **youtube_import.sync_artist(db, artist_id)}
    except youtube_import.YouTubeImportError as e:
        # These are all things the artist can fix — a missing link, a URL
        # that points at a video instead of a channel — so say which.
        raise HTTPException(400, str(e))


# POST, not PUT: tests/test_artist_hero_image.py guards against any PUT to
# /api/artists/ from artist.edit.js, because the artist update route there is
# GET-only and 405s — a trap that has already bitten twice.
@router.post("/api/artists/{artist_id}/youtube-import")
def youtube_set_autoimport(artist_id: int, data: dict,
                           user=Depends(get_current_user), db=Depends(get_db)):
    """Turn the daily refresh on or off."""
    from backend.utils import check_artist_access
    check_artist_access(db, artist_id, user.id)
    on = 1 if data.get("enabled") else 0
    db.execute(text("UPDATE artists SET youtube_autoimport = :v WHERE id = :id"),
               {"v": on, "id": artist_id})
    # Clearing the cached channel id on disable means a changed YouTube URL
    # is re-resolved next time rather than syncing the old channel forever.
    if not on:
        db.execute(text("UPDATE artists SET youtube_channel_id = NULL WHERE id = :id"),
                   {"id": artist_id})
    db.commit()
    return {"ok": True, "enabled": bool(on)}


# -----------------------------
# TIP JAR QR
# -----------------------------
@router.get("/api/tip-qr.svg")
def tip_qr(provider: str, handle: str):
    """Render a payment QR for one handle.

    Stateless on purpose. The edit page needs a live preview before the
    artist has opted in to showing tips publicly, and the public profile
    already receives the handle in its payload (gated there by tips_public),
    so neither caller needs a DB round trip and this needs no auth.

    It also can't be used as a generic QR generator pointed at an arbitrary
    URL: the handle is normalized and charset-checked, then interpolated
    into the provider's own link template, so the encoded destination is
    always venmo.com or paypal.me.
    """
    try:
        norm = tip_jar.normalize_handle(provider, handle)
    except tip_jar.TipHandleError as e:
        raise HTTPException(400, str(e))
    url = tip_jar.tip_url(provider, norm)
    if not url:
        raise HTTPException(404, "No handle supplied")
    return Response(
        content=tip_jar.qr_svg(url),
        media_type="image/svg+xml",
        # The code is a pure function of (provider, handle), both of which
        # are in the query string -- so a changed handle is a different URL
        # and can never serve a stale code.
        headers={"Cache-Control": "public, max-age=86400"},
    )


# -----------------------------
# UPDATE (AUTOSAVE)
# -----------------------------
@router.put("/artists/{artist_id}")
def update_artist(artist_id: int, data: dict, user=Depends(get_current_user), db=Depends(get_db)):
    # v97: Check ownership OR entity_users access
    exists = db.execute(
        text("""
            SELECT 1 FROM artists a
            WHERE a.id = :id 
              AND (
                a.user_id = :uid
                OR EXISTS (
                  SELECT 1 FROM entity_users eu 
                  WHERE eu.entity_type = 'artist' 
                  AND eu.entity_id = a.id 
                  AND eu.user_id = :uid
                )
              )
        """),
        {"id": artist_id, "uid": user.id}
    ).first()

    if not exists:
        raise HTTPException(403)

    # Grab prior name so we can detect a rename after the UPDATE
    # and invalidate cached flyer thumbnails (they bake in the old
    # artist name via canvas-rendered PNGs). Jul 20 2026 addition.
    _prior_artist_name = db.execute(
        text("SELECT name FROM artists WHERE id = :id"), {"id": artist_id}
    ).scalar()

    # Validate city if being updated
    new_city = data.get("city")
    new_state = data.get("state")
    if new_city is not None:
        # Get current state if not in update
        if new_state is None:
            row = db.execute(text("SELECT state FROM artists WHERE id = :id"), {"id": artist_id}).first()
            new_state = row[0] if row else None
        if new_city and new_state:
            city_data = find_city(new_city, new_state)
            if not city_data:
                raise HTTPException(400, "This city is either misspelled or too small for our system. Please enter the closest big city to yours.")

    # Jul 1 2026: has_own_equipment normalized to int (SQLite stores
    # booleans as 0/1). None (field not sent) leaves DB value untouched
    # via COALESCE.
    # 2026-10-01: hero image choice. The id must belong to THIS artist and
    # be one of their own images -- otherwise a crafted request could point
    # the hero at another artist's media row.
    _hero_media_id = None
    if "hero_media_id" in data:
        _raw_hero = data.get("hero_media_id")
        if _raw_hero in (None, "", 0, "0"):
            # Explicit clear. COALESCE ignores NULL, so write it directly.
            db.execute(
                text("UPDATE artists SET hero_media_id = NULL WHERE id = :id"),
                {"id": artist_id},
            )
        else:
            try:
                _cand = int(_raw_hero)
            except (TypeError, ValueError):
                raise HTTPException(400, "hero_media_id must be a number")
            _owned = db.execute(
                text(
                    "SELECT id FROM artist_media "
                    "WHERE id = :mid AND artist_id = :aid "
                    "AND media_type IN ('picture', 'profile')"
                ),
                {"mid": _cand, "aid": artist_id},
            ).first()
            if not _owned:
                raise HTTPException(400, "That image does not belong to this artist")
            _hero_media_id = _cand

    # Focal point, 0-100 on each axis. Clamped rather than rejected: this
    # comes from a drag, and a few pixels past the edge is a UI rounding
    # artefact, not an attack.
    def _focal(key):
        if key not in data:
            return None
        raw = data.get(key)
        if raw in (None, ""):
            return None
        try:
            val = float(raw)
        except (TypeError, ValueError):
            raise HTTPException(400, key + " must be a number")
        return max(0.0, min(100.0, val))

    _focal_x = _focal("hero_focal_x")
    _focal_y = _focal("hero_focal_y")

    # Zoom multiplier. Floor is 1.0 = exactly "cover": below that the image
    # would no longer fill the hero and the page would show bare background
    # at the edges. Ceiling keeps it from being pushed into mush.
    _zoom = None
    if "hero_zoom" in data:
        _raw_z = data.get("hero_zoom")
        if _raw_z not in (None, ""):
            try:
                _zoom = max(1.0, min(4.0, float(_raw_z)))
            except (TypeError, ValueError):
                raise HTTPException(400, "hero_zoom must be a number")

    # Hero height as width/height. 5.0 is a thin letterbox strip, 1.6 is
    # nearly square — beyond that the band pushes the whole page below the
    # fold on a laptop.
    _ratio = None
    if "hero_ratio" in data:
        _raw_r = data.get("hero_ratio")
        if _raw_r not in (None, ""):
            try:
                _ratio = max(1.6, min(5.0, float(_raw_r)))
            except (TypeError, ValueError):
                raise HTTPException(400, "hero_ratio must be a number")

    # Logo overlay. Opacity floors at 0.1 rather than 0 — a mark at zero is
    # indistinguishable from the overlay being off, and the toggle already
    # expresses that.
    _motion = None
    if "hero_motion" in data:
        _motion = 1 if data.get("hero_motion") in (True, 1, "1", "true", "True") else 0

    _logo_overlay = None
    if "hero_logo_overlay" in data:
        _logo_overlay = 1 if data.get("hero_logo_overlay") in (True, 1, "1", "true", "True") else 0
    _logo_opacity = None
    if "hero_logo_opacity" in data:
        _raw_o = data.get("hero_logo_opacity")
        if _raw_o not in (None, ""):
            try:
                _logo_opacity = max(0.1, min(1.0, float(_raw_o)))
            except (TypeError, ValueError):
                raise HTTPException(400, "hero_logo_opacity must be a number")

    # Overlay size as a fraction of hero width. Floor 0.15 keeps it
    # recognisable; 1.0 lets a wordmark span the full band.
    _logo_scale = None
    if "hero_logo_scale" in data:
        _raw_s = data.get("hero_logo_scale")
        if _raw_s not in (None, ""):
            try:
                _logo_scale = max(0.15, min(1.0, float(_raw_s)))
            except (TypeError, ValueError):
                raise HTTPException(400, "hero_logo_scale must be a number")

    # Overlay position. Clamped like the background focal point — this
    # comes from a drag, so a few pixels past the edge is a UI artefact.
    _logo_x = _focal("hero_logo_x")
    _logo_y = _focal("hero_logo_y")

    _hoe_in = data.get("has_own_equipment")
    _hoe = None if _hoe_in is None else (1 if bool(_hoe_in) else 0)
    # 2026-09-14: same 0/1/None coercion for website_public. None →
    # COALESCE keeps the stored value; 0 or 1 → toggle explicitly.
    _wp_in = data.get("website_public")
    _wp = None if _wp_in is None else (1 if bool(_wp_in) else 0)
    _tp_in = data.get("tips_public")
    _tp = None if _tp_in is None else (1 if bool(_tp_in) else 0)

    # 2026-10-05: tip handles. Artists paste profile URLs, "@names" and app
    # share links interchangeably, so normalize to a bare handle. An empty
    # string is how the UI clears a handle, and normalize_handle returns None
    # for it -- but None means "leave alone" to the COALESCE below, so empty
    # input is translated to a literal "" that overwrites. A bad handle
    # raises rather than storing something that renders an unscannable QR.
    _tips = {}
    for _provider in ("venmo", "paypal"):
        _key = _provider + "_handle"
        if _key not in data:
            _tips[_key] = None
            continue
        _raw = data.get(_key)
        try:
            _norm = tip_jar.normalize_handle(_provider, _raw)
        except tip_jar.TipHandleError as e:
            raise HTTPException(400, str(e))
        _tips[_key] = "" if _norm is None else _norm

    # The stored pair, so a one-field autosave is judged against what is
    # already there rather than against the gap in this request.
    _rep_now = db.execute(
        text("SELECT COALESCE(repertoire, '') AS repertoire, "
             "COALESCE(tribute_to, '') AS tribute_to "
             "FROM artists WHERE id = :aid"), {"aid": artist_id}
    ).mappings().first() or {}
    _rep_upd, _trib_upd = _clean_repertoire(
        data.get("repertoire"), data.get("tribute_to"),
        current_repertoire=_rep_now.get("repertoire"),
        current_tribute_to=_rep_now.get("tribute_to"))

    db.execute(
        text("""
            UPDATE artists SET
                name = COALESCE(:name, name),
                city = COALESCE(:city, city),
                state = COALESCE(:state, state),
                bio = COALESCE(:bio, bio),
                artist_type = COALESCE(:artist_type, artist_type),
                band_formats = COALESCE(:band_formats, band_formats),
                styles = COALESCE(:styles, styles),
                repertoire = COALESCE(:repertoire, repertoire),
                tribute_to = COALESCE(:tribute_to, tribute_to),
                has_own_equipment = COALESCE(:has_own_equipment, has_own_equipment),
                hero_media_id = COALESCE(:hero_media_id, hero_media_id),
                hero_focal_x = COALESCE(:hero_focal_x, hero_focal_x),
                hero_focal_y = COALESCE(:hero_focal_y, hero_focal_y),
                hero_zoom = COALESCE(:hero_zoom, hero_zoom),
                hero_ratio = COALESCE(:hero_ratio, hero_ratio),
                hero_motion = COALESCE(:hero_motion, hero_motion),
                hero_logo_overlay = COALESCE(:hero_logo_overlay, hero_logo_overlay),
                hero_logo_opacity = COALESCE(:hero_logo_opacity, hero_logo_opacity),
                hero_logo_scale = COALESCE(:hero_logo_scale, hero_logo_scale),
                hero_logo_x = COALESCE(:hero_logo_x, hero_logo_x),
                hero_logo_y = COALESCE(:hero_logo_y, hero_logo_y),
                booking_contact = COALESCE(:booking_contact, booking_contact),
                spotify_url = COALESCE(:spotify_url, spotify_url),
                instagram_url = COALESCE(:instagram_url, instagram_url),
                facebook_url = COALESCE(:facebook_url, facebook_url),
                youtube_url = COALESCE(:youtube_url, youtube_url),
                twitter_url = COALESCE(:twitter_url, twitter_url),
                tiktok_url = COALESCE(:tiktok_url, tiktok_url),
                website_url = COALESCE(:website_url, website_url),
                website_public = COALESCE(:website_public, website_public),
                venmo_handle = COALESCE(:venmo_handle, venmo_handle),
                paypal_handle = COALESCE(:paypal_handle, paypal_handle),
                tips_public = COALESCE(:tips_public, tips_public),
                social_order = COALESCE(:social_order, social_order)
            WHERE id = :id

        """),
        {
            "id": artist_id,
            "name": data.get("name"),
            "city": data.get("city"),
            "state": data.get("state"),
            "bio": data.get("bio"),
            "artist_type": data.get("artist_type"),
            "band_formats": data.get("band_formats"),
            "styles": data.get("styles"),
            "repertoire": _rep_upd,
            "tribute_to": _trib_upd,
            "has_own_equipment": _hoe,
            "hero_media_id": _hero_media_id,
            "hero_focal_x": _focal_x,
            "hero_focal_y": _focal_y,
            "hero_zoom": _zoom,
            "hero_ratio": _ratio,
            "hero_motion": _motion,
            "hero_logo_overlay": _logo_overlay,
            "hero_logo_opacity": _logo_opacity,
            "hero_logo_scale": _logo_scale,
            "hero_logo_x": _logo_x,
            "hero_logo_y": _logo_y,
            "booking_contact": _resolve_booking_contact(
                db, artist_id, data.get("booking_contact")),
            "spotify_url": data.get("spotify_url"),
            "instagram_url": data.get("instagram_url"),
            "facebook_url": data.get("facebook_url"),
            "youtube_url": data.get("youtube_url"),
            "twitter_url": data.get("twitter_url"),
            "tiktok_url": data.get("tiktok_url"),
            "website_url": data.get("website_url"),
            "website_public": _wp,
            "venmo_handle": _tips["venmo_handle"],
            "paypal_handle": _tips["paypal_handle"],
            "tips_public": _tp,
            "social_order": data.get("social_order"),
        }
    )
    db.commit()

    # Invalidate cached flyer thumbnails on rename — every non-template
    # flyer where this artist is booked bakes the old artist name into
    # its rendered PNG thumbnail. Clearing forces the frontend to
    # regenerate from live canvas data on next open. Filename
    # (flyers.name) is left alone — self-heals on next re-save.
    _new_name = data.get("name")
    if _new_name and _new_name != _prior_artist_name:
        try:
            db.execute(
                text("UPDATE flyers SET thumbnail_data = NULL "
                     "WHERE artist_id = :aid AND is_template = 0"),
                {"aid": artist_id}
            )
            db.commit()
        except Exception:
            # Silent — the DB truth is what matters; a stale thumbnail
            # is a tiny cosmetic issue that self-heals on next save.
            pass

        # Jul 2026: auto-migrate vanity slug on rename if the current
        # slug matches the old-name auto-slug (user never customized).
        # Old slug parks as a 90-day redirect. See
        # maybe_update_slug_on_rename in backend/routes/vanity.py.
        try:
            from backend.routes.vanity import maybe_update_slug_on_rename
            maybe_update_slug_on_rename(
                db, "artist", artist_id, _prior_artist_name, _new_name
            )
        except Exception:
            pass

    # Echo back the normalized tip handles. The server strips "@" and full
    # profile URLs down to a bare handle, so without this the edit page would
    # keep showing what was pasted while the DB held something different --
    # and the QR preview would be built from the wrong string.
    return {
        "ok": True,
        "venmo_handle": _tips["venmo_handle"],
        "paypal_handle": _tips["paypal_handle"],
    }

# Get artist's venues (relationships)
@router.get("/api/artists/{artist_id}/venues")
def get_artist_venues(artist_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    """Get all venues this artist has interacted with"""
    from backend.utils import check_artist_access
    check_artist_access(db, artist_id, user.id)

    # Jul 2026 refactor: collapsed the two separate queries (one for
    # single-slot bookings via gigs.artist_id, one for multi-slot via
    # gig_slots.artist_id) into a single slot-only query. Post-backfill
    # every gig has a `gig_slots` row so this covers both. Reduces the
    # DB round-trips from 2 to 1 and eliminates double-counting when the
    # caller merges the two lists.
    gigs_venues = db.execute(
        text("""
            SELECT DISTINCT
                v.id as venue_id,
                v.venue_name,
                v.address_line_1,
                v.address_line_2,
                v.city,
                v.state,
                COUNT(DISTINCT g.id) as gigs_count,
                MIN(g.date) as next_gig_date,
                'normal' as status
            FROM gig_slots gs
            JOIN gigs g ON gs.gig_id = g.id
            JOIN venues v ON g.venue_id = v.id
            WHERE gs.artist_id = :aid AND gs.status = 'booked'
            GROUP BY v.id
        """),
        {"aid": artist_id}
    ).mappings().all()

    # Legacy slot_venues query retired — same data as gigs_venues above.
    slot_venues = []
    
    # Get preferred status with override fields
    preferred = db.execute(
        text("""
            SELECT 
                venue_id,
                status,
                pay_dollars_override,
                pay_cents_override,
                frequency_days_override
            FROM preferred_artists
            WHERE artist_id = :aid
        """),
        {"aid": artist_id}
    ).mappings().all()
    
    # Get waitlisted gigs venues
    waitlist_venues = db.execute(
        text("""
            SELECT DISTINCT
                v.id as venue_id,
                v.venue_name,
                v.address_line_1,
                v.address_line_2,
                v.city,
                v.state,
                0 as gigs_count,
                g.date as next_gig_date,
                COALESCE(
                    (SELECT gs.start_time FROM gig_slots gs WHERE gs.gig_id = g.id AND gs.status = 'open' ORDER BY gs.start_time ASC LIMIT 1),
                    g.start_time
                ) as waitlist_gig_start,
                COALESCE(
                    (SELECT gs.end_time FROM gig_slots gs WHERE gs.gig_id = g.id AND gs.status = 'open' ORDER BY gs.start_time ASC LIMIT 1),
                    g.end_time
                ) as waitlist_gig_end,
                w.id as waitlist_id,
                -- Position + total scoped to active cancellation-waitlist
                -- rows only (Jun 2026). Hold-cycle history (source='hold',
                -- already-declined offers) and stale declined rows must
                -- not inflate the artist-facing "Position N of M" badge.
                -- Without the source + offer_declined filters, an artist
                -- who joined the cancellation waitlist after a hold ran
                -- saw "Position 1 of 2" — the 2 counted the consumed
                -- hold offer for the artist who booked.
                (SELECT COUNT(*) FROM gig_waitlist w2
                 WHERE w2.gig_id = w.gig_id AND w2.id <= w.id
                   AND (w2.offer_declined = 0 OR w2.offer_declined IS NULL)
                   AND (w2.source IS NULL OR w2.source = 'cancellation')) as waitlist_position,
                (SELECT COUNT(*) FROM gig_waitlist w3
                 WHERE w3.gig_id = w.gig_id
                   AND (w3.offer_declined = 0 OR w3.offer_declined IS NULL)
                   AND (w3.source IS NULL OR w3.source = 'cancellation')) as waitlist_total,
                w.gig_id as waitlist_gig_id
            FROM gig_waitlist w
            JOIN gigs g ON g.id = w.gig_id
            JOIN venues v ON v.id = g.venue_id
            WHERE w.artist_id = :aid
              AND (w.source IS NULL OR w.source = 'cancellation')
              AND (w.offer_declined = 0 OR w.offer_declined IS NULL)
              -- Audit fix (May 2026): include 'open' and 'cancelled_blast' so
              -- the artist's "Venues" tab keeps showing their position when a
              -- waitlist-trigger gig is re-listed (was being silently dropped).
              AND g.status IN ('booked', 'pending_contract', 'awaiting_venue_contract', 'pending_venue_approval', 'open', 'cancelled_blast')
              AND g.date >= date('now', '-1 day')
        """),
        {"aid": artist_id}
    ).mappings().all()

    # The widened floor above needs its narrowing half (2026-11-30;
    # CLAUDE.md, `venue_clock`). These rows span every venue the act is
    # waitlisted at, each on its own clock, so there is no single date to
    # bind -- the SQL bound is over-inclusive on purpose and each row is
    # measured here against ITS OWN venue's today. The date column is
    # aliased `next_gig_date`, not `date`.
    waitlist_venues = _VenueClock(db=db).keep_upcoming(
        waitlist_venues, "next_gig_date", venue_key="venue_id")

    # Merge all venue sources
    venue_dict = {}
    for v in gigs_venues:
        venue_dict[v['venue_id']] = dict(v)
    
    for v in slot_venues:
        vid = v['venue_id']
        if vid in venue_dict:
            # Merge counts (avoid double-counting)
            existing = venue_dict[vid]
            existing['gigs_count'] = existing['gigs_count'] + v['gigs_count']
            if v['next_gig_date'] and (not existing['next_gig_date'] or v['next_gig_date'] < existing['next_gig_date']):
                existing['next_gig_date'] = v['next_gig_date']
        else:
            venue_dict[vid] = dict(v)
    
    # Add waitlist venues
    for v in waitlist_venues:
        vid = v['venue_id']
        vd = dict(v)
        if vid not in venue_dict:
            vd['waitlist_gig_date'] = vd.get('next_gig_date')
            venue_dict[vid] = vd
        else:
            # Merge waitlist info into existing venue entry
            existing = venue_dict[vid]
            if not existing.get('waitlist_gig_id'):
                existing['waitlist_id'] = vd['waitlist_id']
                existing['waitlist_position'] = vd['waitlist_position']
                existing['waitlist_total'] = vd['waitlist_total']
                existing['waitlist_gig_id'] = vd['waitlist_gig_id']
                existing['waitlist_gig_date'] = vd['next_gig_date']
                existing['waitlist_gig_start'] = vd.get('waitlist_gig_start')
                existing['waitlist_gig_end'] = vd.get('waitlist_gig_end')

    for pref in preferred:
        vid = pref['venue_id']
        if vid in venue_dict:
            venue_dict[vid]['status'] = pref['status']
            venue_dict[vid]['preferred_status'] = pref['status']
        else:
            # Venue with preferred status but no gigs yet
            venue_info = db.execute(
                text("SELECT id as venue_id, venue_name, address_line_1, address_line_2, city, state FROM venues WHERE id = :vid"),
                {"vid": vid}
            ).mappings().first()
            if venue_info:
                venue_dict[vid] = dict(venue_info)
                venue_dict[vid]['status'] = pref['status']
                venue_dict[vid]['preferred_status'] = pref['status']
                venue_dict[vid]['gigs_count'] = 0
        
        # Add override/default pay and frequency info
        if vid in venue_dict:
            venue_dict[vid]['pay_dollars_override'] = pref.get('pay_dollars_override')
            venue_dict[vid]['pay_cents_override'] = pref.get('pay_cents_override')
            venue_dict[vid]['frequency_days_override'] = pref.get('frequency_days_override')
    
    # Fetch venue defaults for all venues with preferred status
    pref_venue_ids = [p['venue_id'] for p in preferred]
    if pref_venue_ids:
        # Parameterized IN clause — never interpolate values into SQL
        param_names = [f":vid_{i}" for i in range(len(pref_venue_ids))]
        params = {f"vid_{i}": int(vid) for i, vid in enumerate(pref_venue_ids)}
        venue_defaults = db.execute(
            text(f"SELECT id, default_pay_dollars, default_pay_cents, artist_frequency_days FROM venues WHERE id IN ({','.join(param_names)})"),
            params
        ).mappings().all()
        defaults_map = {v['id']: dict(v) for v in venue_defaults}
        for vid, vdata in venue_dict.items():
            if vid in defaults_map:
                d = defaults_map[vid]
                vdata['venue_default_pay_dollars'] = d.get('default_pay_dollars', 0) or 0
                vdata['venue_default_pay_cents'] = d.get('default_pay_cents', 0) or 0
                vdata['venue_default_freq_days'] = d.get('artist_frequency_days', 0) or 0

    # Can this artist review this venue yet? One flag per row, from the same
    # function the POST enforces (`reviews.has_completed_gig`), so the button
    # and the endpoint cannot disagree.
    #
    # 2026-11-17, the owner: "Only artists that have completed a gig should be
    # shown the Rate Venue button... We don't want disgruntled artists who have
    # not played at a venue posting about how venue won't let them play."
    # `gigs_count` could not answer it: it counts booked slots whatever their
    # date, so a gig next month looked like a gig played.
    try:
        from backend.routes.reviews import has_completed_gig as _played
        for _vid, _vdata in venue_dict.items():
            _vdata["has_completed_gig"] = bool(_played(db, _vid, artist_id))
    except Exception as _e:
        logger.warning("venue review eligibility unavailable for artist %s: %s",
                       artist_id, _e)
        for _vdata in venue_dict.values():
            _vdata["has_completed_gig"] = False

    # Fetch avg_rating, review_count, and this artist's existing review for all venues
    all_venue_ids = list(venue_dict.keys())
    if all_venue_ids:
        r_param_names = [f":rvid_{i}" for i in range(len(all_venue_ids))]
        r_params = {f"rvid_{i}": int(vid) for i, vid in enumerate(all_venue_ids)}
        try:
            rating_rows = db.execute(
                text(f"""SELECT venue_id, ROUND(AVG(rating),1) as avg_rating, COUNT(*) as review_count
                         FROM venue_reviews WHERE venue_id IN ({','.join(r_param_names)}) AND is_visible=1
                         GROUP BY venue_id"""),
                r_params
            ).mappings().all()
            ratings_map = {r['venue_id']: dict(r) for r in rating_rows}
        except Exception:
            ratings_map = {}

        # Fetch this artist's own general review for each venue
        try:
            my_review_rows = db.execute(
                text(f"""SELECT venue_id, rating, review_text
                         FROM venue_reviews
                         WHERE gig_id IS NULL AND artist_id = :aid
                           AND venue_id IN ({','.join(r_param_names)})"""),
                {"aid": artist_id, **r_params}
            ).mappings().all()
            my_review_map = {r['venue_id']: dict(r) for r in my_review_rows}
        except Exception:
            my_review_map = {}

        for vid, vdata in venue_dict.items():
            r = ratings_map.get(vid)
            vdata['avg_rating'] = r['avg_rating'] if r else None
            vdata['review_count'] = r['review_count'] if r else 0
            my_r = my_review_map.get(vid)
            vdata['my_review'] = my_r if my_r else None

    # Part 10k: ban detection — a venue that banned this artist should surface
    # under "Banned Venues" regardless of any gig history. Overrides whatever
    # status was set above. (Venues with gigs but no preferred row keep
    # status='normal', which the frontend treats as the Non-Preferred bucket.)
    if venue_dict:
        ban_param_names = [f":bvid_{i}" for i in range(len(venue_dict))]
        ban_params = {f"bvid_{i}": int(vid) for i, vid in enumerate(venue_dict.keys())}
        ban_params["aid"] = artist_id
        banned_venue_ids = {row[0] for row in db.execute(
            text(f"SELECT venue_id FROM venue_artist_bans WHERE artist_id = :aid AND venue_id IN ({','.join(ban_param_names)})"),
            ban_params
        ).all()}
        for vid in banned_venue_ids:
            if vid in venue_dict:
                venue_dict[vid]['status'] = 'banned'
                venue_dict[vid]['preferred_status'] = 'banned'

    return list(venue_dict.values())


@router.get("/api/artists/{artist_id}/venues-played")
def get_venues_played(artist_id: int, db=Depends(get_db),
                      user=Depends(get_optional_user)):
    """PUBLIC — venues this artist has performed at (past booked gigs).

    Backs the "Venues" tab on artist-profile.html. Returns one row per
    unique venue with gig count + most-recent-gig date + a hero image
    when available. Ordered by most recent play first so fresh activity
    surfaces at the top.

    Filters:
      • gig_slots.artist_id = this artist AND status = 'booked'
        (post-backfill this covers both single- and multi-slot; see
        the /venues endpoint refactor note above for why the old
        two-query merge was collapsed).
      • gigs.date < today — future-dated bookings are "upcoming",
        not "played". Keeps the tab honest: what viewers see happened.
      • venues.deleted_at IS NULL — don't surface tombstoned venues.

    Anonymous access is intentional — this is public social proof.
    """
    rows = db.execute(text("""
        SELECT
            v.id                                             AS venue_id,
            v.venue_name,
            v.city,
            v.state,
            COUNT(DISTINCT g.id)                             AS gig_count,
            MAX(g.date)                                      AS last_played_date,
            (SELECT vu.slug FROM vanity_urls vu
              WHERE vu.entity_type = 'venue' AND vu.entity_id = v.id
              LIMIT 1)                                       AS vanity_slug,
            (SELECT vm.file_path FROM venue_media vm
              WHERE vm.venue_id = v.id
                AND vm.media_type = 'picture'
                AND vm.file_path IS NOT NULL
                AND vm.file_path != ''
              ORDER BY vm.display_order ASC, vm.id ASC
              LIMIT 1)                                       AS hero_image
        FROM gig_slots gs
        JOIN gigs   g ON g.id = gs.gig_id
        JOIN venues v ON v.id = g.venue_id
        WHERE gs.artist_id = :aid
          AND gs.status = 'booked'
          -- Bound, not `date('now')`, which is UTC and so hours AHEAD of
          -- every US venue: a night still in progress counted as played,
          -- and this public card list then claimed the act had played it.
          --
          -- This is the one query shape the per-venue narrowing cannot
          -- fix: the predicate runs BEFORE the GROUP BY below, so by the
          -- time there are rows to filter they are venues, not gigs, and
          -- a stale underlying gig is no longer visible. So it binds the
          -- most conservative date instead -- Hawaii's today, the
          -- earliest anywhere in the US, which a gig must predate to be
          -- past for EVERY venue. The residual error is under-inclusive
          -- by design: a venue appearing a few hours late is nothing
          -- next to claiming an act played a night still going on.
          AND g.date < :played_before
          AND v.deleted_at IS NULL
          -- 2026-10-15: a demo venue is not public social proof. This was
          -- the one public artist surface with no is_test gate, so the
          -- Fridays Past profile advertised "Venue Demo" to anonymous
          -- visitors while the gig list beside it correctly hid it.
          -- Same rule as /api/gigs/artist/{id}/public: admins see
          -- everything, and a demo venue's own people see their own venue.
          AND (:show_test = 1
               OR COALESCE(v.is_test, 0) = 0
               OR (:uid IS NOT NULL AND (
                     v.user_id = :uid
                     OR EXISTS (SELECT 1 FROM entity_users eu
                                 WHERE eu.entity_type = 'venue'
                                   AND eu.entity_id = v.id
                                   AND eu.user_id = :uid))))
        GROUP BY v.id, v.venue_name, v.city, v.state
        ORDER BY last_played_date DESC
    """), {"aid": artist_id,
           "show_test": 1 if to_admin_bool(getattr(user, "is_admin", None)) else 0,
           "played_before": _earliest_us_today(),
           "uid": getattr(user, "id", None)}).mappings().all()
    return {"venues": [dict(r) for r in rows], "total": len(rows)}


@router.get("/api/artists/{artist_id}/venues/{venue_id}/gigs")
def get_artist_venue_gigs(artist_id: int, venue_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    """Get all booked gigs for an artist at a specific venue (including slot bookings)"""
    
    # Jul 2026 refactor: collapsed the two-query merge (single-slot via
    # gigs.artist_id + multi-slot via gig_slots.artist_id, then Python
    # seen_ids dedup) into one slot-only query. Post-backfill every gig
    # has ≥1 gig_slots row, so the slot query returns the same rows the
    # gigs.artist_id query used to, without the dedup dance.
    slot_gigs = db.execute(
        text("""
            SELECT DISTINCT
                g.id, g.date, gs.start_time, gs.end_time, gs.pay, g.notes,
                'booked' as status, gs.artist_id, a.name as artist_name,
                g.title, g.artist_type, g.band_formats, g.styles,
                COALESCE(g.is_multi_slot, 0) as is_multi_slot,
                v.venue_name, v.address_line_1, v.address_line_2, v.city, v.state,
                gs.deal_type, gs.door_pct, gs.guarantee_cents,
                gs.door_receipts_cents, gs.settled_pay_cents, gs.settled_at
            FROM gig_slots gs
            JOIN gigs g ON gs.gig_id = g.id
            LEFT JOIN artists a ON gs.artist_id = a.id
            LEFT JOIN venues v ON g.venue_id = v.id
            WHERE gs.artist_id = :artist_id
                AND g.venue_id = :venue_id
                AND gs.status = 'booked'
            ORDER BY g.date ASC
        """),
        {"artist_id": artist_id, "venue_id": venue_id}
    ).mappings().all()

    result = [dict(g) for g in slot_gigs]
    
    # Add effective_pay (venue override for this artist) to each gig.
    # Override only applies when the artist is actively approved at this venue —
    # revoked/denied rows still carry the override columns from before, but the
    # per-artist negotiated rate no longer applies, so we filter status='approved'.
    pref = db.execute(
        text("SELECT pay_dollars_override, pay_cents_override FROM preferred_artists WHERE venue_id = :vid AND artist_id = :aid AND status = 'approved'"),
        {"vid": venue_id, "aid": artist_id}
    ).mappings().first()
    override_val = None
    if pref and pref.get("pay_dollars_override") is not None:
        override_val = float(pref["pay_dollars_override"]) + float(pref.get("pay_cents_override") or 0) / 100
    for g in result:
        pay = float(g.get("pay") or 0)
        if override_val is not None and override_val > pay:
            pay = override_val
        g["effective_pay"] = round(pay, 2)

    # Stamp pay_summary ONLY for door deals — the flat-pay summary
    # would just be "$<listed pay>" and would mask any venue override
    # (the frontend prefers pay_summary when present). Door deals
    # don't honor overrides (the guarantee is the contract), so the
    # door summary is always correct regardless of override state.
    try:
        from backend.routes.gigs import _enrich_pay_summary
        _door_only = [g for g in result
                      if str(g.get('deal_type') or '').lower() == 'door']
        if _door_only:
            _enrich_pay_summary(_door_only)
    except Exception:
        pass

    result.sort(key=lambda x: x.get('date', ''))
    return result

@router.get("/api/artists/{artist_id}/delete-preview")
def delete_artist_preview(artist_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    """Return everything the frontend needs to render a fully-informed
    delete-artist modal WITHOUT actually deleting:

      - `is_owner`: True only if this user created the artist (delegates get False)
      - `name`, `deleted_at`, `other_users_count`
      - `upcoming_gigs`: [{gig_id, date, venue_name}, ...] the tombstone will cancel
      - `live_txns`: [{status, date, venue_name, ...}, ...] that would BLOCK deletion (409)

    Modal uses `is_owner=False` to grey out the Delete button and show a
    "only the owner can delete" hint. Non-empty `live_txns` blocks and shows
    the mid-flight items so the user can act on them (contact support / wait
    for the payout scheduler / etc.) instead of just seeing a bare 409.
    """
    from backend.utils import utcnow_naive
    from backend.services.entity_delete import (
        count_other_team_members, list_live_transactions,
    )

    row = db.execute(text("""
        SELECT id, name, user_id, deleted_at
        FROM artists WHERE id = :aid
    """), {"aid": artist_id}).mappings().first()
    if not row:
        raise HTTPException(404, "Artist not found")

    # BUG FIX (Jul 2026 audit): access-gate BEFORE the tombstone short-circuit
    # so a random logged-in user can't confirm whether a given id is
    # tombstoned via the response shape. Since utils.check_artist_access now
    # rejects tombstones, we bypass it and manually check ownership +
    # entity_users for the tombstone case.
    is_owner = (row["user_id"] == user.id)
    _is_member = bool(db.execute(text(
        "SELECT 1 FROM entity_users WHERE entity_type='artist' AND entity_id=:aid AND user_id=:uid"
    ), {"aid": artist_id, "uid": user.id}).first())
    if not is_owner and not _is_member:
        raise HTTPException(403, "You don't have access to this artist")

    if row["deleted_at"]:
        # Already tombstoned — the modal shouldn't show any Delete button.
        return {
            "id": row["id"], "name": row["name"], "is_owner": False,
            "already_deleted": True,
            "other_users_count": 0, "upcoming_gigs": [], "live_txns": [],
        }

    # 2026-08-08 audit fix (same class as #5-7): outer `g.status IN (...)`
    # excludes partial multi-slot gigs (parent 'open' until last slot
    # books). Slot-side JOIN already scopes to gigs where this artist
    # holds an active slot; drop the outer filter so delete-preview
    # accurately shows the count of future gigs affected.
    upcoming = db.execute(text("""
        SELECT DISTINCT g.id as gig_id, g.date, v.venue_name
        FROM gigs g
        JOIN gig_slots gs ON gs.gig_id = g.id AND gs.artist_id = :aid
                         AND gs.status IN ('booked','awaiting_venue_contract','pending_contract','pending_venue_approval')
        LEFT JOIN venues v ON v.id = g.venue_id
        WHERE g.date >= :today
        ORDER BY g.date ASC
    """), {"aid": artist_id, "today": utcnow_naive().date().isoformat()}).mappings().all()

    return {
        "id": row["id"], "name": row["name"], "is_owner": is_owner,
        "already_deleted": False,
        "other_users_count": count_other_team_members(db, "artist", artist_id, user.id),
        "upcoming_gigs":    [dict(g) for g in upcoming],
        "live_txns":        list_live_transactions(db, "artist", artist_id),
    }


@router.delete("/api/artists/{artist_id}")
def delete_artist(artist_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    """SOFT-delete (tombstone) an artist. See services/entity_delete.delete_artist
    for the exact pipeline. Owner-only: delegated team members get 403.

    Historical rows (past gig_slots, settled transactions, reviews both
    directions) are PRESERVED so venue history keeps rendering "[Deleted]
    <name>" correctly. Future in-flight bookings are cancelled with
    counter-party notifications. Live (mid-flight) transactions block
    deletion with 409 — the frontend can preview these via GET
    /api/artists/{id}/delete-preview.
    """
    from backend.services.entity_delete import delete_artist as _delete_artist, _rm_tree
    try:
        # Audit fix (Jul 2026): _delete_artist returns the list of dirs
        # to remove AFTER commit. Doing it before meant a commit-fail =
        # media gone but artist row still live.
        _rm_paths = _delete_artist(db, artist_id, user.id) or []
        db.commit()
        for _p in _rm_paths:
            try:
                _rm_tree(_p)
            except Exception:
                pass
        return {"success": True}
    except HTTPException:
        db.rollback()
        raise
    except Exception as e:
        import logging as _log
        _log.getLogger("gigsfill.artists").exception(f"delete_artist failed for artist={artist_id} user={user.id}: {e}")
        db.rollback()
        raise HTTPException(500, "Failed to delete artist. Please try again.")

# ── how far this act will travel ──────────────────────────────────────
#
# 2026-12-03, the owner, of the Mile Radius box on the artist calendar:
# *"make it stick to that artist, if i'm logged in and set it to 100,
# always default that setting to 100."*
#
# On the ARTIST row, not in `localStorage`: one account can own several
# acts (CLAUDE.md, `_artist_for_user`), and browser storage would hand a
# three-band account one radius for all three and lose it on the next
# device. NULL means never chosen, which reads as the 20-mile default --
# so an act that has never touched the box is not pinned to whatever it
# happened to be the first time the page rendered.
#
# Deliberately NOT on `GET /api/artists/{id}`, which is the PUBLIC
# profile endpoint: how far a band will travel is the band's own setting
# and has no business in a public payload.

# The values and the two resolvers live in
# `services/gig_visibility.py`, beside `within_radius_sql`, which is the
# only thing that consumes them. They were defined here first and had to
# move the moment a SCHEDULER needed them: the weekly digest computes its
# own nearby list, and a scheduler module importing a FastAPI route
# module to read one integer is the dependency that eventually becomes a
# circular import. Re-exported, so every existing caller of
# `routes.artists.stored_calendar_radius` -- `list_gigs` is one -- keeps
# working.

from backend.services.gig_visibility import (        # noqa: E402
    CALENDAR_RADIUS_DEFAULT, CALENDAR_RADIUS_MIN, CALENDAR_RADIUS_MAX,
    clamp_calendar_radius, stored_calendar_radius)

@router.get("/api/artists/{artist_id}/calendar-radius")
def get_calendar_radius(artist_id: int, user=Depends(get_current_user),
                        db=Depends(get_db)):
    from backend.utils import check_artist_access
    check_artist_access(db, artist_id, user.id)
    return {"radius_miles": stored_calendar_radius(db, artist_id),
            "min": CALENDAR_RADIUS_MIN, "max": CALENDAR_RADIUS_MAX}


@router.put("/api/artists/{artist_id}/calendar-radius")
def set_calendar_radius(artist_id: int, data: dict,
                        user=Depends(get_current_user), db=Depends(get_db)):
    """Remember this act's radius. Clamped, never refused.

    A number box is not worth a 400: the field offers 1-100 and anything
    outside it is a typo or a stale page, both of which are better
    answered with the nearest legal value than with an error over a
    preference.
    """
    from backend.utils import check_artist_access
    check_artist_access(db, artist_id, user.id)
    n = clamp_calendar_radius((data or {}).get("radius_miles"))
    db.execute(
        text("UPDATE artists SET calendar_radius_miles = :n WHERE id = :a"),
        {"n": n, "a": artist_id})
    db.commit()
    return {"ok": True, "radius_miles": n}

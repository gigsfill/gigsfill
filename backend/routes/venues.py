from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import text
from backend.services.booking_mode import normalize as _bm_normalize
from backend.db import get_db
from backend.routes.auth import get_current_user, get_optional_user
from datetime import datetime
import logging
from backend.utils import coerce_frequency_days, to_admin_bool, utcnow_naive
from backend.rate_limiter import limiter

logger = logging.getLogger("gigsfill.venues")

from backend.services import gig_pay as _gp
from backend.services import notification_service as _nsvc_v
from backend.services.venue_clock import VenueClock as _VenueClock

router = APIRouter()

# CREATE
@router.post("/api/venues")
def create_venue(data: dict, user=Depends(get_current_user), db=Depends(get_db)):
    """v83: Create venue - EXACT copy of signup venue creation logic"""
    from backend.us_cities import find_city
    from backend.utils import DEFAULT_NOTES_TO_ARTISTS as _DEFAULT_NOTES
    
    # v83: DEBUG - Log all incoming data
    
    # Get required fields
    venue_name = data.get("venue_name", "").strip()
    if not venue_name:
        raise HTTPException(400, "Venue name required")
    
    address = data.get("address_line_1", "")
    city = data.get("city", "")
    state = data.get("state", "")
    zip_code = data.get("zip_code", "")
    description = data.get("description", "")
    
    # Parse default pay into dollars and cents
    # One splitter for create and edit (2026-11-20). Blank is now a real
    # answer -- NULL in both columns, rendered TBD -- so the old
    # `data.get("default_pay", "0")` default would have turned "not set"
    # into a $0 standing rate on every new venue.
    default_pay_dollars, default_pay_cents = split_default_pay(
        data.get("default_pay"))
    
    # See `coerce_frequency_days`: the column is INTEGER in name only.
    performance_frequency = coerce_frequency_days(
        data.get("performance_frequency_days"), default=30)
    capacity = data.get("capacity", 0)
    
    # Get amenity fields - EXACT match to signup
    has_stage = data.get("has_stage", 0)
    stage_width_ft = data.get("stage_width") or None
    stage_depth_ft = data.get("stage_depth") or None
    setup_location_description = data.get("setup_location") or None
    has_sound_equipment = data.get("has_sound_equipment", 0)
    sound_equipment_description = data.get("sound_equipment_desc") or None
    has_sound_engineer = data.get("has_sound_engineer", 0)
    sound_engineer_details = data.get("sound_engineer_details") or None
    has_lighting = data.get("has_lighting", 0)
    lighting_description = data.get("lighting_desc") or None
    load_in_out_details = data.get("load_in_out") or None
    bar_tab_details = data.get("bar_tab_details") or None
    food_tab_details = data.get("food_tab_details") or None
    
    # Arrival time fields
    arrival_time_type = data.get("arrival_time_type") or data.get("arrival_type") or "flexible"
    arrival_no_earlier_than_hour = data.get("arrival_no_earlier_than_hour") or data.get("arrival_hour") or None
    arrival_no_earlier_than_period = data.get("arrival_no_earlier_than_period") or data.get("arrival_period") or None
    
    # PRO certification
    pro_certified = 1 if data.get("pro_certified") else 0
    pro_certified_at = utcnow_naive().isoformat() if pro_certified else None
    
    # Geocode city to get coordinates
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
    # 2026-11-18 audit: there were two of these back to back, same query, two
    # different closing sentences, and which one a user saw depended on
    # whether they had filled in a city -- the first ran only when name, city
    # AND state were all truthy. The identical pair was removed from `signup`
    # in May 2026; this is the copy left behind. See routes/artists.py.
    dup_v = db.execute(text("""
        SELECT v.id, v.venue_name, v.city, v.state
        FROM venues v
        WHERE LOWER(v.venue_name) = LOWER(:n) AND LOWER(v.city) = LOWER(:c) AND UPPER(v.state) = UPPER(:s)
        LIMIT 1
    """), {"n": venue_name, "c": city or "", "s": state or ""}).mappings().first()
    if dup_v:
        raise HTTPException(409, f"A venue named '{dup_v['venue_name']}' already exists in {dup_v['city']}, {dup_v['state']}. If this is your venue, request access from the profile owner.")

    # Create venue profile - EXACT match to signup
    from backend.models import Venue
    venue = Venue(
        user_id=user.id,
        venue_name=venue_name,
        address_line_1=address,
        city=city,
        state=state,
        postal_code=zip_code
    )
    db.add(venue)
    db.commit()
    db.refresh(venue)
    
    # Add ALL fields via raw SQL - EXACT match to signup
    try:
        db.execute(
            text("""
                UPDATE venues 
                SET description = :desc,
                    default_pay_dollars = :pay_dollars,
                    default_pay_cents = :pay_cents,
                    artist_frequency_days = :freq,
                    venue_size = :cap,
                    latitude = :lat,
                    longitude = :lon,
                    has_stage = :has_stage,
                    stage_width_ft = :stage_width,
                    stage_depth_ft = :stage_depth,
                    setup_location_description = :setup_loc,
                    has_sound_equipment = :has_sound,
                    sound_equipment_description = :sound_desc,
                    has_sound_engineer = :has_engineer,
                    sound_engineer_details = :engineer_details,
                    has_lighting = :has_lighting,
                    lighting_description = :lighting_desc,
                    load_in_out_details = :load_details,
                    arrival_time_type = :arrival_type,
                    arrival_no_earlier_than_hour = :arrival_hour,
                    arrival_no_earlier_than_period = :arrival_period,
                    bar_tab_details = :bar_tab,
                    food_tab_details = :food_tab,
                    -- A new venue starts with a policy already written and
                    -- switched on (2026-11-16). A venue that sends its own
                    -- keeps it; the default only fills a silent payload.
                    notes_to_artists = COALESCE(:notes_to_artists, :notes_default),
                    notes_to_artists_visible = 1,
                    pro_certified = :pro_cert,
                    pro_certified_at = :pro_cert_at,
                    -- 2026-11-20: the links. Absent from creation since the
                    -- modal was cloned from signup in May, so a venue had
                    -- to re-enter all nine on the edit page afterwards --
                    -- which is exactly what happened with Aztec, and two
                    -- of them (YouTube, TikTok) were added the day before.
                    -- COALESCE so a client that omits one does not blank it.
                    website_url      = COALESCE(:website_url, website_url),
                    facebook_url     = COALESCE(:facebook_url, facebook_url),
                    instagram_url    = COALESCE(:instagram_url, instagram_url),
                    twitter_url      = COALESCE(:twitter_url, twitter_url),
                    youtube_url      = COALESCE(:youtube_url, youtube_url),
                    tiktok_url       = COALESCE(:tiktok_url, tiktok_url),
                    yelp_url         = COALESCE(:yelp_url, yelp_url),
                    google_maps_url  = COALESCE(:google_maps_url, google_maps_url),
                    address_line_2   = COALESCE(:address_line_2, address_line_2)
                WHERE id = :vid
            """),
            {
                "desc": description, 
                "pay_dollars": default_pay_dollars,
                "pay_cents": default_pay_cents,
                "freq": performance_frequency,
                "cap": capacity,
                "lat": latitude,
                "lon": longitude,
                "has_stage": has_stage,
                "stage_width": stage_width_ft,
                "stage_depth": stage_depth_ft,
                "setup_loc": setup_location_description,
                "has_sound": has_sound_equipment,
                "sound_desc": sound_equipment_description,
                "has_engineer": has_sound_engineer,
                "engineer_details": sound_engineer_details,
                "has_lighting": has_lighting,
                "lighting_desc": lighting_description,
                "load_details": load_in_out_details,
                "notes_to_artists": data.get("notes_to_artists") or None,
                "notes_default": _DEFAULT_NOTES,
                "arrival_type": arrival_time_type,
                "arrival_hour": arrival_no_earlier_than_hour,
                "arrival_period": arrival_no_earlier_than_period,
                "bar_tab": bar_tab_details,
                "food_tab": food_tab_details,
                "pro_cert": pro_certified,
                "pro_cert_at": pro_certified_at,
                # Empty string -> None, so a blank input is "not given"
                # rather than a stored empty link.
                **{k: ((data.get(k) or "").strip() or None)
                   for k in ("website_url", "facebook_url", "instagram_url",
                             "twitter_url", "youtube_url", "tiktok_url",
                             "yelp_url", "google_maps_url",
                             "address_line_2")},
                "vid": venue.id
            }
        )
        db.commit()
    except Exception as e:
        raise HTTPException(500, "Failed to save venue details. Please try again.")
    
    # ── the rate card (2026-11-20) ────────────────────────────────────
    #
    # The owner expected creation to capture *"the new pay fields for
    # solo, duo, etc"*. It did not -- the modal only ever sent one flat
    # Default Pay.
    #
    # Through `gig_pay.set_rate_card`, the same function the venue edit
    # page's PUT calls, so the two surfaces cannot price a venue
    # differently. Shape matches that PUT: {live_band: {...},
    # single: {...}} with blank meaning "not set".
    #
    # A blank cell stays blank on purpose. `get_rate_card`'s comment is
    # explicit that blank MEANS "use Default Pay", and that filling every
    # cell with that figure "would say nothing while looking like a
    # decision" -- so an all-blank card writes nothing at all and the
    # venue keeps the fallback.
    _card = data.get("rate_card") or {}
    if isinstance(_card, dict):
        try:
            from backend.services import gig_pay as _gp_rc

            def _cents(v):
                if v is None or str(v).strip() == "":
                    return None
                try:
                    return int(round(float(str(v).replace(",", "").strip()) * 100))
                except (TypeError, ValueError):
                    return None

            cells = []
            for lineup, val in (_card.get("live_band") or {}).items():
                c = _cents(val)
                if c is not None:
                    cells.append((_gp_rc.MULTI_LINEUP_TYPE, lineup, c))
            for at, val in (_card.get("single") or {}).items():
                c = _cents(val)
                if c is not None:
                    cells.append((at, None, c))
            if cells:
                _gp_rc.set_rate_card(db, venue.id, cells)
                db.commit()
        except Exception as _rc_err:
            # Never fail the whole creation over the rate card: the venue
            # exists by now, and it can be set on the edit page. Logged
            # rather than swallowed so it is not invisible.
            logger.warning(f"[CREATE_VENUE] rate card skipped for "
                           f"venue {venue.id}: {_rc_err}")

    # Add creator as owner in entity_users
    db.execute(
        text("""
            INSERT INTO entity_users (entity_type, entity_id, user_id, role, added_by_user_id, created_at)
            VALUES ('venue', :entity_id, :user_id, 'owner', :user_id, CURRENT_TIMESTAMP)
        """),
        {"entity_id": venue.id, "user_id": user.id}
    )
    db.commit()
    
    return {"id": venue.id}

# ✅ NEW: Public venue listing for artists
@router.get("/api/venues/public")
@limiter.limit("30/minute")
def list_public_venues(request: Request, city: str = None, state: str = None,
                       radius: int = 20, q: str = None,
                       user=Depends(get_optional_user), db=Depends(get_db)):
    """Public endpoint for artists to discover venues.

    Rate-limited (Jul 1 2026 audit fix): 30/min per IP prevents catalog
    scraping via anonymous traffic. Legitimate browsers hit this once
    per navigation.

    2026-11-19, the owner: *"hide Test venues from this venues search.
    they should not be found anywhere except for me."* This was the last
    artist-facing venue list with no `is_test` gate -- and it had gone
    unnoticed because nothing linked to the page that calls it, so
    "Venue Demo" and "Venue Demo 2" were about to appear beside real
    venues the moment the Find Venues link shipped.

    The rule is not new; it is copied from
    `/api/artists/{id}/venues/played` and `/api/gigs/artist/{id}/public`
    rather than restated: admins see everything, a demo venue's own
    people see their own venue, and nobody else sees it at all.

    **2026-11-19: this no longer returns the catalog.** The owner: *"i
    don't want anyone to see all venues no matter what. they can search
    by city and that's it. if city is blank, just return blank results."*

    Hiding it in the UI was not enough -- the page fetched every venue
    and filtered locally, so the whole list was one devtools tab away. So:

      * no `city` and no `q` -> **empty list**, not everything;
      * `city` (+ optional `state`) -> venues within `radius` miles of
        that city, measured here so venue coordinates are never
        serialised to the client at all;
      * `q` -> a name search, capped, for the external-gig venue box that
        used to pull the whole list to match names in the browser.

    An unknown city returns empty rather than falling back to everything:
    a typo must not open the catalog.
    """

    from backend.us_cities import find_city as _find_city

    _q = (q or "").strip()
    _city = (city or "").strip()
    if not _city and not _q:
        # The deliberate answer to a blank search. Not an error -- the
        # page asks on first load, before anyone has typed anything.
        return []

    _center = None
    if _city:
        try:
            _center = _find_city(_city, (state or "").strip() or None)
        except Exception as _ce:
            logger.warning("venue search: city lookup failed for %r: %s", _city, _ce)
            _center = None
        if not _center:
            # A city we cannot place. Empty, never everything.
            return []
    rows = db.execute(
        text("""
            SELECT
                id,
                venue_name,
                description,
                address_line_1,
                city,
                state,
                venue_size,
                has_stage,
                has_sound_equipment,
                has_lighting,
                has_sound_engineer,
                default_pay_dollars,
                default_pay_cents,
                -- Selected ONLY to measure the radius below. Stripped from
                -- every row before this function returns: a venue's exact
                -- coordinates are not something a search result needs.
                latitude,
                longitude
            FROM venues
            WHERE COALESCE(payment_status, 'active') != 'suspended'
              AND deleted_at IS NULL
              AND (:show_test = 1
                   OR COALESCE(is_test, 0) = 0
                   OR (:uid IS NOT NULL AND (
                         user_id = :uid
                         OR EXISTS (SELECT 1 FROM entity_users eu
                                     WHERE eu.entity_type = 'venue'
                                       AND eu.entity_id = venues.id
                                       AND eu.user_id = :uid))))
              -- 2026-11-23, the owner: *"fridays past still sees Wolfe
              -- Canyon, so i dont think theyre hidden from everyone."*
              -- They were not: the live gate had gone on the two GIG
              -- lists and not on the venue list itself, which is the
              -- surface "Find Venues" actually reads. Beside the
              -- `is_test` clause, not instead of it -- the two flags
              -- hide for different reasons and a venue can be both.
              --
              -- **NO owner escape hatch on this one, unlike the
              -- `is_test` clause above**, and that difference is the
              -- whole reason the report came in twice.
              --
              -- The owner's account holds Fridays Past (an artist) AND
              -- Wolfe Canyon (the venue). An account-level "you own the
              -- place" clause therefore answered yes, and the venue they
              -- had just hidden kept appearing on the artist-facing
              -- list. `gig_visibility.roster_only_sql` documents the
              -- identical trap at length from 2026-11-22: on an
              -- artist-facing surface the viewer is acting AS an artist,
              -- and who their account happens to own elsewhere is not
              -- the question being asked.
              --
              -- Nothing is lost by dropping it here: this endpoint feeds
              -- `venue-discovery.html` ("Find Venues") and the
              -- venue-name autocomplete, both of which are artists
              -- looking for SOMEBODY ELSE'S venue. A venue's own people
              -- reach their venue through `/api/my/venues` (the account
              -- switcher) and their own dashboard, neither of which
              -- comes through here.
              --
              -- And no roster hatch either. Built briefly on
              -- 2026-11-23 and taken straight back out, the owner:
              -- *"1 no, if venue is hidden, nobody sees it thats the
              -- point. then the venue can create draft gigs nobody sees
              -- until they publish them."* Right -- `is_draft` is the
              -- per-gig tool for building a calendar in private, and a
              -- hidden VENUE is the stronger statement, so it takes no
              -- exceptions at all.
              AND COALESCE(is_live, 1) = 1
            ORDER BY venue_name ASC
        """),
        {"show_test": 1 if to_admin_bool(getattr(user, "is_admin", None)) else 0,
         "uid": getattr(user, "id", None)},
    ).mappings().all()

    # ── narrow here, not in the browser ──────────────────────────────
    import math

    out = []
    for r in rows:
        d = dict(r)
        lat, lon = d.pop("latitude", None), d.pop("longitude", None)
        if _center:
            if lat is None or lon is None:
                continue                      # cannot place it, so do not offer it
            # Same haversine as the radius blast in routes/gigs.py.
            _r = 3958.8
            p1, p2 = math.radians(_center["lat"]), math.radians(lat)
            dp = p2 - p1
            dl = math.radians(lon - _center["lon"])
            a = (math.sin(dp / 2) ** 2
                 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2)
            # Clamped here, not trusted from the query string: `max="100"`
            # in the markup is a hint a browser enforces and a curl does
            # not, and the whole point of this endpoint is that no caller
            # can widen its way to the catalog (2026-11-19).
            _miles = min(100, max(0, int(radius or 20)))
            if _r * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a)) > max(1, _miles):
                continue
        if _q and _q.lower() not in (d.get("venue_name") or "").lower():
            continue
        out.append(d)

    # A name search is a lookup, not a listing: cap it so `q=a` cannot be
    # used to walk the catalog a letter at a time.
    if _q and not _center:
        out = out[:25]
    return out

# v97: Public single venue endpoint for profile viewing
@router.get("/api/venues/{venue_id}/public")
@limiter.limit("60/minute")
def get_venue_public(venue_id: int, request: Request, gig_id: int = None,
                     user=Depends(get_optional_user), db=Depends(get_db)):
    # 2026-11-23: a venue that has not switched itself live has no public
    # profile either -- a direct link or a walked id would otherwise show
    # the page the venue list has just stopped listing. 404 rather than
    # 403, matching `block_if_draft`: a venue that is not public should
    # not be confirmable as existing.
    from backend.services.gig_visibility import block_if_venue_hidden
    block_if_venue_hidden(db, venue_id,
                          user_id=(getattr(user, "id", None) if user else None))
    """Public endpoint to view any venue profile.

    Audit fix (Jun 2026): `user_id` was exposed in the response,
    enabling venue→user enumeration from anonymous traffic.
    Authed routes still surface user_id where needed; only the
    public endpoint drops it.

    Rate-limited (Jul 1 2026 audit fix): 60/min per IP. Public profile
    views are common (one per navigation) but bulk enumeration is not.

    2026-08-07: added `viewer_is_artist` flag so the profile page can
    reveal the "Gig Details" tab (stage, sound, lighting, pay, tabs,
    etc.) to logged-in artist users only. Anonymous and venue-only
    visitors see the current lean public view. Uses `get_optional_user`
    (returns None for anonymous) + a one-shot query that returns true
    when the caller owns or is an entity_user of at least one artist.

    2026-11-19: **pass `gig_id` whenever the caller is looking at one
    gig.** The sixteen spec fields are read `FROM venues` here, which is
    exactly what `services/gig_spec` exists to prevent: a venue that ticks
    "this gig differs from my usual venue setup" was still described to the
    artist by its standing answers. An artist opening "Venue Gig Details"
    from a gig with a PA laid on for the night read "bring your own", and
    worse in the other direction -- "PA provided" on a night it was not,
    so they arrive with nothing. Same bug as the booking emails carried
    until earlier today; this was the surface left over, flagged then
    because it is reached from six places and needed the gig threading
    through rather than a patch.

    The gig must belong to THIS venue. Without that check a crafted
    `gig_id` would paint another venue's overrides onto this one's profile.
    """
    row = db.execute(
        text("""
            SELECT
                id,
                venue_name,
                description,
                address_line_1,
                address_line_2,
                city,
                state,
                postal_code,
                venue_size,
                has_stage,
                stage_width_ft,
                stage_depth_ft,
                setup_location_description,
                has_sound_equipment,
                sound_equipment_description,
                has_sound_engineer,
                sound_engineer_details,
                has_lighting,
                lighting_description,
                load_in_out_details,
                arrival_time_type,
                arrival_no_earlier_than_hour,
                arrival_no_earlier_than_period,
                default_pay_dollars,
                default_pay_cents,
                bar_tab_details,
                food_tab_details,
                notes_to_artists,
                COALESCE(notes_to_artists_visible, 1) AS notes_to_artists_visible,
                artist_frequency_days,
                website_url,
                COALESCE(website_public, 0) as website_public,
                instagram_url,
                facebook_url,
                twitter_url,
                youtube_url,
                tiktok_url,
                yelp_url,
                google_maps_url,
                social_order,
                pro_certified,
                -- 2026-10-01: safe to expose publicly. Rating already
                -- appears on venue cards, and the hero fields are just a
                -- pointer to one of the venue's own public images.
                avg_rating,
                review_count,
                hero_media_id,
                hero_focal_x,
                hero_focal_y,
                hero_zoom,
                hero_ratio,
                hero_logo_overlay,
                hero_logo_opacity,
                hero_logo_scale,
                hero_logo_x,
                hero_logo_y,
                hero_video_path,
                hero_video_poster,
                COALESCE(hero_motion, 0) AS hero_motion
            FROM venues
            WHERE id = :id
              AND deleted_at IS NULL
        """),
        {"id": venue_id}
    ).mappings().first()

    if not row:
        raise HTTPException(404)

    viewer_is_artist = False
    if user is not None:
        _hit = db.execute(
            text("""SELECT 1 FROM artists a
                    WHERE a.deleted_at IS NULL
                      AND (a.user_id = :uid OR EXISTS (
                        SELECT 1 FROM entity_users eu
                        WHERE eu.entity_type = 'artist'
                          AND eu.entity_id = a.id
                          AND eu.user_id = :uid
                      ))
                    LIMIT 1"""),
            {"uid": user.id}
        ).first()
        viewer_is_artist = bool(_hit)

    out = dict(row)
    out["viewer_is_artist"] = viewer_is_artist
    # The gig's own spec, when the caller named a gig and may see the spec
    # at all. Applied BEFORE the non-artist strip below, so this adds no
    # field a non-artist did not already have stripped.
    out["gig_spec_applied"] = False
    if gig_id and viewer_is_artist:
        try:
            _owns = db.execute(
                text("SELECT 1 FROM gigs WHERE id = :g AND venue_id = :v"),
                {"g": int(gig_id), "v": venue_id},
            ).first()
            if _owns:
                from backend.services.gig_spec import FIELDS as _SPEC_FIELDS
                from backend.services.gig_spec import apply_to_venue
                _before = dict(out)
                out = apply_to_venue(db, int(gig_id), out)
                # Whether anything actually DIFFERS, not merely whether the
                # venue ticked the box: the form prefills from the venue, so
                # a gig can carry a complete copy that happens to match. The
                # UI uses this to caption the panel, and captioning an
                # identical spec as "differs" teaches artists to ignore it.
                out["gig_spec_applied"] = any(
                    out.get(f) != _before.get(f) for f in _SPEC_FIELDS)
        except Exception as _spec_err:
            logger.warning("gig spec overlay skipped for venue %s gig %s: %s",
                           venue_id, gig_id, _spec_err)
    # 2026-08-21: expose Free Trial state so the gig modal can render a
    # "GigsFill isn't processing payment — arrange directly with venue"
    # banner BEFORE the artist books, not just in Payments history after.
    # Safe to leak publicly: it's a binary flag, no PII.
    try:
        _ft = db.execute(
            text("SELECT payments_suspended FROM venue_payment_overrides WHERE venue_id = :vid"),
            {"vid": venue_id}
        ).mappings().first()
        out["is_free_trial"] = bool(_ft and _ft.get("payments_suspended"))
    except Exception:
        out["is_free_trial"] = False
    # 2026-11-15: a venue that prices by lineup has a Default Pay figure
    # that is only the fallback for an unpriced rung -- Venue Demo's is
    # $150 while its gigs pay $200-$400 -- so the artist-facing "Default
    # Pay" row was quoting a number no gig uses, in the one place an artist
    # compares venues. Publish the card's range alongside it; the UI shows
    # this instead when present. No new exposure: `default_pay_dollars`
    # already rides on this payload, and every rung is on every gig the
    # venue posts.
    try:
        _lb = (_gp.rate_card(db, venue_id) or {}).get(_gp.MULTI_LINEUP_TYPE) or {}
        _cells = [c for c in _lb.values() if c is not None]
        if _cells:
            _lo, _hi = min(_cells), max(_cells)
            out["lineup_pay_low_cents"] = int(_lo)
            out["lineup_pay_high_cents"] = int(_hi)
            out["lineup_pay_text"] = (
                f"${_lo / 100:,.2f}" if _lo == _hi
                else f"${_lo / 100:,.2f} – ${_hi / 100:,.2f}")
    except Exception:
        pass
    # 2026-08-08 audit fix (finding #11): the endpoint was returning the
    # gated fields to every caller and only the UI hid them, defeating
    # the whole "artist-only Gig Details" gate — an anonymous scraper
    # could enumerate /api/venues/{id}/public and harvest the full
    # venue-ops catalog (rig / pay / bar-food tabs / arrival policy).
    # Enforce server-side: when the caller is NOT an artist, strip the
    # sensitive fields. Non-artist authenticated users and anonymous
    # visitors still get the lean public view (name / address / bio /
    # social / PRO flag / capacity) — nothing new is hidden that the
    # site had public before we added viewer_is_artist.
    if not viewer_is_artist:
        for _gated in (
            "has_stage", "stage_width_ft", "stage_depth_ft",
            "setup_location_description",
            "has_sound_equipment", "sound_equipment_description",
            "has_sound_engineer", "sound_engineer_details",
            "has_lighting", "lighting_description",
            "load_in_out_details",
            "arrival_time_type",
            "arrival_no_earlier_than_hour",
            "arrival_no_earlier_than_period",
            "default_pay_dollars", "default_pay_cents",
            "lineup_pay_low_cents", "lineup_pay_high_cents", "lineup_pay_text",
            "bar_tab_details", "food_tab_details",
            # 2026-11-16: the venue's house policies, written for artists.
            # Stripped here and not merely hidden by the UI, for the reason
            # the comment above gives -- the endpoint is public, so a field
            # the UI hides is still a field a scraper reads.
            "notes_to_artists", "notes_to_artists_visible",
            "artist_frequency_days",
        ):
            out.pop(_gated, None)
    elif not out.get("notes_to_artists_visible"):
        # Switched off. Drop the TEXT, not merely the flag -- a hidden
        # policy that still rides along in the payload is a policy the
        # artist's browser was handed, which is the thing Show/Hide is for.
        out.pop("notes_to_artists", None)
    return out

# LIST (PROFILE PAGE) - MOVED TO me.py (supports display_order and entity_users)
# @router.get("/api/my/venues")
# def my_venues(user=Depends(get_current_user), db=Depends(get_db)):
#     rows = db.execute(
#         text("""
#             SELECT id, venue_name as name
#             FROM venues
#             WHERE user_id = :uid
#             ORDER BY id DESC
#         """),
#         {"uid": user.id}
#     ).mappings().all()
#
#     return [dict(row) for row in rows]

# GET SINGLE
@router.get("/venues/{venue_id}")
def get_venue(venue_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    # v97: Check ownership OR entity_users access
    row = db.execute(
        text("""
            SELECT v.*
            FROM venues v
            WHERE v.id = :id 
              AND (
                v.user_id = :uid
                OR EXISTS (
                  SELECT 1 FROM entity_users eu 
                  WHERE eu.entity_type = 'venue' 
                  AND eu.entity_id = v.id 
                  AND eu.user_id = :uid
                )
              )
        """),
        {"id": venue_id, "uid": user.id}
    ).mappings().first()

    if not row:
        raise HTTPException(404)

    return dict(row)

# GET SINGLE WITH /api/ PREFIX - FOR FRONTEND
@router.get("/api/venues/{venue_id}")
def get_venue_api(venue_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    """Frontend uses /api/ prefix - returns ALL venue fields including default_pay_dollars and default_pay_cents"""
    # v97: Check ownership OR entity_users access
    row = db.execute(
        text("""
            SELECT v.*
            FROM venues v
            WHERE v.id = :id 
              AND (
                v.user_id = :uid
                OR EXISTS (
                  SELECT 1 FROM entity_users eu 
                  WHERE eu.entity_type = 'venue' 
                  AND eu.entity_id = v.id 
                  AND eu.user_id = :uid
                )
              )
        """),
        {"id": venue_id, "uid": user.id}
    ).mappings().first()

    if not row:
        raise HTTPException(404)

    out = dict(row)
    # The editor prefills this for a venue whose note was never set (NULL,
    # as distinct from a note the venue cleared on purpose). Sent from here
    # so the page does not carry its own copy of the wording -- see
    # utils.DEFAULT_NOTES_TO_ARTISTS.
    from backend.utils import DEFAULT_NOTES_TO_ARTISTS as _dn
    out["notes_to_artists_default"] = _dn
    return out

# ✅ NEW: Get venue frequency (PUBLIC - for artists)
@router.get("/api/venues/{venue_id}/frequency")
def get_venue_frequency(venue_id: int, db=Depends(get_db)):
    """Public endpoint to get venue frequency limit"""
    row = db.execute(
        text("""
            SELECT artist_frequency_days
            FROM venues
            WHERE id = :id
        """),
        {"id": venue_id}
    ).mappings().first()

    if not row:
        raise HTTPException(404, "Venue not found")

    # Return 0 if null (no frequency restriction)
    return {
        "artist_frequency_days": row["artist_frequency_days"] or 0
    }

def split_default_pay(raw):
    """A typed Default Pay as `(dollars, cents)`, or `(None, None)` for blank.

    2026-11-20, the owner: *"can Default Pay be set to TBD? I feel like if
    any pay field is blank, it should be set to TBD. Default Pay should
    also."* So the field is one box now and blank is a real answer -- NULL
    in both columns, which every pay surface renders as TBD.

    `round`, not `int`: binary float arrives short of the decimal the venue
    typed ($300.07 is 300.0699999...), and truncating stored 300/06. The
    carry handles a rounded 100 being a whole dollar.

    A typed ZERO is a figure and stays one: `(0, 0)`, not `(None, None)`.
    That is the distinction this whole three-state rule exists for -- a
    charity rate is an answer, an empty box is not.
    """
    if raw is None:
        return None, None
    txt = str(raw).replace(",", "").replace("$", "").strip()
    if txt == "" or txt == ".":
        return None, None
    try:
        f = float(txt)
    except (TypeError, ValueError):
        return None, None
    dollars = int(f)
    cents = round((f - dollars) * 100)
    if cents >= 100:
        dollars += cents // 100
        cents = cents % 100
    return dollars, cents


# UPDATE (SAFE AUTOSAVE)
def _truthy_flag(v) -> bool:
    """`True` for the handful of shapes a checkbox can arrive as.

    Not `bool(v)`: the string `"false"` is truthy in Python, which is the
    bug CLAUDE.md records shipping once already for `is_admin`.
    """
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() in ("1", "true", "yes", "on", "live",
                                      "active")


@router.put("/api/venues/{venue_id}")
@router.put("/venues/{venue_id}")  # Keep old route for compatibility
# Audit fix (May 2026 part 3): autosaved on every keystroke (debounced
# ~600ms in venue.edit.js). A misbehaving client could hammer this without
# a limit. 60/minute is generous for normal editing but caps abuse.


@limiter.limit("60/minute")
def update_venue(venue_id: int, data: dict, request: Request,
                 user=Depends(get_current_user), db=Depends(get_db)):
    from backend.us_cities import find_city
    
    
    # v96: Check access via ownership OR entity_users
    # Also pull venue_name + stripe_customer_id so we can detect a
    # rename after the UPDATE and mirror the new name into Stripe
    # (otherwise the Stripe dashboard + hosted invoices + receipts
    # keep the old name indefinitely — see fix Jul 20 2026).
    #
    # Jul 21 2026 hotfix: `stripe_customer_id` lives on
    # `entity_payment_settings`, NOT on `venues` — the earlier
    # `v.stripe_customer_id` reference blew up with `no such column`
    # and 500'd every save (nobody could rename a venue). LEFT JOIN
    # via entity_type + entity_id to grab it.
    current_venue = db.execute(
        text("""
            SELECT v.city, v.state, v.venue_name, eps.stripe_customer_id,
                   v.booking_mode
              FROM venues v
              LEFT JOIN entity_payment_settings eps
                ON eps.entity_type = 'venue' AND eps.entity_id = v.id
             WHERE v.id = :id
             AND (
                 v.user_id = :uid
                 OR EXISTS (
                     SELECT 1 FROM entity_users eu
                     WHERE eu.entity_type = 'venue'
                     AND eu.entity_id = v.id
                     AND eu.user_id = :uid
                 )
             )
        """),
        {"id": venue_id, "uid": user.id}
    ).first()

    if not current_venue:
        raise HTTPException(403)

    # Use current values if not provided in update
    (current_city, current_state, _prior_venue_name, _stripe_customer_id,
     _prior_booking_mode) = current_venue

    # 2026-10-01: cover photo + framing, same contract as artists. The
    # media id is validated below against THIS venue's own uploads before
    # it reaches the UPDATE.
    _hero_media_id = None
    if "hero_media_id" in data:
        _raw = data.get("hero_media_id")
        if _raw in (None, "", 0, "0"):
            db.execute(text("UPDATE venues SET hero_media_id = NULL WHERE id = :id"),
                       {"id": venue_id})
        else:
            try:
                _cand = int(_raw)
            except (TypeError, ValueError):
                raise HTTPException(400, "hero_media_id must be a number")
            _owned = db.execute(
                # 'profile' included: a venue's logo is a legitimate hero
                # choice, same as on the artist side.
                text("SELECT id FROM venue_media WHERE id = :mid AND venue_id = :vid "
                     "AND media_type IN ('picture', 'profile')"),
                {"mid": _cand, "vid": venue_id},
            ).first()
            if not _owned:
                raise HTTPException(400, "That image does not belong to this venue")
            _hero_media_id = _cand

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

    # Floor of 1.0 = exactly "cover"; below it the hero would show bare
    # background at the edges.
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
    _motion = None
    if "hero_motion" in data:
        _motion = 1 if data.get("hero_motion") in (True, 1, "1", "true", "True") else 0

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

    params = {
        "id": venue_id,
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
        "venue_name": data.get("venue_name"),
        # The name an artist sees as this venue's contact on a contract
        # (2026-11-24). NULL leaves it alone, like every other field here;
        # an empty string CLEARS it, which falls the contract back to the
        # account holder's name -- so "" has to reach the column rather
        # than being coalesced away.
        # Superseded by the four below; nothing reads it any more.
        "booking_contact": (data.get("booking_contact")
                            if data.get("booking_contact") is not None
                            else None),
        # The contact a contract prints (2026-11-24). NULL leaves a value
        # alone, like every field here; "" CLEARS it, which falls that one
        # back to the account value -- so "" has to reach the column
        # rather than being coalesced away.
        # Named for their columns, not shortened: `test_venue_creation_
        # captures_everything` reads the editable field list OUT of this
        # statement's bind names, so `:cc_first` invented a venue field
        # called `cc_first` and the guard asked why it could not be set at
        # signup.
        "contract_contact_first": data.get("contract_contact_first"),
        "contract_contact_last":  data.get("contract_contact_last"),
        "contract_contact_email": data.get("contract_contact_email"),
        "contract_contact_phone": data.get("contract_contact_phone"),
        "description": data.get("description"),
        "address_line_1": data.get("address_line_1"),
        "address_line_2": data.get("address_line_2"),
        "city": data.get("city"),
        "state": data.get("state"),
        "postal_code": data.get("postal_code"),
        "venue_size": data.get("venue_size"),
        "has_stage": data.get("has_stage"),
        "stage_width_ft": data.get("stage_width_ft"),
        "stage_depth_ft": data.get("stage_depth_ft"),
        "setup_location_description": data.get("setup_location_description"),
        "has_sound_equipment": data.get("has_sound_equipment"),
        "sound_equipment_description": data.get("sound_equipment_description"),
        "has_sound_engineer": data.get("has_sound_engineer"),
        "sound_engineer_details": data.get("sound_engineer_details"),
        "has_lighting": data.get("has_lighting"),
        "lighting_description": data.get("lighting_description"),
        "load_in_out_details": data.get("load_in_out_details"),
        "arrival_time_type": data.get("arrival_time_type"),
        "arrival_no_earlier_than_hour": data.get("arrival_no_earlier_than_hour"),
        "arrival_no_earlier_than_period": data.get("arrival_no_earlier_than_period"),
        # A single `default_pay` wins when sent: the form is one box now,
        # and the server owns the split so the PUT and the two creation
        # paths cannot disagree about the cents again. Blank -> NULL in
        # both columns -> TBD everywhere.
        "default_pay_dollars": (
            split_default_pay(data.get("default_pay"))[0]
            if "default_pay" in data else data.get("default_pay_dollars")),
        "default_pay_cents": (
            split_default_pay(data.get("default_pay"))[1]
            if "default_pay" in data else data.get("default_pay_cents")),
        "bar_tab_details": data.get("bar_tab_details"),
        "food_tab_details": data.get("food_tab_details"),
        "notes_to_artists": data.get("notes_to_artists"),
        # Same 0/1/None coercion website_public uses: None leaves the
        # stored value alone, 0 or 1 is an explicit switch.
        "notes_to_artists_visible": (
            None if data.get("notes_to_artists_visible") is None
            else (1 if int(data.get("notes_to_artists_visible") or 0) else 0)),
        # None leaves the stored rule alone under the COALESCE below,
        # which is also where an unreadable value lands -- a junk PUT
        # must not silently reset a rule the venue never retyped.
        "artist_frequency_days": coerce_frequency_days(
            data.get("artist_frequency_days")),
        "website_url": data.get("website_url"),
        # 2026-09-14: same 0/1/None coercion for website_public. None →
        # COALESCE preserves the stored value; 0 or 1 → explicit toggle.
        "website_public": (None if data.get("website_public") is None
                           else (1 if bool(data.get("website_public")) else 0)),
        "facebook_url": data.get("facebook_url"),
        "instagram_url": data.get("instagram_url"),
        "twitter_url": data.get("twitter_url"),
        "youtube_url": data.get("youtube_url"),
        "tiktok_url": data.get("tiktok_url"),
        "yelp_url": data.get("yelp_url"),
        "google_maps_url": data.get("google_maps_url"),
        "social_order": data.get("social_order"),
        "pro_certified": data.get("pro_certified"),
        "pro_certified_at": data.get("pro_certified_at"),
        "auto_flyers": data.get("auto_flyers"),
        "default_flyer_template_id": data.get("default_flyer_template_id"),
        # 2026-08-10: same-day booking approval gate — moved from
        # per-user email pref to per-venue policy. Editable on the
        # venue's Email Notifications tab.
        "require_same_day_approval": data.get("require_same_day_approval"),
        # 2026-11-20 (Phase 1): how this venue fills its dates.
        # NORMALISED, never passed through: an unrecognized string would
        # otherwise sit in the column, and `booking_mode.normalize` reads
        # anything unknown as `artist_books` -- so a typo here would look
        # like the toggle silently not working rather than like bad data.
        # None means "not submitted", which the COALESCE below leaves
        # alone, so an older client that does not send the field cannot
        # reset a venue's mode.
        "booking_mode": (
            _bm_normalize(data.get("booking_mode"))
            if data.get("booking_mode") is not None else None),
        # 2026-09-29: venue elects to cover the artist's share of the
        # platform fee. Only ever moves cost off the artist; the
        # platform take is unchanged.
        "absorbs_artist_fee": data.get("absorbs_artist_fee"),
        # 2026-11-23, the owner: *"i want venue to have complete control
        # to fully setup their account and calendar, then the switch this
        # setting and they are live to the world."*
        #
        # The venue's own switch, so it goes through this endpoint beside
        # its other preferences rather than through admin. Coerced to 0/1
        # and left ALONE when absent (the COALESCE below), so an older
        # client that does not send the field cannot take a live venue
        # off the site.
        "is_live": (None if data.get("is_live") is None
                    else (1 if _truthy_flag(data.get("is_live")) else 0)),
    }
    
    # Geocode city to get coordinates
    # Use current values if not in update data
    geocode_city = params["city"] if params["city"] is not None else current_city
    geocode_state = params["state"] if params["state"] is not None else current_state
    
    if geocode_city and geocode_state:
        city_data = find_city(geocode_city, geocode_state)
        if city_data:
            params["latitude"] = city_data["lat"]
            params["longitude"] = city_data["lon"]
        else:
            # Try without state as fallback
            city_data = find_city(geocode_city)
            if city_data:
                params["latitude"] = city_data["lat"]
                params["longitude"] = city_data["lon"]
            else:
                # If city field is being actively updated, reject invalid city
                if params["city"] is not None:
                    raise HTTPException(400, "This city is either misspelled or too small for our system. Please enter the closest big city to yours.")
                params["latitude"] = None
                params["longitude"] = None
    else:
        params["latitude"] = None
        params["longitude"] = None

    db.execute(
    text("""
        UPDATE venues SET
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
            venue_name = COALESCE(:venue_name, venue_name),
            booking_contact = COALESCE(:booking_contact, booking_contact),
            contract_contact_first = COALESCE(:contract_contact_first, contract_contact_first),
            contract_contact_last  = COALESCE(:contract_contact_last,  contract_contact_last),
            contract_contact_email = COALESCE(:contract_contact_email, contract_contact_email),
            contract_contact_phone = COALESCE(:contract_contact_phone, contract_contact_phone),
            description = COALESCE(:description, description),
            address_line_1 = COALESCE(:address_line_1, address_line_1),
            address_line_2 = COALESCE(:address_line_2, address_line_2),
            city = COALESCE(:city, city),
            state = COALESCE(:state, state),
            postal_code = COALESCE(:postal_code, postal_code),
            venue_size = COALESCE(:venue_size, venue_size),
            has_stage = COALESCE(:has_stage, has_stage),
            stage_width_ft = COALESCE(:stage_width_ft, stage_width_ft),
            stage_depth_ft = COALESCE(:stage_depth_ft, stage_depth_ft),
            setup_location_description = COALESCE(:setup_location_description, setup_location_description),
            has_sound_equipment = COALESCE(:has_sound_equipment, has_sound_equipment),
            sound_equipment_description = COALESCE(:sound_equipment_description, sound_equipment_description),
            has_sound_engineer = COALESCE(:has_sound_engineer, has_sound_engineer),
            sound_engineer_details = COALESCE(:sound_engineer_details, sound_engineer_details),
            has_lighting = COALESCE(:has_lighting, has_lighting),
            lighting_description = COALESCE(:lighting_description, lighting_description),
            load_in_out_details = CASE WHEN :load_in_out_details_set = 1 THEN :load_in_out_details ELSE load_in_out_details END,
            arrival_time_type = CASE WHEN :arrival_time_type_set = 1 THEN :arrival_time_type ELSE arrival_time_type END,
            arrival_no_earlier_than_hour = CASE WHEN :arrival_hour_set = 1 THEN :arrival_no_earlier_than_hour ELSE arrival_no_earlier_than_hour END,
            arrival_no_earlier_than_period = CASE WHEN :arrival_period_set = 1 THEN :arrival_no_earlier_than_period ELSE arrival_no_earlier_than_period END,
            -- CASE, not COALESCE (2026-11-20). The owner: *"default pay
            -- on venue edit not saving blank. defaulting to 0.00"* -- and
            -- this line was the whole reason. In this autosave NULL means
            -- "not submitted", so a COALESCE over the bind kept the stored
            -- value and a cleared box could never reach the column.
            -- (No colon-word in this comment on purpose: SQLAlchemy parses
            -- one inside a `--` comment as a real bind parameter, which is
            -- how writing it out the obvious way broke this statement.)
            -- Blank is a
            -- real answer now (TBD), so it needs the same `_set` flag the
            -- arrival fields and `notes_to_artists` already use for
            -- exactly this: a value the venue deliberately emptied.
            default_pay_dollars = CASE WHEN :default_pay_set = 1
                THEN :default_pay_dollars ELSE default_pay_dollars END,
            default_pay_cents = CASE WHEN :default_pay_set = 1
                THEN :default_pay_cents ELSE default_pay_cents END,
            bar_tab_details = COALESCE(:bar_tab_details, bar_tab_details),
            food_tab_details = COALESCE(:food_tab_details, food_tab_details),
            -- CASE/_set rather than COALESCE, like load_in_out_details
            -- above: a venue that deletes its policy note means to delete
            -- it, and under COALESCE an explicit null reads as "leave it
            -- alone" so the old text would stay on every artist's screen.
            notes_to_artists = CASE WHEN :notes_to_artists_set = 1 THEN :notes_to_artists ELSE notes_to_artists END,
            notes_to_artists_visible = COALESCE(:notes_to_artists_visible, notes_to_artists_visible),
            artist_frequency_days = COALESCE(:artist_frequency_days, artist_frequency_days),
            latitude = COALESCE(:latitude, latitude),
            longitude = COALESCE(:longitude, longitude),
            website_url = COALESCE(:website_url, website_url),
            website_public = COALESCE(:website_public, website_public),
            facebook_url = COALESCE(:facebook_url, facebook_url),
            instagram_url = COALESCE(:instagram_url, instagram_url),
            twitter_url = COALESCE(:twitter_url, twitter_url),
            youtube_url = COALESCE(:youtube_url, youtube_url),
            tiktok_url = COALESCE(:tiktok_url, tiktok_url),
            yelp_url = COALESCE(:yelp_url, yelp_url),
            google_maps_url = COALESCE(:google_maps_url, google_maps_url),
            social_order = COALESCE(:social_order, social_order),
            pro_certified = COALESCE(:pro_certified, pro_certified),
            pro_certified_at = COALESCE(:pro_certified_at, pro_certified_at),
            auto_flyers = COALESCE(:auto_flyers, auto_flyers),
            default_flyer_template_id = COALESCE(:default_flyer_template_id, default_flyer_template_id),
            require_same_day_approval = COALESCE(:require_same_day_approval, require_same_day_approval),
            booking_mode = COALESCE(:booking_mode, booking_mode),
            absorbs_artist_fee = COALESCE(:absorbs_artist_fee, absorbs_artist_fee),
            is_live = COALESCE(:is_live, is_live)
        WHERE id = :id
    """),
    {
        **params,
        # Arrival fields: use CASE/flag pattern so explicit null clears the value
        "arrival_time_type_set":  1 if "arrival_time_type" in data else 0,
        "arrival_hour_set":       1 if "arrival_no_earlier_than_hour" in data else 0,
        "arrival_period_set":     1 if "arrival_no_earlier_than_period" in data else 0,
        "load_in_out_details_set":1 if "load_in_out_details" in data else 0,
        "notes_to_artists_set":   1 if "notes_to_artists" in data else 0,
        # Set when EITHER spelling is submitted: the form now sends a single
        # `default_pay`, while an older client may still send the two
        # columns. Both must be able to clear.
        "default_pay_set": 1 if ("default_pay" in data
                                 or "default_pay_dollars" in data) else 0,
    }
)
    
    db.commit()

    # ── the venue stopped hand-booking, and acts were still waiting ──
    #
    # 2026-11-23, the owner, on what should happen to outstanding
    # availability when `booking_mode` goes back to `artist_books`:
    # *"3, yes that sounds good"* -- keep the rows, tell the artists.
    #
    # Until now the flip did nothing to them. The Line-up tab is
    # mode-specific, so it simply disappeared, and with it the venue's
    # only way to answer -- while the dates became directly bookable. An
    # act that had raised a hand sat waiting on an answer that could
    # never come, a pick the venue had already made went inert and
    # invisible, and a stranger could book the night out from under it.
    #
    # The rows STAY, which is what keeps a mis-flip costless: flip back
    # and the whole list is exactly where it was. What was missing is the
    # artists being told, and being told the useful thing -- the date is
    # now theirs to book.
    #
    # Fires on the TRANSITION only, which is also its idempotency: a
    # second save with the mode unchanged reads `_prior_booking_mode`
    # as already `artist_books` and does nothing. `normalize` on both
    # sides, so a venue stored as 'Venue_Books' is not read as having
    # been artist-books all along -- the drift `booking_mode.venue_books_sql`
    # exists to prevent, here in the direction that would tell nobody.
    #
    # Swallowed: the venue's save has already committed, and failing the
    # request now would tell them it did not happen.
    try:
        from backend.services import booking_mode as _bm_mod
        _new_mode = params.get("booking_mode")
        # The constants, never the literals: `tests/test_booking_mode.py`
        # refuses a hand-written `== "venue_books"` anywhere outside that
        # module, because a literal is the rule copied and a copy cannot
        # honour `normalize`.
        if (_new_mode is not None
                and _bm_normalize(_prior_booking_mode) == _bm_mod.VENUE_BOOKS
                and _bm_normalize(_new_mode) == _bm_mod.ARTIST_BOOKS):
            from backend.services import venue_lineup as _vl_flip
            _flip = _vl_flip.notify_mode_flip(db, venue_id)
            logger.info("[LINEUP] venue %s left hand-booking: %s",
                        venue_id, _flip)
    except Exception as _fe:
        logger.error("mode-flip notice failed for venue %s: %s",
                     venue_id, _fe, exc_info=True)

    # Mirror the venue-name change into Stripe so the Customer.name
    # (visible on the Stripe dashboard, hosted invoices, and any
    # receipt/statement descriptor derived from it) stays in sync with
    # the venue's chosen display name. Best-effort — a Stripe API
    # failure shouldn't roll back the local update. Idempotent: if the
    # name didn't change, we skip the call entirely.
    _new_name = params.get("venue_name")
    if _stripe_customer_id and _new_name and _new_name != _prior_venue_name:
        try:
            import stripe as _stripe_mod
            _stripe_mod.Customer.modify(_stripe_customer_id, name=_new_name)
            logger.info(f"[STRIPE] Customer.name updated for venue #{venue_id}: "
                        f"{_prior_venue_name!r} → {_new_name!r}")
        except Exception as e:
            # Log but don't fail — the DB truth is what matters; Stripe
            # can be reconciled later via retry or admin action.
            logger.warning(f"[STRIPE] Customer.name update failed for venue "
                           f"#{venue_id} (customer {_stripe_customer_id}): {e}")

    # Invalidate cached flyer thumbnails on rename. Every non-template
    # flyer for this venue has a rendered PNG thumbnail baked in with
    # the old venue name; clearing forces the frontend to regenerate
    # from live canvas data on next open. flyers.name (the download
    # filename) is left alone — it self-heals on re-save and is
    # rarely user-visible.
    if _new_name and _new_name != _prior_venue_name:
        try:
            db.execute(
                text("UPDATE flyers SET thumbnail_data = NULL "
                     "WHERE venue_id = :vid AND is_template = 0"),
                {"vid": venue_id}
            )
            db.commit()
        except Exception as e:
            logger.warning(f"[FLYERS] thumbnail invalidation failed for venue "
                           f"#{venue_id} rename: {e}")

        # Jul 2026: auto-migrate the vanity slug when the venue name
        # changes, but only if the user never customized it (i.e. current
        # slug == slugify(old_name)). Old slug parks in vanity_url_redirects
        # for 90 days so previously-shared links keep working. See
        # maybe_update_slug_on_rename in backend/routes/vanity.py.
        try:
            from backend.routes.vanity import maybe_update_slug_on_rename
            maybe_update_slug_on_rename(
                db, "venue", venue_id, _prior_venue_name, _new_name
            )
        except Exception as e:
            logger.warning(f"[VANITY] slug rename skipped for venue #{venue_id}: {e}")

    return {"ok": True}

@router.get("/venues/{venue_id}/preferred-requests")
def list_preferred_requests(
    venue_id: int,
    user=Depends(get_current_user),
    db=Depends(get_db)
):
    # Audit fix (May 2026 part 3): use check_venue_access so venue
    # managers / bookers added via entity_users can see pending
    # preferred-artist requests in the UI. Previously this owner-only
    # check made the requests invisible to staff users.
    from backend.utils import check_venue_access
    check_venue_access(db, venue_id, user.id)

    rows = db.execute(
        text("""
            SELECT
                pa.artist_id,
                a.name AS artist_name,
                -- The artist's own note. This is the screen where the venue
                -- decides, so it is the screen that needs their case.
                pa.request_note,
                pa.created_at
            FROM preferred_artists pa
            JOIN artists a ON a.id = pa.artist_id
            WHERE pa.venue_id = :vid
            AND pa.status = 'pending'
            ORDER BY pa.created_at ASC
        """),
        {"vid": venue_id}
    ).mappings().all()

    return rows

@router.post("/venues/{venue_id}/preferred-requests/{artist_id}")
def resolve_preferred_request(
    venue_id: int,
    artist_id: int,
    data: dict,
    user=Depends(get_current_user),
    db=Depends(get_db)
):
    action = data.get("action")
    pay_dollars = data.get("pay_dollars_override")
    pay_cents = data.get("pay_cents_override")
    # Same column family, same affinity trap: every reader COALESCEs
    # this ahead of the venue default, so junk here poisons the read
    # for one artist exactly as the venue column does for all of them.
    frequency_days = coerce_frequency_days(
        data.get("frequency_days_override"))

    if action not in ("approved", "denied"):
        raise HTTPException(400, "Invalid action")

    # Verify venue ownership
    venue = db.execute(
        text("SELECT user_id, venue_name FROM venues WHERE id=:id"),
        {"id": venue_id}
    ).mappings().first()

    # Allow entity_users (venue staff) to manage preferred artists too
    from backend.utils import check_venue_access as _cva
    _cva(db, venue_id, user.id)

    if not venue:
        raise HTTPException(403, "Not your venue")

    # Get artist info for notification
    artist_info = db.execute(
        text("SELECT user_id, name FROM artists WHERE id = :aid"),
        {"aid": artist_id}
    ).mappings().first()

    # Update with custom values
    db.execute(
        text("""
            UPDATE preferred_artists
            SET status = :status,
                pay_dollars_override = :pay_dollars,
                pay_cents_override = :pay_cents,
                frequency_days_override = :freq
            WHERE venue_id = :vid
              AND artist_id = :aid
        """),
        {
            "status": action,
            "pay_dollars": pay_dollars,
            "pay_cents": pay_cents,
            "freq": frequency_days,
            "vid": venue_id,
            "aid": artist_id
        }
    )

    # Create notification for artist
    if artist_info:
        if action == "approved":
            title = "Preferred Status Approved!"
            message = f"{venue['venue_name']} has approved you as a preferred artist. You can now book gigs at this venue!"
            notif_type = "preferred_approved"
        else:
            title = "Preferred Status Denied"
            message = f"{venue['venue_name']} has denied your preferred artist request."
            notif_type = "preferred_denied"
        
        # The whole ACT (2026-11-30). This is the SECOND door into
        # approve/deny -- `preferred_artists.py`'s three routes were
        # swept the same morning and this one was missed, because the
        # sweep was scoped to that file. "You can now book gigs at this
        # venue!" reached whoever registered the act and nobody else on
        # it, which on a band is the difference between knowing the
        # calendar opened and not.
        _nsvc_v.notify_artist_team(
            db, artist_id, notif_type, title, message,
            venue_id=venue_id)

    db.commit()
    return {"ok": True}

# CRITICAL FIX: This endpoint MUST accept artist_id from query params
@router.get("/venues/{venue_id}/preferred-status")
def preferred_status(
    venue_id: int,
    request: Request,
    user=Depends(get_current_user),
    db=Depends(get_db)
):
    # CRITICAL: Get artist_id from query params
    artist_id = request.query_params.get('artist_id')
    
    if not artist_id:
        # Fallback to first artist (but frontend should always provide it)
        artist = db.execute(
            text("SELECT id FROM artists WHERE user_id = :uid LIMIT 1"),
            {"uid": user.id}
        ).mappings().first()

        if not artist:
            return {"status": None}
        artist_id = int(artist["id"])
    else:
        # v96: Verify user has access via ownership OR entity_users
        artist = db.execute(
            text("""
                SELECT a.id FROM artists a
                WHERE a.id = :aid 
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
            {"aid": int(artist_id), "uid": user.id}
        ).mappings().first()
        
        if not artist:
            return {"status": None}
        artist_id = int(artist_id)

    # Get status for THIS specific artist
    row = db.execute(
        text("""
            SELECT status
            FROM preferred_artists
            WHERE venue_id = :vid
              AND artist_id = :aid
        """),
        {
            "vid": venue_id,
            "aid": artist_id
        }
    ).mappings().first()

    return {
        "status": row["status"] if row else None
    }

# v93: Get all preferred artists for a venue (for search filtering)
@router.get("/api/venues/{venue_id}/preferred-artists")
def get_venue_preferred_artists(
    venue_id: int,
    for_gig_date: str = None,
    user=Depends(get_current_user),
    db=Depends(get_db)
):
    """Get all preferred artists for a venue.

    Optional `for_gig_date=YYYY-MM-DD` — when provided, adds a `freq_status`
    object to each artist row describing whether they are currently under
    the venue's frequency policy for a hypothetical gig on that date.
    Used by the Hold-gig artist picker so the venue sees a chip next to
    each under-freq artist and is warned that adding them will require
    waiving the rule. Without the param the response shape is unchanged.
    """
    # Verify venue access (ownership OR entity_users)
    access = db.execute(
        text("""
            SELECT 1 FROM venues v
            WHERE v.id = :vid 
            AND (
                v.user_id = :uid
                OR EXISTS (
                    SELECT 1 FROM entity_users eu 
                    WHERE eu.entity_type = 'venue' 
                    AND eu.entity_id = v.id 
                    AND eu.user_id = :uid
                )
            )
        """),
        {"vid": venue_id, "uid": user.id}
    ).scalar()
    
    if not access:
        raise HTTPException(status_code=403, detail="Not authorized")
    
    # Get all preferred artists with full data + type/format/styles
    # for the Hold-Gig filter on the create modal (Jun 2026).
    preferred = db.execute(
        text("""
            SELECT
                pa.artist_id,
                pa.status,
                pa.pay_dollars_override,
                pa.pay_cents_override,
                a.name as artist_name,
                u.email as artist_email,
                a.city,
                a.state,
                a.artist_type,
                a.band_formats,
                a.styles,
                -- The ROW's id, which every action on this relationship
                -- is keyed by (2026-12-02). This feed returned the
                -- artist id and the status and not the row, so the
                -- Search Artists page could render an "Invitation Sent"
                -- chip and had nothing to hang a Withdraw button on --
                -- the owner: *"no need to have users clicking around to
                -- find functions"*. Aliased `preferred_id`, the name
                -- `preferred-artists-with-gigs` already uses, so the
                -- two feeds agree about what to call it.
                pa.id AS preferred_id
            FROM preferred_artists pa
            JOIN artists a ON pa.artist_id = a.id
            JOIN users u ON a.user_id = u.id
            WHERE pa.venue_id = :vid
            ORDER BY a.name
        """),
        {"vid": venue_id}
    ).mappings().all()

    banned_ids = {r[0] for r in db.execute(
        text("SELECT artist_id FROM venue_artist_bans WHERE venue_id = :vid"),
        {"vid": venue_id}
    ).all()}

    result = [dict(row) for row in preferred]
    for r in result:
        r["is_banned"] = r["artist_id"] in banned_ids

    # Also include banned artists not in preferred_artists
    banned_only = db.execute(
        text("""SELECT vab.artist_id, 'banned' as status, NULL as pay_dollars_override,
                       NULL as pay_cents_override, a.name as artist_name, u.email as artist_email,
                       a.city, a.state
                FROM venue_artist_bans vab
                JOIN artists a ON a.id = vab.artist_id
                JOIN users u ON a.user_id = u.id
                WHERE vab.venue_id = :vid
                  AND vab.artist_id NOT IN (
                      SELECT artist_id FROM preferred_artists WHERE venue_id = :vid
                  )"""),
        {"vid": venue_id}
    ).mappings().all()
    for r in banned_only:
        d = dict(r); d["is_banned"] = True
        result.append(d)

    # Per-artist frequency status for the Hold-gig picker (Jun 2026).
    # Returns nothing extra when the caller didn't ask for a specific
    # gig date — keeps existing consumers wire-compatible.
    if for_gig_date:
        try:
            from datetime import datetime as _dt
            _gd = _dt.strptime(for_gig_date[:10], "%Y-%m-%d").date()
            # Single query for the venue-default freq days — used as the
            # fallback when an artist has no per-artist override.
            _venue_freq_default = db.execute(
                text("SELECT artist_frequency_days FROM venues WHERE id = :vid"),
                {"vid": venue_id}
            ).scalar()
            for r in result:
                if r.get("is_banned"):
                    r["freq_status"] = None
                    continue
                # Per-artist override else venue default. status of the
                # preferred_artists row doesn't gate the freq policy —
                # the policy itself is venue-side.
                _row = db.execute(
                    text("""SELECT COALESCE(pa.frequency_days_override, v.artist_frequency_days) as freq_days
                            FROM preferred_artists pa
                            JOIN venues v ON v.id = pa.venue_id
                            WHERE pa.venue_id = :vid AND pa.artist_id = :aid"""),
                    {"vid": venue_id, "aid": r["artist_id"]}
                ).mappings().first()
                _freq_days = (_row["freq_days"] if _row else _venue_freq_default) or 0
                if _freq_days <= 0:
                    # 0 = no restriction
                    r["freq_status"] = {"applies": False, "freq_days": 0}
                    continue
                # Closest booking at this venue, in either direction.
                # Jul 2026 refactor: dropped `g.artist_id = :aid` OR-leg.
                _booked = db.execute(text("""
                    SELECT g.date FROM gigs g
                    JOIN gig_slots gs ON gs.gig_id = g.id AND gs.artist_id = :aid
                    WHERE g.venue_id = :vid
                      AND gs.status IN ('booked','pending_contract','awaiting_venue_contract','pending_venue_approval')
                    ORDER BY ABS(julianday(g.date) - julianday(:date)) ASC
                    LIMIT 1
                """), {"vid": venue_id, "aid": r["artist_id"], "date": for_gig_date}).mappings().first()
                if not _booked:
                    r["freq_status"] = {"applies": True, "freq_days": int(_freq_days), "under_limit": False}
                    continue
                _last_dt = _dt.strptime(str(_booked["date"])[:10], "%Y-%m-%d").date()
                _diff = (_gd - _last_dt).days
                _abs = abs(_diff)
                r["freq_status"] = {
                    "applies": True,
                    "freq_days": int(_freq_days),
                    "under_limit": _abs <= int(_freq_days),
                    "last_gig_date": str(_booked["date"])[:10],
                    "days_between": _diff,
                    "abs_days_between": _abs,
                }
        except Exception as _fse:
            # Don't fail the whole endpoint if the freq enrichment trips
            # over odd data — picker still works, just without chips.
            import logging as _lg
            _lg.getLogger("gigsfill").warning(f"freq_status enrichment failed venue={venue_id} date={for_gig_date}: {_fse}")

    return result

@router.get("/api/venues/{venue_id}/delete-preview")
def delete_venue_preview(venue_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    """Preview payload for the delete-venue modal. See
    /api/artists/{id}/delete-preview for the shape rationale — same fields,
    upcoming_gigs now lists artist_name of each booked counter-party."""
    from backend.utils import utcnow_naive, check_venue_access
    from backend.services.entity_delete import (
        count_other_team_members, list_live_transactions,
    )

    row = db.execute(text("""
        SELECT id, venue_name, user_id, deleted_at
        FROM venues WHERE id = :vid
    """), {"vid": venue_id}).mappings().first()
    if not row:
        raise HTTPException(404, "Venue not found")

    # BUG FIX (Jul 2026 audit): access-gate BEFORE the tombstone short-circuit.
    is_owner = (row["user_id"] == user.id)
    _is_member = bool(db.execute(text(
        "SELECT 1 FROM entity_users WHERE entity_type='venue' AND entity_id=:vid AND user_id=:uid"
    ), {"vid": venue_id, "uid": user.id}).first())
    if not is_owner and not _is_member:
        raise HTTPException(403, "You don't have access to this venue")

    if row["deleted_at"]:
        return {
            "id": row["id"], "name": row["venue_name"], "is_owner": False,
            "already_deleted": True,
            "other_users_count": 0, "upcoming_gigs": [], "live_txns": [],
        }

    # 2026-08-08 audit fix (same class as #5-7): outer `g.status IN (...)`
    # excluded partial multi-slot gigs (parent 'open' until last slot
    # books), so the venue's delete-preview undercounted future gigs
    # with any booked slot. Filter to gigs with at least one active
    # slot via an EXISTS instead.
    upcoming = db.execute(text("""
        SELECT DISTINCT g.id as gig_id, g.date,
               (SELECT GROUP_CONCAT(a.name, ', ')
                  FROM gig_slots gs2
                  LEFT JOIN artists a ON a.id = gs2.artist_id
                  WHERE gs2.gig_id = g.id
                    AND gs2.status IN ('booked','awaiting_venue_contract','pending_contract','pending_venue_approval')
                    AND gs2.artist_id IS NOT NULL) as artist_names
        FROM gigs g
        WHERE g.venue_id = :vid
          AND g.date >= :today
          AND EXISTS (
              SELECT 1 FROM gig_slots gs
              WHERE gs.gig_id = g.id
                AND gs.status IN ('booked','awaiting_venue_contract','pending_contract','pending_venue_approval')
          )
        ORDER BY g.date ASC
    """), {"vid": venue_id, "today": utcnow_naive().date().isoformat()}).mappings().all()

    return {
        "id": row["id"], "name": row["venue_name"], "is_owner": is_owner,
        "already_deleted": False,
        "other_users_count": count_other_team_members(db, "venue", venue_id, user.id),
        "upcoming_gigs":    [dict(g) for g in upcoming],
        "live_txns":        list_live_transactions(db, "venue", venue_id),
    }


@router.delete("/api/venues/{venue_id}")
def delete_venue(venue_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    """SOFT-delete (tombstone) a venue. See services/entity_delete.delete_venue
    for the exact pipeline. Owner-only — even entity_users role='owner'
    co-owners are refused (deletion is reserved to the original creator on
    venues.user_id).

    Past gigs/slots/reviews/settled txns are PRESERVED so artist history
    keeps rendering "[Deleted] <venue>" correctly. Future in-flight
    bookings are cancelled with artist notifications. Live txns block with
    409 — preview via GET /api/venues/{id}/delete-preview.
    """
    from backend.services.entity_delete import delete_venue as _delete_venue, _rm_tree
    try:
        # Audit fix (Jul 2026): delete_venue now returns the list of
        # filesystem paths to clean up AFTER the commit succeeds. Doing
        # rmtree before commit meant a commit failure = permanent media
        # loss with the venue still live.
        _rm_paths = _delete_venue(db, venue_id, user.id) or []
        db.commit()
        for _p in _rm_paths:
            try:
                _rm_tree(_p)
            except Exception:
                pass  # _rm_tree already logs its own failures
        return {"success": True}
    except HTTPException:
        db.rollback()
        raise
    except Exception as e:
        import logging as _log
        _log.getLogger("gigsfill.venues").exception(f"delete_venue failed for venue={venue_id} user={user.id}: {e}")
        db.rollback()
        raise HTTPException(500, "Failed to delete venue. Please try again.")

# v89: PROACTIVE PREFERRED ARTIST APPROVAL
# REMOVED 2026-10-05 — POST /api/venues/{venue_id}/preferred-artists/{artist_id}/approve
#
# It set preferred_artists.status = 'approved' outright and notified nobody,
# so a venue could make an artist preferred without asking or telling them —
# granting a booking-approval bypass and whatever pay_*_override and
# frequency_days_override that venue had set. The sibling endpoint had the
# same behavior removed on 2026-09-29 (see the docstring on
# artists/{artist_id}/make-preferred in preferred_artists.py, which explains
# the reasoning); this one was missed.
#
# Its last caller, the calendar's Search Artists panel, moved to the invite
# flow on 2026-10-05, leaving the route live but unused — a silent privilege
# grant reachable by anything that knew the URL. Deleting it is what actually
# closes that, rather than only hiding the button.
#
# A venue that wants an artist preferred uses
# POST /api/venues/{venue_id}/artists/{artist_id}/make-preferred, which emails
# the artist and leaves the row at 'invited' until they accept.

@router.get("/api/venues/{venue_id}/pro-licenses")
def get_pro_licenses(venue_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    # The shared gate, never a fourth restatement of it: every inline copy
    # in this tree has turned out to be missing `deleted_at IS NULL`, so a
    # tombstoned venue passed (CLAUDE.md, and the 2026-12-21 sweep).
    from backend.utils import check_venue_access as _cva
    _cva(db, venue_id, user.id)
    
    licenses = db.execute(
        text("SELECT * FROM pro_licenses WHERE venue_id = :vid ORDER BY pro_name"),
        {"vid": venue_id}
    ).mappings().fetchall()
    # The recovery settings ride along on the same GET (2026-12-23): the
    # panel is one panel, and a second fetch is a second chance for half of
    # it to paint. `recovery` carries the calculator's own answer beside the
    # stored figure, because the venue may type a figure the calculator did
    # not suggest and the panel has to be able to say so.
    from backend.services import pro_license as _pl
    out = []
    for l in licenses:
        d = dict(l)
        # NULL means ON. The column arrived on 2026-12-23 with DEFAULT 1
        # because the owner asked for the reminder on by default, and the
        # browser must not have to re-derive that -- `alerts_on` is the one
        # reader of the rule and this is where it reaches the panel.
        d["expiry_alerts"] = 1 if _pl.alerts_on(l) else 0
        # Opposite default, deliberately: a reminder is opt-OUT and a fee
        # that comes out of artist pay is opt-IN. `recovered` is the one
        # reader of that rule on this side too.
        d["include_in_recovery"] = 1 if _pl.recovered(l) else 0
        # Which rows the venue may delete. Derived from `PRO_NAMES`, never
        # stored, so the four fixed rows are fixed because they are in that
        # tuple and there is no second fact to keep in step.
        d["is_custom"] = 0 if _pl.is_fixed_pro(d.get("pro_name")) else 1
        out.append(d)
    return {"licenses": out,
            "recovery": _pl.settings(db, venue_id),
            "fixed_pros": list(_pl.PRO_NAMES),
            "max_licenses": _MAX_PRO_LICENSES,
            "max_name_len": _pl.MAX_PRO_NAME_LEN}


# ==========================================
# PRO LICENSES - SAVE (upsert all at once)
# ==========================================
@router.put("/api/venues/{venue_id}/pro-licenses")
def save_pro_licenses(venue_id: int, data: dict, user=Depends(get_current_user), db=Depends(get_db)):
    # The shared gate, never a fourth restatement of it: every inline copy
    # in this tree has turned out to be missing `deleted_at IS NULL`, so a
    # tombstoned venue passed (CLAUDE.md, and the 2026-12-21 sweep).
    from backend.utils import check_venue_access as _cva
    _cva(db, venue_id, user.id)
    
    from backend.services import pro_license as _pl

    now = utcnow_naive().isoformat()
    licenses = data.get("licenses", [])

    # The names this venue already has, so a save cannot mint a SECOND row
    # for a license it is already carrying. `UNIQUE(venue_id, pro_name)` is
    # case-sensitive in SQLite, so without this a venue adding "Jukebox
    # permit" beside its own "Jukebox Permit" would get two rows the panel
    # draws twice and `annual_total_cents` sums twice. The stored spelling
    # wins -- it is the one the venue has been looking at.
    _existing = {}
    try:
        for _r in db.execute(text(
                "SELECT pro_name FROM pro_licenses WHERE venue_id = :vid"),
                {"vid": venue_id}).fetchall():
            _nm = (_r[0] or "").strip()
            if _nm:
                _existing[_nm.casefold()] = _nm
    except Exception as _ex_err:
        logger.warning(f"[PRO] could not read existing license names for "
                       f"venue {venue_id}: {_ex_err}")

    for lic in licenses:
        # Bounded and folded to its canonical spelling. A name that cannot
        # be stored is SKIPPED rather than 400'd: this endpoint saves the
        # whole panel on a debounce, and refusing the request over one bad
        # row would lose the five good ones beside it.
        pro_name = _pl.canonical_pro_name(lic.get("pro_name"))
        if not pro_name:
            continue
        pro_name = _existing.get(pro_name.casefold(), pro_name)
        if (pro_name.casefold() not in _existing
                and len(_existing) >= _MAX_PRO_LICENSES):
            # A new row beyond the cap. Skipped, not refused, for the same
            # reason -- and the browser holds the same limit, so this is
            # the backstop rather than the message the venue reads.
            logger.info(f"[PRO] venue {venue_id} is at the {_MAX_PRO_LICENSES} "
                        f"license cap; '{pro_name}' not added")
            continue
        _existing.setdefault(pro_name.casefold(), pro_name)

        # Only a key that is actually PRESENT is written. Absent means "not
        # told", which is not the same as zero or off -- a venue that typed
        # a fee in one row and left the others blank must not have the
        # blanks read as "this license is free", and a save from an older
        # client must not switch every reminder off.
        _cols = {
            "license_number": (lic.get("license_number") or "").strip() or None,
            "expiration_date": (lic.get("expiration_date") or "").strip() or None,
        }
        if "annual_fee_cents" in lic:
            _cols["annual_fee_cents"] = _coerce_fee_cents(lic.get("annual_fee_cents"))
        if "expiry_alerts" in lic:
            _cols["expiry_alerts"] = 1 if lic.get("expiry_alerts") else 0
        if "include_in_recovery" in lic:
            _cols["include_in_recovery"] = 1 if lic.get("include_in_recovery") else 0

        # The column NAMES come from the literal dict above, never from the
        # request, so this is a fixed set of identifiers with every value
        # still bound.
        _names = list(_cols.keys())
        _ins = ", ".join(_names)
        _vals = ", ".join(f":{n}" for n in _names)
        _upd = ", ".join(f"{n} = :{n}" for n in _names)
        _params = dict(_cols)
        _params.update({"vid": venue_id, "pro": pro_name, "now": now})
        db.execute(text(f"""
            INSERT INTO pro_licenses (venue_id, pro_name, {_ins}, updated_at)
            VALUES (:vid, :pro, {_vals}, :now)
            ON CONFLICT(venue_id, pro_name) DO UPDATE SET
                {_upd}, updated_at = :now
        """), _params)

    # ── recovery settings ────────────────────────────────────────────────
    # Same endpoint because it is the same panel. A venue switching the
    # recovery ON and setting the figure in two requests would, between
    # them, be recovering a stale number.
    _rec = data.get("recovery")
    if isinstance(_rec, dict):
        _enabled = 1 if _rec.get("enabled") else 0
        _pct = _coerce_pct(_rec.get("pct"))
        _shows = _coerce_shows(_rec.get("expected_shows"))
        _per = _coerce_fee_cents(_rec.get("per_show_cents"))
        db.execute(text("""
            UPDATE venues
               SET pro_recover_from_artist = :en,
                   pro_recover_pct = :pct,
                   pro_expected_shows = :shows,
                   pro_per_show_cents = :per
             WHERE id = :vid
        """), {"en": _enabled, "pct": _pct, "shows": _shows,
               "per": _per, "vid": venue_id})

    db.commit()
    return {"status": "saved", "recovery": _pl.settings(db, venue_id)}


def _coerce_fee_cents(v):
    """A money field from the panel: cents, never negative, or None.

    None and 0 are different answers here -- None is "not told" and 0 is
    "this license costs nothing" -- so an empty string stays None rather
    than collapsing to zero.
    """
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    try:
        return max(0, int(round(float(v))))
    except (TypeError, ValueError):
        return None


def _coerce_pct(v):
    """0-100, or None. Clamped rather than refused: the browser already
    holds the range, and a refusal here would lose the rest of the save."""
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    try:
        return max(0, min(100, int(round(float(v)))))
    except (TypeError, ValueError):
        return None


def _coerce_shows(v):
    """A show count: at least 1, or None. Zero would divide by nothing."""
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    try:
        n = int(round(float(v)))
    except (TypeError, ValueError):
        return None
    return max(1, n) if n > 0 else None


# ==========================================
# PRO LICENSE FILE UPLOAD
# ==========================================
from fastapi import UploadFile, File, Form
import shutil, uuid

# `_PRO_UPLOAD_NAMES`, a frozen set of five codes, lived here until
# 2026-12-23. It cannot survive a venue adding licenses of its own, and a
# whitelist that admits anything would be a whitelist in name only -- so
# the question became *"does this venue have a license by this name?"*,
# which `_resolve_pro_name` answers from the venue's own rows. Deleted
# rather than left beside it: a dead validator with a confident comment is
# what the next reader calls again.


def _resolve_pro_name(db, venue_id, pro_name):
    """The stored `pro_name` for this venue's license, or 400.

    This is the gate on all three file endpoints. `pro_name` arrives in a
    URL path segment and used to reach the filename on disk, which is why
    there was a whitelist at all (path traversal, May 2026 audit part 8).
    The filename no longer carries it -- `_pro_file_slug` does, and strips
    to `[a-z0-9]` -- so the gate's job now is the plainer one: you may
    only attach a file to a license you actually have.

    The four fixed PROs pass whether or not a row exists yet, because the
    panel draws those four before anything is saved and an upload creates
    the row. Anything else must already be in the table, which is what
    stops a crafted name from minting one.

    Returns the STORED spelling, so the caller's UPDATE matches the row
    the venue has been looking at rather than the case it was asked in.
    """
    from backend.services import pro_license as _pl
    name = _pl.canonical_pro_name(pro_name)
    if not name:
        raise HTTPException(400, "Invalid PRO name")
    try:
        row = db.execute(text(
            "SELECT pro_name FROM pro_licenses "
            " WHERE venue_id = :vid AND LOWER(pro_name) = LOWER(:pro)"),
            {"vid": venue_id, "pro": name}).fetchone()
    except Exception as err:
        # Falls CLOSED. Every other lookup in this feature falls closed too
        # (see `pro_license`'s module docstring) and this one guards a
        # write to disk, where a guess is the expensive direction.
        logger.warning(f"[PRO] name lookup failed for venue {venue_id} "
                       f"{name!r}: {err}")
        raise HTTPException(400, "Could not read your licenses")
    if row and (row[0] or "").strip():
        return (row[0] or "").strip()
    if _pl.is_fixed_pro(name):
        return name
    raise HTTPException(404, "No license by that name")


def _pro_file_slug(pro_name):
    """A filename-safe stand-in for a PRO name.

    Everything but `[a-z0-9]` is dropped, so no separator, dot or slash
    survives whatever the name is -- which is what makes it safe to put in
    a path. It is a LABEL and not an identity: the row is found by its
    name in the database, never by reading this back off the filesystem.
    """
    import re as _re
    slug = _re.sub(r'[^a-z0-9]', '', str(pro_name or '').lower())[:24]
    return slug or 'license'


def _unlink_pro_file(venue_id, stored):
    """Delete one license PDF, but only from inside this venue's own folder.

    The stored path is a STRING, not a fact. Every unlink in this tree
    that trusted one has had to be fixed, so the bytes are touched only
    when the path really resolves inside
    `uploads/venue/{id}/pro_licenses` -- a legacy value, a hand-edited one
    or another venue's is left exactly where it is. One copy, because both
    the file Remove and the whole-row Delete reach it.
    """
    if not stored:
        return
    import os
    try:
        base = os.path.realpath(
            f"app/static/uploads/venue/{venue_id}/pro_licenses")
        target = os.path.realpath(str(stored).lstrip("/"))
        if target.startswith(base + os.sep):
            os.remove(target)
    except FileNotFoundError:
        # Already gone. The pointer is cleared either way, which is the
        # whole reason that happens first.
        pass
    except Exception as _e:
        logger.warning(f"[PRO] could not unlink license file for venue "
                       f"{venue_id}: {_e}")


# How many licenses one venue may carry. The four fixed rows plus room for
# the venue's own; a bound rather than none because the save endpoint
# CREATES a row for any name it is given, and an unbounded list is a table
# anybody with a session can grow.
_MAX_PRO_LICENSES = 20

@router.post("/api/venues/{venue_id}/pro-licenses/{pro_name}/upload")
def upload_pro_license(
    venue_id: int,
    pro_name: str,
    file: UploadFile = File(...),
    user=Depends(get_current_user),
    db=Depends(get_db)
):
    # The shared gate, never a fourth restatement of it: every inline copy
    # in this tree has turned out to be missing `deleted_at IS NULL`, so a
    # tombstoned venue passed (CLAUDE.md, and the 2026-12-21 sweep).
    from backend.utils import check_venue_access as _cva
    _cva(db, venue_id, user.id)

    import os
    # Audit fix (May 2026 part 8): four security upgrades.
    # 1. `pro_name` is gated — it used to be interpolated into the filename,
    #    so a crafted one was path traversal. The gate is now
    #    `_resolve_pro_name` (a license this venue actually has) and the
    #    filename carries `_pro_file_slug`, which keeps `[a-z0-9]` only.
    # 2. Extension whitelist (was accepting any extension from the filename).
    # 3. 10 MB size cap (was unlimited → disk exhaustion DoS).
    # 4. Magic-byte check — file must actually be a PDF, not just .pdf extension.
    _pro_stored = _resolve_pro_name(db, venue_id, pro_name)

    # Read file content + size check
    content = file.file.read()
    if len(content) > 10 * 1024 * 1024:
        raise HTTPException(413, "License file too large (max 10 MB)")

    # Extension + magic-byte check (PDFs start with %PDF-)
    raw_ext = file.filename.rsplit(".", 1)[-1].lower() if file.filename and "." in file.filename else ""
    if raw_ext != "pdf":
        raise HTTPException(400, "License must be a PDF file (.pdf)")
    if not content.startswith(b"%PDF-"):
        raise HTTPException(400, "File content is not a valid PDF")

    folder = f"app/static/uploads/venue/{venue_id}/pro_licenses"
    os.makedirs(folder, exist_ok=True)

    filename = f"{_pro_file_slug(_pro_stored)}_{uuid.uuid4().hex[:8]}.pdf"
    filepath = f"{folder}/{filename}"

    with open(filepath, "wb") as buffer:
        buffer.write(content)

    web_path = f"/{filepath}"
    now = utcnow_naive().isoformat()
    
    # Upsert license record with file path
    # The STORED spelling, not the one the URL asked in: a row written as
    # 'ASCAP' and asked for as 'ascap' would otherwise gain a second row.
    db.execute(text("""
        INSERT INTO pro_licenses (venue_id, pro_name, license_file_path, updated_at)
        VALUES (:vid, :pro, :path, :now)
        ON CONFLICT(venue_id, pro_name) DO UPDATE SET license_file_path = :path, updated_at = :now
    """), {"vid": venue_id, "pro": _pro_stored, "path": web_path, "now": now})
    
    db.commit()
    return {"status": "uploaded", "file_path": web_path}


# ==========================================
# PRO LICENSE FILE - REMOVE
# ==========================================
@router.delete("/api/venues/{venue_id}/pro-licenses/{pro_name}/upload")
def delete_pro_license_file(
    venue_id: int,
    pro_name: str,
    user=Depends(get_current_user),
    db=Depends(get_db)
):
    """Detach the PDF from one PRO row, and delete it from disk.

    2026-12-23, the owner: *"just have a 'Remove' button next to the
    uploaded file so user can delete it. then, user can just erase the text
    boxes if they don't want anything entered"* -- so this clears the FILE
    and nothing else. The number and the expiry are ordinary boxes that
    already save an empty value as NULL through the panel's own PUT, and a
    button that wiped all three would be a second way to clear two fields
    the venue can already clear by looking at them.

    THE ROW SURVIVES. `pro_licenses` is upserted on `(venue_id, pro_name)`
    and `annual_fee_cents` sits in it -- a DELETE of the row would take the
    annual fee with it, which is the figure the recovery calculator is built
    on, and nothing on screen would explain where it went.

    The path on disk is NOT trusted. It is a stored string, and every other
    unlink in this tree that trusted one has had to be fixed, so the file is
    removed only when it really resolves inside this venue's own licensing
    folder. A path that does not -- a legacy row, a hand-edited value -- has
    its column cleared and its bytes left alone.
    """
    # The shared gate, never a fourth restatement of it: every inline copy
    # in this tree has turned out to be missing `deleted_at IS NULL`, so a
    # tombstoned venue passed (CLAUDE.md, and the 2026-12-21 sweep).
    from backend.utils import check_venue_access as _cva
    _cva(db, venue_id, user.id)

    # Matched case-insensitively, and resolved to the spelling the row
    # actually carries: the upsert stores whatever case the panel sent
    # ('ASCAP'), and the browser asks in that same case today -- but a row
    # written by any other caller must still be reachable by its own
    # Remove button.
    _pro_stored = _resolve_pro_name(db, venue_id, pro_name)

    row = db.execute(text("""
        SELECT license_file_path FROM pro_licenses
         WHERE venue_id = :vid AND LOWER(pro_name) = LOWER(:pro)
    """), {"vid": venue_id, "pro": _pro_stored}).fetchone()
    if not row:
        # Nothing attached and nothing to say about it. Answering 404 here
        # would put a refusal on screen for a button the venue can only have
        # pressed because a file WAS showing, which reads as a fault.
        return {"status": "removed", "file_path": None}

    stored = row._mapping.get("license_file_path")

    # Clear the pointer FIRST and commit it. If the unlink then fails the
    # venue has what they asked for -- the file is detached, unreachable and
    # unlisted -- rather than a row still pointing at a file nobody can
    # remove. An orphaned PDF under `uploads/` is a disk-space matter; a
    # pointer that cannot be cleared is a dead button.
    now = utcnow_naive().isoformat()
    db.execute(text("""
        UPDATE pro_licenses
           SET license_file_path = NULL, updated_at = :now
         WHERE venue_id = :vid AND LOWER(pro_name) = LOWER(:pro)
    """), {"vid": venue_id, "pro": _pro_stored, "now": now})
    db.commit()

    _unlink_pro_file(venue_id, stored)

    return {"status": "removed", "file_path": None}


# ==========================================
# PRO LICENSE - REMOVE A VENUE'S OWN ROW
# ==========================================
@router.delete("/api/venues/{venue_id}/pro-licenses/{pro_name}")
def delete_pro_license(
    venue_id: int,
    pro_name: str,
    user=Depends(get_current_user),
    db=Depends(get_db)
):
    """Delete a license the venue ADDED, and everything that hangs off it.

    2026-12-23, the owner: *"an + ADD License button, clicking this allows
    the user to create other PROs or things they want to keep track of"*.
    Anything that can be added has to be removable, or a typed name is
    permanent -- and the save endpoint creates a row for any name it is
    given, so a mis-typed one is a row on screen for ever.

    ONLY the venue's own. The four fixed PROs are the panel's structure:
    deleting one would drop its annual fee -- the figure the recovery
    calculator rests on -- and the panel would draw the row back empty on
    the next render, so the venue would see the number vanish with nothing
    on screen to explain it. Clearing those boxes is how they are emptied,
    which is what they already do.

    Unlike the file Remove above, the ROW really goes, so its uploaded PDF
    and its reminder claims go with it. The claims are rows in
    `pro_license_alerts`, which carries no foreign key -- a survivor would
    block nothing, but it would mean a license re-added under the same
    name found its reminders already "sent".
    """
    # The shared gate, never a fourth restatement of it: every inline copy
    # in this tree has turned out to be missing `deleted_at IS NULL`, so a
    # tombstoned venue passed (CLAUDE.md, and the 2026-12-21 sweep).
    from backend.utils import check_venue_access as _cva
    _cva(db, venue_id, user.id)

    from backend.services import pro_license as _pl

    _name = _pl.canonical_pro_name(pro_name)
    if not _name:
        raise HTTPException(400, "Invalid PRO name")
    if _pl.is_fixed_pro(_name):
        raise HTTPException(
            400,
            f"{_name} is one of the four standard PROs and cannot be removed. "
            f"Clear its boxes instead.")

    row = db.execute(text("""
        SELECT id, pro_name, license_file_path FROM pro_licenses
         WHERE venue_id = :vid AND LOWER(pro_name) = LOWER(:pro)
    """), {"vid": venue_id, "pro": _name}).fetchone()
    if not row:
        # Already gone. A 404 here would put a refusal on screen for a
        # button the venue can only have pressed because the row WAS
        # showing, which reads as a fault rather than as "done".
        return {"status": "removed", "pro_name": _name}

    _lic_id, _stored_name, _stored_path = row[0], row[1], row[2]

    # The row and its claims first, COMMITTED, then the bytes -- the same
    # order as the file Remove and for the same reason: if the unlink
    # fails the venue still has what they asked for, rather than a row
    # they cannot get rid of. An orphaned PDF is a disk-space matter.
    db.execute(text("DELETE FROM pro_license_alerts WHERE pro_license_id = :id"),
               {"id": _lic_id})
    db.execute(text("DELETE FROM pro_licenses WHERE id = :id"), {"id": _lic_id})
    db.commit()

    _unlink_pro_file(venue_id, _stored_path)

    return {"status": "removed", "pro_name": _stored_name or _name}


# ── FLYER SETTINGS (in venues.py so they work even if flyers.py not registered) ──

@router.get("/api/venues/{venue_id}/settings/default-template")
def get_default_template_setting(venue_id: int, user=Depends(get_current_user), db=Depends(get_db)):
    row = db.execute(text(
        "SELECT default_flyer_template_id FROM venues WHERE id = :vid AND (user_id = :uid OR EXISTS (SELECT 1 FROM entity_users eu WHERE eu.entity_type='venue' AND eu.entity_id = :vid AND eu.user_id = :uid))"
    ), {"vid": venue_id, "uid": user.id}).fetchone()
    if not row:
        raise HTTPException(404)
    tid = row._mapping.get("default_flyer_template_id")
    return {"template_id": tid}

@router.put("/api/venues/{venue_id}/settings/default-template")
async def set_default_template_setting(venue_id: int, request: Request, user=Depends(get_current_user), db=Depends(get_db)):
    row = db.execute(text(
        "SELECT id FROM venues WHERE id = :vid AND (user_id = :uid OR EXISTS (SELECT 1 FROM entity_users eu WHERE eu.entity_type='venue' AND eu.entity_id = :vid AND eu.user_id = :uid))"
    ), {"vid": venue_id, "uid": user.id}).fetchone()
    if not row:
        raise HTTPException(404)
    body = await request.json()
    tid = body.get("template_id") or None
    db.execute(text(
        "UPDATE venues SET default_flyer_template_id = :tid WHERE id = :vid"
    ), {"tid": tid, "vid": venue_id})
    if tid:
        db.execute(text("UPDATE venues SET auto_flyers = 1 WHERE id = :vid"), {"vid": venue_id})
    db.commit()
    return {"ok": True}



# ── billing preference ────────────────────────────────────────────────────
#
# 2026-11-12. Who pays the artist: GigsFill (full service — we charge the
# venue's card for pay + fee and transfer to the artist) or the venue
# itself (self-pay — we charge a booking fee for the tools and never touch
# the gig money).
#
# The mode already existed as `venue_payment_overrides.billing_mode`, set
# by an admin. This makes it the venue's own setting, which is what the
# feature video claims. **The admin control stays** — the two write the
# same column, and support still needs to set it for a venue on the phone.
#
# Everything a panel displays comes from `platform_settings` through
# `platform_fees`, never from a number typed into the HTML: change the fee
# in Admin and this page changes with it.

_SELF_PAY = "self_pay"
# A transaction that has not yet taken the venue's money. Anything in this
# set is a promise GigsFill has made to an artist and has still to keep.
_UNCHARGED = ("scheduled", "charge_retry", "pending", "processing")


def _billing_settings(db):
    from backend.services import platform_fees as pf
    rows = db.execute(text(
        "SELECT setting_key, setting_value FROM platform_settings")).fetchall()
    wanted = set(pf.SETTING_KEYS) | {
        "self_pay_fee_type", "self_pay_flat_fee", "self_pay_fee_percent",
        "self_pay_billing_day", "self_pay_min_invoice",
        "self_pay_billing_enabled",
    }
    return {r[0]: r[1] for r in rows if r[0] in wanted}


def _billing_state(db, venue_id):
    """The venue's current arrangement, and what is mid-flight under it."""
    row = db.execute(text(
        "SELECT payments_suspended, billing_mode, billing_mode_set_by "
        "FROM venue_payment_overrides WHERE venue_id = :vid"),
        {"vid": venue_id}).mappings().first()
    suspended = bool(row and row["payments_suspended"])
    mode = ((row["billing_mode"] if row else "") or "").strip().lower()
    if suspended and mode == _SELF_PAY:
        current = _SELF_PAY
    elif suspended:
        # payments_suspended with no billing_mode is a free trial: GigsFill
        # charges nothing at all. That is an arrangement support makes, not
        # a preference, so the venue cannot change it from here.
        current = "free_trial"
    else:
        current = "full_service"
    return current, (row["billing_mode_set_by"] if row else None)


def _mid_flight(db, venue_id):
    """Bookings already made whose payment arrangement is already fixed.

    This is what the confirmation has to say out loud. A venue switching to
    self-pay is not switching the gigs it has already booked: an artist
    accepted those on the understanding that GigsFill pays, and the payout
    scheduler honours them (see the self-pay branch there). Likewise fees
    already accrued still appear on the next invoice after switching back —
    the monthly sweep selects on `self_pay_invoice_id IS NULL`, which has no
    date window in it.
    """
    # This venue's today, bound (2026-11-30). `DATE('now', 'localtime')`
    # is UTC on this droplet, so from about 4pm Pacific a booking dated
    # TONIGHT fell out of both counts -- and these two numbers are what
    # the switch confirmation states out loud about money already
    # committed. Under-stating them is the direction that matters here.
    _vtoday = _VenueClock(db=db).today(int(venue_id)).isoformat()

    gigsfill_pays = db.execute(text(f"""
        SELECT COUNT(DISTINCT t.gig_id) AS gigs,
               COALESCE(SUM(t.artist_payout_cents), 0) AS cents
          FROM transactions t JOIN gigs g ON g.id = t.gig_id
         WHERE g.venue_id = :vid
           AND COALESCE(t.transaction_type, 'single') IN ('venue_charge', 'single')
           AND t.status IN ({','.join("'" + s + "'" for s in _UNCHARGED)})
           AND g.date >= :today
    """), {"vid": venue_id, "today": _vtoday}).mappings().first()

    accrued = db.execute(text("""
        SELECT COUNT(*) AS fees, COALESCE(SUM(venue_charge_cents), 0) AS cents
          FROM transactions t JOIN gigs g ON g.id = t.gig_id
         WHERE g.venue_id = :vid
           AND t.transaction_type = 'self_pay_fee'
           AND t.status = 'fee_accrued'
           AND t.self_pay_invoice_id IS NULL
    """), {"vid": venue_id}).mappings().first()

    you_pay = db.execute(text("""
        SELECT COUNT(DISTINCT t.gig_id) AS gigs
          FROM transactions t JOIN gigs g ON g.id = t.gig_id
         WHERE g.venue_id = :vid
           AND t.transaction_type = 'self_pay_fee'
           AND g.date >= :today
    """), {"vid": venue_id, "today": _vtoday}).mappings().first()

    return {
        "gigsfill_pays_gigs": int(gigsfill_pays["gigs"] or 0),
        "gigsfill_pays_cents": int(gigsfill_pays["cents"] or 0),
        "you_pay_gigs": int(you_pay["gigs"] or 0),
        "accrued_fee_count": int(accrued["fees"] or 0),
        "accrued_fee_cents": int(accrued["cents"] or 0),
    }


@router.get("/api/venues/{venue_id}/billing-mode")
def get_venue_billing_mode(venue_id: int, user=Depends(get_current_user),
                           db=Depends(get_db)):
    from backend.services import platform_fees as pf
    from backend.utils import check_venue_access
    check_venue_access(db, venue_id, user.id)

    settings = _billing_settings(db)
    current, set_by = _billing_state(db, venue_id)
    absorbs = db.execute(text(
        "SELECT COALESCE(absorbs_artist_fee, 0) AS a FROM venues WHERE id = :vid"),
        {"vid": venue_id}).mappings().first()
    rates = pf.headline_rates(settings, venue_absorbs=bool(absorbs and absorbs["a"]))

    card = db.execute(text(
        "SELECT stripe_payment_method_id FROM entity_payment_settings "
        "WHERE entity_type = 'venue' AND entity_id = :vid"),
        {"vid": venue_id}).mappings().first()
    has_card = bool(card and card.get("stripe_payment_method_id"))

    def _f(key, default):
        try:
            return float(settings.get(key, default))
        except (TypeError, ValueError):
            return default

    # The same $300 gig costed both ways, from the same functions that
    # charge it. An example beats a rate: "5% of gig pay" and "$5 per
    # booking" are not comparable until a number is put through both.
    example_cents = 30000
    return {
        "mode": current,
        "changeable": current in ("full_service", _SELF_PAY),
        "locked_reason": (
            "Your venue is on a free trial — GigsFill charges nothing at all "
            "while it runs. Contact us to change how you're billed."
            if current == "free_trial" else None),
        "set_by_admin": bool(set_by),
        "has_card": has_card,
        "self_pay_billing_enabled": str(
            settings.get("self_pay_billing_enabled", "")).strip().lower()
            in ("1", "true", "yes", "on"),
        "mid_flight": _mid_flight(db, venue_id),
        # 2026-11-16: whether the ARTIST is charged any share of the fee at
        # all. The venue page uses it to decide whether to offer "Cover the
        # artist's share" — a preference that buys nothing while this is 0,
        # since every artist then already keeps 100% of the listed pay. See
        # platform_fees.artist_pays_a_share.
        "artist_rate_percent": rates["artist_rate_percent"],
        "full_service": {
            "rate_percent": rates["venue_rate_percent"],
            "rate_steps_down": rates["steps_down"],
            "min_fee_dollars": _f("platform_min_fee", 0.0),
            "max_fee_dollars": _f("platform_max_fee", 0.0),
            "example_gig_dollars": example_cents / 100.0,
            "example_fee_dollars": pf.gross_fee_cents(example_cents, settings) / 100.0,
        },
        "self_pay": {
            "fee_type": (settings.get("self_pay_fee_type") or "flat").strip().lower(),
            "summary": pf.self_pay_summary(settings),
            "billing_day": int(_f("self_pay_billing_day", 1)),
            "min_invoice_dollars": _f("self_pay_min_invoice", 0.0),
            "example_gig_dollars": example_cents / 100.0,
            "example_fee_dollars": pf.self_pay_fee_cents(example_cents, settings) / 100.0,
        },
    }


@router.put("/api/venues/{venue_id}/billing-mode")
async def set_venue_billing_mode(venue_id: int, request: Request,
                                 user=Depends(get_current_user),
                                 db=Depends(get_db)):
    from backend.utils import check_venue_access
    check_venue_access(db, venue_id, user.id)

    body = await request.json()
    want = (body.get("mode") or "").strip().lower()
    if want not in ("full_service", _SELF_PAY):
        raise HTTPException(400, "mode must be 'full_service' or 'self_pay'")

    current, _ = _billing_state(db, venue_id)
    if current == "free_trial":
        # Ending a free trial has consequences this endpoint does not
        # handle (the admin one converts audit rows into real charges).
        raise HTTPException(
            409, "This venue is on a free trial. Contact GigsFill to change "
                 "how you're billed.")
    if current == want:
        return {"ok": True, "mode": current, "changed": False}

    if want == _SELF_PAY:
        # Self-pay is not "no card needed": the monthly invoice for the
        # booking fees is charged to one, and a venue that switches with
        # no card on file simply fails that invoice a month later and gets
        # suspended for it. Refuse now, with the reason.
        card = db.execute(text(
            "SELECT stripe_payment_method_id FROM entity_payment_settings "
            "WHERE entity_type = 'venue' AND entity_id = :vid"),
            {"vid": venue_id}).mappings().first()
        if not (card and card.get("stripe_payment_method_id")):
            raise HTTPException(
                400, "Add a payment method first — booking fees are billed "
                     "to it once a month.")

    now = utcnow_naive()
    exists = db.execute(text(
        "SELECT id FROM venue_payment_overrides WHERE venue_id = :vid"),
        {"vid": venue_id}).fetchone()
    if want == _SELF_PAY:
        if exists:
            db.execute(text("""
                UPDATE venue_payment_overrides
                   SET payments_suspended = 1, billing_mode = 'self_pay',
                       billing_mode_set_by = :uid, billing_mode_set_at = :now
                 WHERE venue_id = :vid"""),
                {"vid": venue_id, "uid": user.id, "now": now})
        else:
            db.execute(text("""
                INSERT INTO venue_payment_overrides
                    (venue_id, payments_suspended, suspended_by, suspended_at,
                     notes, billing_mode, billing_mode_set_by, billing_mode_set_at)
                VALUES (:vid, 1, :uid, :now, :notes, 'self_pay', :uid, :now)"""),
                {"vid": venue_id, "uid": user.id, "now": now,
                 "notes": "Self-pay chosen by the venue"})
    else:
        # Back to full service. The row is UPDATEd, not deleted: it also
        # carries admin's own fields (fee_pct_override, the zero-pay
        # counters, notes), and a venue flipping a preference must not
        # wipe those. Nothing here touches `venues.payment_status`, which
        # is where a suspension for non-payment lives — otherwise this
        # setting would be a way to un-suspend yourself.
        db.execute(text("""
            UPDATE venue_payment_overrides
               SET payments_suspended = 0, billing_mode = NULL,
                   billing_mode_set_by = :uid, billing_mode_set_at = :now
             WHERE venue_id = :vid"""),
            {"vid": venue_id, "uid": user.id, "now": now})
    # Append to the history BEFORE committing, so "what was the mode at
    # 9:59pm" and "what is the mode" can never disagree. mode_at() reads
    # this table; see services/billing_mode.py for why the column alone is
    # not enough.
    from backend.services import billing_mode as bm
    bm.record_change(db, venue_id, want, changed_by=user.id, source="venue",
                     when=now)
    db.commit()

    logger.info("venue %s billing mode %s -> %s by user %s",
                venue_id, current, want, user.id)
    # Artists who have already booked a gig here were told at booking how
    # they would be paid, and that has just changed under them. The money
    # is the same either way -- the venue still owes it -- but nobody would
    # otherwise tell them which hand it comes from.
    try:
        bm.notify_artists_of_change(db, venue_id, want)
    except Exception as err:
        logger.warning("venue %s: could not notify artists of billing change: %s",
                       venue_id, err)
    return {"ok": True, "mode": want, "changed": True,
            "mid_flight": _mid_flight(db, venue_id)}

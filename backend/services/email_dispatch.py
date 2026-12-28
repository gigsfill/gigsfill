"""
Email Dispatch Service
=======================
Centralized email sending for gig events (booking, cancellation).
Replaces the copy-pasted try/except blocks scattered across gigs.py.
"""

import logging
from sqlalchemy import text

from backend.services import gig_pay as _gp
from backend.services import gig_artists as _ga
# One word for "no price set yet", defined in gig_pay beside the three-state
# rule it belongs to. Imported rather than restated: this module and
# api-globals.js are the two places that render it to a human.
from backend.services.gig_pay import PAY_TBD
from backend.services.notification_service import format_time_12hr

logger = logging.getLogger("gigsfill.services.email_dispatch")


def _pays_vars(db, gig_id, venue_id, venue_name=None) -> dict:
    """Who pays the artist, as template variables.

    2026-11-13. Four templates carried a `{{#is_free_trial}}` block and
    `_venue_on_free_trial` tested `payments_suspended` alone — which is
    set by self-pay as well — so a SELF-PAY booking told the artist
    "Free Trial venue" and told the venue "your card will not be charged
    for this booking", omitting the booking fee that was accruing. Right
    instruction, wrong label, and on the venue side materially wrong.

    One helper, the same one the gig modal and the contract use, so the
    sentence cannot be worded three ways.
    """
    try:
        from backend.services import billing_mode as bm
        return bm.disclosure_vars(db, gig_id, venue_id, venue_name)
    except Exception as err:
        logger.warning("could not build pays vars for gig %s: %s", gig_id, err)
        return {}


def _venue_on_free_trial(db, venue_id) -> bool:
    """Check if a venue is currently on Free Trial (payments suspended).

    Feeds `is_free_trial` to the VENUE templates only, as of 2026-11-17 --
    the owner: *"this info is not for anyone to know but me and the venue"*.
    The venue's block says their card will not be charged, which they need
    before an artist books; the artist's copy was removed, because what the
    artist needs is who pays them and `{{pays_artist}}` says exactly that
    (services/billing_mode.disclosure) without naming an arrangement that is
    between GigsFill and the venue.

    Silent-false on any error (defensive: emails should never fail because
    the trial-check couldn't run).
    """
    if not venue_id:
        return False
    try:
        row = db.execute(
            text("SELECT payments_suspended, billing_mode FROM venue_payment_overrides "
                 "WHERE venue_id = :vid"),
            {"vid": venue_id}
        ).mappings().first()
        if not (row and row.get("payments_suspended")):
            return False
        # A free trial and self-pay share this column; `billing_mode` is
        # the only thing telling them apart. Without this test every
        # self-pay booking was labelled "Free Trial venue".
        return (row.get("billing_mode") or "").strip().lower() != "self_pay"
    except Exception:
        return False


def _pay_var(dollars):
    """A `{{pay}}` template variable: the figure WITHOUT a "$", or TBD.

    Every gig email template writes the symbol itself ("${{pay}}"), which
    is why this returns "200.00" and not "$200.00". TBD is the one value
    that must not read as money after that "$", and
    `email_service.strip_dollar_before_tbd` is what removes it.
    """
    if dollars is None:
        return PAY_TBD
    try:
        return f"{float(dollars):,.2f}"
    except (TypeError, ValueError):
        return PAY_TBD


def _booking_pay_dollars(db, gig, slot, artist_id):
    """The act's resolved flat pay for this slot, in dollars, or None.

    Split out of `_booking_pay_var` on 2026-12-23 because the licensing
    block needs the FIGURE and not the words. One resolution, because the
    email's pay line and the email's licensing line describing a deduction
    from it may not disagree.
    """
    stated = _gp.first_stated(slot.get('pay'), gig.get('pay'))
    if stated is None:
        return None
    return _get_effective_pay_for_slot(
        db, gig['venue_id'], artist_id, float(stated))


def _booking_pay_var(db, gig, slot, artist_id):
    """The `{{pay}}` variable for a flat booking confirmation.

    Extracted on 2026-11-20 from an inline expression that read
    `float(slot['pay'] or gig.get('pay') or 0)`. Two faults in one chain:
    the `or 0` told the artist "$0.00" about a gig nobody had priced, and a
    slot's real ZERO fell through to the gig's figure, so a charity night
    on a $200 gig promised the artist $200.

    The GROSS, deliberately, even where the venue recovers a licensing
    share from it: `{{pay}}` is the fee that was agreed, and the deduction
    is disclosed as its own line by `_pro_license_vars`. Netting it here
    would leave the act a smaller number and no explanation of it.
    """
    eff = _booking_pay_dollars(db, gig, slot, artist_id)
    if eff is None:
        return PAY_TBD
    return _pay_var(eff)


def _pro_license_vars(db, gig, slot, artist_id, venue_name=None) -> dict:
    """The venue's public performance license share, as template variables.

    Worded in `services/pro_license.py` and nowhere else, the same rule
    `_pays_vars` follows: this sentence also appears on the gig modal, in
    the signed contract and on the act's Payments tab.

    A DOOR slot takes nothing at booking -- its guarantee is the booking
    figure and its pay arrives with the receipts -- so it gets the sentence
    about settlement rather than a figure, which is the honest version of
    the same disclosure. Falls SILENT on any failure, like every other
    reader of this setting.
    """
    try:
        from backend.services import pro_license as _prol
        _venue_id = gig['venue_id']
        if (slot.get('deal_type') or '').lower() == 'door':
            share = _prol.per_show_cents(db, _venue_id)
            if share <= 0:
                return {"pro_fee_applies": "", "pro_fee_line": ""}
            acts = _prol.acts_on_night(db, gig.get('id') or gig.get('gig_id'))
            each = share // max(1, acts)
            who = venue_name or "The venue"
            return {
                "pro_fee_applies": "1",
                "pro_fee_label": _prol.LABEL,
                "pro_fee_amount": f"${each / 100:,.2f}",
                "pro_fee_line": (
                    f"{who} recovers up to ${each / 100:,.2f} of its public "
                    f"performance license fees (ASCAP, BMI and the like) from "
                    f"this booking. Because this is a door deal, it comes off "
                    f"the figure settled after the show rather than the "
                    f"guarantee, and it never takes more than "
                    f"{int(_prol.MAX_SHARE_OF_PAY * 100)}% of what you are "
                    f"paid."
                ),
            }
        pay = _booking_pay_dollars(db, gig, slot, artist_id)
        cents = None if pay is None else int(round(float(pay) * 100))
        return _prol.email_vars(db, gig.get('id') or gig.get('gig_id'),
                                _venue_id, cents, venue_name=venue_name)
    except Exception as err:
        logger.warning("could not build licensing vars for gig %s: %s",
                       gig.get('id'), err)
        return {"pro_fee_applies": "", "pro_fee_line": ""}


def format_slot_pay_summary(slot_or_gig, fallback_pay=None):
    """Render a pay description for use INSIDE an email template that
    already prepends "$" before the {pay} placeholder (the convention
    in backend/email_templates.py — "${{pay}}" → "${pay}").

    For flat-pay slots: "60.00".
    For door-split slots (deal_type='door'): "50.00 guarantee + 20% of door".

    For surfaces OUTSIDE of email-template substitution (JSON API responses,
    contracts, direct frontend display) use `format_pay_summary_with_sign`
    instead — it adds the leading "$".

    `slot_or_gig` is a dict-like (sqlalchemy mappings row or plain dict).
    `fallback_pay` is used when the slot has no pay column. All values
    are coerced safely so a missing column doesn't blow up the email send.
    """
    def _get(k, default=None):
        if slot_or_gig is None:
            return default
        try:
            v = slot_or_gig.get(k) if hasattr(slot_or_gig, 'get') else slot_or_gig[k]
        except (KeyError, IndexError, TypeError):
            return default
        return v if v is not None else default

    deal_type = (_get('deal_type', 'flat') or 'flat').lower()
    pay_raw = _get('pay')
    if pay_raw is None:
        pay_raw = fallback_pay
    # NO FIGURE AT ALL is its own answer, and it is not zero. 2026-11-20,
    # the owner: *"i think 0 should be a legitimate value. maybe charity gig
    # so both agree on 0 gig fee... TBD means artist knows no price set yet,
    # or venue uses ticket system so nobody lnows until show is over and
    # they count the door"* -- and, on what TBD should do: *"it should
    # behave like any other pay. pay everywhere just says tbd instead of
    # dollar amt. this is an understanding between venue and artists."*
    #
    # Checked BEFORE the float coercion, because `float(None or 0)` is the
    # line that has always turned the absence into $0.00. The door branch
    # still gets first refusal below: a door deal is not an unknown price,
    # it is a known formula, and it says so.
    tbd = pay_raw is None and not slot_has_door_terms(slot_or_gig)
    try:
        pay_f = float(pay_raw or 0)
    except (TypeError, ValueError):
        pay_f = 0.0

    # IMPORTANT: do NOT include the leading "$" — every gig-related email
    # template already prepends a literal "$" before the {pay} placeholder
    # (see email_templates.py — "${{pay}}" is the convention). Adding "$"
    # here would produce "$$60.00" in the rendered email.
    if deal_type == 'door':
        gua_cents = int(_get('guarantee_cents', 0) or 0)
        pct = int(_get('door_pct', 0) or 0)
        gua_dollars = gua_cents / 100.0
        # If neither guarantee nor pct is set, fall back to flat formatting
        # so emails don't say "$0 guarantee + 0% of door" — that's worse
        # than just hiding the deal terms.
        if gua_cents > 0 or pct > 0:
            # Returns e.g. "50.00 guarantee + 20% of door" → template adds
            # the "$": "$50.00 guarantee + 20% of door"
            return f"{gua_dollars:,.2f} guarantee + {pct}% of door"
    if tbd:
        # The one return from this function that must NOT read as money
        # after the "$" every gig email template prepends to it. That is
        # `email_service.render_template`'s job: a value of PAY_TBD eats the
        # "$" in front of its placeholder, so "${{pay}}" renders "TBD" and
        # not "$TBD". Nine templates write that shape today.
        return PAY_TBD
    return f"{pay_f:,.2f}"


def format_pay_summary_with_sign(slot_or_gig, fallback_pay=None) -> str:
    """Same as `format_slot_pay_summary` but INCLUDES the leading "$".
    Use for JSON API responses (e.g. pay_summary field), contract bodies,
    SMS strings, anywhere outside of "${{pay}}" template substitution.

    Returns "$60.00" for flat or "$50.00 guarantee + 20% of door" for door deals.

    "TBD" comes back WITHOUT a "$" (2026-11-20): a gig with no figure set
    has no amount to sign, and "$TBD" is not a thing.
    """
    inner = format_slot_pay_summary(slot_or_gig, fallback_pay)
    if inner == PAY_TBD:
        return PAY_TBD
    return "$" + inner


def slot_has_door_terms(slot_or_gig) -> bool:
    """True if the slot/gig dict carries usable door-deal terms.
    Mirrors the logic in `format_slot_pay_summary` so the two stay in sync.
    """
    if slot_or_gig is None:
        return False
    try:
        deal_type = (slot_or_gig.get('deal_type') if hasattr(slot_or_gig, 'get') else slot_or_gig['deal_type']) or 'flat'
    except (KeyError, IndexError, TypeError):
        return False
    if str(deal_type).lower() != 'door':
        return False
    try:
        gua = int(slot_or_gig.get('guarantee_cents') or 0)
        pct = int(slot_or_gig.get('door_pct') or 0)
    except (KeyError, IndexError, TypeError, ValueError):
        return False
    return gua > 0 or pct > 0


def compute_slot_times(db, gig_id: int, artist_id=None) -> str:
    """Return a human-readable time string for a gig's slot(s).

    - artist_id given: returns THAT artist's slot's "start - end" if booked on
      a multi-slot gig; falls back to the gig's overall start-end otherwise.
    - artist_id None: for multi-slot, returns all booked slot times joined
      by " | " (e.g., "7:00 PM - 9:00 PM | 9:00 PM - 11:00 PM").
      For single-slot or no booked slots, returns the gig's start-end.

    Used by all dispatch paths that include the {{slot_times}} placeholder.
    """
    try:
        rows = db.execute(
            text("""SELECT gs.start_time, gs.end_time, gs.artist_id
                    FROM gig_slots gs
                    WHERE gs.gig_id = :gid AND gs.status = 'booked'
                    ORDER BY gs.slot_number ASC"""),
            {"gid": gig_id}
        ).mappings().all()
        if rows:
            if artist_id is not None:
                for r in rows:
                    if r["artist_id"] == artist_id:
                        return f"{format_time_12hr(r['start_time'])} - {format_time_12hr(r['end_time'])}"
            return " | ".join(
                f"{format_time_12hr(r['start_time'])} - {format_time_12hr(r['end_time'])}"
                for r in rows
            )
        g = db.execute(
            text("SELECT start_time, end_time FROM gigs WHERE id = :gid"),
            {"gid": gig_id}
        ).mappings().first()
        if g and g["start_time"]:
            if g["end_time"]:
                return f"{format_time_12hr(g['start_time'])} - {format_time_12hr(g['end_time'])}"
            return format_time_12hr(g["start_time"])
    except Exception as _e:
        logger.warning(f"compute_slot_times failed for gig {gig_id}: {_e}")
    return ""


def _get_effective_pay_for_slot(db, venue_id: int, artist_id: int, base_pay: float) -> float:
    """Return max(base_pay, artist pay override) for email display.

    Override only applies when status='approved' — a pending/denied/revoked row still
    carries the override columns from before, but should not affect emails.

    2026-11-17: the read moved into `gig_pay.override_cents`, which the
    post-show lineup correction also needs. Two copies of this SQL is how an
    email comes to quote a figure the booking does not pay — the same bug
    one layer over from the one that made `relineup` discard the override
    outright. The MAX stays here because this half is display-side and
    takes dollars.
    """
    try:
        from backend.services.gig_pay import override_cents as _ov
        ov = _ov(db, venue_id, artist_id) / 100.0
        if ov > base_pay:
            return ov
    except Exception:
        pass
    return base_pay


def format_email_date(date_val) -> str:
    """Convert YYYY-MM-DD or date object to 'Friday, March 6, 2026' format."""
    try:
        from datetime import datetime as _dt
        if isinstance(date_val, str):
            d = _dt.strptime(str(date_val)[:10], "%Y-%m-%d")
        else:
            d = _dt.combine(date_val, _dt.min.time())
        return d.strftime("%A, %B %-d, %Y")
    except Exception:
        return str(date_val)


def _maps_url(address: str) -> str:
    """Return a Google Maps URL for the given address string."""
    from urllib.parse import quote
    return f"https://www.google.com/maps/search/?api=1&query={quote(address)}"


def _fetch_venue_detail_vars(db, venue_id, gig_notes=None, gig_id=None):
    """Venue details as human-readable template variables.

    **Pass `gig_id` whenever the email is about one gig.** Without it this
    returns the venue's standing defaults, which is right for a venue-level
    message (a radius blast advertising the room) and wrong for anything
    describing a specific night.

    2026-11-19, the owner: *"make sure email templates, like artist booked a
    gig, venue notice that artist booked gig, etc... that we are using the
    venue details from the gig modal if Venue user clicked the option 'This
    gig differs from my usual venue setup'. i don't think we are currently."*
    They were right. This read `FROM venues` alone, and it only ever took a
    `venue_id`, so it had no way to see a per-gig override even in
    principle. A venue providing a PA for one big night emailed the artist
    "No — bring your own", and a venue NOT providing one on a night it
    usually does emailed "Provided" — the worse direction, since the artist
    turns up with nothing.

    `services/gig_spec` is the one resolver for these sixteen fields, and
    its docstring says so: *"Everything that reads a spec field must come
    through here."* This is now one of those callers.
    """
    try:
        v = db.execute(text("""
            SELECT venue_size,
                   address_line_1, address_line_2, city, state, postal_code,
                   has_stage, stage_width_ft, stage_depth_ft, setup_location_description,
                   has_sound_equipment, sound_equipment_description,
                   has_sound_engineer, sound_engineer_details,
                   has_lighting, lighting_description,
                   arrival_time_type, arrival_no_earlier_than_hour, arrival_no_earlier_than_period,
                   bar_tab_details, food_tab_details
            FROM venues WHERE id = :vid
        """), {"vid": venue_id}).mappings().first()
        if not v:
            return {}
        # The override, when this email is about one gig. Address and
        # capacity are properties of the building and are not overridable,
        # so they pass straight through.
        if gig_id:
            from backend.services.gig_spec import apply_to_venue
            v = apply_to_venue(db, gig_id, dict(v))

        # Address — build multi-line string
        parts = []
        if v.get('address_line_1'): parts.append(v['address_line_1'])
        if v.get('address_line_2'): parts.append(v['address_line_2'])
        city_state_zip = ' '.join(filter(None, [v.get('city'), v.get('state'), v.get('postal_code')]))
        if city_state_zip: parts.append(city_state_zip)
        venue_address = ', '.join(parts) if parts else 'Not provided'

        # Capacity
        cap = v.get('venue_size') or ''
        venue_capacity = cap if cap else 'Not specified'

        # Arrival
        atype = (v.get('arrival_time_type') or '').lower().strip()
        if atype == 'flexible':
            arrival_info = 'Flexible'
        elif atype == 'no_earlier_than' and v.get('arrival_no_earlier_than_hour'):
            h = int(v['arrival_no_earlier_than_hour'])
            period = (v.get('arrival_no_earlier_than_period') or 'PM').upper()
            arrival_info = f'No earlier than {h}:00 {period}'
        elif atype == 'no_earlier_than':
            arrival_info = 'No earlier than — time not specified'
        else:
            arrival_info = 'Flexible'

        # Stage — 2026-08-06 rewrite: show dimensions AND description
        # together when both are set (previously dropped the description
        # when dimensions were present). Also stopped surfacing a stale
        # setup description on the No branch — if there's no stage, the
        # setup notes are irrelevant.
        if v.get('has_stage'):
            _parts = ['Yes']
            # `feet()` because the gig's override column is REAL where the
            # venue's is INTEGER -- without it an overridden stage reads
            # "20.0ft x 16.0ft" and the venue's own reads "20ft x 16ft".
            from backend.services.gig_spec import feet as _feet
            _w, _d = _feet(v.get('stage_width_ft')), _feet(v.get('stage_depth_ft'))
            if _w and _d:
                _parts.append(f'{_w}ft x {_d}ft')
            _desc = (v.get('setup_location_description') or '').strip()
            if _desc:
                _parts.append(_desc)
            stage_info = ' — '.join(_parts) if len(_parts) > 1 else 'Yes'
        else:
            stage_info = 'No'

        # Sound equipment
        if v.get('has_sound_equipment'):
            desc = v.get('sound_equipment_description') or ''
            sound_info = f'Provided — {desc}' if desc else 'Provided'
        else:
            sound_info = 'No — bring your own'

        # Sound engineer
        if v.get('has_sound_engineer'):
            details = v.get('sound_engineer_details') or ''
            engineer_info = f'Provided — {details}' if details else 'Provided'
        else:
            engineer_info = 'No'

        # Lighting
        if v.get('has_lighting'):
            desc = v.get('lighting_description') or ''
            lighting_info = f'Provided — {desc}' if desc else 'Provided'
        else:
            lighting_info = 'No'

        # Jul 2026 full-site audit (E-H1): venue_address_link went into
        # emails as raw HTML, so a `"` in the address (or malicious
        # markup embedded via venue edit) escaped the href and injected
        # scripts. HTML-escape the visible text AND the href attr.
        import html as _html
        _addr_visible = _html.escape(venue_address) if venue_address else ''
        _addr_href = _html.escape(_maps_url(venue_address), quote=True) if venue_address else ''
        _addr_link = (
            f'<a href="{_addr_href}" target="_blank" style="color: #8b5cf6; text-decoration: none;">{_addr_visible}</a>'
            if venue_address and venue_address != 'Not provided'
            else _addr_visible
        )
        return {
            'venue_address':      venue_address,
            'venue_address_link': _addr_link,
            'venue_capacity':  venue_capacity,
            'arrival_info':    arrival_info,
            'stage_info':      stage_info,
            'sound_info':      sound_info,
            'engineer_info':   engineer_info,
            'lighting_info':   lighting_info,
            'bar_tab':         v.get('bar_tab_details') or 'None',
            'food_tab':        v.get('food_tab_details') or 'None',
            'notes_to_artist': gig_notes or '',
        }
    except Exception as e:
        logger.warning(f"Could not fetch venue details for {venue_id}: {e}")
        return {}


def send_booking_emails(db, gig_id_or_details, slot_id: int = None, skip_artist: bool = False):
    """
    Send booking confirmation emails for a specific slot booking.
    If slot_id is provided, only emails for that slot (not all booked slots).
    Accepts either a gig_id (int) or a dict with 'id'. Always queries DB fresh.

    skip_artist=True (2026-08-24): only send to venue-side, skip artist.
    Used by approve_booking so the artist doesn't get two emails (the
    enriched artist_booking_approved template already carries all the
    details the standard booked email would provide).
    """
    try:
        from backend.email_service import EmailService
        from backend.utils import get_all_entity_users

        gig_id = int(gig_id_or_details) if not isinstance(gig_id_or_details, dict) else (gig_id_or_details.get('id') or gig_id_or_details.get('gig_id'))
        if not gig_id:
            logger.error("[BOOKING EMAIL] No gig_id")
            return

        # Query gig base info
        gig = db.execute(text("""
            SELECT g.id, g.date, g.start_time, g.end_time, g.pay, g.title, g.notes,
                   g.venue_id, g.artist_id, g.artist_type, g.band_formats, g.styles,
                   v.venue_name
            FROM gigs g
            JOIN venues v ON g.venue_id = v.id
            WHERE g.id = :gid
        """), {"gid": gig_id}).mappings().first()

        if not gig:
            logger.error(f"[BOOKING EMAIL] Gig {gig_id} not found")
            return

        # Find all booked slots to determine who to email
        _slot_filter = "AND gs.id = :sid" if slot_id else ""
        _slot_params = {"gid": gig_id, "sid": slot_id} if slot_id else {"gid": gig_id}
        booked_slots = db.execute(text(f"""
            SELECT gs.id, gs.artist_id, gs.start_time, gs.end_time, gs.pay,
                   gs.artist_type, gs.band_formats, gs.styles, gs.booked_lineup, gs.pay_solo, gs.pay_duo, gs.pay_trio, gs.pay_full_band,
                   gs.deal_type, gs.door_pct, gs.guarantee_cents,
                   a.name as artist_name
            FROM gig_slots gs
            JOIN artists a ON a.id = gs.artist_id
            -- Audit fix (May 2026 part 6): include awaiting_venue_contract + pending_venue_approval
            WHERE gs.gig_id = :gid AND gs.status IN ('booked', 'pending_contract', 'awaiting_venue_contract', 'pending_venue_approval')
            {_slot_filter}
        """), _slot_params).mappings().all()

        if not booked_slots:
            # Jul 2026: legacy single-slot gig.artist_id fallback removed.
            # Backfill in db.setup_database ensures every gig has ≥1
            # gig_slots row, so if no booked_slots came back from the
            # slot query, there really is no booking to email about.
            # (The old fallback synthesized a slot from gig-level fields
            # for pre-multi-slot data; that shape no longer exists.)
            logger.error(f"[BOOKING EMAIL] No booked slots for gig {gig_id}")
            return

        email_service = EmailService(db)
        venue_vars = _fetch_venue_detail_vars(
            db, gig["venue_id"], gig_notes=gig.get("notes", ""), gig_id=gig_id)
        # 2026-08-21: pass Free Trial status through so booking-confirmation
        # templates can render a "no card charge — arrange payment directly"
        # note. Empty string when NOT on trial so {{#is_free_trial}} blocks
        # evaluate to falsy per the Mustache render at email_service.py:229.
        _is_free_trial = '1' if _venue_on_free_trial(db, gig["venue_id"]) else ''

        # Far-away-booking detection (May 2026 part 10h). The blast email
        # radius (20mi default) only limits who gets NOTIFIED — any artist on
        # the platform can book during an open-blast window. So a touring band
        # from out of state can legitimately grab an opening. We don't block
        # that, but we (a) flag it to the venue so they're not surprised, and
        # (b) drop a soft notice on the artist's confirmation so they're sure
        # the venue is far. Threshold is admin-configurable.
        try:
            _far_miles = float(db.execute(text(
                "SELECT COALESCE(setting_value, '50') FROM platform_settings WHERE setting_key='far_booking_alert_miles'"
            )).scalar() or 50)
        except Exception:
            _far_miles = 50.0
        _venue_geo = db.execute(text(
            "SELECT latitude, longitude, city, state FROM venues WHERE id = :vid"
        ), {"vid": gig["venue_id"]}).mappings().first()

        def _miles_between(lat1, lon1, lat2, lon2):
            import math
            if None in (lat1, lon1, lat2, lon2):
                return None
            R = 3959.0  # Earth radius miles
            p1, p2 = math.radians(lat1), math.radians(lat2)
            dphi = math.radians(lat2 - lat1)
            dlmb = math.radians(lon2 - lon1)
            a = math.sin(dphi/2)**2 + math.cos(p1)*math.cos(p2)*math.sin(dlmb/2)**2
            return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))

        # Send one email per booked artist using THEIR specific slot's details.
        # The venue also gets one email per booking event — using that artist's slot data
        # so the venue sees exactly which slot was just filled.
        venue_users = get_all_entity_users(db, 'venue', gig["venue_id"])

        for slot in booked_slots:
            aid = slot["artist_id"]
            email_vars = {
                # Empty-name fallback: artists.name is nullable; without a
                # default the email body renders "Hi ," (broken). Use a
                # neutral placeholder so emails always read cleanly.
                'artist_name':  slot.get("artist_name") or "there",
                'venue_name':   gig["venue_name"] or "the venue",
                'artist_id':    str(aid),
                'venue_id':     str(gig["venue_id"]),
                'gig_id':       str(gig_id),
                'date':         format_email_date(gig["date"]),
                'start_time':   format_time_12hr(slot["start_time"]),
                'end_time':     format_time_12hr(slot["end_time"]),
                # Door-deal aware. format_slot_pay_summary returns
                # "60.00" for flat or "50.00 guarantee + 20% of door"
                # when this slot is a door split (no leading "$" — the
                # template prepends one). For flat we keep the existing
                # preferred-artist override via _get_effective_pay_for_slot.
                # `first_stated`, not `slot or gig or 0` (2026-11-20). Two
                # faults in one chain: the `or 0` told the artist $0.00
                # about a gig nobody had priced, and a slot's real ZERO
                # fell through to the gig's figure -- so a charity night on
                # a $200 gig promised the artist $200. An override cannot
                # rescue an absent base; it is a MAX over a figure.
                'pay':          format_slot_pay_summary(slot) if (slot.get('deal_type') == 'door')
                                else _booking_pay_var(db, gig, slot, aid),
                'title':        gig.get("title") or "",
                'artist_type':  slot.get("artist_type") or gig.get("artist_type") or "",
                # The BOOKED lineup once there is one -- this email is
                # about a booking, and the agreement it accompanies names a
                # single lineup. See gig_pay.display_lineup.
                'band_formats': _gp.display_lineup(slot, gig),
                'styles':       ", ".join(x.strip() for x in (slot.get("styles") or gig.get("styles") or "").split(",") if x.strip()),
                'far_notice_artist': '',
                'far_notice_venue': '',
                'is_free_trial': _is_free_trial,
                # Who pays the artist, worded once in billing_mode.
                **_pays_vars(db, gig_id, gig["venue_id"],
                             venue_vars.get('venue_name')),
                # The venue's public performance license share, if it takes
                # one out of artist pay. Worded once in pro_license. The
                # flag is POSITIVE -- there is no inverted section pass --
                # so an absent key leaves nothing behind.
                **_pro_license_vars(db, {**gig, 'id': gig_id}, slot, aid,
                                    venue_vars.get('venue_name')),
                # The WHOLE bill, for the venue copy (2026-11-18). The venue
                # email names the one act that just booked -- correct, it is
                # a booking notice -- but on a multi-act night the venue also
                # needs to see who else is on the date and which slots are
                # still open. Empty string on a one-act gig, so that email
                # renders exactly as it did. See services/gig_artists.py.
                **_ga.email_vars(db, gig_id, highlight_artist_id=aid),
                **venue_vars,
            }

            # Compute artist↔venue distance and, if beyond the threshold, build
            # the two notice blocks (HTML — added to _HTML_SAFE_KEYS so they
            # render as markup, not escaped text).
            try:
                _art_geo = db.execute(text(
                    "SELECT latitude, longitude, city, state FROM artists WHERE id = :aid"
                ), {"aid": aid}).mappings().first()
                if _venue_geo and _art_geo:
                    _dist = _miles_between(
                        _art_geo["latitude"], _art_geo["longitude"],
                        _venue_geo["latitude"], _venue_geo["longitude"]
                    )
                    if _dist is not None and _dist > _far_miles:
                        # Jul 2026 full-site audit (E-H1): escape the
                        # user-controlled fragments before interpolating
                        # into the "safe HTML" block. Whitelist covers the
                        # wrapper only, not `artist_name`/city/state.
                        import html as _html
                        _mi = int(round(_dist))
                        _v_loc = _html.escape(", ".join([p for p in [_venue_geo.get("city"), _venue_geo.get("state")] if p]) or "the venue's area")
                        _a_loc = _html.escape(", ".join([p for p in [_art_geo.get("city"), _art_geo.get("state")] if p]) or "out of the area")
                        _art_name_esc = _html.escape(slot.get("artist_name") or "this artist")
                        email_vars['far_notice_artist'] = (
                            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
                            f'style="margin:16px 0;"><tr><td style="background:#fffbeb;border:1px solid #fcd34d;'
                            f'border-radius:6px;padding:14px 16px;font-size:13px;line-height:1.5;color:#92400e;">'
                            f'📍 Heads up: this venue is in <strong>{_v_loc}</strong>, about '
                            f'<strong>{_mi} miles</strong> from your listed location. Just making sure '
                            f'you can perform in person — if you booked this by mistake, please cancel so '
                            f'the venue can re-open the slot.</td></tr></table>'
                        )
                        email_vars['far_notice_venue'] = (
                            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
                            f'style="margin:16px 0;"><tr><td style="background:#eff6ff;border:1px solid #bfdbfe;'
                            f'border-radius:6px;padding:14px 16px;font-size:13px;line-height:1.5;color:#1e40af;">'
                            f'📍 Heads up: <strong>{_art_name_esc}</strong> is based in '
                            f'<strong>{_a_loc}</strong>, about <strong>{_mi} miles</strong> away. They booked through '
                            f'your open-gig window. If this looks like a mistake, you can cancel the booking from the '
                            f'gig details.</td></tr></table>'
                        )
            except Exception as _de:
                logger.warning(f"[BOOKING EMAIL] far-distance notice failed for gig {gig_id} artist {aid}: {_de}")

            # Artist email — each booked artist gets their own slot-specific confirmation.
            # Audit fix (May 2026 part 4): track which emails we sent on
            # the artist side so the venue loop below can skip the same
            # email if the same user owns both sides. Previously a user
            # who owned both the artist and the venue got two emails for
            # the same booking.
            # 2026-08-24: skip_artist=True caller (approve_booking) wants
            # only venue-side to fire because the artist already got the
            # enriched artist_booking_approved email with all the same
            # detail.
            artist_users = get_all_entity_users(db, 'artist', aid)
            _booked_sent_artists = set()
            if skip_artist:
                # Still track artist_users' emails so the venue-side loop
                # below can skip a shared owner (same-user-owns-both), which
                # is why we populate _booked_sent_artists rather than
                # returning early.
                for au in artist_users:
                    _booked_sent_artists.add(au["email"])
                logger.info(f"[BOOKING EMAIL] skip_artist=True — skipping {len(artist_users)} artist recipient(s) for gig {gig_id}")
            else:
                for au in artist_users:
                    if au["email"] in _booked_sent_artists:
                        continue
                    _booked_sent_artists.add(au["email"])
                    result = email_service.send_notification_email(
                        user_email=au["email"], user_id=au["user_id"],
                        notification_type='artist_gig_booked', variables=email_vars
                    )
                    logger.info(f"[BOOKING EMAIL] artist result={result} to={au['email']}")

            # Venue email — bypass preferences, venue must always know about bookings
            # 2026-08-24: removed the "shared user" skip. When one person owns
            # both the artist and the venue on a booking, they still need
            # BOTH emails: the artist email says "You're booked at X!" (pay,
            # venue details for the performer), the venue email says
            # "{{artist}} booked your gig" (artist info, venue-side recap).
            # Distinct subjects + perspectives — not real duplicates. The
            # skip was a May 2026 fix aimed at literal-duplicate suppression
            # that turned out too aggressive.
            _booked_sent_venues = set()
            for vu in venue_users:
                if vu["email"] in _booked_sent_venues:
                    continue
                _booked_sent_venues.add(vu["email"])
                try:
                    from backend.email_service import _smtp_send as _bk_smtp
                    from email.mime.multipart import MIMEMultipart as _BM
                    from email.mime.text import MIMEText as _BT
                    from email.utils import formataddr as _bkfa
                    tpl = email_service.get_template('venue_gig_booked')
                    if tpl and email_service.enabled:
                        subj = email_service.render_template(tpl['subject'], email_vars)
                        body = email_service.render_template(tpl['body'], email_vars)
                        msg = _BM("alternative")
                        msg['Subject'] = subj
                        msg['From'] = _bkfa((email_service.from_name, email_service.from_email)) if email_service.from_name else email_service.from_email
                        msg['To'] = vu["email"]
                        msg['X-Mailer'] = 'GigsFill'
                        msg.attach(_BT(body, 'html'))
                        # `template_key` is what files this row in `email_log`
                        # under the template it was rendered from. This block
                        # bypasses `send_notification_email` (which passes it
                        # for itself), so it has to name the key here.
                        _bk_smtp(email_service.smtp_server, email_service.smtp_port,
                                 email_service.smtp_username, email_service.smtp_password, msg,
                                 template_key='venue_gig_booked')
                        logger.info(f"[BOOKING EMAIL] venue booked sent to {vu['email']}")
                    else:
                        result = email_service.send_notification_email(
                            user_email=vu["email"], user_id=vu["user_id"],
                            notification_type='venue_gig_booked', variables=email_vars
                        )
                        logger.info(f"[BOOKING EMAIL] venue result={result} to={vu['email']}")
                except Exception as _bve:
                    logger.error(f"[BOOKING EMAIL] venue send FAILED to {vu['email']}: {_bve}", exc_info=True)

    except Exception as e:
        import traceback
        logger.error(f"[BOOKING EMAIL] ERROR: {e}\n{traceback.format_exc()}")


def send_cancellation_emails(db, gig_details: dict, cancellation_reason: str = "",
                             slot_info: str = "", skip_venue_email: bool = False,
                             cancelled_by: str = "venue"):
    """
    Send cancellation emails to ALL entity users for both artist and venue.
    Venue email includes a waitlist status message if artists are waiting.
    skip_venue_email: set True when within blast window — blast summary covers venue notification.
    cancelled_by: "venue" or "artist" — drives the subject line on the venue email
                  so the venue can immediately see who actually cancelled.
    """
    logger.info(f"[CANCEL EMAIL] send_cancellation_emails: gig={gig_details.get('id') or gig_details.get('gig_id')}, artist_id={gig_details.get('artist_id')}, venue_id={gig_details.get('venue_id')}, cancelled_by={cancelled_by}")
    try:
        from backend.email_service import EmailService
        from backend.utils import get_all_entity_users
        email_service = EmailService(db)

        reason = cancellation_reason or "No reason provided"

        # ── Build waitlist message for venue email ────────────────────────
        gig_id = gig_details.get('id') or gig_details.get('gig_id')
        waitlist_message = ""
        if gig_id:
            try:
                from sqlalchemy import text as _text
                from datetime import datetime as _dt, timezone as _tz, timedelta as _td
                wl_rows = db.execute(
                    _text("""
                        SELECT a.name as artist_name, w.id, w.offer_sent, w.offer_declined,
                               w.offer_expires_at
                        FROM gig_waitlist w
                        JOIN artists a ON a.id = w.artist_id
                        WHERE w.gig_id = :gid
                          AND (w.offer_declined = 0 OR w.offer_declined IS NULL)
                          -- 2026-11-20: must match what
                          -- `_send_sequential_offer` will actually offer.
                          -- This paragraph PROMISES things -- "an email
                          -- was sent to X, they have until 4:43 PM",
                          -- "we will automatically contact Y, Z" -- and
                          -- with availability or hold rows counted here
                          -- not one of those sentences was true: that
                          -- sender filters them out, so nobody was
                          -- emailed and nobody would be. At a
                          -- hand-booking venue, whose whole premise is
                          -- that IT picks, the venue would read that the
                          -- platform is working a queue and wait.
                          --
                          -- Counting them for the venue is fine; the
                          -- `booking_mode` docstring is right that the
                          -- rows are useful to it. Announcing offers to
                          -- them is not.
                          AND (w.source IS NULL OR w.source = 'cancellation')
                        ORDER BY w.id ASC
                    """),
                    {"gid": gig_id}
                ).mappings().all()

                # Compute the offer deadline we WILL send (same logic as waitlist.py)
                # since venue email fires before notify_waitlist sets offer_expires_at
                try:
                    _gig_date = gig_details.get("date", "")
                    _gig_start = gig_details.get("start_time", "00:00")
                    _gig_dt = _dt.fromisoformat(f"{_gig_date}T{str(_gig_start)[:5]}")
                    # Use platform timezone for consistent comparison with naive gig datetimes
                    try:
                        import pytz as _ed_pytz
                        _ed_tz_str = db.execute(_text("SELECT setting_value FROM platform_settings WHERE setting_key='platform_timezone'")).scalar() or "America/Los_Angeles"
                        _now_platform = _dt.now(_ed_pytz.timezone(_ed_tz_str)).replace(tzinfo=None)
                    except Exception:
                        _now_platform = _dt.utcnow()
                    _hours_until = (_gig_dt - _now_platform).total_seconds() / 3600
                    # Tiered: >1wk=24h, 36h-1wk=2h, <36h=30min
                    if _hours_until < 36:
                        _offer_hours = 0.5
                    elif _hours_until <= 168:
                        _offer_hours = 2
                    else:
                        _offer_hours = 24
                except Exception:
                    _offer_hours = 24
                _computed_expires = _dt.now(_tz.utc) + _td(hours=_offer_hours)

                if wl_rows:
                    names = [r["artist_name"] for r in wl_rows]
                    first = names[0]
                    # Get radius for blast fallback message
                    blast_settings = db.execute(
                        _text("""SELECT COALESCE(ven_r.radius_miles, 20) as radius,
                                        COALESCE(ven_c.blast_all_enabled, 0) as cancelled_blast_all,
                                        COALESCE(ven_c.blast_all_radius, 20) as cancelled_blast_radius
                                 FROM gigs g
                                 LEFT JOIN venue_email_notifications ven_r
                                       ON ven_r.venue_id = g.venue_id AND ven_r.notification_key = 'radius_blast'
                                 LEFT JOIN venue_email_notifications ven_c
                                       ON ven_c.venue_id = g.venue_id AND ven_c.notification_key = 'cancelled_blast'
                                 WHERE g.id = :gid"""),
                        {"gid": gig_id}
                    ).mappings().first()
                    blast_all = blast_settings and bool(blast_settings["cancelled_blast_all"])
                    blast_radius = int((blast_settings["cancelled_blast_radius"] if blast_settings else None) or 20)
                    blast_suffix = (
                        (f" and all artists within {blast_radius} miles" if blast_all else "")
                        + " depending on your Email Center settings."
                    )

                    # The clock time the first artist's offer runs out, in
                    # the platform's zone. Computed ONCE, above the branch:
                    # it used to sit inside the `len(names) == 1` arm while
                    # the `else` arm read `_deadline_str` anyway, so every
                    # cancellation with TWO OR MORE waitlisted artists raised
                    # NameError into the `except Exception as _wl_err` below
                    # and the venue's email lost the whole "here is who we
                    # are contacting, and in what order" paragraph. Silently,
                    # as a logged warning -- the mail still went, just
                    # missing the part that answers the venue's question.
                    _deadline_str = ""
                    try:
                        from zoneinfo import ZoneInfo as _ZI
                        from sqlalchemy import text as _tz_tx
                        _tz_name = db.execute(_tz_tx(
                            "SELECT setting_value FROM platform_settings WHERE setting_key='platform_timezone'"
                        )).scalar() or "America/Los_Angeles"
                        _local_exp = _computed_expires.astimezone(_ZI(_tz_name))
                        _deadline_str = _local_exp.strftime("%-I:%M %p")
                    except Exception:
                        pass

                    # And when the clock time cannot be built, the DURATION
                    # -- never the literal "24 hours", which this said until
                    # 2026-12-05. `_offer_hours` above is TIERED by how soon
                    # the night is: 0.5 inside 36 hours, 2 inside a week, 24
                    # beyond it. So "24 hours" was wrong in two tiers out of
                    # three, and wrong in the direction that costs the venue
                    # the gig: a date cancelled the day before gives the act
                    # THIRTY MINUTES, and the venue was told it had a day, so
                    # it had no reason to chase anyone. `gig_hold._window_label`
                    # is the one speller for a window (CLAUDE.md), and it says
                    # "less than an hour" rather than "0 hours" for the short
                    # tier.
                    try:
                        from backend.services.gig_hold import _window_label as _wl
                        _offer_window_human = _wl(_offer_hours)
                    except Exception:
                        _offer_window_human = "24 hours"

                    if len(names) == 1:
                        _deadline_phrase = (
                            f"<strong>{first}</strong> has until <strong>{_deadline_str}</strong> to book it!"
                            if _deadline_str else
                            f"<strong>{first}</strong> has {_offer_window_human} to respond"
                        )
                        waitlist_message = (
                            f"The gig is now open again. There is 1 waitlisted artist "
                            f"(<strong>{first}</strong>), so we will email them first. "
                            f"{_deadline_phrase}. "
                            f"If they cannot perform, an email blast will be sent to your Preferred Artists"
                            + blast_suffix
                        )
                    else:
                        rest = names[1:]
                        rest_str = ", ".join(f"<strong>{n}</strong>" for n in rest)
                        _deadline_phrase2 = (
                            f"they have until <strong>{_deadline_str}</strong> to book it!"
                            if _deadline_str
                            else f"they have {_offer_window_human} to respond"
                        )
                        waitlist_message = (
                            f"The gig is now open again. There are {len(names)} waitlisted artists, "
                            f"so we will email them in order to try and fill this gig. "
                            f"An email was sent to <strong>{first}</strong> (#1 on the waitlist) — "
                            f"{_deadline_phrase2}. If they cannot perform, we will automatically "
                            f"contact {rest_str}. "
                            f"If nobody on the waitlist can fill this gig, an email blast will be sent to your Preferred Artists"
                            + blast_suffix
                        )
            except Exception as _wl_err:
                logger.warning(f"Could not build waitlist message: {_wl_err}")

        if not waitlist_message:
            # No waitlist — generic message
            waitlist_message = (
                "The gig is now open again. An email blast will be sent to your Preferred Artists "
                "and/or artists within your configured radius depending on your Email Center settings."
            )

        # 2026-08-21: propagate Free Trial status into cancellation copy so
        # both parties see "cancelled — nothing to refund (Free Trial)"
        # instead of the standard cancellation language that implies money
        # was in flight.
        _cx_is_free_trial = '1' if _venue_on_free_trial(db, gig_details.get('venue_id')) else ''
        cancel_vars = {
            # Act type + lineup, like every other gig email. 2026-11-15: the
            # template rows went in without this, so every cancellation went out
            # with both rows empty. A row renders only when its variable is
            # supplied -- the half that rots quietly, and the half the owner saw.
            **_gp.email_lineup_vars(db, gig_id,
                                    artist_id=gig_details.get('artist_id')),
            'user_name': gig_details.get('artist_name', 'Artist'),
            'venue_name': gig_details.get('venue_name', ''),
            'artist_name': gig_details.get('artist_name', ''),
            'artist_id': str(gig_details.get('artist_id', '')),
            'venue_id': str(gig_details.get('venue_id', '')),
            'gig_id': str(gig_id or ''),
            'date': format_email_date(gig_details.get('date', '')),
            'is_free_trial': _cx_is_free_trial,
            **_pays_vars(db, gig_details.get('id') or gig_details.get('gig_id'),
                         gig_details.get('venue_id'),
                         gig_details.get('venue_name')),
            # FIX (May 2026): include time fields so cancellation emails can show
            # the slot/gig time. format_time_12hr returns '' for empty input.
            'start_time': format_time_12hr(gig_details.get('start_time', '')),
            'end_time':   format_time_12hr(gig_details.get('end_time', '')),
            # {{slot_times}} placeholder: prefer the supplied start/end (e.g. for
            # a single-slot cancel, dispatch passes that slot's times). Otherwise
            # fall back to compute_slot_times() which inspects gig_slots.
            'slot_times': (
                f"{format_time_12hr(gig_details.get('start_time'))} - {format_time_12hr(gig_details.get('end_time'))}"
                if gig_details.get('start_time') and gig_details.get('end_time')
                else compute_slot_times(db, gig_id)
            ),
            'cancellation_reason': reason,
            'waitlist_message': waitlist_message,
            # Who is STILL on this date (2026-11-18). Read after the slot
            # has been freed -- cancel_slot NULLs the slot and commits
            # before it calls here -- so the cancelled act is already gone
            # from this block and the slot it vacated shows as open.
            # min_taken=1: on a whole-gig cancel nothing is left but open
            # slots, and listing those under "Gig Cancelled" says nothing.
            **_ga.email_vars(db, gig_id, include_open=True, min_taken=1,
                             heading="Still on this date"),
        }

        # Send to ALL artist + venue users in ONE SMTP session
        import smtplib as _smtplib
        from backend.email_service import smtp_pooling_supported
        _smtp = None
        # Skip the pool when mail goes out over the HTTP API — nothing to
        # reuse, and the open would just burn a 15s timeout before the
        # per-call fallback in _cancel_send takes over.
        try:
            if email_service.enabled and smtp_pooling_supported():
                if email_service.smtp_port == 465:
                    _smtp = _smtplib.SMTP_SSL(email_service.smtp_server, email_service.smtp_port, timeout=15)
                else:
                    _smtp = _smtplib.SMTP(email_service.smtp_server, email_service.smtp_port, timeout=15)
                    _smtp.starttls()
                _smtp.login(email_service.smtp_username, email_service.smtp_password)
        except Exception as _e:
            logger.warning(f"SMTP open failed for cancellation emails: {_e}")
            _smtp = None

        # Artist email — bypass preferences, cancellations are always critical
        _cancel_artist_id = gig_details.get('artist_id')
        def _cancel_send(to_email, notification_type, subject_override=None):
            """Send cancellation email bypassing preference check.

            Audit fix (May 2026 part 3): use the pre-opened pooled ``_smtp``
            connection from the enclosing scope so the entire batch goes
            through one SMTP session. Previously this called ``_smtp_send``
            which opens a fresh connection per recipient — the optimization
            comment above the pool setup ("Send to ALL artist + venue users
            in ONE SMTP session") was a lie. Falls back to per-call open
            when the pool isn't available (SMTP login earlier failed).

            subject_override: if set, use this string instead of the template subject.
            """
            from backend.email_service import _smtp_send as _do_send
            from email.mime.multipart import MIMEMultipart as _MM
            from email.mime.text import MIMEText as _MT
            from email.utils import formataddr
            logger.info(f"[CANCEL EMAIL] _cancel_send: to={to_email} type={notification_type} smtp_enabled={email_service.enabled} smtp_server={email_service.smtp_server} smtp_user={email_service.smtp_username!r}")
            if not email_service.enabled:
                logger.error(f"[CANCEL EMAIL] EmailService not enabled — smtp_username={email_service.smtp_username!r} smtp_password_set={bool(email_service.smtp_password)}")
                return False
            tpl = email_service.get_template(notification_type)
            if not tpl:
                logger.error(f"[CANCEL EMAIL] No template '{notification_type}' — cannot send to {to_email}")
                return False
            if subject_override is not None:
                subj = email_service.render_template(subject_override, cancel_vars)
            else:
                subj = email_service.render_template(tpl['subject'], cancel_vars)
            body = email_service.render_template(tpl['body'], cancel_vars)
            msg = _MM("alternative")  # "alternative" prevents Outlook paperclip
            msg['Subject'] = subj
            msg['From'] = formataddr((email_service.from_name, email_service.from_email)) if email_service.from_name else email_service.from_email
            msg['To'] = to_email
            msg['X-Mailer'] = 'GigsFill'
            msg.attach(_MT(body, 'html'))
            # Use pooled connection when available, fall back to per-call open.
            if _smtp is not None:
                try:
                    # pooled_send applies the demo-address redirect and
                    # writes the email_log row — a pooled send reaches
                    # neither on its own. False means "deliberately not
                    # sent" (a demo address with nowhere to redirect), which
                    # must not fall through to the per-call retry below.
                    from backend.email_service import pooled_send
                    if not pooled_send(_smtp, msg, notification_type, None):
                        return False
                    logger.info(f"[CANCEL EMAIL] _cancel_send SUCCESS (pooled) to {to_email}")
                    return True
                except Exception as _pe:
                    logger.warning(f"[CANCEL EMAIL] pooled send failed, falling back to per-call: {_pe}")
            # The pooled attempt above passes `notification_type` as its third
            # POSITIONAL argument; this fallback has to name the same key, or a
            # pooled failure silently drops the attribution with the retry.
            _do_send(email_service.smtp_server, email_service.smtp_port,
                     email_service.smtp_username, email_service.smtp_password, msg,
                     template_key=notification_type)
            logger.info(f"[CANCEL EMAIL] _cancel_send SUCCESS to {to_email}")
            return True

        if _cancel_artist_id:
            try:
                artist_users = get_all_entity_users(db, 'artist', _cancel_artist_id)
                for au in artist_users:
                    try:
                        _cancel_send(au["email"], 'artist_gig_cancelled')
                        logger.info(f"[CANCEL EMAIL] artist cancel sent to {au['email']}")
                    except Exception as _ae:
                        logger.error(f"[CANCEL EMAIL] artist cancel FAILED to {au['email']}: {_ae}")
            except Exception as _ae2:
                logger.error(f"[CANCEL EMAIL] artist email error: {_ae2}")
        else:
            logger.warning(f"[CANCEL EMAIL] No artist_id — skipping artist cancel email for gig {gig_id}")

        # Venue email — bypass preferences, always fires independently
        _cancel_venue_id = gig_details.get('venue_id')
        if not _cancel_venue_id:
            logger.error(f"[CANCEL EMAIL] No venue_id — cannot send venue cancel email for gig {gig_id}")
        elif not skip_venue_email:
            try:
                venue_users = get_all_entity_users(db, 'venue', _cancel_venue_id)
                logger.info(f"[CANCEL EMAIL] sending to {len(venue_users)} venue user(s) for gig {gig_id}")
                _sent_venue_emails = set()
                # Build venue email subject based on who cancelled (May 2026 fix).
                # Default template subject hardcodes "{{artist_name}} cancelled their gig"
                # which is wrong when the venue is the canceller.
                if cancelled_by == "venue":
                    _venue_subject = "You cancelled your gig on {{date}}"
                else:
                    _venue_subject = None  # use template default ("{{artist_name}} cancelled their gig on {{date}}")
                for vu in venue_users:
                    if vu["email"] in _sent_venue_emails:
                        continue
                    _sent_venue_emails.add(vu["email"])
                    try:
                        _cancel_send(vu["email"], 'venue_gig_cancelled', subject_override=_venue_subject)
                        logger.info(f"[CANCEL EMAIL] venue cancel sent to {vu['email']} (subject_override={_venue_subject!r})")
                    except Exception as _ve:
                        logger.error(f"[CANCEL EMAIL] venue cancel FAILED to {vu['email']}: {_ve}", exc_info=True)
            except Exception as _ve2:
                logger.error(f"[CANCEL EMAIL] venue email error: {_ve2}", exc_info=True)
        else:
            logger.info(f"[CANCEL EMAIL] skipping venue generic cancel email — blast summary will cover it")

    except Exception as e:
        logger.error(f"[CANCEL EMAIL] send_cancellation_emails outer error: {e}", exc_info=True)
    finally:
        # Close the pooled SMTP connection if we opened one. Use
        # locals().get to handle the case where execution bailed before
        # _smtp was assigned.
        _smtp_local = locals().get('_smtp')
        if _smtp_local is not None:
            try:
                _smtp_local.quit()
            except Exception:
                pass


def send_contract_sign_email(db, venue_id: int, artist_id: int, gig_id: int, gig_date: str):
    """
    Send email to ALL venue users when an artist signs a contract,
    prompting them to countersign.

    Idempotent per CONTRACT, so a double-clicked Sign sends once and a
    cancel-then-rebook of the same act on the same night sends again.

    THAT WAS NOT TRUE UNTIL 2026-12-06, and the comment on the guard
    claimed it anyway: the key was `contract_sign_needed_{artist_id}`
    scoped to the gig, which is IDENTICAL on a re-book, and nothing on
    the cancel paths that keep the gig row cleared it. So the venue was
    never told to countersign the second booking, and the booking sat at
    `artist_signed` with the artist waiting and the venue with no idea
    (gig 790, reported live -- the first booking's log row from 21:21 was
    still there at 22:33).

    Somebody had already hit this on ONE path and patched it there:
    `routes/contracts.py`'s artist-uploads-signed-PDF branch DELETEs this
    exact key before calling, commented *"Clear idempotency so venue gets
    notified fresh"*. That delete is now redundant rather than wrong --
    keyed on the contract, there is nothing to clear. Four call sites
    reach this function and a fix that needed each of them to clear a key
    would be three more chances to forget; the key is resolved HERE
    instead, and none of the callers changed.

    The contract is the newest row for this (gig, artist) -- each booking
    mints one, so "newest" is the booking being signed. `ORDER BY id DESC`
    is defensive rather than load-bearing today: a cancel marks the row
    `cancelled` and `cleanup_gig_records` then DELETEs it, so only one
    ever exists per (gig, artist) and ASC would answer the same. A
    mutation to ASC survives this file's tests for exactly that reason.
    It is DESC so that a future path which keeps the cancelled row for
    audit -- the way `transactions` keeps `free_trial` rows -- picks the
    new booking rather than resurrecting the old key.

    On a lookup failure it falls back to the OLD gig+artist key: that is
    today's behavior, which errs toward not sending a duplicate, and this
    lookup reads the row the caller has just written.
    """
    try:
        from backend.email_service import EmailService
        from backend.utils import get_all_entity_users
        from sqlalchemy import text as _cse_text

        try:
            _cid = None
            try:
                _cid = db.execute(
                    _cse_text("""SELECT id FROM gig_contracts
                                  WHERE gig_id = :gid AND artist_id = :aid
                                  ORDER BY id DESC LIMIT 1"""),
                    {"gid": gig_id, "aid": artist_id}).scalar()
            except Exception as _ce:
                logger.warning(
                    "contract-sign idempotency: contract lookup failed for "
                    "gig=%s artist=%s (%s) -- falling back to the per-gig "
                    "key, which will not re-send after a rebook",
                    gig_id, artist_id, _ce)
            _ig_key = (f"contract_sign_needed_{artist_id}_c{int(_cid)}"
                       if _cid else f"contract_sign_needed_{artist_id}")
            already_sent = db.execute(
                _cse_text("SELECT 1 FROM gig_email_log WHERE gig_id = :gid AND notification_key = :key LIMIT 1"),
                {"gid": gig_id, "key": _ig_key}
            ).first()
            if already_sent:
                logger.info(f"Contract sign email already sent for gig {gig_id} artist {artist_id} contract {_cid} — skipping duplicate")
                return
            db.execute(
                _cse_text("INSERT OR IGNORE INTO gig_email_log (gig_id, venue_id, notification_key, recipient_count) VALUES (:gid, :vid, :key, 1)"),
                {"gid": gig_id, "vid": venue_id, "key": _ig_key}
            )
        except Exception as _ig_err:
            logger.warning(f"Contract sign idempotency check failed: {_ig_err}")
        # 2026-12-17: the commit was INSIDE the try, so a failed idempotency
        # INSERT skipped it -- and an uncommitted write holds SQLite's write
        # lock, while everything below this line SENDS. `_log_email` opens its
        # own SessionLocal per message, so it would block the full 10s
        # busy_timeout and lose the record of mail already sent.
        #
        # Commit rather than roll back, and commit on both paths: one caller
        # (`contracts.py` upload_signed_pdf) reaches here with the
        # contract-hold deadline and both notification fan-outs still
        # uncommitted, so a rollback would discard them -- and the SUCCESS
        # path already committed exactly those. The fallback rollback is only
        # for a session a failed statement left unable to commit; releasing
        # the lock matters more than the claim row, since a lost claim merely
        # risks a duplicate prompt while a held lock stalls the whole process.
        try:
            db.commit()
        except Exception as _cm_err:
            logger.warning(f"Contract sign idempotency commit failed: {_cm_err}")
            db.rollback()
        from sqlalchemy import text

        email_service = EmailService(db)
        if not email_service.enabled:
            logger.warning(f"Contract sign email skipped — SMTP not configured (gig {gig_id})")
            return

        venue = db.execute(
            text("SELECT venue_name FROM venues WHERE id = :vid"),
            {"vid": venue_id}
        ).mappings().first()
        artist = db.execute(
            text("SELECT name FROM artists WHERE id = :aid"),
            {"aid": artist_id}
        ).mappings().first()

        if not venue or not artist:
            logger.warning(f"Contract sign email: venue or artist not found (venue={venue_id}, artist={artist_id})")
            return

        date_display = format_email_date(gig_date)
        venue_name = venue['venue_name']
        artist_name = artist['name']

        # Build a rich slot-details block (Time / Pay / Type / Lineup / Styles)
        # for the artist's specific slot(s) so the venue email matches the
        # detail level of the other gig emails. May 15 2026 — was just a
        # bare "{{slot_times}}" inline string before.
        from sqlalchemy import text as _cse_text2
        gig_row = db.execute(_cse_text2("""
            SELECT g.title, g.notes, g.start_time, g.end_time, g.pay,
                   g.artist_type, g.band_formats, g.styles
            FROM gigs g WHERE g.id = :gid
        """), {"gid": gig_id}).mappings().first()
        slot_rows = db.execute(_cse_text2("""
            SELECT gs.slot_number, gs.start_time, gs.end_time, gs.pay,
                   gs.artist_type, gs.band_formats, gs.styles,
                   gs.deal_type, gs.door_pct, gs.guarantee_cents
            FROM gig_slots gs
            WHERE gs.gig_id = :gid AND gs.artist_id = :aid
              AND gs.status IN ('booked', 'pending_contract', 'awaiting_venue_contract')
            ORDER BY gs.slot_number ASC
        """), {"gid": gig_id, "aid": artist_id}).mappings().all()

        def _fmt_pay(v):
            try:
                pf = float(v); return f"{pf:.2f}" if pf != int(pf) else str(int(pf))
            except (ValueError, TypeError):
                return str(v or '')

        def _commas(s):
            return ', '.join(x.strip() for x in (s or '').split(',') if x.strip())

        ROW = ('<tr><td style="padding:6px 0;font-size:14px;color:#6b7280;width:130px;">{label}</td>'
               '<td style="padding:6px 0;font-size:14px;color:{color};font-weight:{weight};">{value}</td></tr>')
        SEP = '<tr><td colspan="2" style="padding:4px 0;border-top:1px solid #e5e7eb;"></td></tr>'

        slot_rows_html = []
        if slot_rows:
            for i, sl in enumerate(slot_rows):
                if i > 0:
                    slot_rows_html.append(SEP)
                t_s = format_time_12hr(sl["start_time"] or '')
                t_e = format_time_12hr(sl["end_time"] or '')
                time_str = f"{t_s} – {t_e}" if t_e else t_s
                # Door-deal aware pay rendering. format_pay_summary_with_sign
                # returns "$60.00" for flat or "$50.00 guarantee + 20% of door".
                pay_display = format_pay_summary_with_sign(
                    sl, fallback_pay=(gig_row.get("pay") if gig_row else None)
                )
                atype  = sl.get("artist_type")  or (gig_row.get("artist_type")  if gig_row else '')
                lineup = _commas(sl.get("band_formats") or (gig_row.get("band_formats") if gig_row else ''))
                styles = _commas(sl.get("styles")       or (gig_row.get("styles")       if gig_row else ''))
                slot_rows_html.append(ROW.format(label="Time",   color="#111827", weight="500", value=time_str))
                slot_rows_html.append(ROW.format(label="Pay",    color="#059669", weight="600", value=pay_display))
                if atype:  slot_rows_html.append(ROW.format(label="Type",   color="#111827", weight="500", value=atype))
                if lineup: slot_rows_html.append(ROW.format(label="Lineup", color="#111827", weight="500", value=lineup))
                if styles: slot_rows_html.append(ROW.format(label="Styles", color="#111827", weight="500", value=styles))
        # Jul 2026: legacy single-slot fallback removed — every gig has a
        # gig_slots row (see db.setup_database backfill). If we hit this
        # branch it means the caller's slot query returned nothing when it
        # should have, so we log and produce no rows rather than silently
        # swapping in gig-level umbrella data.
        elif gig_row:
            logger.warning(
                f"[CONTRACT SIGN EMAIL] gig {gig_row.get('id','?')} has no matching slots — "
                f"slot rows may have been deleted out of band. Email will have empty terms."
            )

        slots_html = ''.join(slot_rows_html)
        gig_title  = (gig_row.get("title") if gig_row else '') or ''

        email_vars = {
            'artist_name': artist_name,
            'venue_name': venue_name,
            'venue_id': str(venue_id),
            'date': date_display,
            # Keep slot_times for backward-compat with anything still using it
            'slot_times': compute_slot_times(db, gig_id, artist_id=artist_id),
            'gig_title': gig_title,
            'title': gig_title,
            'slots_html': slots_html,
        }

        venue_users = get_all_entity_users(db, 'venue', venue_id)
        logger.info(f"Contract sign email: {len(venue_users)} venue user(s) for gig {gig_id}")

        _sent_emails = set()
        for vu in venue_users:
            if vu["email"] in _sent_emails:
                continue
            _sent_emails.add(vu["email"])
            try:
                from backend.email_service import _smtp_send as _cs_smtp2
                from email.mime.multipart import MIMEMultipart as _CSM
                from email.mime.text import MIMEText as _CST
                from email.utils import formataddr as _csfa
                tpl = email_service.get_template('venue_contract_sign_needed')
                if tpl and email_service.enabled:
                    subj = email_service.render_template(tpl['subject'], email_vars)
                    body = email_service.render_template(tpl['body'], email_vars)
                    msg = _CSM("alternative")
                    msg['Subject'] = subj
                    msg['From'] = _csfa((email_service.from_name, email_service.from_email)) if email_service.from_name else email_service.from_email
                    msg['To'] = vu["email"]
                    msg['X-Mailer'] = 'GigsFill'
                    msg.attach(_CST(body, 'html'))
                    _cs_smtp2(email_service.smtp_server, email_service.smtp_port,
                              email_service.smtp_username, email_service.smtp_password, msg,
                              template_key='venue_contract_sign_needed')
                    logger.info(f"Contract sign email sent to {vu['email']} for gig {gig_id}")
                else:
                    result = email_service.send_notification_email(
                        user_email=vu["email"], user_id=vu["user_id"],
                        notification_type='venue_contract_sign_needed', variables=email_vars)
                    logger.info(f"Contract sign email to {vu['email']}: result={result}")
            except Exception as _cse:
                logger.error(f"Contract sign email FAILED to {vu['email']}: {_cse}", exc_info=True)

    except Exception as e:
        logger.error(f"Contract sign email error: {e}")


def send_gig_edited_emails(db, gig_id: int):
    """Send gig-edited notification to all booked artists (single-slot and multi-slot)."""
    try:
        from backend.email_service import EmailService
        from backend.utils import get_all_entity_users
        from backend.services.email_dispatch import _fetch_venue_detail_vars

        email_service = EmailService(db)

        gig = db.execute(text("""
            SELECT g.id, g.date, g.start_time, g.end_time, g.pay, g.title, g.notes,
                   g.venue_id, g.artist_id,
                   g.artist_type, g.band_formats, g.styles,
                   v.venue_name
            FROM gigs g
            JOIN venues v ON g.venue_id = v.id
            WHERE g.id = :gid
        """), {"gid": gig_id}).mappings().first()
        if not gig:
            return

        date_display = format_email_date(gig["date"])
        venue_vars = _fetch_venue_detail_vars(
            db, gig["venue_id"], gig_notes=gig.get("notes", ""), gig_id=gig_id)

        base_vars = {
            "venue_name":   gig["venue_name"],
            "date":         date_display,
            "start_time":   format_time_12hr(gig["start_time"]),
            "end_time":     format_time_12hr(gig["end_time"]),
            # TBD when the gig states nothing; overridden per-artist below.
            "pay":          _pay_var(_gp.first_stated(gig['pay'])),
            "title":        gig.get("title") or "",
            "notes":        gig.get("notes") or "",
            "artist_type":  gig.get("artist_type") or "",
            "band_formats": ", ".join(x.strip() for x in (gig.get("band_formats") or "").split(",") if x.strip()),
            "styles":       ", ".join(x.strip() for x in (gig.get("styles") or "").split(",") if x.strip()),
            "gig_id":       str(gig_id),
            **venue_vars,
        }

        # Collect all booked artists from slots
        # BUG FIX (Jul 2026 audit): match the status set notify_gig_edited uses
        # so artists mid-contract-flow (pending_contract / awaiting_venue_contract
        # / pending_venue_approval) get the edit email in addition to the in-app
        # notification. Previously they got the notification but no email — a
        # silent divergence per the audit report.
        _IN_FLIGHT = ('booked','pending_contract','awaiting_venue_contract','pending_venue_approval')
        artist_ids = set()
        slots_all = db.execute(text("""
            SELECT DISTINCT artist_id FROM gig_slots
            WHERE gig_id = :gid AND status IN ('booked','pending_contract','awaiting_venue_contract','pending_venue_approval')
              AND artist_id IS NOT NULL
        """), {"gid": gig_id}).fetchall()
        for s in slots_all:
            artist_ids.add(s[0])
        # Also include gig.artist_id as fallback
        if gig["artist_id"] and not artist_ids:
            artist_ids.add(gig["artist_id"])

        for aid in artist_ids:
            artist = db.execute(text(
                "SELECT id, name, user_id FROM artists WHERE id = :aid"
            ), {"aid": aid}).mappings().first()
            if not artist:
                continue

            # Override base_vars with this artist's slot data
            slot_vars = {}
            slot = db.execute(text("""
                SELECT start_time, end_time, pay, artist_type, band_formats, styles,
                       booked_lineup,
                       deal_type, door_pct, guarantee_cents
                FROM gig_slots
                WHERE gig_id = :gid AND artist_id = :aid
                  AND status IN ('booked','pending_contract','awaiting_venue_contract','pending_venue_approval')
                LIMIT 1
            """), {"gid": gig_id, "aid": aid}).mappings().first()
            if slot:
                _slot_stated = _gp.first_stated(slot['pay'], gig.get('pay'))
                _slot_base_pay = (0.0 if _slot_stated is None
                                  else float(_slot_stated))
                _slot_eff_pay  = (None if _slot_stated is None else
                                  _get_effective_pay_for_slot(
                                      db, gig["venue_id"], aid,
                                      _slot_base_pay))
                # Door-deal slots: render "50.00 guarantee + 20% of door" instead
                # of the flat amount. The {pay} placeholder in templates already
                # prepends "$" so we use the no-sign variant. For flat we keep
                # the venue-override-aware effective pay.
                if (slot.get('deal_type') or '').lower() == 'door':
                    _pay_str = format_slot_pay_summary(slot, fallback_pay=gig.get('pay'))
                else:
                    _pay_str = _pay_var(_slot_eff_pay)
                slot_vars = {
                    "start_time":   format_time_12hr(slot["start_time"]),
                    "end_time":     format_time_12hr(slot["end_time"]),
                    "pay":          _pay_str,
                    "artist_type":  slot.get("artist_type") or base_vars["artist_type"],
                    # A booked artist reading "your gig changed" needs the
                    # lineup THEY booked, not everything the gig once accepted.
                    "band_formats": (_gp.display_lineup(slot)
                                     or base_vars["band_formats"]),
                    "styles":       ", ".join(x.strip() for x in (slot.get("styles") or base_vars["styles"]).split(",") if x.strip()),
                }

            email_vars = {
                **base_vars,
                **slot_vars,
                "artist_name": artist["name"],
                "artist_id":   str(aid),
            }

            # Apply per-artist pay override if no slot override already set it
            if not slot_vars:
                _stated = _gp.first_stated(gig.get('pay'))
                if _stated is None:
                    email_vars["pay"] = PAY_TBD
                else:
                    _eff_pay = _get_effective_pay_for_slot(
                        db, gig["venue_id"], aid, float(_stated))
                    email_vars["pay"] = _pay_var(_eff_pay)

            # FIX (May 2026): build slots_html so the {{slots_html}} placeholder
            # in the artist_gig_edited template gets substituted. Without this,
            # the artist's update email displayed literal "{{slots_html}}" text
            # where Time/Pay rows should appear.
            _row = '<tr><td style="padding:6px 0;font-size:14px;color:#6b7280;width:130px;">{label}</td><td style="padding:6px 0;font-size:14px;color:#111827;font-weight:500;">{value}</td></tr>'
            email_vars["slots_html"] = (
                _row.format(label="Time",
                            value=f"{email_vars.get('start_time','')} – {email_vars.get('end_time','')}")
                # The "$" is decided HERE, not by the template. `slots_html`
                # is in `_HTML_SAFE_KEYS`, so `render_template`'s
                # strip-the-dollar-before-TBD rule never sees inside it --
                # a hardcoded "$" would have rendered "$TBD" (2026-11-20).
                + _row.format(label="Pay", value=(
                    PAY_TBD if email_vars.get('pay') == PAY_TBD
                    else f"${email_vars.get('pay', '0.00')}"))
            )

            users = get_all_entity_users(db, "artist", aid)
            for u in users:
                email_service.send_notification_email(
                    user_email=u["email"],
                    user_id=u["user_id"],
                    notification_type="artist_gig_edited",
                    variables=email_vars,
                )

        logger.info(f"[GIG_EDITED] Emails sent for gig {gig_id} to {len(artist_ids)} artist(s)")

    except Exception as e:
        logger.error(f"[GIG_EDITED] Email send error: {e}", exc_info=True)


def send_approval_request_emails(db, gig_details: dict, artist_id: int, slot_info: str = "", is_reminder: bool = False, is_weekly_reminder: bool = False):
    """
    Send a booking approval request to ALL venue users, and a
    'pending approval' notification to ALL artist users.

    2026-09-16: previously only fired for same-day bookings; the venue
    policy toggle now gates every non-preferred booking, so this can
    fire for gigs any distance out.

    2026-09-16 (later same day): also drives the 3d/2d/1d reminder
    emails. When `is_reminder=True`, the caller is the scheduler's
    `_remind_pending_venue_approvals` task — reuse the existing
    approval token so links from prior emails don't break, don't
    overwrite the token's `reminder_tier_sent` counter, and prefix
    the subject line so venues can visually distinguish reminders.

    2026-09-22: `is_weekly_reminder` distinguishes the two reminder
    cadences. Both set `is_reminder=True`; the weekly flag only changes
    the explanatory copy, because "we'll remind you at 3 days, 2 days
    and 1 day" is wrong for a gig that's still three weeks out.

    gig_details must include: id, venue_id, artist_id, artist_name, venue_name,
                               date, start_time, end_time, pay, title,
                               venue_user_id (for token lookup)
    """
    try:
        from backend.email_service import EmailService
        from backend.utils import get_all_entity_users
        import secrets

        email_service = EmailService(db)
        gig_id = gig_details.get('id') or gig_details.get('gig_id')
        venue_id = gig_details.get('venue_id')
        # Door-deal aware pay rendering. Look up the artist's slot (any
        # in-flight state) so the email pay line reflects the actual deal
        # terms — flat OR "$X guarantee + Y% of door". For flat deals we
        # keep the venue-override-aware effective pay.
        _slot_row = db.execute(text("""
            SELECT pay, deal_type, door_pct, guarantee_cents, start_time, end_time
            FROM gig_slots
            WHERE gig_id = :gid AND artist_id = :aid
              AND status IN ('booked', 'pending_contract', 'awaiting_venue_contract', 'pending_venue_approval')
            ORDER BY slot_number ASC LIMIT 1
        """), {"gid": gig_id, "aid": artist_id}).mappings().first()
        _base_stated = _gp.first_stated(gig_details.get('pay'))
        base_pay = 0.0 if _base_stated is None else float(_base_stated)
        if _slot_row and (_slot_row.get('deal_type') or '').lower() == 'door':
            pay_display = format_slot_pay_summary(_slot_row, fallback_pay=base_pay)
        else:
            # The SLOT's pay first: on a gig priced per lineup the booking
            # settled at a rung and `gigs.pay` is only the fallback, so this
            # told an approved full band $200 for a $400 booking.
            _slot_pay = None
            try:
                if _slot_row and _slot_row.get('pay'):
                    _slot_pay = float(_slot_row['pay'])
            except (TypeError, ValueError):
                _slot_pay = None
            effective_pay = _get_effective_pay_for_slot(
                db, venue_id, artist_id, _slot_pay if _slot_pay else base_pay)
            pay_display = f"{effective_pay:,.2f}"

        # Jul 2026 bug fix: use the artist's slot times, not the gig umbrella,
        # so approval-request emails show the actual slot the artist requested
        # (8-10pm) instead of the whole gig window (7-11pm) on multi-slot gigs.
        _slot_start = (_slot_row.get('start_time') if _slot_row else None) or gig_details.get('start_time')
        _slot_end   = (_slot_row.get('end_time')   if _slot_row else None) or gig_details.get('end_time')

        # Generate a one-time approval token. Audit fix (May 2026 part 5):
        # previously this overwrote a single `gigs.approval_token` column —
        # two artists requesting same-day on the same multi-slot gig would
        # invalidate each other's email links. Now we store per-(gig, artist)
        # tokens in pending_approval_tokens. The legacy gigs.approval_token
        # is still updated as a fallback for handlers that haven't migrated
        # to the new lookup yet (compat during rollout).
        from sqlalchemy import text as _text
        from backend.utils import utcnow_naive as _utcnow_naive
        # 2026-09-16: token lifecycle depends on whether this is a fresh
        # request or a reminder. Reminder path REUSES the existing token
        # (so links in earlier emails stay valid AND `reminder_tier_sent`
        # tracking isn't wiped). Fresh-request path deletes + recreates,
        # matching the original replay-safety property from May 2026.
        approval_token = None
        if is_reminder:
            _existing = db.execute(
                _text("SELECT token FROM pending_approval_tokens WHERE gig_id = :gid AND artist_id = :aid ORDER BY created_at DESC LIMIT 1"),
                {"gid": gig_id, "aid": artist_id}
            ).first()
            if _existing:
                approval_token = _existing[0]
        if not approval_token:
            approval_token = secrets.token_urlsafe(32)
            try:
                # Replace any prior pending row for this (gig, artist) — a fresh
                # request supersedes its predecessor.
                db.execute(_text("DELETE FROM pending_approval_tokens WHERE gig_id = :gid AND artist_id = :aid"),
                           {"gid": gig_id, "aid": artist_id})
                # 2026-09-16: token expiry now aligns with gig start —
                # the venue can approve/deny up until the gig starts.
                # Previously fixed 72h, which killed the token before
                # the 2d + 1d reminders for far-out gigs. Falls back to
                # 72h when the gig start can't be parsed.
                _now_utc = _utcnow_naive()
                from datetime import timedelta as _td, datetime as _dt
                _expires_at = _now_utc + _td(hours=72)
                try:
                    _gd = str(gig_details.get('date') or '')[:10]
                    _gt = str((_slot_row.get('start_time') if _slot_row else None)
                              or gig_details.get('start_time') or '00:00')[:5]
                    _gig_start_utcish = _dt.fromisoformat(f"{_gd}T{_gt}")
                    # Use whichever is later — the fallback 72h floor
                    # protects short-notice bookings from a too-tight token
                    # window if the gig is only a few hours out.
                    if _gig_start_utcish > _expires_at:
                        _expires_at = _gig_start_utcish
                except Exception:
                    pass
                db.execute(_text("INSERT INTO pending_approval_tokens (token, gig_id, artist_id, created_at, expires_at, reminder_tier_sent) VALUES (:tok, :gid, :aid, :now, :exp, 0)"),
                           {"tok": approval_token, "gid": gig_id, "aid": artist_id,
                            "now": _now_utc, "exp": _expires_at})
            except Exception as _pe:
                logger.warning(f"[APPROVAL_EMAIL] pending_approval_tokens write failed: {_pe}")
        db.execute(_text("UPDATE gigs SET approval_token = :tok WHERE id = :gid"),
                   {"tok": approval_token, "gid": gig_id})
        db.flush()
        # 2026-12-17: and COMMIT it. `flush` sends the statements, which takes
        # SQLite's write lock, but does not release it -- so on the normal
        # path as much as the swallowed-failure one, the token write was still
        # open across every send below, and `_log_email`'s own session blocked
        # for the full busy_timeout per message.
        #
        # Committing is also the right order on its own terms: the email
        # carries approve/deny links that resolve this token row, so a caller
        # that later rolled back would leave the venue holding links to a row
        # that never existed.
        try:
            db.commit()
        except Exception as _tk_err:
            logger.warning(f"[APPROVAL_EMAIL] approval-token commit failed for gig {gig_id}: {_tk_err}")
            db.rollback()

        # Audit fix (May 2026 part 4): read site_url from platform_settings
        # so staging / test envs aren't hardcoded to production. Falls back
        # to gigsfill.com if the setting is missing.
        base_url = "https://gigsfill.com"
        try:
            _row = db.execute(_text(
                "SELECT setting_value FROM platform_settings WHERE setting_key = 'site_url'"
            )).scalar()
            if _row:
                base_url = _row.rstrip("/")
        except Exception:
            pass
        approve_url = f"{base_url}/api/gigs/{gig_id}/approve-booking?token={approval_token}&artist_id={artist_id}"
        deny_url    = f"{base_url}/api/gigs/{gig_id}/deny-booking?token={approval_token}&artist_id={artist_id}"

        # 2026-08-24: auto-populate slot_info from the fetched slot when
        # the caller didn't pass one (book_gig single-slot path). Templates
        # dropped the redundant "Time" row and rely solely on Slot for
        # time display — an empty slot_info would leave the artist with
        # no time info in the email.
        if not slot_info and _slot_row:
            _sn = _slot_row.get("slot_number") or 1
            slot_info = f"Slot {_sn}: {format_time_12hr(_slot_start)} – {format_time_12hr(_slot_end)}"
        slot_vars = {"slot_info": slot_info} if slot_info else {}

        email_vars = {
            # Act type + lineup, like every other gig email. A booking REQUEST
            # is about one artist on one gig, so the venue deciding on it needs
            # to see what is being offered to bring.
            **_gp.email_lineup_vars(db, gig_id, artist_id=artist_id),
            'artist_name': gig_details.get('artist_name', ''),
            'venue_name':  gig_details.get('venue_name', ''),
            'artist_id':   str(artist_id),
            'venue_id':    str(venue_id),
            'gig_id':      str(gig_id),
            'date':        format_email_date(gig_details.get('date', '')),
            'start_time':  format_time_12hr(_slot_start),
            'end_time':    format_time_12hr(_slot_end),
            'pay':         pay_display,
            'approve_url': approve_url,
            'deny_url':    deny_url,
            # 2026-09-16: Mustache truthy sections in the template use
            # `{{#is_reminder}}Reminder: {{/is_reminder}}` so the subject
            # of a 3d/2d/1d nag is visually distinct from the original.
            'is_reminder': 1 if is_reminder else 0,
            # 2026-09-22: weekly nudges are reminders too, but the body
            # copy has to describe the right cadence. Mutually exclusive
            # with is_countdown_reminder below.
            'is_weekly_reminder': 1 if (is_reminder and is_weekly_reminder) else 0,
            'is_countdown_reminder': 1 if (is_reminder and not is_weekly_reminder) else 0,
            **slot_vars,
        }

        # Venue users — approval request
        venue_users = get_all_entity_users(db, 'venue', venue_id)
        logger.info(f"[APPROVAL_EMAIL] venue_id={venue_id} artist_id={artist_id} gig_id={gig_id} venue_users={[u['email'] for u in venue_users]} smtp_enabled={email_service.enabled} reminder={is_reminder}")
        for vu in venue_users:
            result = email_service.send_notification_email(
                user_email=vu["email"],
                user_id=vu["user_id"],
                notification_type='venue_booking_approval_request',
                variables=email_vars,
            )
            logger.info(f"[APPROVAL_EMAIL] venue email to {vu['email']}: sent={result}")

        # Artist users — pending notification. Reminders only re-nag the
        # venue; the artist already knows they're waiting and doesn't
        # need a duplicate email every day the venue sits on the request.
        if not is_reminder:
            artist_email_vars = {k: v for k, v in email_vars.items() if k not in ('approve_url', 'deny_url')}
            artist_users = get_all_entity_users(db, 'artist', artist_id)
            logger.info(f"[APPROVAL_EMAIL] artist_users={[u['email'] for u in artist_users]}")
            for au in artist_users:
                result = email_service.send_notification_email(
                    user_email=au["email"],
                    user_id=au["user_id"],
                    notification_type='artist_booking_pending_approval',
                    variables=artist_email_vars,
                )
                logger.info(f"[APPROVAL_EMAIL] artist email to {au['email']}: sent={result}")

    except Exception as e:
        import traceback
        logger.error(f"[APPROVAL_REQUEST_EMAIL] ERROR: {e}\n{traceback.format_exc()}")


def send_approval_decision_emails(db, gig_details: dict, artist_id: int,
                                  approved: bool, slot_info: str = ""):
    """Send approved/denied email to ALL artist users."""
    try:
        from backend.email_service import EmailService
        from backend.utils import get_all_entity_users

        email_service = EmailService(db)
        # Door-deal aware pay rendering (mirror of send_approval_request_emails).
        _base_stated = _gp.first_stated(gig_details.get('pay'))
        base_pay = 0.0 if _base_stated is None else float(_base_stated)
        venue_id = gig_details.get('venue_id')
        gig_id = gig_details.get('id') or gig_details.get('gig_id')
        _slot_row = db.execute(text("""
            SELECT pay, deal_type, door_pct, guarantee_cents, start_time, end_time,
                   booked_lineup
            FROM gig_slots
            WHERE gig_id = :gid AND artist_id = :aid
              AND status IN ('booked', 'pending_contract', 'awaiting_venue_contract', 'pending_venue_approval')
            ORDER BY slot_number ASC LIMIT 1
        """), {"gid": gig_id, "aid": artist_id}).mappings().first() if gig_id else None
        if _slot_row and (_slot_row.get('deal_type') or '').lower() == 'door':
            pay_display = format_slot_pay_summary(_slot_row, fallback_pay=base_pay)
        else:
            # The SLOT's pay first: on a gig priced per lineup the booking
            # settled at a rung and `gigs.pay` is only the fallback, so this
            # told an approved full band $200 for a $400 booking.
            _slot_pay = None
            try:
                if _slot_row and _slot_row.get('pay'):
                    _slot_pay = float(_slot_row['pay'])
            except (TypeError, ValueError):
                _slot_pay = None
            effective_pay = _get_effective_pay_for_slot(
                db, venue_id, artist_id, _slot_pay if _slot_pay else base_pay)
            pay_display = f"{effective_pay:,.2f}"
        notification_type = 'artist_booking_approved' if approved else 'artist_booking_denied'

        # Jul 2026 bug fix: render artist's slot time, not gig umbrella.
        _slot_start = (_slot_row.get('start_time') if _slot_row else None) or gig_details.get('start_time')
        _slot_end   = (_slot_row.get('end_time')   if _slot_row else None) or gig_details.get('end_time')

        # 2026-08-24: auto-populate slot_info from the fetched slot when
        # caller didn't pass one. Templates dropped the redundant Time
        # row and rely on Slot for time display.
        if not slot_info and _slot_row:
            _sn2 = _slot_row.get("slot_number") or 1
            slot_info = f"Slot {_sn2}: {format_time_12hr(_slot_start)} – {format_time_12hr(_slot_end)}"
        slot_vars = {"slot_info": slot_info} if slot_info else {}

        # 2026-08-24: enrich the approval email with the same venue/gig
        # detail bag the standard artist_gig_booked template uses, so
        # the artist gets ONE email (approval) with everything instead
        # of two (approval + standard booked). approve_booking now skips
        # the artist side of send_booking_emails.
        _gig_extras = {}
        _venue_extras = {}
        # A DENIAL is about the same gig and the same request, so it
        # names the act type and lineup too -- the gate here was
        # copied from the pay logic, where only an approval has a
        # figure to quote. Caught by capturing the rendered mail.
        if gig_id:
            try:
                _g = db.execute(text("""
                    SELECT g.title, g.notes as gig_notes, g.artist_type, g.band_formats, g.styles
                    FROM gigs g WHERE g.id = :gid
                """), {"gid": gig_id}).mappings().first()
                if _g:
                    _gig_extras = {
                        'title':        _g.get('title') or '',
                        'artist_type':  _g.get('artist_type') or '',
                        # "Booking approved" is about one artist's booking,
                        # so it names the lineup that booking locked in.
                        'band_formats': _gp.display_lineup(_slot_row, _g),
                        'styles':       ", ".join(x.strip() for x in (_g.get('styles') or '').split(',') if x.strip()),
                    }
                    if venue_id:
                        _venue_extras = _fetch_venue_detail_vars(
                            db, venue_id, gig_notes=_g.get('gig_notes') or '',
                            gig_id=gig_id)
            except Exception as _xe:
                logger.warning(f"[APPROVAL_DECISION_EMAIL] enrichment fetch failed: {_xe}")

        email_vars = {
            'artist_name': gig_details.get('artist_name', ''),
            'venue_name':  gig_details.get('venue_name', ''),
            'artist_id':   str(artist_id),
            'venue_id':    str(venue_id) if venue_id else '',
            'gig_id':      str(gig_id) if gig_id else '',
            'date':        format_email_date(gig_details.get('date', '')),
            'start_time':  format_time_12hr(_slot_start),
            'end_time':    format_time_12hr(_slot_end),
            'pay':         pay_display,
            'far_notice_artist': '',
            # The venue's license share, on the APPROVAL copy too: when the
            # venue approves, `approve_booking` skips the artist half of
            # `send_booking_emails` (2026-08-24), so this is the only
            # booking confirmation that act receives -- the one place the
            # deduction could have gone undisclosed entirely. A DENIAL
            # renders nothing from it, there being no booking to deduct
            # from, and the positive flag takes care of that by itself.
            **(_pro_license_vars(db, {'id': gig_id, 'venue_id': venue_id,
                                      'pay': gig_details.get('pay')},
                                 dict(_slot_row) if _slot_row else {},
                                 artist_id, gig_details.get('venue_name'))
               if (approved and gig_id and venue_id) else {}),
            **_gig_extras,
            **_venue_extras,
            **slot_vars,
        }

        artist_users = get_all_entity_users(db, 'artist', artist_id)
        for au in artist_users:
            email_service.send_notification_email(
                user_email=au["email"],
                user_id=au["user_id"],
                notification_type=notification_type,
                variables=email_vars,
            )

    except Exception as e:
        import traceback
        logger.error(f"[APPROVAL_DECISION_EMAIL] ERROR: {e}\n{traceback.format_exc()}")

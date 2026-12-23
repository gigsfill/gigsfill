"""
GigsFill SQLAlchemy Models
===========================
Kept in sync with db.py setup_database().
All tables and columns defined here must match the CREATE TABLE statements in db.py.
"""

from sqlalchemy import (Column, Integer, String, Text, Boolean, ForeignKey,
                        DateTime, Date, Float, UniqueConstraint)
from sqlalchemy.orm import declarative_base, relationship
from datetime import datetime

Base = declarative_base()


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True)
    email = Column(String, unique=True, nullable=False)
    password = Column(String, nullable=False)
    first_name = Column(String)
    last_name = Column(String)
    phone = Column(String)
    # BUG FIX (Jul 2026 audit): the live SQLite DB stores is_admin as VARCHAR
    # ('0'/'1' — verified via PRAGMA), not INTEGER as the old comment
    # claimed. Declaring Boolean here caused SQLAlchemy Column definition
    # to imply schema drift (declared type != actual type). We use String
    # to match reality; the canonical admin check anywhere in the codebase
    # is `str(user.is_admin).lower() in ('true', '1')` per CLAUDE.md, which
    # handles both the current VARCHAR '0'/'1' values AND the legacy
    # 'true'/'false' shape without change.
    is_admin = Column(String, default='0')
    affiliate_code = Column(String, unique=True)
    password_changed_at = Column(DateTime)
    created_at = Column(DateTime, default=datetime.utcnow)


class Artist(Base):
    __tablename__ = "artists"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)

    name = Column(String)
    city = Column(String)
    state = Column(String)
    # NULL = never chosen, which the calendar reads as 20 miles.
    calendar_radius_miles = Column(Integer)
    latitude = Column(Float)
    longitude = Column(Float)
    bio = Column(Text)

    artist_type = Column(String)
    band_formats = Column(String)
    styles = Column(String)
    # 2026-11-19: whose songs they play, comma-separated from
    # gig_pay.REPERTOIRE_OPTIONS. `tribute_to` is free text and only
    # meaningful when repertoire contains "Tribute".
    repertoire = Column(String)
    tribute_to = Column(String)
    booking_contact = Column(String)

    spotify_url = Column(Text)
    instagram_url = Column(Text)
    facebook_url = Column(Text)
    youtube_url = Column(Text)
    twitter_url = Column(Text)
    tiktok_url = Column(Text)
    website_url = Column(Text)
    # Part 10p (2026-06-16): comma-separated brand keys for the order of
    # social tiles on the public profile. NULL → use the natural fallback.
    social_order = Column(Text)

    display_order = Column(Integer, default=0)
    # 2026-10-01 — mirrors backend/db.py. Which artist_media picture fills
    # the profile hero; NULL falls back to the first picture.
    hero_media_id = Column(Integer)
    # Focal point percentages for the hero crop; NULL = centered.
    hero_focal_x = Column(Float)
    hero_focal_y = Column(Float)
    hero_zoom = Column(Float)
    hero_ratio = Column(Float)
    hero_logo_overlay = Column(Boolean, default=False)
    hero_logo_opacity = Column(Float)
    hero_logo_scale = Column(Float)
    hero_logo_x = Column(Float)
    hero_logo_y = Column(Float)
    # Jul 1 2026: MC-type equipment gate (see db.py notes).
    has_own_equipment = Column(Boolean, default=False)
    # 2026-10-05 — mirrors backend/db.py. Tip jar handles; GigsFill renders a
    # QR from these but never processes the money. tips_public gates whether
    # they appear on the public profile.
    venmo_handle = Column(Text)
    paypal_handle = Column(Text)
    tips_public = Column(Boolean, default=True)
    # Bumped to revoke calendar-feed URLs (see services/calendar_feed.py).
    calendar_feed_rev = Column(Integer, default=0)
    created_at = Column(DateTime, default=datetime.utcnow)
    is_test = Column(Integer, default=0)  # mirrors venues.is_test

    user = relationship("User")


class Venue(Base):
    __tablename__ = "venues"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    # A test venue is hidden from the public and from every non-admin, but
    # stays fully usable for an admin. Off for everyone who signs up —
    # it is only ever turned on deliberately, from the admin directory.
    is_test = Column(Integer, default=0)
    # Whether this venue is visible to the world. **0 here and DEFAULT 1
    # in the schema**, and the split is deliberate: the column default
    # backfills the venues already on the platform as LIVE, while every
    # venue created from now on starts hidden and goes live when its
    # owner says so. Both creation paths use this model, so neither has
    # to remember. See `gig_visibility.venue_live_sql`.
    is_live = Column(Integer, default=0)

    venue_name = Column(String)
    description = Column(Text)

    address_line_1 = Column(String)
    address_line_2 = Column(String)
    city = Column(String)
    state = Column(String)
    postal_code = Column(String)
    latitude = Column(Float)
    longitude = Column(Float)

    venue_size = Column(String)
    # 2026-11-20: 'artist_books' (default, today's behavior) or
    # 'venue_books' (artists mark availability; the venue picks who
    # plays). Mirrored by hand per CLAUDE.md -- this file tracks
    # db.py:setup_database() manually and the two drift silently.
    # Note this mirror is PARTIAL: `require_same_day_approval`, the
    # sibling policy flag, is not here at all.
    booking_mode = Column(String, default="artist_books")
    # 2026-11-20: is the rate card switched on, independent of whether
    # it holds values. Mirrored by hand per CLAUDE.md.
    rate_card_enabled = Column(Integer, default=0)

    has_stage = Column(Boolean, default=False)
    stage_width_ft = Column(Integer)
    stage_depth_ft = Column(Integer)
    setup_location_description = Column(Text)

    has_sound_equipment = Column(Boolean, default=False)
    sound_equipment_description = Column(Text)

    has_sound_engineer = Column(Boolean, default=False)
    sound_engineer_details = Column(Text)

    has_lighting = Column(Boolean, default=False)
    lighting_description = Column(Text)

    load_in_out_details = Column(Text)

    arrival_time_type = Column(String)
    arrival_no_earlier_than_hour = Column(Integer)
    arrival_no_earlier_than_period = Column(String)

    default_pay_dollars = Column(Integer, default=0)
    default_pay_cents = Column(Integer, default=0)

    bar_tab_details = Column(Text)
    food_tab_details = Column(Text)
    # 2026-11-16: artist-only house policies, free text. Gated by
    # `viewer_is_artist` on the public profile the same way the rest of the
    # room spec is; see backend/db.py for why it is not a contract term.
    notes_to_artists = Column(Text)
    # Show/Hide for the note. Default and NULL both mean shown.
    notes_to_artists_visible = Column(Integer, default=1)

    artist_frequency_days = Column(Integer)

    website_url = Column(Text)
    facebook_url = Column(Text)
    instagram_url = Column(Text)
    twitter_url = Column(Text)
    # 2026-11-19: venues get the same two as artists.
    youtube_url = Column(Text)
    tiktok_url = Column(Text)
    yelp_url = Column(Text)
    google_maps_url = Column(Text)
    social_order = Column(Text)

    display_order = Column(Integer, default=0)
    # 2026-10-01 — mirrors backend/db.py. Venue cover photo + framing.
    hero_media_id = Column(Integer)
    hero_focal_x = Column(Float)
    hero_focal_y = Column(Float)
    hero_zoom = Column(Float)
    hero_ratio = Column(Float)
    hero_logo_overlay = Column(Boolean, default=False)
    hero_logo_opacity = Column(Float)
    hero_logo_scale = Column(Float)
    hero_logo_x = Column(Float)
    hero_logo_y = Column(Float)
    created_at = Column(DateTime, default=datetime.utcnow)

    # PRO / Payment status
    pro_certified = Column(Integer, default=0)
    pro_certified_at = Column(DateTime)
    # PRO licensing cost recovery (2026-12-23). `pro_per_show_cents` is the
    # stored figure that is actually deducted; the other three are the
    # calculator that produced it. Mirrored by hand per CLAUDE.md.
    pro_recover_from_artist = Column(Integer, default=0)
    pro_recover_pct = Column(Integer)
    pro_expected_shows = Column(Integer)
    pro_per_show_cents = Column(Integer)
    payment_status = Column(String, default='active')
    payment_suspended_at = Column(DateTime)
    payment_suspension_reason = Column(Text)

    # Bumped to revoke calendar-feed URLs (see services/calendar_feed.py).
    calendar_feed_rev = Column(Integer, default=0)

    user = relationship("User")


class Gig(Base):
    __tablename__ = "gigs"

    id = Column(Integer, primary_key=True)
    venue_id = Column(Integer, ForeignKey("venues.id"), nullable=False)
    artist_id = Column(Integer, ForeignKey("artists.id"), nullable=True)

    date = Column(String, nullable=False)
    start_time = Column(String)
    end_time = Column(String)

    title = Column(String)
    pay = Column(Integer, default=0)
    # Per-lineup pay ladder, in CENTS (2026-11-15). NULL = this gig is not
    # accepting that lineup; all four NULL = a flat gig priced by `pay`.
    # Resolved only through backend/services/gig_pay.py.
    pay_solo = Column(Integer)
    pay_duo = Column(Integer)
    pay_trio = Column(Integer)
    pay_full_band = Column(Integer)
    notes = Column(Text)
    styles = Column(String)
    # 2026-11-19: what the venue wants on this night; NULL = no preference.
    repertoire = Column(String)

    status = Column(String, default="open")
    # 2026-11-20: draft gigs. 0 = published, 1 = the venue is still
    # curating and nothing artist-facing may show it. Mirrored here by
    # hand, per CLAUDE.md -- this file tracks db.py:setup_database()
    # manually and the two drift silently when only one is updated.
    # `default=0` matches the DDL, so a row created through the ORM is
    # published, exactly like one created by the raw INSERT.
    is_draft = Column(Integer, default=0)

    artist_type = Column(String)
    band_formats = Column(String)

    is_recurring = Column(Boolean, default=False)
    recurring_group_id = Column(String)
    recurrence_pattern = Column(Text)
    recurring = Column(Integer)
    recurring_interval_weeks = Column(Integer)
    recurring_days_of_week = Column(Text)
    recurring_end_type = Column(Text)
    recurring_end_after = Column(Integer)
    recurring_end_by_date = Column(Text)

    is_multi_slot = Column(Integer, default=0)
    frequency_exempt = Column(Integer, default=0)

    contract_hold_artist_id = Column(Integer)
    contract_hold_expires_at = Column(Text)

    created_at = Column(DateTime, default=datetime.utcnow)

    venue = relationship("Venue")
    artist = relationship("Artist")


class GigSlot(Base):
    __tablename__ = "gig_slots"

    id = Column(Integer, primary_key=True)
    gig_id = Column(Integer, ForeignKey("gigs.id", ondelete="CASCADE"), nullable=False)
    slot_number = Column(Integer, nullable=False)
    start_time = Column(String, nullable=False)
    end_time = Column(String, nullable=False)
    pay = Column(Float, default=0)
    artist_id = Column(Integer, ForeignKey("artists.id"), nullable=True)
    status = Column(String, default="open")
    artist_type = Column(String)
    band_formats = Column(String)
    styles = Column(String)
    repertoire = Column(String)
    # 2026-11-15: the lineup the artist locked in, one of gig_pay.LINEUPS.
    # Picks the rung of the gig's pay ladder that applies, and is the figure
    # the contract states. NULL on a flat gig and on pre-existing bookings.
    booked_lineup = Column(String)
    # 2026-11-16: this slot's own ladder, cents, same names as on Gig. NULL
    # = this slot does not price itself and the gig's ladder applies. See
    # gig_pay.ladder_for and the db.py notes on the two-band night.
    pay_solo = Column(Integer)
    pay_duo = Column(Integer)
    pay_trio = Column(Integer)
    pay_full_band = Column(Integer)
    # Door deals (Jun 2026). These had been live in the schema for months
    # without reaching this mirror; added 2026-11-16 while auditing
    # multi-slot gigs. Raw SQL reads them everywhere, so nothing was broken
    # by their absence -- but this class is meant to be the schema's mirror.
    deal_type = Column(String, default="flat")
    door_pct = Column(Integer, default=0)
    guarantee_cents = Column(Integer, default=0)
    door_receipts_cents = Column(Integer)
    settled_pay_cents = Column(Integer)
    settled_at = Column(DateTime)
    apply_override = Column(Integer, default=0)
    # Jul 1 2026: nullable — NULL means the venue didn't specify. Only
    # matched-against when set. See db.py notes on MC-type flow.
    requires_equipment = Column(Boolean, nullable=True, default=None)
    created_at = Column(DateTime, default=datetime.utcnow)

    gig = relationship("Gig")
    artist = relationship("Artist")


class VenueDefaultFee(Base):
    """A venue's standing rate card: one row per (artist_type, lineup).

    2026-11-15. Nine cells — only 'Live Band' splits into Solo/Duo/Trio/
    Full Band; the other five artist types carry one fee each with
    `lineup` NULL. Read only when creating a gig, to prefill that gig's
    own ladder; see backend/services/gig_pay.py.
    """
    __tablename__ = "venue_default_fees"

    id = Column(Integer, primary_key=True)
    venue_id = Column(Integer, ForeignKey("venues.id"), nullable=False)
    artist_type = Column(String, nullable=False)
    lineup = Column(String)
    pay_cents = Column(Integer, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)


class PreferredArtist(Base):
    __tablename__ = "preferred_artists"

    id = Column(Integer, primary_key=True)
    venue_id = Column(Integer, ForeignKey("venues.id"), nullable=False)
    artist_id = Column(Integer, ForeignKey("artists.id"), nullable=False)

    status = Column(String, default="pending")
    frequency_days_override = Column(Integer, nullable=True)
    pay_dollars_override = Column(Integer, nullable=True)
    pay_cents_override = Column(Integer, nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow)

    __table_args__ = (UniqueConstraint("venue_id", "artist_id"),)

    venue = relationship("Venue")
    artist = relationship("Artist")


class ArtistMedia(Base):
    __tablename__ = "artist_media"

    id = Column(Integer, primary_key=True)
    artist_id = Column(Integer, ForeignKey("artists.id"), nullable=False)

    media_type = Column(String)
    title = Column(String)
    file_path = Column(String)
    video_url = Column(String)
    display_order = Column(Integer, default=0)
    caption = Column(Text)
    # 2026-10-07 — mirrors backend/db.py. 'manual' or 'youtube'; the sync
    # only ever touches rows it created. external_id is the YouTube video id.
    source = Column(Text, default="manual")
    external_id = Column(Text)

    artist = relationship("Artist")


class VenueMedia(Base):
    __tablename__ = "venue_media"

    id = Column(Integer, primary_key=True)
    venue_id = Column(Integer, ForeignKey("venues.id"), nullable=False)

    media_type = Column(String, nullable=False)
    title = Column(String)
    file_path = Column(String)
    video_url = Column(String)
    display_order = Column(Integer, default=0)
    caption = Column(Text)

    venue = relationship("Venue", backref="media")


class Notification(Base):
    __tablename__ = "notifications"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)

    notification_type = Column(String, nullable=False)
    title = Column(String, nullable=False)
    message = Column(Text, nullable=False)

    gig_id = Column(Integer, ForeignKey("gigs.id"), nullable=True)
    venue_id = Column(Integer, ForeignKey("venues.id"), nullable=True)
    artist_id = Column(Integer, ForeignKey("artists.id"), nullable=True)

    cancellation_reason = Column(Text, nullable=True)
    entity_type = Column(String)
    entity_id = Column(Integer)
    action_token = Column(String)

    is_read = Column(Boolean, default=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    user = relationship("User")
    gig = relationship("Gig")
    venue = relationship("Venue")
    artist = relationship("Artist")


class EntityUser(Base):
    __tablename__ = "entity_users"

    id = Column(Integer, primary_key=True)
    entity_type = Column(Text, nullable=False)
    entity_id = Column(Integer, nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    role = Column(Text, default="member")
    added_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    __table_args__ = (UniqueConstraint("entity_type", "entity_id", "user_id"),)

    user = relationship("User", foreign_keys=[user_id])
    added_by = relationship("User", foreign_keys=[added_by_user_id])


class EntityInvitation(Base):
    __tablename__ = "entity_invitations"

    id = Column(Integer, primary_key=True)
    entity_type = Column(Text, nullable=False)
    entity_id = Column(Integer, nullable=False)
    entity_name = Column(Text, nullable=False)
    invited_email = Column(Text, nullable=False)
    invited_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    inviter_first_name = Column(Text)
    inviter_last_name = Column(Text)
    token = Column(Text, nullable=False, unique=True)
    status = Column(Text, default="pending")
    created_at = Column(DateTime, default=datetime.utcnow)
    responded_at = Column(DateTime)
    # 2026-11-16: whether a browser ever opened the invitation page. Written
    # by GET /api/invitations/{token}; see the note in db.py for why that
    # endpoint and not the page itself. Mirrors db.py by hand.
    first_opened_at = Column(DateTime)
    last_opened_at = Column(DateTime)
    open_count = Column(Integer, default=0)

    invited_by = relationship("User")


class VenueContract(Base):
    __tablename__ = "venue_contracts"

    id = Column(Integer, primary_key=True)
    venue_id = Column(Integer, ForeignKey("venues.id"), nullable=False)
    contract_type = Column(Text, nullable=False)
    name = Column(Text, nullable=False, default="Standard Contract")
    is_active = Column(Integer, default=1)
    require_for_booking = Column(Integer, default=0)
    per_gig_pdf = Column(Integer, default=0)
    pdf_file_path = Column(Text)
    contract_body = Column(Text)
    custom_fields = Column(Text)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    venue = relationship("Venue")


class GigContract(Base):
    __tablename__ = "gig_contracts"

    id = Column(Integer, primary_key=True)
    gig_id = Column(Integer, ForeignKey("gigs.id"), nullable=False)
    venue_contract_id = Column(Integer, ForeignKey("venue_contracts.id"), nullable=False)
    venue_id = Column(Integer, ForeignKey("venues.id"), nullable=False)
    artist_id = Column(Integer, ForeignKey("artists.id"), nullable=False)
    contract_type = Column(Text, nullable=False)
    rendered_body = Column(Text)
    filled_fields = Column(Text)
    pdf_file_path = Column(Text)
    signed_pdf_path = Column(Text)
    status = Column(Text, default="pending")
    artist_signature_name = Column(Text)
    artist_signature_date = Column(DateTime)
    artist_signature_ip = Column(Text)
    venue_signature_name = Column(Text)
    venue_signature_date = Column(DateTime)
    venue_signature_ip = Column(Text)
    hold_expires_at = Column(Text)
    created_at = Column(DateTime, default=datetime.utcnow)

    gig = relationship("Gig")
    venue_contract = relationship("VenueContract")
    venue = relationship("Venue")
    artist = relationship("Artist")


class GigEmailLog(Base):
    __tablename__ = "gig_email_log"

    id = Column(Integer, primary_key=True)
    gig_id = Column(Integer, ForeignKey("gigs.id"), nullable=False)
    venue_id = Column(Integer, ForeignKey("venues.id"), nullable=False)
    notification_key = Column(Text, nullable=False)
    sent_at = Column(DateTime, default=datetime.utcnow)
    recipient_count = Column(Integer, default=0)

    __table_args__ = (UniqueConstraint("gig_id", "notification_key"),)

    gig = relationship("Gig")
    venue = relationship("Venue")


class EmailTemplate(Base):
    __tablename__ = "email_templates"

    id = Column(Integer, primary_key=True)
    template_key = Column(Text, nullable=False, unique=True)
    subject = Column(Text)
    body = Column(Text)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class EmailPreference(Base):
    __tablename__ = "email_preferences"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    notification_type = Column(Text, nullable=False)
    enabled = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    __table_args__ = (UniqueConstraint("user_id", "notification_type"),)

    user = relationship("User")


class SmsPreference(Base):
    __tablename__ = "sms_preferences"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    notification_type = Column(Text, nullable=False)
    enabled = Column(Boolean, default=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    __table_args__ = (UniqueConstraint("user_id", "notification_type"),)

    user = relationship("User")


class UserSetting(Base):
    __tablename__ = "user_settings"

    user_id = Column(Integer, ForeignKey("users.id"), primary_key=True)
    setting_key = Column(Text, primary_key=True)
    setting_value = Column(Text)

    __table_args__ = (UniqueConstraint("user_id", "setting_key"),)


class VenueEmailNotification(Base):
    __tablename__ = "venue_email_notifications"

    id = Column(Integer, primary_key=True)
    venue_id = Column(Integer, ForeignKey("venues.id"), nullable=False)
    notification_key = Column(Text, nullable=False)
    enabled = Column(Integer, default=0)
    time_value = Column(Integer, default=1)
    time_unit = Column(Text, default="weeks")
    radius_miles = Column(Integer, nullable=True)
    blast_all_enabled = Column(Integer, default=0)
    blast_all_radius = Column(Integer, nullable=True)
    blink_enabled = Column(Integer, default=0)
    blink_color = Column(Text, nullable=True)
    waive_frequency = Column(Integer, default=1)  # Jul 2026: gate frequency_exempt UPDATE
    cancel_notify_preferred = Column(Integer, default=0)      # Jul 2026: cancellation blast → preferred
    cancel_notify_all_enabled = Column(Integer, default=0)    # Jul 2026: cancellation blast → non-preferred in radius
    cancel_notify_all_radius = Column(Integer, default=20)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    __table_args__ = (UniqueConstraint("venue_id", "notification_key"),)

    venue = relationship("Venue")


class VenueEmailHistory(Base):
    __tablename__ = "venue_email_history"

    id = Column(Integer, primary_key=True)
    venue_id = Column(Integer, ForeignKey("venues.id"), nullable=False)
    venue_name = Column(Text, nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    subject = Column(Text, nullable=False)
    body = Column(Text, nullable=False)
    recipient_count = Column(Integer, nullable=False)
    sent_at = Column(DateTime, default=datetime.utcnow)
    recipients_json = Column(Text)

    venue = relationship("Venue")
    user = relationship("User")


class PaymentMethod(Base):
    __tablename__ = "payment_methods"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)

    payment_type = Column(String, nullable=False)
    account_identifier = Column(String, nullable=False)
    account_display_name = Column(String)

    is_preferred = Column(Boolean, default=False)
    is_verified = Column(Boolean, default=False)

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    user = relationship("User", backref="payment_methods")


class EntityPaymentSetting(Base):
    __tablename__ = "entity_payment_settings"

    id = Column(Integer, primary_key=True)
    entity_type = Column(String, nullable=False)
    entity_id = Column(Integer, nullable=False)
    default_payment_method = Column(String, default="stripe")
    stripe_account_id = Column(String)
    stripe_publishable_key = Column(String)
    stripe_secret_key = Column(String)
    stripe_onboarding_complete = Column(Boolean, default=False)
    stripe_customer_id = Column(String)
    stripe_payment_method_id = Column(String)
    stripe_connect_account_id = Column(String)
    stripe_connect_onboarding_complete = Column(Boolean, default=False)
    # Kept so a payout account the pointer moved off can still be found.
    previous_stripe_connect_account_id = Column(String)
    affiliate_stripe_connect_account_id = Column(String)
    affiliate_stripe_connect_onboarding_complete = Column(Boolean, default=False)
    paypal_email = Column(String)
    venmo_username = Column(String)
    zelle_email = Column(String)
    cashapp_cashtag = Column(String)
    bank_account_last4 = Column(String)
    bank_routing_last4 = Column(String)
    # 2026-09-29 (ACH microdeposits) — mirrors backend/db.py. Held here
    # rather than in stripe_payment_method_id because a bank awaiting
    # microdeposit confirmation cannot be charged yet.
    ach_pending_setup_intent_id = Column(String)
    ach_pending_verification_url = Column(String)
    ach_pending_bank_last4 = Column(String)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    __table_args__ = (UniqueConstraint("entity_type", "entity_id"),)


class Transaction(Base):
    __tablename__ = "transactions"

    id = Column(Integer, primary_key=True)
    gig_id = Column(Integer, ForeignKey("gigs.id"), nullable=False)

    from_user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    to_user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    artist_id = Column(Integer, ForeignKey("artists.id"), nullable=True)

    amount_cents = Column(Integer, nullable=False)
    venue_charge_cents = Column(Integer, nullable=False)
    artist_payout_cents = Column(Integer, nullable=False)
    commission_cents = Column(Integer, nullable=False)
    credit_card_fee_cents = Column(Integer, default=0)

    payment_method_type = Column(String)
    payment_method_from = Column(String)
    payment_method_to = Column(String)

    status = Column(String, default="pending")

    scheduled_process_at = Column(DateTime, nullable=True)
    processed_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    charge_attempts = Column(Integer, default=0)
    # 2026-11-20: platform-side failures, counted apart from the venue's.
    # Mirrored by hand per CLAUDE.md -- this file tracks
    # db.py:setup_database() manually and the two drift silently.
    platform_error_attempts = Column(Integer, default=0)
    last_charge_attempt_at = Column(DateTime)
    charge_failure_reason = Column(Text)
    cancel_reason = Column(Text)
    cancelled_at = Column(DateTime)
    platform_fee_charged_cents = Column(Integer, default=0)

    notes = Column(Text)

    stripe_payment_intent_id = Column(String)
    stripe_transfer_id = Column(String)
    external_transaction_id = Column(String)

    # Set when a status='fee_accrued' self-pay fee is swept into a monthly
    # invoice. See SelfPayInvoice.
    self_pay_invoice_id = Column(Integer)

    # The public performance licensing deduction as it stood AT BOOKING
    # (2026-12-23). `amount_cents` already carries the net pay, so nothing
    # downstream reads this -- it exists so the act's Payments tab and
    # support can still explain the figure after the venue's settings move
    # on. Snapshot, never re-read as live policy.
    pro_license_deduction_cents = Column(Integer)

    gig = relationship("Gig")
    from_user = relationship("User", foreign_keys=[from_user_id])
    to_user = relationship("User", foreign_keys=[to_user_id])
    artist = relationship("Artist")


class PaymentCancellation(Base):
    __tablename__ = "payment_cancellations"

    id = Column(Integer, primary_key=True)
    transaction_id = Column(Integer, ForeignKey("transactions.id"), nullable=False)
    gig_id = Column(Integer, ForeignKey("gigs.id"), nullable=False)
    cancelled_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    cancellation_reason = Column(Text, nullable=False)
    cancelled_at = Column(DateTime, default=datetime.utcnow)

    transaction = relationship("Transaction")
    gig = relationship("Gig")
    cancelled_by = relationship("User")


class PlatformSetting(Base):
    __tablename__ = "platform_settings"

    id = Column(Integer, primary_key=True)
    setting_key = Column(String, unique=True, nullable=False)
    setting_value = Column(String, nullable=False)
    description = Column(Text)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    updated_by = Column(Integer, ForeignKey("users.id"), nullable=True)


class PublicActivity(Base):
    __tablename__ = "public_activity"

    id = Column(Integer, primary_key=True)
    event_type = Column(Text, nullable=False)
    event_data = Column(Text)
    city = Column(Text)
    state = Column(Text)
    venue_id = Column(Integer, ForeignKey("venues.id"), nullable=True)
    artist_id = Column(Integer, ForeignKey("artists.id"), nullable=True)
    gig_id = Column(Integer, ForeignKey("gigs.id"), nullable=True)
    ip_hash = Column(Text)
    user_agent = Column(Text)
    session_id = Column(Text)
    referrer = Column(Text)
    created_at = Column(DateTime, default=datetime.utcnow)

    venue = relationship("Venue")
    artist = relationship("Artist")
    gig = relationship("Gig")


class VenueProspect(Base):
    """The venue outreach list — admin-only. See routes/venue_prospects.py."""
    __tablename__ = "venue_prospects"

    id = Column(Integer, primary_key=True)
    tier = Column(Text)                 # 'cv' | 'sm' | 'vc' — drive time band
    name = Column(Text, nullable=False)
    city = Column(Text)
    address = Column(Text)
    nights = Column(Text)               # the venue's own published schedule
    fit = Column(Text)                  # 'low' = books through an agency
    source = Column(Text, default="seed")   # 'seed' | 'manual' | 'inbound'
    phone = Column(Text)
    website = Column(Text)
    email = Column(Text)
    contact_name = Column(Text)
    status = Column(Text, default="")
    note = Column(Text, default="")
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime)


class CoverageRequest(Base):
    """Someone searched a town GigsFill has nothing in and asked to be told
    when that changes. Doubles as the demand map — see routes/coverage.py."""
    __tablename__ = "coverage_requests"

    id = Column(Integer, primary_key=True)
    email = Column(Text, nullable=False)
    city = Column(Text)
    state = Column(Text)
    role = Column(Text)              # 'artist' | 'venue' | None
    mile_radius = Column(Integer)
    session_id = Column(Text)
    notified_at = Column(DateTime)
    created_at = Column(DateTime, default=datetime.utcnow)


# `City` / `cities` removed 2026-11-18. The model described a table
# `setup_database()` does not create, nothing in the codebase read it, and the
# empty table in production is a leftover: city lookup is served from the
# static list in `backend/us_cities.py` (see routes/cities.py), which is where
# the data actually lives. Found by tests/test_orm_mirrors_schema.py.


class VenuePaymentOverride(Base):
    __tablename__ = "venue_payment_overrides"

    id = Column(Integer, primary_key=True)
    venue_id = Column(Integer, ForeignKey("venues.id"), nullable=False, unique=True)
    payments_suspended = Column(Boolean, default=True)
    suspended_by = Column(Integer, ForeignKey("users.id"))
    suspended_at = Column(DateTime, default=datetime.utcnow)
    notes = Column(Text)

    venue = relationship("Venue")
    suspended_by_user = relationship("User")


class SupportTicket(Base):
    __tablename__ = "support_tickets"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    user_email = Column(Text)
    user_name = Column(Text)
    category = Column(Text, nullable=False)
    subject = Column(Text, nullable=False)
    description = Column(Text, nullable=False)
    status = Column(Text, default="open")
    created_at = Column(DateTime, default=datetime.utcnow)

    user = relationship("User")


class Recommendation(Base):
    __tablename__ = "recommendations"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    user_name = Column(Text)
    recipient_email = Column(Text, nullable=False)
    recipient_name = Column(Text)
    message = Column(Text)
    sent_at = Column(DateTime, default=datetime.utcnow)

    user = relationship("User")


class ArtistInvitation(Base):
    __tablename__ = "artist_invitations"

    id = Column(Integer, primary_key=True)
    venue_id = Column(Integer, ForeignKey("venues.id"), nullable=False)
    venue_name = Column(Text, nullable=False)
    invited_email = Column(Text, nullable=False)
    invited_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    inviter_name = Column(Text)
    message = Column(Text)
    status = Column(Text, default="pending")
    sent_at = Column(DateTime, default=datetime.utcnow)
    signed_up_at = Column(DateTime)
    signed_up_user_id = Column(Integer, ForeignKey("users.id"))
    resent_count = Column(Integer, default=0)
    last_resent_at = Column(DateTime)

    venue = relationship("Venue")
    invited_by = relationship("User", foreign_keys=[invited_by_user_id])
    signed_up_user = relationship("User", foreign_keys=[signed_up_user_id])


class W9Form(Base):
    __tablename__ = "w9_forms"

    id = Column(Integer, primary_key=True)
    entity_type = Column(Text, nullable=False)
    entity_id = Column(Integer, nullable=False)
    tax_name = Column(Text, nullable=False)
    business_name = Column(Text)
    tax_classification = Column(Text, nullable=False)
    other_classification = Column(Text)
    exempt_payee_code = Column(Text)
    fatca_exemption_code = Column(Text)
    address_line_1 = Column(Text)
    address_line_2 = Column(Text)
    city = Column(Text)
    state = Column(Text)
    zip_code = Column(Text)
    tin_type = Column(Text, nullable=False)
    tin_encrypted = Column(Text, nullable=False)
    tin_last4 = Column(Text, nullable=False)
    certified_at = Column(DateTime)
    tax_year = Column(Integer)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    __table_args__ = (UniqueConstraint("entity_type", "entity_id", "tax_year"),)


class VenueTaxSetting(Base):
    __tablename__ = "venue_tax_settings"

    id = Column(Integer, primary_key=True)
    venue_id = Column(Integer, ForeignKey("venues.id"), nullable=False, unique=True)
    require_w9 = Column(Integer, default=0)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    venue = relationship("Venue")


class Tax1099(Base):
    __tablename__ = "tax_1099s"

    id = Column(Integer, primary_key=True)
    venue_id = Column(Integer, ForeignKey("venues.id"), nullable=False)
    artist_id = Column(Integer, ForeignKey("artists.id"), nullable=False)
    tax_year = Column(Integer, nullable=False)
    total_earnings_cents = Column(Integer, nullable=False, default=0)
    gig_count = Column(Integer, default=0)
    artist_name = Column(Text)
    artist_tin_last4 = Column(Text)
    artist_address = Column(Text)
    venue_name = Column(Text)
    venue_address = Column(Text)
    venue_tin_last4 = Column(Text)
    status = Column(Text, default="generated")
    sent_at = Column(DateTime)
    created_at = Column(DateTime, default=datetime.utcnow)

    __table_args__ = (UniqueConstraint("venue_id", "artist_id", "tax_year"),)

    venue = relationship("Venue")
    artist = relationship("Artist")


class ProLicense(Base):
    __tablename__ = "pro_licenses"

    id = Column(Integer, primary_key=True)
    venue_id = Column(Integer, ForeignKey("venues.id"), nullable=False)
    pro_name = Column(Text, nullable=False)
    license_number = Column(Text)
    expiration_date = Column(Text)
    license_file_path = Column(Text)
    # What this one PRO costs per year (2026-12-23). The recovery settings
    # on `venues` work off the SUM across the venue's PROs.
    annual_fee_cents = Column(Integer)
    # Remind this venue before it expires (2026-12-23). Default 1, and NULL
    # is read as 1 by `pro_license.alerts_on` -- only an explicit 0 is off.
    expiry_alerts = Column(Integer, default=1)
    # Does this license's fee feed the recovery calculator (2026-12-23)?
    # Default 0, the opposite of the switch above: a reminder costs nobody
    # anything, a deduction reaches a musician's pay.
    include_in_recovery = Column(Integer, default=0)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    __table_args__ = (UniqueConstraint("venue_id", "pro_name"),)

    venue = relationship("Venue")


class ProLicenseAlert(Base):
    """One row per expiry reminder actually sent -- the rate limit itself.

    No ForeignKey to `pro_licenses`, deliberately: every FK to a parent in
    this tree is NO ACTION, and a surviving child makes the parent's DELETE
    fail -- while these parents really are deleted, by a venue removing one
    of its own licenses and by `entity_delete`. Both places clean these
    rows explicitly instead.
    """
    __tablename__ = "pro_license_alerts"

    id = Column(Integer, primary_key=True)
    pro_license_id = Column(Integer, nullable=False)
    venue_id = Column(Integer, nullable=False)
    expiration_date = Column(Text, nullable=False)
    tier = Column(Text, nullable=False)
    sent_at = Column(DateTime, default=datetime.utcnow)

    __table_args__ = (
        UniqueConstraint("pro_license_id", "expiration_date", "tier"),
    )


# ── Affiliate Program ──────────────────────────────────────────────────────────

class AffiliateRecommendEmail(Base):
    __tablename__ = "affiliate_recommend_emails"

    id = Column(Integer, primary_key=True)
    sender_user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    recipient_email = Column(Text, nullable=False)
    affiliate_code = Column(Text, nullable=False)
    sent_at = Column(DateTime, default=datetime.utcnow)
    clicked = Column(Integer, default=0)
    clicked_at = Column(DateTime)
    # Mirrored by hand from db.py, as the rest of this file is. recipient_name
    # and the resend pair were already live in the schema and missing here.
    recipient_name = Column(Text)
    resend_count = Column(Integer, default=0)
    last_resent_at = Column(DateTime)
    bounce_reason = Column(Text)
    bounced_at = Column(DateTime)
    # 0 for recommends sent while the affiliate program was switched off.
    # Attribution matches on recipient_email alone, so this is what stops a
    # later re-enable from retroactively crediting those signups.
    attributable = Column(Integer, default=1)

    sender = relationship("User")


class AffiliateReferral(Base):
    __tablename__ = "affiliate_referrals"

    id = Column(Integer, primary_key=True)
    affiliate_user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    venue_id = Column(Integer, ForeignKey("venues.id", ondelete="CASCADE"), nullable=False)
    link_method = Column(Text, nullable=False, default="cookie")
    initial_rate_percent = Column(Float, nullable=False, default=1.0)
    reduced_rate_percent = Column(Float, nullable=False, default=0.5)
    reduced_after_days = Column(Integer, nullable=False, default=365)
    linked_at = Column(DateTime, default=datetime.utcnow)
    manually_linked_by = Column(Integer, ForeignKey("users.id"))

    __table_args__ = (UniqueConstraint("venue_id"),)

    affiliate_user = relationship("User", foreign_keys=[affiliate_user_id])
    venue = relationship("Venue")


class AffiliateEarning(Base):
    __tablename__ = "affiliate_earnings"

    id = Column(Integer, primary_key=True)
    affiliate_user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    venue_id = Column(Integer, ForeignKey("venues.id", ondelete="CASCADE"), nullable=False)
    transaction_id = Column(Integer, ForeignKey("transactions.id", ondelete="CASCADE"), nullable=False)
    gig_fee_cents = Column(Integer, nullable=False, default=0)
    rate_percent = Column(Float, nullable=False, default=1.0)
    earned_cents = Column(Integer, nullable=False, default=0)
    quarter = Column(Text, nullable=False)
    payout_id = Column(Integer, ForeignKey("affiliate_payouts.id"))
    accrued_at = Column(DateTime, default=datetime.utcnow)

    __table_args__ = (UniqueConstraint("transaction_id"),)

    affiliate_user = relationship("User")
    venue = relationship("Venue")


class AffiliatePayout(Base):
    __tablename__ = "affiliate_payouts"

    id = Column(Integer, primary_key=True)
    affiliate_user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    quarter = Column(Text, nullable=False)
    total_cents = Column(Integer, nullable=False, default=0)
    status = Column(Text, nullable=False, default="processing")
    stripe_transfer_id = Column(Text)
    notes = Column(Text)
    paid_at = Column(DateTime)
    created_at = Column(DateTime, default=datetime.utcnow)
    # Which affiliate_earnings rows total_cents covers (see db.py).
    snapshot_max_earning_id = Column(Integer)

    __table_args__ = (UniqueConstraint("affiliate_user_id", "quarter"),)

    affiliate_user = relationship("User")


class GigArtistDecline(Base):
    """An artist saying "I can't play that night", from a reminder email.

    The only artist-initiated suppression in the system — every other
    exclusion belongs to the venue or is implied by the schedule. Honoured
    by every path that emails about a gig; see backend/db.py.
    """

    __tablename__ = "gig_artist_declines"

    id = Column(Integer, primary_key=True)
    gig_id = Column(Integer, ForeignKey("gigs.id", ondelete="CASCADE"), nullable=False)
    artist_id = Column(Integer, ForeignKey("artists.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(Integer)
    source = Column(Text, default="email")
    created_at = Column(DateTime, default=datetime.utcnow)

    __table_args__ = (UniqueConstraint("gig_id", "artist_id"),)


class GigReminderLog(Base):
    """One row per manual reminder a venue fires, so the cooldown has a
    history to measure against. `gig_email_log` is UNIQUE(gig_id,
    notification_key) and can only say sent / not sent."""

    __tablename__ = "gig_reminder_log"

    id = Column(Integer, primary_key=True)
    gig_id = Column(Integer, ForeignKey("gigs.id", ondelete="CASCADE"), nullable=False)
    venue_id = Column(Integer, nullable=False)
    user_id = Column(Integer)
    audience = Column(Text)
    recipient_count = Column(Integer, default=0)
    sent_at = Column(DateTime, default=datetime.utcnow)


class UserMessageThread(Base):
    """One conversation with a user. The subject lives here, not on the
    message — which is what lets a reply continue an exchange rather than
    open a second one beside it, and what makes mail clients group them."""

    __tablename__ = "user_message_threads"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    subject = Column(Text, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)
    last_message_at = Column(DateTime, default=datetime.utcnow)


class UserMessage(Base):
    """Correspondence with a user, as a thread.

    Nothing recorded who we had emailed a *person*: every other email log
    is keyed to a gig or a venue, and `gig_email_log` stores a recipient
    count rather than an identity. Sending writes the row, so the record
    cannot drift from reality the way a notes field does.
    """

    __tablename__ = "user_messages"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    thread_id = Column(Integer)
    kind = Column(Text, nullable=False, default="admin")
    sender_name = Column(Text)
    subject = Column(Text)
    body = Column(Text, nullable=False)
    emailed = Column(Integer, default=0)
    admin_user_id = Column(Integer)
    read_by_admin = Column(Integer, default=1)
    created_at = Column(DateTime, default=datetime.utcnow)


class SelfPayInvoice(Base):
    """One month of a self-pay venue's accrued platform fees, billed once.

    A self-pay venue pays its artists directly, so no money moves per
    booking; only the platform fee is owed. Those fees are written as
    `transactions` rows with status='fee_accrued' and collected here
    monthly, because Stripe's 30c per charge is 6% of a $5 fee and 0.75%
    of a $40 invoice.

    Mirrors `self_pay_invoices` in db.py:setup_database() — kept in sync by
    hand, as the rest of this file is.
    """

    __tablename__ = "self_pay_invoices"

    id = Column(Integer, primary_key=True)
    venue_id = Column(Integer, ForeignKey("venues.id"), nullable=False)

    period_start = Column(Text, nullable=False)
    period_end = Column(Text, nullable=False)

    fee_count = Column(Integer, nullable=False, default=0)
    amount_cents = Column(Integer, nullable=False, default=0)

    # open | paid | failed | void
    status = Column(Text, nullable=False, default="open")

    attempts = Column(Integer, nullable=False, default=0)
    last_attempt_at = Column(DateTime)
    failure_reason = Column(Text)
    stripe_payment_intent_id = Column(Text)

    created_at = Column(DateTime, default=datetime.utcnow)
    paid_at = Column(DateTime)
    notes = Column(Text)


class VenueArtistMessage(Base):
    """A conversation between a venue and an artist with NO gig between them.

    Mirrors `venue_artist_messages` in db.py:setup_database() -- kept in sync
    by hand, as the rest of this file is. Deliberately its own table rather
    than a nullable `gig_messages.gig_id`: a conversation about whether to
    book has no gig by definition, while a gig thread wants that NOT NULL and
    its foreign key. See the PRE-BOOKING section of routes/messages.py.
    """
    __tablename__ = "venue_artist_messages"

    id = Column(Integer, primary_key=True)
    venue_id = Column(Integer, ForeignKey("venues.id"), nullable=False)
    artist_id = Column(Integer, ForeignKey("artists.id"), nullable=False)
    sender_user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    sender_type = Column(Text, nullable=False)        # venue | artist | admin
    sender_name = Column(Text, nullable=False, default="")
    body = Column(Text, nullable=False)
    is_read = Column(Integer, default=0)
    created_at = Column(DateTime, default=datetime.utcnow)


class ArtistGigPaymentStatus(Base):
    """The act's own money notes for one gig: has the venue paid us, and what
    did we take in tips.

    Mirrors `artist_gig_payment_status` in db.py:setup_database(). NO MONEY
    MOVES THROUGH THIS -- it is a record the band keeps for itself. `status`
    is only meaningful where GigsFill is not the payer (for a full-service
    gig the transaction row is the truth and this is ignored), while
    `tips_cents` applies to any gig and is divided along with the pay. See
    routes/band_splits.py.
    """
    __tablename__ = "artist_gig_payment_status"

    id = Column(Integer, primary_key=True)
    artist_id = Column(Integer, ForeignKey("artists.id"), nullable=False)
    gig_id = Column(Integer, ForeignKey("gigs.id"), nullable=False)
    status = Column(Text, nullable=False, default="pending")   # pending | paid
    marked_at = Column(DateTime)
    marked_by_user_id = Column(Integer)
    tips_cents = Column(Integer, default=0)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime)


class ArtistBandMember(Base):
    """The band's pay roster, typed once and reused on every gig.

    Mirrors `artist_band_members` in db.py:setup_database(). Seeded from
    `entity_users` on first read but a COPY, not a view: a hired sideman has
    no GigsFill account (`user_id` NULL), and a member who leaves the account
    must not vanish from last month's splits -- which is also why removal
    sets `is_active = 0` rather than deleting the row.

    Holds payment HANDLES only. A Venmo @name is the public identifier you
    give a stranger so they can pay you; a bank account is not, and must
    never be stored here.
    """
    __tablename__ = "artist_band_members"

    id = Column(Integer, primary_key=True)
    artist_id = Column(Integer, ForeignKey("artists.id"), nullable=False)
    user_id = Column(Integer)                  # NULL for a non-user sideman
    name = Column(Text, nullable=False)
    payment_method = Column(Text, default="venmo")   # venmo|paypal|cashapp|other
    payment_method_other = Column(Text)
    payment_handle = Column(Text)
    sort_order = Column(Integer, default=0)
    is_active = Column(Integer, default=1)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime)


class GigBandSplit(Base):
    """What each person is owed for ONE gig.

    Mirrors `gig_band_splits` in db.py:setup_database(). Per-gig rather than
    per-member because the line-up changes -- a duo night is two lines -- and
    name, method and handle are SNAPSHOTTED here, so changing a handle today
    does not rewrite what was paid in March. `percent` is the input and
    `amount_cents` is derived from the gig pay plus tips, server-side; see
    routes/band_splits.py for why the browser is never trusted with it.
    """
    __tablename__ = "gig_band_splits"

    id = Column(Integer, primary_key=True)
    artist_id = Column(Integer, ForeignKey("artists.id"), nullable=False)
    gig_id = Column(Integer, ForeignKey("gigs.id"), nullable=False)
    member_id = Column(Integer)                # NULL for a one-off line
    name = Column(Text, nullable=False, default="")
    payment_method = Column(Text, default="venmo")
    payment_method_other = Column(Text)
    payment_handle = Column(Text)
    percent = Column(Float, default=0)
    amount_cents = Column(Integer, default=0)
    paid = Column(Integer, default=0)
    paid_date = Column(Date)
    sort_order = Column(Integer, default=0)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime)

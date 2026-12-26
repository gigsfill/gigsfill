"""
GigsFill Test Configuration
============================
In-memory SQLite database with core table schemas and test fixtures.
Used by all test modules via pytest fixtures.
"""
import pytest
import sys
import os
import tempfile
from pathlib import Path
from datetime import datetime, date, timedelta

# Add project root to path
PROJECT_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

# ─── Point every backend module at a throwaway database ────────────
#
# This MUST happen before any `backend.*` import. `backend/db.py` reads
# GIGSFILL_DB_PATH once, at import time, and `backend/main.py` calls
# ensure_database() at module level — so importing it runs the full
# setup_database() migration and upserts all 65 email templates. Three test
# modules import backend.main, which meant every test run was writing to the
# production backend.db (found 2026-11-06). The in-memory engine below covers
# the fixtures; it cannot cover an import side effect.
#
# pytest imports conftest.py before collecting any test module, so setting it
# here is early enough. The file is deliberately left on disk rather than
# deleted: setup_database() is slow enough that recreating it for every run is
# wasteful.
#
# "A stale copy is harmless because the schema is additive" is what this
# comment said until 2026-12-18, and it is only half true. The ADDITIVE parts
# do reach a stale file: `_add_columns()` ALTERs new columns in, and every
# `CREATE INDEX IF NOT EXISTS` is its own statement that runs against an
# existing database. A CREATE TABLE's own NOT NULLs, types, DEFAULTs and
# UNIQUEs never do, because `CREATE TABLE IF NOT EXISTS` is a no-op once the
# table exists -- so for those this file is a snapshot of whenever it was
# first built. On 2026-12-18 it still carried a declaration two edits old.
# That is fine for the fixtures, which only need columns, and fatal for any
# test that asserts on a DECLARATION: see
# `test_a_fresh_database_is_not_laxer.py`, which builds its own schema into a
# fresh file in a subprocess for exactly this reason.
# test_tests_do_not_touch_production.py asserts this actually took effect.
os.environ.setdefault(
    "GIGSFILL_DB_PATH",
    str(Path(tempfile.gettempdir()) / "gigsfill-test-backend.db"),
)
# A DATABASE_URL in the developer's environment would point the SQLAlchemy
# engine at a real Postgres and make the override above meaningless.
os.environ.pop("DATABASE_URL", None)

from sqlalchemy import create_engine, text, event
from sqlalchemy.orm import sessionmaker


# ─── In-memory DB engine ───────────────────────────────────────

@pytest.fixture(scope="function")
def db():
    """Create a fresh in-memory SQLite DB per test with all required tables."""
    engine = create_engine("sqlite:///:memory:", echo=False)
    
    @event.listens_for(engine, "connect")
    def set_sqlite_pragma(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()
    
    Session = sessionmaker(bind=engine)
    session = Session()
    
    # The schema is built ONCE and cloned into each test's database.
    #
    # It used to be rebuilt per test, which was fine at 12ms -- and then
    # mirroring the production columns (below) added 116 `ALTER TABLE ADD
    # COLUMN`, each of which rewrites `sqlite_master`, for 111ms a test and
    # 50s on the suite. A finished in-memory schema copies in well under a
    # millisecond, so the mirror costs nothing per test and the suite got
    # faster than it was before any of this.
    if not _clone_schema_into(session):
        _create_fixture_tables(session)
        _mirror_production_columns(session)
        session.commit()
        _save_schema_template(session)

    yield session

    session.close()
    engine.dispose()


def _create_fixture_tables(session):
    """Every table a test can rely on, written by hand.

    By hand because `setup_database()` takes ~1.7s and seeds email
    templates and venue prospects no test wants. Whatever these
    hand-written tables are missing is filled in afterwards by
    `_mirror_production_columns`, so the shortfall costs nothing.
    """
    # Create core tables
    session.execute(text("""
        CREATE TABLE users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            first_name VARCHAR, last_name VARCHAR,
            email VARCHAR UNIQUE NOT NULL,
            password VARCHAR NOT NULL,
            -- TEXT in production, not boolean: the literal string 'false'
            -- is truthy in Python, which is how an admin gate once shipped
            -- open (Changelog 2026-05-04). Mirrored as TEXT so tests meet
            -- the same trap the code does.
            is_admin TEXT DEFAULT 'false',
            phone VARCHAR,
            sms_carrier VARCHAR,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    """))
    session.execute(text("""
        CREATE TABLE artists (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            -- Nullable, as production is (2026-11-21). The tombstone in
            -- `entity_delete.delete_artist` sets `user_id = NULL`, so a
            -- NOT NULL here made the real delete path untestable: every
            -- test that drove it died on the constraint instead of
            -- reaching the behavior. Production has 8 tombstoned artists,
            -- so the constraint was the fixture's invention.
            user_id INTEGER,
            name VARCHAR NOT NULL,
            city VARCHAR, state VARCHAR,
            artist_type VARCHAR DEFAULT 'solo',
            -- Soft delete. Production has had this for a long time and most
            -- real queries filter on it, so leaving it out meant any test
            -- touching one of those queries failed on the schema rather than
            -- on the behavior it was written to check.
            deleted_at DATETIME,
            -- Mirrors backend/db.py. A demo artist exists to be shown in a
            -- demo; a test VENUE may only ever solicit these, never a real
            -- artist (see gig_reminders._SHARED_EXCLUSIONS).
            is_test INTEGER DEFAULT 0,
            latitude REAL,
            longitude REAL,
            -- What an act is and plays; the reminder matches these against
            -- the open slot before deciding an artist is a candidate.
            band_formats VARCHAR,
            styles VARCHAR,
            has_own_equipment INTEGER DEFAULT 0,
            FOREIGN KEY (user_id) REFERENCES users(id)
        )
    """))
    session.execute(text("""
        CREATE TABLE venues (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            -- Nullable for the same reason as `artists.user_id` above:
            -- `delete_venue` nulls it when it tombstones.
            user_id INTEGER,
            venue_name VARCHAR NOT NULL,
            city VARCHAR, state VARCHAR,
            -- Mirrors backend/db.py. absorbs_artist_fee changes which rate
            -- a venue is quoted; payment_status is where a suspension for
            -- non-payment lives (NOT venue_payment_overrides, which is the
            -- free-trial/self-pay arrangement). Kept in sync by hand.
            absorbs_artist_fee INTEGER DEFAULT 0,
            -- The venue's single default gig fee. The per-lineup rate card
            -- (2026-11-15) falls back to it for any rung a venue left blank,
            -- so a half-filled card still yields a complete ladder.
            default_pay_dollars INTEGER,
            payment_status VARCHAR DEFAULT 'active',
            payment_suspended_at DATETIME,
            payment_suspension_reason TEXT,
            is_test INTEGER DEFAULT 0,
            -- Resolved from `state` on first use and cached back here; the
            -- gig-end calculation needs it to turn "10pm" into an instant.
            timezone VARCHAR,
            -- How often the same act may play here. The reminder refuses to
            -- email an artist the booking page would then turn away.
            artist_frequency_days INTEGER,
            -- Mirrors backend/db.py. The reminder puts the address in the
            -- email and the lat/lon drive the radius search.
            address_line_1 VARCHAR,
            address_line_2 VARCHAR,
            postal_code VARCHAR,
            latitude REAL,
            longitude REAL,
            -- The venue's room spec, mirroring backend/db.py. Added
            -- 2026-11-16 alongside the gig's `ovr_*` overrides: the gig
            -- modal resolves every one of these through gig_spec, so
            -- without them that endpoint could not be driven by a test at
            -- all -- and its per-slot pay is the thing an artist reads
            -- before deciding to book.
            has_stage BOOLEAN DEFAULT FALSE,
            stage_width_ft INTEGER,
            stage_depth_ft INTEGER,
            setup_location_description TEXT,
            has_sound_equipment BOOLEAN DEFAULT FALSE,
            sound_equipment_description TEXT,
            has_sound_engineer BOOLEAN DEFAULT FALSE,
            sound_engineer_details TEXT,
            has_lighting BOOLEAN DEFAULT FALSE,
            lighting_description TEXT,
            load_in_out_details TEXT,
            arrival_time_type VARCHAR,
            arrival_no_earlier_than_hour INTEGER,
            arrival_no_earlier_than_period VARCHAR,
            bar_tab_details TEXT,
            food_tab_details TEXT,
            -- 2026-11-16: the venue's house policies for artists, free
            -- text. Mirrors backend/db.py.
            notes_to_artists TEXT,
            notes_to_artists_visible INTEGER DEFAULT 1,
            -- Set by the Venue ORM model on insert, so POST /api/venues
            -- cannot run without it. Mirrors backend/db.py.
            display_order INTEGER,
            created_at DATETIME,
            calendar_feed_rev INTEGER,
            default_pay_cents INTEGER DEFAULT 0,
            auto_flyers INTEGER DEFAULT 0,
            default_flyer_template_id INTEGER,
            -- The rest of what PUT /api/venues/{id} writes, mirroring
            -- backend/db.py. Added 2026-11-16: every autosave from the
            -- venue editor goes through one UPDATE naming all 55 of these
            -- columns, so a fixture short of any one of them made the
            -- whole endpoint undrivable by a test.
            description TEXT,
            venue_size VARCHAR,
            website_url TEXT,
            website_public INTEGER DEFAULT 0,
            facebook_url TEXT,
            instagram_url TEXT,
            twitter_url TEXT,
            yelp_url TEXT,
            google_maps_url TEXT,
            social_order TEXT,
            pro_certified INTEGER DEFAULT 0,
            pro_certified_at TIMESTAMP,
            -- PRO licensing cost recovery (2026-12-23). `pro_per_show_cents`
            -- is the figure that is actually deducted from artist pay; the
            -- other three are the calculator behind it.
            pro_recover_from_artist INTEGER DEFAULT 0,
            pro_recover_pct INTEGER,
            pro_expected_shows INTEGER,
            pro_per_show_cents INTEGER,
            require_same_day_approval INTEGER DEFAULT 1,
            hero_media_id INTEGER,
            hero_focal_x REAL,
            hero_focal_y REAL,
            hero_ratio REAL,
            hero_zoom REAL,
            hero_logo_scale REAL,
            hero_logo_x REAL,
            hero_logo_y REAL,
            hero_logo_opacity REAL,
            hero_logo_overlay INTEGER,
            hero_motion INTEGER DEFAULT 0,
            hero_video_path TEXT,
            hero_video_poster TEXT,
            avg_rating REAL,
            review_count INTEGER DEFAULT 0,
            -- A tombstoned venue keeps its row so historical joins render
            -- "[Deleted] X"; check_venue_access refuses every write to one.
            deleted_at DATETIME,
            FOREIGN KEY (user_id) REFERENCES users(id)
        )
    """))
    session.execute(text("""
        CREATE TABLE gigs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            venue_id INTEGER NOT NULL,
            artist_id INTEGER,
            date DATE NOT NULL,
            start_time VARCHAR, end_time VARCHAR,
            pay REAL DEFAULT 0,
            -- 2026-11-15: the per-lineup pay ladder, in CENTS. NULL means
            -- this gig isn't accepting that lineup; all four NULL means a
            -- flat gig priced by `pay`, which is every gig from before the
            -- ladder existed.
            pay_solo INTEGER,
            pay_duo INTEGER,
            pay_trio INTEGER,
            pay_full_band INTEGER,
            status VARCHAR DEFAULT 'open',
            -- 2026-11-20: draft gigs. `DEFAULT 0` here for the same reason
            -- as in db.py -- every gig any other test seeds is published,
            -- so adding this column changes no existing test's meaning.
            is_draft INTEGER DEFAULT 0,
            title VARCHAR,
            notes TEXT,
            is_multi_slot BOOLEAN DEFAULT 0,
            artist_type VARCHAR,
            band_formats VARCHAR,
            -- Mirrors backend/db.py. The reminder reads all of these:
            -- `styles` to match an act to the open slot, and
            -- `radius_blast_token` to decide whether the gig is already
            -- open to everyone (a stamped token also waives the frequency
            -- limit). The radius itself is NOT a gigs column: it comes
            -- from `COALESCE(ven.blast_all_radius, 20)` on
            -- venue_email_notifications, which is why the `blast_radius`
            -- this table used to declare matched nothing in production.
            styles VARCHAR,
            frequency_exempt INTEGER DEFAULT 0,
            radius_blast_token VARCHAR,
            is_recurring BOOLEAN DEFAULT 0,
            recurring_group_id VARCHAR,
            -- The rest of the recurring set, mirroring backend/db.py. Added
            -- 2026-11-16 so a test can drive `create_gig` itself -- its
            -- INSERT names all six, so without them the real endpoint could
            -- not be exercised at all and multi-slot creation had to be
            -- faked by hand.
            recurring_interval_weeks INTEGER,
            recurring_days_of_week VARCHAR,
            recurring_end_type VARCHAR,
            recurring_end_after INTEGER,
            recurring_end_by_date DATE,
            -- Per-gig room spec overrides and the hold columns, mirroring
            -- backend/db.py. Added 2026-11-16: the gig modal SELECTs all of
            -- them, so until now nothing could drive that endpoint at all
            -- and its per-slot pay could only be checked by reading it.
            ovr_enabled INTEGER DEFAULT 0,
            ovr_has_stage INTEGER,
            ovr_stage_width_ft REAL,
            ovr_stage_depth_ft REAL,
            ovr_setup_location_description TEXT,
            ovr_has_sound_equipment INTEGER,
            ovr_sound_equipment_description TEXT,
            ovr_has_sound_engineer INTEGER,
            ovr_sound_engineer_details TEXT,
            ovr_has_lighting INTEGER,
            ovr_lighting_description TEXT,
            ovr_load_in_out_details TEXT,
            ovr_arrival_time_type TEXT,
            ovr_arrival_no_earlier_than_hour TEXT,
            ovr_arrival_no_earlier_than_period TEXT,
            ovr_bar_tab_details TEXT,
            ovr_food_tab_details TEXT,
            contract_hold_artist_id INTEGER,
            contract_hold_expires_at TEXT,
            hold_status TEXT,
            hold_offer_window_hours INTEGER DEFAULT 24,
            -- Deliberately NO deleted_at: production's `gigs` has none.
            -- Gigs are hard-deleted by gig_cleanup.delete_gig_completely;
            -- only venues and artists are tombstoned. A column added here
            -- that production lacks turns a broken query green, which is
            -- exactly how the 2026-11-15 rate-card save shipped broken.
            FOREIGN KEY (venue_id) REFERENCES venues(id),
            FOREIGN KEY (artist_id) REFERENCES artists(id)
        )
    """))
    session.execute(text("""
        CREATE TABLE gig_slots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            gig_id INTEGER NOT NULL,
            slot_number INTEGER NOT NULL,
            start_time VARCHAR, end_time VARCHAR,
            pay REAL DEFAULT 0,
            status VARCHAR DEFAULT 'open',
            artist_id INTEGER,
            artist_type VARCHAR,
            band_formats VARCHAR,
            styles VARCHAR,
            -- 2026-11-15: the lineup the artist locked in at booking. Picks
            -- the rung of the gig's ladder that applies, and is the term the
            -- contract states.
            booked_lineup VARCHAR,
            -- Mirrors backend/db.py. The reminder's eligibility check reads
            -- it when matching an act to an open slot.
            requires_equipment INTEGER DEFAULT 0,
            -- Door-deal columns (Jun 2026). Tests that exercise door split
            -- can SELECT/INSERT these directly; defaults match production
            -- (flat pay with no door terms).
            deal_type VARCHAR DEFAULT 'flat',
            door_pct INTEGER DEFAULT 0,
            guarantee_cents INTEGER DEFAULT 0,
            door_receipts_cents INTEGER,
            settled_pay_cents INTEGER,
            settled_at DATETIME,
            -- The venue's per-slot opt-in for honouring a pay override on a
            -- door slot. Live in production since Jun 2026; it had never
            -- reached this schema, so a test could not exercise it.
            apply_override INTEGER DEFAULT 0,
            -- 2026-11-16: this slot's OWN pay ladder, cents. NULL = priced
            -- by the gig's ladder, which is every slot that does not set
            -- its own. A two-band night needs these: one ladder per gig
            -- could not hold an opener at $150 and a headliner at $400.
            pay_solo INTEGER,
            pay_duo INTEGER,
            pay_trio INTEGER,
            pay_full_band INTEGER,
            FOREIGN KEY (gig_id) REFERENCES gigs(id),
            FOREIGN KEY (artist_id) REFERENCES artists(id)
        )
    """))
    session.execute(text("""
        CREATE TABLE venue_contracts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            venue_id INTEGER NOT NULL,
            contract_type TEXT NOT NULL,
            name TEXT NOT NULL DEFAULT 'Standard Contract',
            is_active INTEGER DEFAULT 1,
            -- The gig modal asks whether a signature is required before
            -- booking, so this table has to exist for it to answer at all.
            -- Mirrors backend/db.py; added 2026-11-16.
            require_for_booking INTEGER DEFAULT 0,
            pdf_file_path TEXT,
            contract_body TEXT,
            custom_fields TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (venue_id) REFERENCES venues(id)
        )
    """))
    session.execute(text("""
        CREATE TABLE gig_templates (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            venue_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            -- Free-form JSON, exactly the slot list the create form posts.
            -- Mirrors backend/db.py; added 2026-11-16 so a test can check
            -- that a saved night keeps each slot's own pay ladder.
            slots_json TEXT NOT NULL,
            notes TEXT DEFAULT '',
            created_by_user_id INTEGER,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (venue_id) REFERENCES venues(id)
        )
    """))
    session.execute(text("""
        CREATE TABLE notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            notification_type VARCHAR NOT NULL,
            title VARCHAR NOT NULL,
            message TEXT NOT NULL,
            gig_id INTEGER,
            venue_id INTEGER,
            artist_id INTEGER,
            cancellation_reason TEXT,
            is_read BOOLEAN DEFAULT 0,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id)
        )
    """))
    session.execute(text("""
        CREATE TABLE transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            gig_id INTEGER NOT NULL,
            -- Nullable, as in production (backend/db.py): a row can exist
            -- without a payer (self-pay invoices) or payee (legacy rows).
            from_user_id INTEGER,
            to_user_id INTEGER,
            artist_id INTEGER,
            amount_cents INTEGER NOT NULL,
            venue_charge_cents INTEGER NOT NULL,
            artist_payout_cents INTEGER NOT NULL,
            commission_cents INTEGER NOT NULL,
            credit_card_fee_cents INTEGER DEFAULT 0,
            payment_method_type VARCHAR,
            transaction_type VARCHAR DEFAULT 'single',
            status VARCHAR DEFAULT 'pending',
            scheduled_process_at DATETIME,
            processed_at DATETIME,
            parent_transaction_id INTEGER,
            stripe_payment_intent_id VARCHAR,
            stripe_transfer_id VARCHAR,
            external_transaction_id VARCHAR,
            cancel_reason TEXT,
            cancelled_at DATETIME,
            platform_fee_charged_cents INTEGER DEFAULT 0,
            -- Snapshot of venues.absorbs_artist_fee at booking time; mirrors
            -- the production column added in db.py. Kept in sync by hand,
            -- like the rest of this fixture schema.
            venue_absorbed_artist_fee INTEGER DEFAULT 0,
            slot_id INTEGER,
            -- Set when a self-pay fee is attached to a monthly invoice. The
            -- billing sweep's backlog is "self_pay_invoice_id IS NULL", with
            -- no date window, which is what makes it safe to re-run.
            self_pay_invoice_id INTEGER,
            -- The public performance license share taken off this payout, as
            -- it stood AT BOOKING. `amount_cents` above already carries the
            -- net, so nothing downstream subtracts this again -- it exists so
            -- the figure stays explainable after the venue's settings move on.
            pro_license_deduction_cents INTEGER,
            notes TEXT,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (gig_id) REFERENCES gigs(id)
        )
    """))
    session.execute(text("""
        CREATE TABLE gig_contracts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            gig_id INTEGER NOT NULL,
            venue_contract_id INTEGER NOT NULL,
            venue_id INTEGER NOT NULL,
            artist_id INTEGER NOT NULL,
            contract_type TEXT NOT NULL,
            rendered_body TEXT,
            filled_fields TEXT,
            pdf_file_path TEXT,
            signed_pdf_path TEXT,
            status TEXT DEFAULT 'pending',
            artist_signature_name TEXT,
            artist_signature_date TIMESTAMP,
            artist_signature_ip TEXT,
            venue_signature_name TEXT,
            venue_signature_date TIMESTAMP,
            venue_signature_ip TEXT,
            hold_expires_at TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (gig_id) REFERENCES gigs(id)
        )
    """))
    session.execute(text("""
        CREATE TABLE payment_cancellations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            transaction_id INTEGER NOT NULL,
            gig_id INTEGER NOT NULL,
            cancelled_by_user_id INTEGER NOT NULL,
            cancellation_reason TEXT NOT NULL,
            cancelled_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (transaction_id) REFERENCES transactions(id)
        )
    """))
    session.execute(text("""
        CREATE TABLE entity_users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            entity_type VARCHAR NOT NULL,
            entity_id INTEGER NOT NULL,
            role VARCHAR DEFAULT 'member',
            -- Written when a venue or artist is created and when a user is
            -- invited; mirrors backend/db.py. Added 2026-11-16 so
            -- POST /api/venues can be driven by a test.
            added_by_user_id INTEGER,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id)
        )
    """))
    # Member availability. The UNIQUE index matters: _toggle_day relies on
    # INSERT OR IGNORE, and without it the "mark every band twice" paths
    # would quietly pass here and duplicate in production.
    session.execute(text("""
        CREATE TABLE member_days_off (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            artist_id INTEGER NOT NULL DEFAULT 0,
            day DATE NOT NULL,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id)
        )
    """))
    session.execute(text(
        "CREATE UNIQUE INDEX idx_member_days_off_unique "
        "ON member_days_off(user_id, artist_id, day)"))
    session.execute(text("""
        CREATE TABLE availability_reminders (
            user_id INTEGER PRIMARY KEY,
            last_sent_at DATETIME,
            last_ack_at DATETIME,
            send_count INTEGER NOT NULL DEFAULT 0,
            FOREIGN KEY (user_id) REFERENCES users(id)
        )
    """))
    # Tables touched by gig_cleanup.delete_gig_completely / cleanup_gig_records.
    # Minimal schemas (only the columns the cleanup queries actually reference);
    # production schemas are richer but the tests don't exercise the extras.
    session.execute(text("""
        CREATE TABLE gig_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            gig_id INTEGER NOT NULL,
            sender_user_id INTEGER NOT NULL,
            sender_type TEXT NOT NULL,
            sender_name TEXT NOT NULL DEFAULT '',
            body TEXT,
            -- The unread badge and the inbox both read these; production has
            -- them (added by ALTER in `_ensure_gig_messages_table`) and this
            -- table did not, so /api/me/messages/unread-count raised "no such
            -- column" under test and nothing covered it. Added 2026-11-17.
            is_read INTEGER DEFAULT 0,
            sender_entity_id INTEGER,
            target_artist_id INTEGER,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """))
    session.execute(text("""
        -- 2026-11-21: this copy had drifted from production in the one way
        -- that mattered. It was missing `UNIQUE(gig_id, notification_key)`,
        -- which is the WHOLE mechanism -- every claim through this table is
        -- an `INSERT ... ON CONFLICT`, and SQLite refuses that statement
        -- outright when no matching constraint exists. So any test of an
        -- atomic claim failed with "ON CONFLICT clause does not match any
        -- PRIMARY KEY or UNIQUE constraint" instead of exercising it, and
        -- a test that only ever INSERTed passed against a ledger that
        -- would happily have recorded the same send twice.
        -- `recipient_count` and `sent_for_date` came with it.
        CREATE TABLE gig_email_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            gig_id INTEGER NOT NULL,
            venue_id INTEGER,
            notification_key TEXT NOT NULL,
            sent_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            recipient_count INTEGER DEFAULT 0,
            sent_for_date TEXT,
            UNIQUE(gig_id, notification_key)
        )
    """))
    session.execute(text("""
        CREATE TABLE public_activity (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_type TEXT NOT NULL,
            event_data TEXT,
            gig_id INTEGER,
            city TEXT, state TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """))
    session.execute(text("""
        CREATE TABLE gig_waitlist (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            gig_id INTEGER NOT NULL,
            artist_id INTEGER NOT NULL,
            notified INTEGER DEFAULT 0,
            notified_at DATETIME,
            -- An artist who turned a hold offer down is not asked again by
            -- the reminder; mirrors backend/db.py.
            offer_declined INTEGER DEFAULT 0,
            -- The rest of the offer/hold set, mirroring backend/db.py.
            -- Added 2026-11-16 with the gig-modal columns above: the modal
            -- reads offer_sent/offer_expires_at to decide whether a slot is
            -- under offer, so without these it could not be driven.
            offer_sent INTEGER DEFAULT 0,
            offer_sent_at DATETIME,
            offer_expires_at DATETIME,
            offer_token TEXT,
            source TEXT DEFAULT 'cancellation',
            position INTEGER DEFAULT 0,
            reminder_sent_at DATETIME,
            -- Why they turned it down, quoted by the venue's artist log.
            decline_reason TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """))
    session.execute(text("""
        CREATE TABLE waitlist_offered (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            gig_id INTEGER NOT NULL,
            artist_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            offer_token TEXT UNIQUE NOT NULL,
            -- Mirrors backend/db.py, where it is NOT NULL; nullable here so
            -- a fixture can insert a row without inventing an expiry.
            offer_expires_at DATETIME,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """))
    session.execute(text("""
        CREATE TABLE artist_reviews (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            -- Nullable, like production: a general (not gig-tied) review is
            -- stored as gig_id IS NULL. Mirrored NOT NULL from db.py until
            -- 2026-11-17, which hid the fact that db.py's own DDL
            -- contradicted the code writing to it.
            gig_id INTEGER,
            venue_id INTEGER NOT NULL,
            artist_id INTEGER NOT NULL,
            reviewer_user_id INTEGER NOT NULL,
            rating INTEGER,
            review_text TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """))
    # Platform settings — _recompute_gig_fees reads from this table.
    # Seeded with the production defaults so tests get realistic math.
    session.execute(text("""
        CREATE TABLE platform_settings (
            setting_key VARCHAR PRIMARY KEY,
            setting_value VARCHAR,
            description TEXT
        )
    """))
    session.execute(text("""
        INSERT INTO platform_settings (setting_key, setting_value) VALUES
            ('platform_fee_percent', '10'),
            ('platform_fee_split', 'split'),
            ('platform_min_fee', '0')
    """))
    # Mirrors backend/db.py. Append-only record of which billing arrangement
    # a venue was on and when — `billing_mode` alone answers "what is it
    # now", and the rule is that the arrangement in force when a gig ENDS
    # governs that gig. Kept in sync by hand.
    # Small exclusion tables the reminder's recipient query joins against.
    # Mirrors backend/db.py; without them the query fails on the schema
    # rather than on the behavior a test is checking.
    for _ddl in (
        "CREATE TABLE venue_artist_bans (id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "venue_id INTEGER NOT NULL, artist_id INTEGER NOT NULL, banned_by INTEGER, "
        "reason TEXT, created_at DATETIME DEFAULT CURRENT_TIMESTAMP)",
        # The pre-booking pair thread. Both message tables feed the unread
        # badge, so the venue's artist log reads both or disagrees with it.
        "CREATE TABLE venue_artist_messages (id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "venue_id INTEGER NOT NULL, artist_id INTEGER NOT NULL, "
        "sender_user_id INTEGER NOT NULL, sender_type TEXT NOT NULL, "
        "sender_name TEXT NOT NULL DEFAULT '', body TEXT NOT NULL, "
        "is_read INTEGER DEFAULT 0, created_at DATETIME DEFAULT CURRENT_TIMESTAMP)",
        "CREATE TABLE gig_artist_declines (id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "gig_id INTEGER NOT NULL, artist_id INTEGER NOT NULL, user_id INTEGER, "
        "source TEXT DEFAULT 'email', created_at DATETIME DEFAULT CURRENT_TIMESTAMP, "
        "UNIQUE(gig_id, artist_id))",
        # `cancelled_by` ("artist" | "venue" | "expired" | NULL) since
        # 2026-12-22: this table records both directions, so the venue's
        # artist log needs to know which one before it prints a sentence.
        "CREATE TABLE gig_cancelled_artists (id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "gig_id INTEGER NOT NULL, artist_id INTEGER NOT NULL, cancelled_by TEXT, "
        "cancelled_at DATETIME DEFAULT CURRENT_TIMESTAMP)",
        # The venue's running record of one artist (2026-12-22).
        "CREATE TABLE venue_artist_notes (id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "venue_id INTEGER NOT NULL, artist_id INTEGER NOT NULL, note_date TEXT, "
        "body TEXT NOT NULL, author_user_id INTEGER, source_key TEXT, "
        "created_at DATETIME DEFAULT CURRENT_TIMESTAMP, updated_at DATETIME)",
        # The constraint behind "Edit re-opens the same note": without it a
        # second press stacks another note under one event, and the route's
        # race handler has nothing to catch. Declared here because the
        # fixture copies COLUMNS out of the real schema and never indexes.
        "CREATE UNIQUE INDEX idx_venue_artist_notes_src ON venue_artist_notes"
        "(venue_id, artist_id, source_key) WHERE source_key IS NOT NULL",
        # Delete on a DERIVED line hides it -- there is no source row it
        # would be safe to remove.
        "CREATE TABLE venue_artist_log_hides (id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "venue_id INTEGER NOT NULL, artist_id INTEGER NOT NULL, "
        "source_key TEXT NOT NULL, author_user_id INTEGER, "
        "created_at DATETIME DEFAULT CURRENT_TIMESTAMP, "
        "UNIQUE (venue_id, artist_id, source_key))",
        # PRO licenses, one row per (venue, PRO). Absent from this fixture
        # until 2026-12-23, so `pro_license.annual_total_cents` raised
        # `no such table` the first time a test reached it -- the same shape
        # as `venue_tax_settings` missing from `_run_prebooking_checks`.
        "CREATE TABLE pro_licenses (id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "venue_id INTEGER NOT NULL, pro_name TEXT NOT NULL, license_number TEXT, "
        "expiration_date TEXT, license_file_path TEXT, annual_fee_cents INTEGER, "
        "expiry_alerts INTEGER DEFAULT 1, "
        "include_in_recovery INTEGER DEFAULT 0, "
        "created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, "
        "updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, "
        "UNIQUE(venue_id, pro_name))",
        # One row per expiry reminder sent, which IS the rate limit -- so a
        # test of the sweep that runs without this table does not merely
        # skip the claim, it raises `no such table` inside a per-venue
        # `except` and reports "nothing was due".
        "CREATE TABLE pro_license_alerts (id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "pro_license_id INTEGER NOT NULL, venue_id INTEGER NOT NULL, "
        "expiration_date TEXT NOT NULL, tier TEXT NOT NULL, "
        "sent_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, "
        "UNIQUE(pro_license_id, expiration_date, tier))",
        # The per-NIGHT notes the log folds in.
        "CREATE TABLE venue_gig_notes (id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "venue_id INTEGER NOT NULL, gig_id INTEGER NOT NULL, artist_id INTEGER NOT NULL, "
        "notes TEXT, updated_at DATETIME DEFAULT CURRENT_TIMESTAMP, "
        "UNIQUE (venue_id, gig_id, artist_id))",
        # 2026-11-20: `/api/gigs/public` sub-selects a vanity slug per
        # venue/artist, so driving that endpoint from a test needs the
        # table. Mirrors production's shape (slug/entity_type/entity_id).
        "CREATE TABLE vanity_urls (slug TEXT PRIMARY KEY, "
        "entity_type TEXT, entity_id INTEGER, "
        "created_at DATETIME, updated_at DATETIME)",
        "CREATE TABLE venue_email_notifications (id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "venue_id INTEGER, notification_key TEXT, enabled INTEGER DEFAULT 1, "
        "time_value INTEGER, time_unit TEXT, waive_frequency INTEGER, "
        "blast_all_enabled INTEGER DEFAULT 0, blast_all_radius INTEGER DEFAULT 20)",
        # Mirrors backend/db.py. Every outbound message, written at the one
        # transport function all send sites pass through.
        "CREATE TABLE email_log (id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "sent_at DATETIME NOT NULL, to_email TEXT, from_email TEXT, subject TEXT, "
        "template_key TEXT, user_id INTEGER, status TEXT NOT NULL DEFAULT 'sent', "
        "error TEXT, transport TEXT)",
        # File is canonical, DB is runtime: _populate_email_templates syncs
        # backend/email_templates.py into this on startup.
        "CREATE TABLE email_templates (id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "template_key VARCHAR, subject TEXT, body TEXT)",
        # 2026-12-26. Absent until a test first reached
        # `connect_health._maybe_email_artist`, which then raised `no such
        # table` -- the FOURTH time this shape has appeared, after
        # `venue_tax_settings`, `pro_licenses` and `tax_1099s`. Columns and
        # nullability match `db.py:1470` plus its `_add_columns` block;
        # the index is left out, as `_real_schema` would not carry one
        # either.
        "CREATE TABLE connect_account_health ("
        "artist_id INTEGER PRIMARY KEY, "
        "stripe_connect_account_id TEXT NOT NULL, "
        "charges_enabled INTEGER, payouts_enabled INTEGER, "
        "details_submitted INTEGER, disabled_reason TEXT, "
        "currently_due_json TEXT, past_due_json TEXT, errors_json TEXT, "
        "requirements_count INTEGER DEFAULT 0, "
        "last_polled_at DATETIME, last_changed_at DATETIME, "
        "artist_emailed_at DATETIME, unhealthy_since DATETIME, "
        "admin_alerted_at DATETIME, auto_suspended_at DATETIME)",
        "CREATE TABLE email_preferences (id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "user_id INTEGER NOT NULL, notification_type VARCHAR NOT NULL, "
        "enabled BOOLEAN DEFAULT 1)",
        "CREATE TABLE gig_reminder_log (id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "gig_id INTEGER NOT NULL, venue_id INTEGER NOT NULL, user_id INTEGER, "
        "audience TEXT, source TEXT DEFAULT 'manual', "
        "recipient_count INTEGER DEFAULT 0, "
        "sent_at DATETIME DEFAULT CURRENT_TIMESTAMP)",
        # 2026-12-24. Absent until a test first reached `send_1099`, which
        # then raised `no such table` -- the same shape as the missing
        # `venue_tax_settings` and `pro_licenses`. Columns and their
        # nullability are copied from `db.py:3849` so
        # `test_a_fresh_database_is_not_laxer.py` stays green; the
        # UNIQUE and the two foreign keys are deliberately NOT here,
        # since `_real_schema` would not have carried them either and a
        # test that needs the constraint builds it itself.
        "CREATE TABLE tax_1099s (id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "venue_id INTEGER NOT NULL, artist_id INTEGER NOT NULL, "
        "tax_year INTEGER NOT NULL, "
        "total_earnings_cents INTEGER NOT NULL DEFAULT 0, "
        "gig_count INTEGER DEFAULT 0, artist_name TEXT, "
        "artist_tin_last4 TEXT, artist_address TEXT, venue_name TEXT, "
        "venue_address TEXT, venue_tin_last4 TEXT, "
        "status TEXT DEFAULT 'generated', sent_at TIMESTAMP, "
        "created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)",
    ):
        session.execute(text(_ddl))

    session.execute(text("""
        CREATE TABLE venue_billing_mode_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            venue_id INTEGER NOT NULL,
            mode TEXT NOT NULL,
            changed_at DATETIME NOT NULL,
            changed_by INTEGER,
            source TEXT
        )
    """))
    session.execute(text("""
        CREATE TABLE venue_payment_reminder_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            gig_id INTEGER NOT NULL UNIQUE,
            venue_id INTEGER,
            mode TEXT,
            sent_at DATETIME NOT NULL
        )
    """))
    session.execute(text("""
        -- 2026-11-15: the venue's standing rate card, one row per
        -- (artist_type, lineup). Only 'Live Band' splits into
        -- Solo/Duo/Trio/Full Band; the other five artist types carry one
        -- fee each with lineup NULL. Read only to prefill a new gig's own
        -- ladder -- see backend/services/gig_pay.py.
        CREATE TABLE venue_default_fees (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            venue_id INTEGER NOT NULL,
            artist_type VARCHAR NOT NULL,
            lineup VARCHAR,
            pay_cents INTEGER NOT NULL,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    """))
    session.execute(text("""
        CREATE TABLE venue_payment_overrides (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            venue_id INTEGER NOT NULL UNIQUE,
            payments_suspended BOOLEAN DEFAULT 0,
            suspended_by INTEGER,
            suspended_at DATETIME,
            fee_pct_override REAL,
            zero_pay_booking_count INTEGER DEFAULT 0,
            last_zero_pay_at DATETIME,
            notes TEXT,
            -- 2026-11-09: how the venue is billed. NULL/'full_service' is
            -- normal; 'self_pay' means it pays its artists directly and owes
            -- only a platform fee. Shares payments_suspended with free trial,
            -- so this column is the only thing telling them apart.
            billing_mode TEXT,
            billing_mode_set_by INTEGER,
            billing_mode_set_at DATETIME
        )
    """))

    # Mirrors backend/db.py:setup_database(). Added 2026-09-29 for the
    # ACH admin-visibility tests. Only the columns those tests touch.
    session.execute(text("""
        CREATE TABLE entity_payment_settings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            entity_type VARCHAR NOT NULL,
            entity_id INTEGER NOT NULL,
            default_payment_method VARCHAR DEFAULT 'stripe',
            stripe_customer_id VARCHAR,
            stripe_payment_method_id VARCHAR,
            stripe_connect_account_id VARCHAR,
            stripe_connect_onboarding_complete BOOLEAN DEFAULT 0,
            ach_pending_setup_intent_id VARCHAR,
            ach_pending_verification_url TEXT,
            ach_pending_bank_last4 VARCHAR,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(entity_type, entity_id)
        )
    """))

    # 2026-12-02: ABSENT until a test first reached
    # `_run_prebooking_checks`, which reads `require_w9` straight after
    # the frequency gate and raised `no such table` -- so the whole
    # pre-booking path was untestable and nobody had noticed. Same class
    # as the `gig_email_log` UNIQUE that had drifted from production
    # (CLAUDE.md): this schema is hand-written for speed, so a table
    # added to `db.py:setup_database()` does not arrive here on its own.
    # One statement per execute() -- sqlite3 takes no more.
    session.execute(text("""
        CREATE TABLE venue_tax_settings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            venue_id INTEGER NOT NULL UNIQUE,
            require_w9 INTEGER DEFAULT 0,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """))

    # Mirrors backend/db.py:setup_database(). Added 2026-09-29 for the
    # frequency/pay override status-filter tests.
    session.execute(text("""
        CREATE TABLE preferred_artists (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            venue_id INTEGER NOT NULL,
            artist_id INTEGER NOT NULL,
            status VARCHAR DEFAULT 'pending',
            frequency_days_override INTEGER,
            pay_dollars_override INTEGER,
            pay_cents_override INTEGER,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            -- The note each side wrote with its ask / its answer. Shown as
            -- context on the venue's running record of the act.
            request_note TEXT,
            decision_note TEXT,
            UNIQUE(venue_id, artist_id)
        )
    """))
    session.commit()


_SCHEMA_TEMPLATE = None


def _raw_sqlite(session):
    """The sqlite3 connection under SQLAlchemy's pooling proxy."""
    raw = session.connection().connection
    return getattr(raw, "driver_connection", raw)


def _save_schema_template(session):
    global _SCHEMA_TEMPLATE
    import sqlite3
    tmpl = sqlite3.connect(":memory:")
    _raw_sqlite(session).backup(tmpl)
    _SCHEMA_TEMPLATE = tmpl


def _clone_schema_into(session):
    """True when the finished schema was copied in; False on the first test."""
    if _SCHEMA_TEMPLATE is None:
        return False
    _SCHEMA_TEMPLATE.backup(_raw_sqlite(session))
    return True


_REAL_SCHEMA = None


def _real_schema():
    """{table: [(column, declaration)]} from the real `setup_database()`.

    Built once per session, against GIGSFILL_DB_PATH -- the temp file set at
    the top of this module, never production. `test_tests_do_not_touch_
    production.py` is what keeps that honest.
    """
    global _REAL_SCHEMA
    if _REAL_SCHEMA is not None:
        return _REAL_SCHEMA
    import sqlite3
    path = Path(os.environ["GIGSFILL_DB_PATH"])
    assert "backend.db" not in path.name or str(path).startswith(
        tempfile.gettempdir()), f"refusing to build a schema at {path}"
    from backend.db import setup_database
    setup_database()                      # idempotent and additive
    con = sqlite3.connect(str(path))
    out = {}
    try:
        tables = [r[0] for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")]
        for t in tables:
            cols = []
            for _, name, ctype, _notnull, dflt, _pk in con.execute(
                    f"PRAGMA table_info({t})"):
                decl = ctype or "TEXT"
                if dflt is not None:
                    decl += f" DEFAULT {dflt}"
                cols.append((name, decl))
            out[t] = cols
    finally:
        con.close()
    _REAL_SCHEMA = out
    return out


_MIRROR_SQL = None


def _mirror_sql(session):
    """The ALTER statements, worked out once and reused."""
    global _MIRROR_SQL
    if _MIRROR_SQL is not None:
        return _MIRROR_SQL
    real = _real_schema()
    stmts = []
    rows = session.execute(text(
        "SELECT name FROM sqlite_master WHERE type='table'")).fetchall()
    for (table,) in rows:
        if table not in real:
            continue
        have = {r[1] for r in session.execute(
            text(f"PRAGMA table_info({table})")).fetchall()}
        for name, decl in real[table]:
            if name not in have:
                stmts.append(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")
    _MIRROR_SQL = stmts
    return _MIRROR_SQL


def _mirror_production_columns(session):
    """Add every production column the hand-written tables above lack.

    2026-11-16. Writing the tables by hand was a deliberate trade, and the
    cost had quietly become the thing that stops a test driving a real
    endpoint. On one day: `create_gig` needed five `recurring_*` columns,
    the gig modal needed 21 `ovr_*`/hold columns on `gigs` and 17 room-spec
    columns on `venues`, `PUT /api/venues` names 55 columns in one UPDATE,
    and `POST /api/venues` wanted `display_order`, `created_at` and
    `calendar_feed_rev`. Each was found the same way -- write the test,
    watch it fail on `no such column`, add one line, repeat. The measured
    gap across the 27 fixture tables was **103 columns**, including
    `gigs.last_cancelled_artist_id`, which CLAUDE.md names as a
    cancellation invariant and no test could reach.

    So the gap closes itself now. Additive only: new tables are NOT created
    (a test that wants one still says so, and an endpoint reaching an
    unexpected table should still fail loudly), existing declarations are
    untouched, and columns are appended -- so a positional
    `INSERT INTO x VALUES (...)` keeps working. NOT NULL is deliberately
    dropped: SQLite cannot add a NOT NULL column without a default, and a
    fixture row is not production data.
    """
    stmts = _mirror_sql(session)
    if not stmts:
        return
    raw = session.connection().connection
    try:
        raw.executescript(";\n".join(stmts) + ";")
    except Exception:
        # One declaration SQLite will not take as an ADD COLUMN (a
        # generated column, say) must not cost the other hundred. Fall
        # back to one at a time and skip only what fails.
        session.rollback()
        for stmt in stmts:
            try:
                session.execute(text(stmt))
            except Exception:
                session.rollback()


_REAL_DDL = None


def _real_ddl():
    """{table: 'CREATE TABLE ...'} exactly as production declares it.

    `_real_schema()` is column-level (PRAGMA table_info), which loses every
    table constraint -- FOREIGN KEY above all. A fixture table without its
    FK cannot reproduce an FK bug, and a test written against one passes
    before the fix as happily as after it.
    """
    global _REAL_DDL
    if _REAL_DDL is not None:
        return _REAL_DDL
    import sqlite3
    _real_schema()                       # builds the schema at GIGSFILL_DB_PATH
    con = sqlite3.connect(os.environ["GIGSFILL_DB_PATH"])
    try:
        _REAL_DDL = {r[0]: r[1] for r in con.execute(
            "SELECT name, sql FROM sqlite_master WHERE type='table'") if r[1]}
    finally:
        con.close()
    return _REAL_DDL


def code_only(src: str) -> str:
    """`src` with every comment and docstring removed.

    For the assertions of the form `"<thing>" not in source`, which are
    about CODE and keep catching PROSE. CLAUDE.md records this trap biting
    twice; by 2026-12-01 it had bitten four times, the last two being a
    docstring that names the surface a gate must agree with
    (`test_band_splits.py`, "stripe") and a comment explaining why there is
    no inverted-section pass (`test_showcases.py`, "{{^"). Writing the
    comment is the correct thing to do, so the test is what has to change.

    Works on Python source. Comments go through `tokenize`, docstrings
    through `ast`.
    """
    import ast
    import io
    import tokenize
    kept = [t for t in tokenize.generate_tokens(io.StringIO(src).readline)
            if t.type != tokenize.COMMENT]
    out = tokenize.untokenize(kept)
    docs = set()
    for node in ast.walk(ast.parse(out)):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef,
                             ast.ClassDef)):
            doc = ast.get_docstring(node, clean=False)
            if doc is not None:
                docs.add(doc)
    for doc in docs:
        out = out.replace(doc, "")
    return out


def create_real_table(session, *tables, constraints=False):
    """Create one of production's tables in a fixture DB, from its REAL DDL.

    2026-11-16. `_mirror_production_columns` deliberately refuses to create
    tables it wasn't asked for, so that an endpoint wandering into an
    unexpected table still fails loudly. That rule stands. This is the
    other half of it: a test that genuinely needs a table says so by name,
    and gets production's own column list instead of a hand-copied CREATE
    that can drift from it.

    Hand-copying is what the suite did before -- `test_venue_handover.py`
    spells out `venue_tax_settings` twice -- and a fixture table that has
    quietly diverged from production is worse than a missing one: the test
    passes against a schema that doesn't exist anywhere.

    Primary keys and NOT NULL are dropped for the same reason they are in
    the column mirror: a fixture row is not production data, and a test
    that wants a constraint should assert on it rather than inherit it.

    `constraints=True` is the exception, for a test whose subject IS a
    constraint. It runs production's own CREATE TABLE verbatim, so the
    FOREIGN KEY clauses come with it -- and the fixture runs
    `PRAGMA foreign_keys=ON`, so they are enforced. Pass it only when the
    constraint is what the test is about, and create the parent tables in
    the same call: a child whose parent is missing cannot be inserted into
    at all.
    """
    real = _real_schema()
    ddl = _real_ddl() if constraints else {}
    for table in tables:
        assert table in real, f"{table} is not a production table"
        have = session.execute(text(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=:t"),
            {"t": table}).first()
        if have:
            continue
        if constraints:
            assert table in ddl, f"{table} has no recorded CREATE statement"
            session.execute(text(ddl[table]))
        else:
            cols = ", ".join(f"{n} {d}" for n, d in real[table])
            session.execute(text(f"CREATE TABLE {table} ({cols})"))
    session.commit()


# ─── Seed data fixtures ────────────────────────────────────────

@pytest.fixture
def seed_users(db):
    """Create 3 test users: artist_owner, venue_owner, dual_owner (owns both)."""
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password)
        VALUES
            (1, 'Alice', 'Artist', 'alice@test.com', 'hash1'),
            (2, 'Bob', 'Venue', 'bob@test.com', 'hash2'),
            (3, 'Charlie', 'Both', 'charlie@test.com', 'hash3')
    """))
    db.commit()
    return {"artist_user": 1, "venue_user": 2, "dual_user": 3}


@pytest.fixture
def seed_entities(db, seed_users):
    """Create artist and venue entities."""
    db.execute(text("""
        INSERT INTO artists (id, user_id, name, city, state)
        VALUES
            (10, 1, 'Alice Band', 'Nashville', 'TN'),
            (11, 3, 'Charlie Solo', 'Austin', 'TX')
    """))
    db.execute(text("""
        INSERT INTO venues (id, user_id, venue_name, city, state)
        VALUES
            (20, 2, 'Bobs Bar', 'Nashville', 'TN'),
            (21, 3, 'Charlies Club', 'Austin', 'TX')
    """))
    db.commit()
    return {
        "artist_alice": 10, "artist_charlie": 11,
        "venue_bob": 20, "venue_charlie": 21,
    }


@pytest.fixture
def seed_booked_gig(db, seed_entities):
    """Create a booked single-artist gig with transaction and contract."""
    gig_date = (date.today() + timedelta(days=7)).isoformat()
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, artist_id, date, start_time, end_time, pay, status)
        VALUES (100, 20, 10, :d, '20:00', '23:00', 200.00, 'booked')
    """), {"d": gig_date})
    db.execute(text("""
        INSERT INTO transactions (id, gig_id, from_user_id, to_user_id, artist_id,
            amount_cents, venue_charge_cents, artist_payout_cents, commission_cents, status)
        VALUES (1000, 100, 2, 1, 10, 20000, 21000, 18000, 2000, 'pending')
    """))
    db.execute(text("""
        INSERT INTO gig_contracts (id, gig_id, venue_contract_id, venue_id, artist_id, contract_type, status)
        VALUES (500, 100, 1, 20, 10, 'standard', 'countersigned')
    """))
    db.execute(text("""
        INSERT INTO notifications (id, user_id, notification_type, title, message, gig_id, venue_id, artist_id)
        VALUES
            (2000, 1, 'gig_booked', 'Gig Booked', 'You booked a gig', 100, 20, 10),
            (2001, 2, 'gig_booked', 'Gig Booked', 'Artist booked your gig', 100, 20, 10),
            (2002, 1, 'contract_signed', 'Contract Signed', 'Contract signed', 100, 20, 10),
            (2003, 2, 'contract_countersigned', 'Countersigned', 'Countersigned', 100, 20, 10)
    """))
    db.execute(text("""
        INSERT INTO payment_cancellations (id, transaction_id, gig_id, cancelled_by_user_id, cancellation_reason)
        VALUES (3000, 1000, 100, 2, 'test cancellation')
    """))
    db.commit()
    return {"gig_id": 100, "venue_id": 20, "artist_id": 10}


@pytest.fixture
def seed_multi_slot_gig(db, seed_entities):
    """Create a multi-slot gig with 2 booked slots by different artists."""
    gig_date = (date.today() + timedelta(days=14)).isoformat()
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, date, start_time, end_time, pay, status, is_multi_slot)
        VALUES (200, 20, :d, '18:00', '23:00', 0, 'booked', 1)
    """), {"d": gig_date})
    db.execute(text("""
        INSERT INTO gig_slots (id, gig_id, slot_number, start_time, end_time, pay, status, artist_id)
        VALUES
            (300, 200, 1, '18:00', '20:00', 150.00, 'booked', 10),
            (301, 200, 2, '20:30', '23:00', 200.00, 'booked', 11)
    """))
    db.execute(text("""
        INSERT INTO transactions (id, gig_id, from_user_id, to_user_id, artist_id,
            amount_cents, venue_charge_cents, artist_payout_cents, commission_cents, status)
        VALUES
            (1100, 200, 2, 1, 10, 15000, 15750, 13500, 1500, 'pending'),
            (1101, 200, 2, 3, 11, 20000, 21000, 18000, 2000, 'pending')
    """))
    db.execute(text("""
        INSERT INTO gig_contracts (id, gig_id, venue_contract_id, venue_id, artist_id, contract_type, status)
        VALUES
            (510, 200, 1, 20, 10, 'standard', 'countersigned'),
            (511, 200, 1, 20, 11, 'standard', 'countersigned')
    """))
    db.execute(text("""
        INSERT INTO notifications (id, user_id, notification_type, title, message, gig_id, venue_id, artist_id)
        VALUES
            (2100, 1, 'gig_booked', 'Slot Booked', 'Slot 1 booked', 200, 20, 10),
            (2101, 3, 'gig_booked', 'Slot Booked', 'Slot 2 booked', 200, 20, 11),
            (2102, 1, 'contract_signed', 'Signed', 'Contract signed', 200, 20, 10)
    """))
    db.commit()
    return {
        "gig_id": 200, "venue_id": 20,
        "slot1_id": 300, "slot2_id": 301,
        "artist_alice": 10, "artist_charlie": 11,
    }


@pytest.fixture
def seed_same_user_gig(db, seed_entities):
    """Create a booked gig where the same user owns both artist and venue."""
    gig_date = (date.today() + timedelta(days=10)).isoformat()
    db.execute(text("""
        INSERT INTO gigs (id, venue_id, artist_id, date, start_time, end_time, pay, status)
        VALUES (300, 21, 11, :d, '21:00', '23:30', 300.00, 'booked')
    """), {"d": gig_date})
    db.commit()
    return {"gig_id": 300, "venue_id": 21, "artist_id": 11, "user_id": 3}

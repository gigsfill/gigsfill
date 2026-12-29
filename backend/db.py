"""
GigsFill Database Configuration and Setup
==========================================
This module handles all database configuration, table creation, and initial data population.
If no database exists, it will be created automatically with all required tables.
"""

import sqlite3
import os
from pathlib import Path
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

# Database path / URL
# Set DATABASE_URL env var to switch to PostgreSQL:
#   export DATABASE_URL="postgresql://user:password@host:5432/gigsfill"
#
# GIGSFILL_DB_PATH overrides which SQLite file this process uses. Production
# never sets it, so the default below is unchanged there.
#
# Why it exists (2026-11-06): `backend/main.py` calls `ensure_database()` at
# MODULE level, so merely importing it runs `setup_database()` and upserts all
# 65 rows of `email_templates`. Three test modules import `backend.main`, so
# every `pytest` run was doing that against this live file — the in-memory
# engine in tests/conftest.py covers the fixtures but not an import side
# effect. Discovered because a template edit showed up in the production DB
# with `updated_at` inside the test run, before any restart.
#
# The damage was quiet rather than catastrophic (`setup_database()` is
# additive) with one real bite: the template upsert is ON CONFLICT DO UPDATE,
# so any admin-UI template edit not yet auto-exported back to
# `email_templates.py` was reverted by anyone running the tests.
#
# `tests/conftest.py` sets this before any backend module is imported, and
# `tests/test_tests_do_not_touch_production.py` fails loudly if that wiring
# ever breaks — the point is that a regression here is noisy, not silent.
_DB_PATH_OVERRIDE = os.environ.get("GIGSFILL_DB_PATH", "").strip()
DB_PATH = (Path(_DB_PATH_OVERRIDE) if _DB_PATH_OVERRIDE
           else Path(__file__).parent.parent / "backend.db")
DATABASE_URL = os.environ.get("DATABASE_URL") or f"sqlite:///{DB_PATH}"

# Normalize DigitalOcean / Heroku postgres:// -> postgresql://
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql://", 1)

# SQLAlchemy setup
from sqlalchemy import event

# ── Database engine — supports both SQLite (dev/legacy) and PostgreSQL (prod) ──
_IS_POSTGRES = DATABASE_URL.startswith("postgresql")

if _IS_POSTGRES:
    # PostgreSQL: use connection pooling
    engine = create_engine(
        DATABASE_URL,
        pool_size=10,          # maintain up to 10 persistent connections
        max_overflow=20,       # allow 20 extra connections under burst load
        pool_timeout=30,       # wait up to 30s for a connection before error
        pool_pre_ping=True,    # verify connections are alive before using
        pool_recycle=1800,     # recycle connections every 30 min
    )
    import logging as _lg
    _lg.getLogger("gigsfill.db").info("✅ Database: PostgreSQL with connection pooling")

    # Audit fix (May 2026 part 10c): translate SQLite-flavored SQL on the
    # fly for every text() query the ORM issues. The _sqlite_to_pg function
    # is defined below this engine-creation block; we attach the listener
    # lazily after class definition (see _attach_pg_translation_listener
    # at the end of this module).
else:
    # SQLite: single-writer with WAL mode for concurrent reads
    engine = create_engine(
        DATABASE_URL,
        connect_args={"check_same_thread": False},
        pool_size=5,
        max_overflow=10,
    )

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragmas(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=10000")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.execute("PRAGMA cache_size=-16000")
        cursor.execute("PRAGMA wal_autocheckpoint=500")
        cursor.execute("PRAGMA temp_store=MEMORY")
        cursor.execute("PRAGMA mmap_size=134217728")
        cursor.close()

    import logging as _lg
    _lg.getLogger("gigsfill.db").info("✅ Database: SQLite with WAL mode")

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

def get_db():
    """FastAPI dependency for database sessions"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

def get_db_connection():
    """
    Get a raw database connection compatible with both SQLite and PostgreSQL.
    
    Returns a connection whose cursor uses dict-style rows (sqlite3.Row equivalent).
    Uses ? placeholders for SQLite, %s for PostgreSQL — handled transparently.
    All callers can use the same API: conn.execute(), conn.commit(), conn.close()
    """
    if _IS_POSTGRES:
        import psycopg2
        import psycopg2.extras
        # Parse postgresql:// URL
        conn = psycopg2.connect(DATABASE_URL, cursor_factory=psycopg2.extras.RealDictCursor)
        conn.autocommit = False
        # Wrap to translate ? -> %s so existing callers need no changes
        return _PgCompatConn(conn)
    else:
        conn = sqlite3.connect(str(DB_PATH))
        conn.row_factory = sqlite3.Row
        # Audit fix (Jul 2026 full-site audit): SQLite requires
        # PRAGMA foreign_keys=ON per-connection. Was only set on the
        # SQLAlchemy engine event, so raw callers (main.py:484,632,658,
        # messages.py:29, and this helper's own users) skipped FK
        # enforcement — that's how the venue=3/user=6 orphans got in.
        try:
            conn.execute("PRAGMA foreign_keys=ON")
        except Exception:
            pass
        return conn


def _sqlite_to_pg(sql: str) -> str:
    """Translate SQLite-flavored SQL to PostgreSQL.

    Audit fix (May 2026 part 10c): the codebase has ~190 SQLite-specific
    patterns spread across raw `conn.execute(...)` calls AND SQLAlchemy
    `db.execute(text(...))` calls. Rather than rewriting each one (high
    risk of breaking SQLite + huge surface area), we translate at the
    boundary. This function is called from BOTH:
      - _PgCompatConn._translate() — covers raw-conn callers
      - sqlalchemy.event.listen 'before_cursor_execute' — covers ORM text() callers

    Pattern coverage (best-effort, not 100% — see the doc string at the
    bottom of this file for what's NOT translated):
      * `?` placeholders → `%s`
      * `INSERT OR IGNORE INTO` → `INSERT INTO ... ON CONFLICT DO NOTHING`
      * `INSERT OR REPLACE INTO` → flagged (caller must use ON CONFLICT DO UPDATE)
      * `datetime('now', '-N days|hours|minutes|seconds')` → `(CURRENT_TIMESTAMP - INTERVAL 'N <unit>')`
      * `datetime('now', '+N days|hours|...')` → `(CURRENT_TIMESTAMP + INTERVAL '...')`
      * `datetime('now')` → `CURRENT_TIMESTAMP`
      * `date('now')` → `CURRENT_DATE`
      * `date('now', '+N days')` → `(CURRENT_DATE + INTERVAL 'N days')`
      * `julianday(a) - julianday(b)` → `EXTRACT(EPOCH FROM (a::timestamp - b::timestamp))/86400.0`
      * `last_insert_rowid()` → `lastval()`
      * `strftime('%Y', x)` → `to_char(x::timestamp, 'YYYY')`
      * `strftime('%Y-%m', x)` → `to_char(x::timestamp, 'YYYY-MM')`
      * `strftime('%Y-%m-%d', x)` → `to_char(x::timestamp, 'YYYY-MM-DD')`
      * `INTEGER PRIMARY KEY AUTOINCREMENT` → `SERIAL PRIMARY KEY`

    Patterns NOT translated (run a manual audit if migrating):
      * `INSERT OR REPLACE` (requires column-list awareness)
      * Complex `strftime` formats outside the ones above
      * `PRAGMA` statements (no-ops on PG; setup code already branches)
      * SQLite-specific `||` string-concat patterns work natively on PG — no-op
      * `JSON_*` functions (not used in this codebase)
    """
    if not sql:
        return sql
    import re as _re
    s = sql
    # Placeholder translation
    s = s.replace("?", "%s")
    # INTEGER PRIMARY KEY AUTOINCREMENT (mainly in CREATE TABLE)
    s = _re.sub(
        r'\bINTEGER\s+PRIMARY\s+KEY\s+AUTOINCREMENT\b',
        'SERIAL PRIMARY KEY', s, flags=_re.IGNORECASE
    )
    # INSERT OR IGNORE → INSERT ... ON CONFLICT DO NOTHING (append at end before any RETURNING)
    if _re.search(r'\bINSERT\s+OR\s+IGNORE\b', s, _re.IGNORECASE):
        s = _re.sub(r'\bINSERT\s+OR\s+IGNORE\b', 'INSERT', s, flags=_re.IGNORECASE)
        # Append ON CONFLICT DO NOTHING before the terminator (handles trailing ; or RETURNING)
        if not _re.search(r'\bON\s+CONFLICT\b', s, _re.IGNORECASE):
            # Insert before optional trailing semicolon
            s = s.rstrip(' ;\n\r\t')
            s = s + " ON CONFLICT DO NOTHING"
    # INSERT OR REPLACE: too complex to autotranslate (needs column list).
    # Log a warning so admin can find the call site during migration.
    if _re.search(r'\bINSERT\s+OR\s+REPLACE\b', s, _re.IGNORECASE):
        # Strip the SQLite-only keyword so PG at least parses; the semantic
        # is wrong (will fail on conflict) but the error will be loud.
        s = _re.sub(r'\bINSERT\s+OR\s+REPLACE\b', 'INSERT', s, flags=_re.IGNORECASE)
        import logging as _l
        _l.getLogger('gigsfill.db').warning(
            "SQL contains INSERT OR REPLACE which needs manual ON CONFLICT DO UPDATE for PG: %s",
            sql[:200]
        )
    # date/datetime arithmetic
    # datetime('now', '-N <unit>') / datetime('now', '+N <unit>')
    def _dt_interval(m):
        sign, n, unit = m.group(1), m.group(2), m.group(3).lower()
        # Normalize unit
        unit_map = {'day': 'days', 'days': 'days', 'hour': 'hours', 'hours': 'hours',
                    'minute': 'minutes', 'minutes': 'minutes',
                    'second': 'seconds', 'seconds': 'seconds',
                    'month': 'months', 'months': 'months', 'year': 'years', 'years': 'years'}
        unit = unit_map.get(unit, unit)
        return f"(CURRENT_TIMESTAMP {sign} INTERVAL '{n} {unit}')"
    s = _re.sub(
        r"datetime\(\s*'now'\s*,\s*'\s*([+-])\s*(\d+)\s+(\w+)\s*'\s*\)",
        _dt_interval, s, flags=_re.IGNORECASE
    )
    s = _re.sub(
        r"date\(\s*'now'\s*,\s*'\s*([+-])\s*(\d+)\s+(\w+)\s*'\s*\)",
        lambda m: f"(CURRENT_DATE {m.group(1)} INTERVAL '{m.group(2)} {m.group(3)}')",
        s, flags=_re.IGNORECASE
    )
    s = _re.sub(r"datetime\(\s*'now'\s*\)", 'CURRENT_TIMESTAMP', s, flags=_re.IGNORECASE)
    s = _re.sub(r"date\(\s*'now'\s*\)", 'CURRENT_DATE', s, flags=_re.IGNORECASE)
    # julianday subtraction. Special-case 'now' since the inner-arg rewrite
    # needs to apply before the subtraction pattern matches.
    s = _re.sub(
        r"julianday\(\s*'now'\s*\)",
        "julianday(CURRENT_TIMESTAMP)", s, flags=_re.IGNORECASE
    )
    s = _re.sub(
        r"julianday\(([^)]+)\)\s*-\s*julianday\(([^)]+)\)",
        r"EXTRACT(EPOCH FROM ((\1)::timestamp - (\2)::timestamp))/86400.0",
        s, flags=_re.IGNORECASE
    )
    # last_insert_rowid()
    s = _re.sub(r'\blast_insert_rowid\(\s*\)', 'lastval()', s, flags=_re.IGNORECASE)
    # strftime('%Y', x), strftime('%Y-%m', x), strftime('%Y-%m-%d', x),
    # strftime('%Y-%m-%d %H:%M', x)
    # 2026-08-08 audit fix (finding #14): the minute-bucket format is
    # used by my_digest_history / _preview / _resend to group sends by
    # minute. Without this rule the query passed through untranslated
    # to Postgres and every request against those endpoints 500'd
    # (Postgres has no strftime function).
    s = _re.sub(
        r"strftime\(\s*'%Y-%m-%d %H:%M'\s*,\s*([^)]+)\)",
        r"to_char((\1)::timestamp, 'YYYY-MM-DD HH24:MI')", s, flags=_re.IGNORECASE
    )
    s = _re.sub(
        r"strftime\(\s*'%Y'\s*,\s*([^)]+)\)",
        r"to_char((\1)::timestamp, 'YYYY')", s, flags=_re.IGNORECASE
    )
    s = _re.sub(
        r"strftime\(\s*'%Y-%m'\s*,\s*([^)]+)\)",
        r"to_char((\1)::timestamp, 'YYYY-MM')", s, flags=_re.IGNORECASE
    )
    s = _re.sub(
        r"strftime\(\s*'%Y-%m-%d'\s*,\s*([^)]+)\)",
        r"to_char((\1)::timestamp, 'YYYY-MM-DD')", s, flags=_re.IGNORECASE
    )
    # Hold-audit Y3 gaps (Jul 1 2026):
    #   date('now', 'localtime') / time('now', 'localtime')
    #   date(col, '+N unit')     / time(col, '+N unit')
    # These forms show up in scheduler.py (gig-start cleanup) and
    # open_gig_digest.py (queue pruning). SQLite treats 'localtime' as
    # "apply the server's TZ offset"; Postgres has no equivalent single-
    # arg form. Rewriting to CURRENT_DATE / CURRENT_TIMESTAMP loses the
    # localtime nuance, but every caller of these forms already applies
    # the venue's tz upstream anyway (venue-local `today` string).
    s = _re.sub(
        r"date\(\s*'now'\s*,\s*'\s*localtime\s*'\s*\)",
        'CURRENT_DATE', s, flags=_re.IGNORECASE
    )
    s = _re.sub(
        r"time\(\s*'now'\s*,\s*'\s*localtime\s*'\s*\)",
        "to_char(CURRENT_TIMESTAMP, 'HH24:MI:SS')", s, flags=_re.IGNORECASE
    )
    # time(col, '+N unit') / date(col, '+N unit') where col is not 'now'
    s = _re.sub(
        r"time\(\s*([a-zA-Z_][a-zA-Z_0-9\.]*)\s*,\s*'\s*([+-])\s*(\d+)\s+(\w+)\s*'\s*\)",
        lambda m: f"to_char((({m.group(1)})::timestamp {m.group(2)} INTERVAL '{m.group(3)} {m.group(4)}'), 'HH24:MI:SS')",
        s, flags=_re.IGNORECASE
    )
    s = _re.sub(
        r"date\(\s*([a-zA-Z_][a-zA-Z_0-9\.]*)\s*,\s*'\s*([+-])\s*(\d+)\s+(\w+)\s*'\s*\)",
        lambda m: f"((({m.group(1)})::date {m.group(2)} INTERVAL '{m.group(3)} {m.group(4)}'))",
        s, flags=_re.IGNORECASE
    )
    # GROUP_CONCAT → STRING_AGG (Jul 1 2026 audit R3)
    s = _re.sub(
        r"\bGROUP_CONCAT\(\s*([^,)]+)\s*,\s*'([^']*)'\s*\)",
        r"STRING_AGG((\1)::text, '\2')", s, flags=_re.IGNORECASE
    )
    s = _re.sub(
        r"\bGROUP_CONCAT\(\s*([^,)]+?)\s*\)",
        r"STRING_AGG((\1)::text, ',')", s, flags=_re.IGNORECASE
    )
    # INSTR(a, b) → POSITION(b IN a). Note argument order flip. (Audit R5)
    s = _re.sub(
        r"\bINSTR\(\s*([^,)]+?)\s*,\s*([^)]+?)\s*\)",
        r"POSITION((\2) IN (\1))", s, flags=_re.IGNORECASE
    )
    return s


class _PgCompatConn:
    """
    Thin wrapper around psycopg2 connection that translates sqlite3-style ?
    placeholders to PostgreSQL %s — lets all existing raw-SQL callers work
    unchanged when we switch DATABASE_URL to postgresql://.
    """
    def __init__(self, conn):
        self._conn = conn
        self.row_factory = None  # accepted but ignored (psycopg2 uses RealDictCursor)

    @staticmethod
    def _translate(sql):
        """Translate SQLite → PG using the central rewriter."""
        return _sqlite_to_pg(sql)

    def execute(self, sql, params=None):
        cur = self._conn.cursor()
        cur.execute(self._translate(sql), params or ())
        return cur

    def cursor(self):
        return _PgCompatCursor(self._conn.cursor())

    def commit(self):
        self._conn.commit()

    def rollback(self):
        self._conn.rollback()

    def close(self):
        self._conn.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if exc_type:
            self.rollback()
        else:
            self.commit()
        self.close()


class _PgCompatCursor:
    """Wraps psycopg2 cursor to translate SQLite SQL → PostgreSQL."""
    def __init__(self, cur):
        self._cur = cur

    def execute(self, sql, params=None):
        self._cur.execute(_sqlite_to_pg(sql), params or ())
        return self

    def executemany(self, sql, seq):
        self._cur.executemany(_sqlite_to_pg(sql), seq)

    def fetchone(self):
        return self._cur.fetchone()

    def fetchall(self):
        return self._cur.fetchall()

    @property
    def rowcount(self):
        return self._cur.rowcount

    @property
    def lastrowid(self):
        return self._cur.lastrowid

    def close(self):
        self._cur.close()

    def __iter__(self):
        return iter(self._cur)

def _setup_conn():
    """Return a raw connection for schema setup — routes to SQLite or PostgreSQL.

    2026-08-08 audit fix (finding #8): the previous Postgres branch
    returned a raw psycopg2 connection with NO _sqlite_to_pg translation,
    so setup_database()'s 27+ `CREATE TABLE ... INTEGER PRIMARY KEY
    AUTOINCREMENT` DDLs and `?`-placeholder INSERTs raised syntax errors
    on the first CREATE and the service failed to boot. Wrap the Postgres
    connection in the same _PgCompatConn that get_db_connection() uses so
    every cursor.execute() gets translated (AUTOINCREMENT → SERIAL, ? → %s,
    datetime('now') → CURRENT_TIMESTAMP, etc). The dead _setup_placeholder
    helper below can go now — the wrapper handles this automatically.
    """
    if _IS_POSTGRES:
        import psycopg2
        conn = psycopg2.connect(DATABASE_URL)
        conn.autocommit = False
        return _PgCompatConn(conn)
    else:
        # Jul 2026 full-site audit: enable FK enforcement per-connection.
        conn = sqlite3.connect(str(DB_PATH))
        try:
            conn.execute("PRAGMA foreign_keys=ON")
        except Exception:
            pass
        return conn


def _setup_placeholder(sql):
    """Translate SQLite SQL → PostgreSQL for setup-time DDL/DML."""
    if _IS_POSTGRES:
        return _sqlite_to_pg(sql).replace(
            "INTEGER PRIMARY KEY", "SERIAL PRIMARY KEY"
        )
    return sql


def setup_database():
    """
    Create all database tables and populate initial data.
    Safe to run multiple times - uses CREATE TABLE IF NOT EXISTS.
    Works with both SQLite and PostgreSQL.
    """
    db_path = str(DB_PATH)
    conn = _setup_conn()
    cursor = conn.cursor()
    
    # ==========================================
    # USERS
    # ==========================================
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email VARCHAR NOT NULL UNIQUE,
            password VARCHAR NOT NULL,
            first_name VARCHAR,
            last_name VARCHAR,
            phone VARCHAR,
            is_admin INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    # Audit fix (May 2026 part 6): declare columns here so Postgres deploys
    # have them at startup. Previously these were added lazily via SQLite-only
    # PRAGMA paths inside auth.py / me.py which silently no-op on Postgres,
    # so email-change, verify-email, signup-collision throttle, and
    # delete-preview all 500'd on PG.
    _add_columns(cursor, "users", [
        "email_verified INTEGER DEFAULT 0",
        "signup_collision_last_at TIMESTAMP",
        # iCal calendar feed token — random UUID. Surfaced via
        # /api/calendar/{token}.ics so users can subscribe in Google
        # Calendar / Apple Calendar / Outlook without needing auth on
        # every fetch (the token IS the auth).
        "calendar_token TEXT",
        # SMS opt-in. Users with a phone + carrier can elect to receive
        # urgent (1-week, 36-hour, cancellation) notifications via SMS
        # in addition to email. Sent via the carrier's email-to-SMS
        # gateway — no Twilio account required.
        "sms_notifications_enabled INTEGER DEFAULT 0",
        # 2026-11-18 audit: the carrier itself was declared NOWHERE. It was
        # created lazily by `routes/me.py` (on the SMS-preferences read) and
        # by `routes/emails.py` (on save), so it existed on this database
        # only because somebody had once opened that screen. But
        # `email_service.py` reads `SELECT phone, sms_carrier FROM users` on
        # EVERY notification email, so on a fresh install every single send
        # logged an SMS dispatch error -- caught, so the email still went --
        # and SMS could not work at all until someone happened to visit the
        # preferences page. Declared here, where the schema lives, so no
        # reader depends on a lazy ALTER having run first.
        "sms_carrier VARCHAR",
    ])

    # ==========================================
    # ARTISTS
    # ==========================================
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS artists (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            -- Nullable so tombstoned rows can release ownership when the
            -- owner deletes their account (see entity_delete.py:392, and
            -- the 2026-07-26 fix for the FK-blocked delete_account bug).
            user_id INTEGER,
            name VARCHAR,
            city VARCHAR,
            state VARCHAR,
            latitude FLOAT,
            longitude FLOAT,
            bio TEXT,
            artist_type VARCHAR,
            band_formats VARCHAR,
            styles VARCHAR,
            booking_contact VARCHAR,
            spotify_url TEXT,
            instagram_url TEXT,
            facebook_url TEXT,
            youtube_url TEXT,
            twitter_url TEXT,
            tiktok_url TEXT,
            website_url TEXT,
            display_order INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id)
        )
    """)
    _add_columns(cursor, "artists", [
        # How far this act will travel, as set on its own calendar
        # (2026-12-03). NULL means "never chosen" and reads as the
        # 20-mile default; the column exists so the choice follows the
        # ACT rather than the browser -- the owner: *"make it stick to
        # that artist, if i'm logged in and set it to 100, always
        # default that setting to 100."*
        "calendar_radius_miles INTEGER",
        "latitude FLOAT",
        "longitude FLOAT",
        "spotify_url TEXT",
        "instagram_url TEXT",
        "facebook_url TEXT",
        "youtube_url TEXT",
        "twitter_url TEXT",
        "tiktok_url TEXT",
        "website_url TEXT",
        # 2026-09-14: per-artist opt-in to surface the private website
        # link in the hero area of the public profile. Off by default so
        # existing artists don't leak a link they didn't explicitly
        # choose to publish.
        "website_public INTEGER DEFAULT 0",
        "display_order INTEGER DEFAULT 0",
        "styles VARCHAR",
        # 2026-11-19: whose songs they play -- "Originals,Covers,Tribute",
        # comma-separated like `styles`. A separate axis from genre on
        # purpose; see services/gig_pay.REPERTOIRE_OPTIONS for why it is
        # not a style. `tribute_to` is the companion free text, meaningful
        # only when repertoire contains "Tribute" -- a venue cannot book
        # "a tribute act", only a tribute to somebody.
        "repertoire VARCHAR",
        "tribute_to VARCHAR",
        "avg_rating REAL DEFAULT NULL",
        "review_count INTEGER DEFAULT 0",
        # Jul 1 2026: gates MC-type artists (Open Mic MC / Karaoke MC)
        # against slots that require the artist to bring PA/mic/speakers.
        # Extended to any type — venue can require equipment for a Live
        # Band slot too — but the UI only exposes the checkbox on MC types.
        "has_own_equipment BOOLEAN DEFAULT FALSE",
        # Comma-separated list of brand keys in the order the user wants them
        # displayed on the public profile's Social Media tab. NULL means use
        # the natural fallback order from artist-profile.html. Example:
        # "instagram,spotify,website,facebook,youtube,twitter,tiktok"
        "social_order TEXT",
        # Jul 2026: soft-delete tombstone marker. When an artist is deleted,
        # instead of hard-deleting the row and orphaning every gig/txn/review
        # that referenced it, we set `deleted_at`, prefix the name with
        # "[Deleted]", and wipe owner-private data (uploads, W-9, payment
        # methods, entity_users). Historical joins keep resolving — a venue
        # browsing their payment history still sees "played [Deleted] Fridays
        # Past" rather than a NULL row. Active-listing queries filter
        # `deleted_at IS NULL` so tombstones don't show up in discovery.
        "deleted_at TIMESTAMP DEFAULT NULL",
        # 2026-10-01: which of the artist's own pictures fills the profile
    # hero. Previously the page just took the first picture, which for one
    # band meant a dark backstage shot while their best photo sat further
    # down the gallery. NULL = fall back to first picture, then profile pic.
    "hero_media_id INTEGER",
    # 2026-10-01: focal point for the hero image, as percentages. The hero
    # is a wide band and uploads are usually 4:3 or 3:2, so `cover` crops
    # top and bottom -- which is how heads get cut off. These let the artist
    # say which part must stay visible. NULL = 50/50 (center).
    "hero_focal_x REAL",
    "hero_focal_y REAL",
    # 2026-10-01: hero zoom as a multiplier (1.0 = exactly "cover"). Lets
    # the user push in past the default crop. Applied as a transform on the
    # hero background, with the focal point as the transform origin so
    # zooming keeps the chosen subject centered rather than drifting.
    "hero_zoom REAL",
    # 2026-10-01: how tall the hero band is, stored as width/height. The
    # default 64/21 (~3.05) is a wide letterbox; lower is taller. NULL uses
    # the default. Stored as a ratio rather than pixels so it holds its
    # proportions across viewport widths.
    "hero_ratio REAL",
    # 2026-10-01: lay the logo over the background image. A wordmark on a
    # stage photo is the standard EPK header, and it lets one image carry
    # both identity and atmosphere. Opacity is stored separately so a busy
    # photo can take a softer mark.
    "hero_logo_overlay INTEGER",
    "hero_logo_opacity REAL",
    # 2026-10-01: overlay logo size, as a fraction of the hero width. A
    # wide wordmark and a square badge need very different sizes to read
    # well over the same photo.
    "hero_logo_scale REAL",
    # 2026-10-01: where the overlay logo sits, as percentages of the hero
    # box. Center is the sensible default, but a wordmark often reads
    # better off to one side of whatever the photo's subject is.
    "hero_logo_x REAL",
    "hero_logo_y REAL",
    # 2026-10-05: tip jar. We store the artist's own Venmo/PayPal *handle*
    # and render a QR from it -- GigsFill never touches tip money. Processing
    # a $5 tip costs ~8.9% in Stripe fees against a fee model built for a $20
    # minimum, and tips invite chargebacks from the public at a size where one
    # dispute fee eats a dozen tips. See backend/services/tip_jar.py.
    # Handles, not URLs: they re-render crisp at flyer print size and survive
    # a provider changing its link format.
    "venmo_handle TEXT",
    "paypal_handle TEXT",
    # Defaults ON: an artist who bothers to enter a Venmo handle wants fans
    # to be able to use it, so making them tick a second box to publish it
    # just loses tips. Still a real toggle -- someone saving a handle only
    # for a flyer can untick it. (Safe to default 1: the column had not
    # reached any database before this changed.)
    "tips_public INTEGER DEFAULT 1",
    # 2026-10-05: bumping this invalidates every calendar-feed URL handed
    # out so far. The feed is credential-in-the-URL (a calendar app sends no
    # cookies) and its event descriptions carry pay, so "reset my link" has
    # to be a real revocation. See backend/services/calendar_feed.py.
    "calendar_feed_rev INTEGER DEFAULT 0",
    # 2026-10-07: YouTube auto-import, opt-in. The channel id is resolved
    # once from youtube_url and cached — a /@handle URL needs a page fetch
    # to find it, which is not something to repeat on every sync.
    "youtube_autoimport INTEGER DEFAULT 0",
    "youtube_channel_id TEXT",
    "youtube_synced_at TEXT",
])
    
    # ==========================================
    # VENUES
    # ==========================================
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS venues (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            -- Nullable so tombstoned rows can release ownership when the
            -- owner deletes their account (see entity_delete.py:591, and
            -- the 2026-07-26 fix for the FK-blocked delete_account bug).
            user_id INTEGER,
            venue_name VARCHAR,
            description TEXT,
            address_line_1 VARCHAR,
            address_line_2 VARCHAR,
            city VARCHAR,
            state VARCHAR,
            postal_code VARCHAR,
            latitude FLOAT,
            longitude FLOAT,
            venue_size VARCHAR,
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
            default_pay_dollars INTEGER DEFAULT 0,
            default_pay_cents INTEGER DEFAULT 0,
            bar_tab_details TEXT,
            food_tab_details TEXT,
            artist_frequency_days INTEGER,
            website_url TEXT,
            facebook_url TEXT,
            instagram_url TEXT,
            twitter_url TEXT,
            yelp_url TEXT,
            google_maps_url TEXT,
            display_order INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id)
        )
    """)
    _add_columns(cursor, "venues", [
        "latitude FLOAT",
        "longitude FLOAT",
        "description TEXT",
        "address_line_2 VARCHAR",
        "venue_size VARCHAR",
        "default_pay_dollars INTEGER DEFAULT 0",
        "default_pay_cents INTEGER DEFAULT 0",
        "artist_frequency_days INTEGER",
        "stage_width_ft INTEGER",
        "stage_depth_ft INTEGER",
        "setup_location_description TEXT",
        "sound_equipment_description TEXT",
        "has_sound_engineer BOOLEAN DEFAULT FALSE",
        "sound_engineer_details TEXT",
        "lighting_description TEXT",
        "load_in_out_details TEXT",
        "arrival_time_type VARCHAR",
        "arrival_no_earlier_than_hour INTEGER",
        "arrival_no_earlier_than_period VARCHAR",
        "bar_tab_details TEXT",
        "food_tab_details TEXT",
        # 2026-11-16: the venue's standing policies, in its own words, for
        # artists only. The owner's example: "We book artists that are able
        # to bring people to their performances. If you are unable to, we
        # will have no choice but to revoke your preferred status." The
        # point is to let a venue say that ONCE, up front, instead of
        # having the conversation after a quiet night -- so it sits with
        # the other artist-only room-spec fields, behind the same
        # `viewer_is_artist` gate, and never on the public profile.
        #
        # Deliberately NOT a contract term and NOT in any email: it is a
        # policy the venue states, not something the artist signs, and a
        # paragraph of house rules in a blast would be noise.
        "notes_to_artists TEXT",
        # Show/Hide for the note above, default ON. A venue can switch its
        # policy off without deleting it -- which is also what lets the
        # editor offer a ready-made default: the venue can read it, decide
        # it is too blunt, and turn it off in one click rather than
        # clearing the box and losing the wording.
        #
        # NULL on every venue that predates the column, and read as ON, so
        # a note written before this existed does not vanish.
        "notes_to_artists_visible INTEGER DEFAULT 1",
        "website_url TEXT",
        # 2026-09-14: per-venue opt-in to surface the website link in
        # the hero area of the public profile. Off by default.
        "website_public INTEGER DEFAULT 0",
        "facebook_url TEXT",
        "instagram_url TEXT",
        "twitter_url TEXT",
        # 2026-11-19, the owner: *"venue edit page, need to add YouTube
        # option under Social Media. we have this under Artist edit page,
        # venue needs it too. Should also add TikTok, same as Artist
        # page."* Venues were missing the columns, not just the inputs --
        # which is probably why nobody had added the fields.
        "youtube_url TEXT",
        "tiktok_url TEXT",
        "yelp_url TEXT",
        "google_maps_url TEXT",
        "display_order INTEGER DEFAULT 0",
        # Comma-separated brand keys for the order of social tiles on the
        # public venue profile. NULL = fallback to natural order.
        "social_order TEXT",
        # 2026-10-01: venue cover photo + framing, mirroring artists. Same
    # reason: the profile hero is a wide band, uploads are not.
    "hero_media_id INTEGER",
    "hero_focal_x REAL",
    "hero_focal_y REAL",
    # 2026-10-01: hero zoom as a multiplier (1.0 = exactly "cover"). Lets
    # the user push in past the default crop. Applied as a transform on the
    # hero background, with the focal point as the transform origin so
    # zooming keeps the chosen subject centered rather than drifting.
    "hero_zoom REAL",
    # 2026-10-01: how tall the hero band is, stored as width/height. The
    # default 64/21 (~3.05) is a wide letterbox; lower is taller. NULL uses
    # the default. Stored as a ratio rather than pixels so it holds its
    # proportions across viewport widths.
    "hero_ratio REAL",
    # 2026-10-01: lay the logo over the background image. A wordmark on a
    # stage photo is the standard EPK header, and it lets one image carry
    # both identity and atmosphere. Opacity is stored separately so a busy
    # photo can take a softer mark.
    "hero_logo_overlay INTEGER",
    "hero_logo_opacity REAL",
    # 2026-10-01: overlay logo size, as a fraction of the hero width. A
    # wide wordmark and a square badge need very different sizes to read
    # well over the same photo.
    "hero_logo_scale REAL",
    # 2026-10-01: where the overlay logo sits, as percentages of the hero
    # box. Center is the sensible default, but a wordmark often reads
    # better off to one side of whatever the photo's subject is.
    "hero_logo_x REAL",
    "hero_logo_y REAL",
    # 2026-10-05: bumping this invalidates every calendar-feed URL handed
    # out so far. The feed is credential-in-the-URL (a calendar app sends no
    # cookies) and its event descriptions carry pay, so "reset my link" has
    # to be a real revocation. See backend/services/calendar_feed.py.
    "calendar_feed_rev INTEGER DEFAULT 0",
])
    
    # ==========================================
    # GIGS
    # ==========================================
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS gigs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            venue_id INTEGER NOT NULL,
            artist_id INTEGER,
            date VARCHAR NOT NULL,
            start_time VARCHAR,
            end_time VARCHAR,
            title VARCHAR,
            pay INTEGER,
            notes TEXT,
            status VARCHAR DEFAULT 'open',
            artist_type VARCHAR,
            band_formats VARCHAR,
            styles VARCHAR,
            is_recurring BOOLEAN DEFAULT FALSE,
            recurring_group_id VARCHAR,
            recurrence_pattern TEXT,
            recurring INTEGER,
            recurring_interval_weeks INTEGER,
            recurring_days_of_week TEXT,
            recurring_end_type TEXT,
            recurring_end_after INTEGER,
            recurring_end_by_date TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (venue_id) REFERENCES venues(id),
            FOREIGN KEY (artist_id) REFERENCES artists(id)
        )
    """)
    # ── Per-gig overrides of the venue's room spec (2026-10-07) ───────────
    # NULL means "inherit the venue default", which is the overwhelmingly
    # common case, so existing rows need no backfill.
    #
    # Prefixed `ovr_` rather than reusing the venue column names. Several
    # queries already do `SELECT g.*, v.has_stage, v.has_sound_equipment ...`;
    # same-named columns on both sides would silently collide in the row dict
    # and whichever came last would win — a bug that would look like the
    # override randomly working or not.
    #
    # Reads must go through services/gig_spec.py, never read the venue column
    # directly, or an overridden gig keeps advertising the venue default. That
    # matters most in artist search, which filters on these fields.
    _add_columns(cursor, "gigs", [
        # 2026-10-08: switched from per-field COALESCE to an all-or-nothing
        # flag. When set, the gig carries its own complete copy of the spec,
        # prefilled from the venue at the moment the venue ticked the box, and
        # the venue columns are ignored entirely. Simpler to reason about and
        # identical to the venue edit form, which is what venues already know.
        #
        # The trade is that the gig becomes a snapshot: later edits to the
        # venue profile do not reach it. For a gig that has already been
        # advertised with these details that is arguably the safer behavior.
        "ovr_enabled INTEGER DEFAULT 0",
        "ovr_has_stage INTEGER",
        "ovr_stage_width_ft REAL",
        "ovr_stage_depth_ft REAL",
        "ovr_setup_location_description TEXT",
        "ovr_has_sound_equipment INTEGER",
        "ovr_sound_equipment_description TEXT",
        "ovr_has_sound_engineer INTEGER",
        "ovr_sound_engineer_details TEXT",
        "ovr_has_lighting INTEGER",
        "ovr_lighting_description TEXT",
        "ovr_load_in_out_details TEXT",
        "ovr_arrival_time_type TEXT",
        "ovr_arrival_no_earlier_than_hour TEXT",
        "ovr_arrival_no_earlier_than_period TEXT",
        "ovr_bar_tab_details TEXT",
        "ovr_food_tab_details TEXT",
    ])

    _add_columns(cursor, "gigs", [
        "title VARCHAR",
        "pay INTEGER",
        # 2026-11-15: the per-lineup pay ladder, in CENTS. A Live Band gig
        # open to several lineups prices each one, so a full band sees $400
        # where a solo act sees $200 instead of both seeing one figure that
        # only suits the small end. See backend/services/gig_pay.py.
        #
        # The gig carries its OWN copy, snapshotted from the venue's rate
        # card at creation, rather than resolving against the venue live: a
        # posted gig is an offer, and a venue editing its rate card must not
        # silently re-price gigs artists are already looking at.
        #
        # NULL = this gig is not accepting that lineup -- but only on a gig
        # that has a ladder at all. All four NULL means a flat gig, whose
        # accepted lineups come from `band_formats` and whose price is `pay`,
        # exactly as before this existed. That is what keeps it additive.
        "pay_solo INTEGER",
        "pay_duo INTEGER",
        "pay_trio INTEGER",
        "pay_full_band INTEGER",
        "is_recurring BOOLEAN DEFAULT FALSE",
        "recurring_group_id VARCHAR",
        "recurrence_pattern TEXT",
        "recurring INTEGER",
        "recurring_interval_weeks INTEGER",
        "recurring_days_of_week TEXT",
        "recurring_end_type TEXT",
        "recurring_end_after INTEGER",
        "recurring_end_by_date TEXT",
        "frequency_exempt INTEGER DEFAULT 0",
        "is_multi_slot INTEGER DEFAULT 1",
        "contract_hold_artist_id INTEGER",
        "contract_hold_expires_at TEXT",
        "styles VARCHAR",
        # 2026-11-19: what the venue is asking for on this night. NULL or
        # empty means "no preference", which matches every act -- the
        # default every gig predating this field has.
        "repertoire VARCHAR",
        "radius_blast_token VARCHAR",
        "last_cancelled_artist_id INTEGER",
        # Jun 2026: Hold feature. When venue holds a gig at creation
        # time, the gig stays status='open' (so existing booking flow
        # works after acceptance) but hold_status='active' hides it
        # from the artist search and shows it as 'held' to other
        # artists. On waitlist exhaustion → hold_status='exhausted'
        # (venue must choose Cancel or Open). On acceptance → hold_status
        # cleared, normal booking flow proceeds. `hold_offer_window_hours`
        # is venue-configurable (default 24).
        "hold_status TEXT",
        "hold_offer_window_hours INTEGER DEFAULT 24",
        # 2026-11-20: draft gigs. A venue can build a calendar and curate it
        # before anyone sees it. The owner's reason, which is the whole
        # feature: *"it's a bad look if he publishes dates, an artist is
        # right on top of it and says they are available for a date, then he
        # deletes it 5 minutes later because he's still curating."*
        #
        # `DEFAULT 0` is load-bearing, not incidental. SQLite's ALTER TABLE
        # ADD COLUMN fills existing rows with the default, so every gig
        # already in the database is published the moment this deploys and
        # there is no backfill to get wrong. The alternative shape --
        # `published_at` with NULL meaning draft -- would have turned every
        # existing gig into a draft and emptied the artist calendar.
        #
        # Which direction a mistake runs also follows from it: a query that
        # forgets the filter is over-inclusive (shows a draft), while one
        # reading a missing/NULL value still sees 0 and shows the gig. The
        # dangerous failure for a visibility rule is the under-inclusive one
        # that silently shows nobody anything, and this shape cannot produce
        # it. The rule itself lives in exactly one place:
        # `services/gig_visibility.py`.
        "is_draft INTEGER DEFAULT 0",
        # Same-day / non-preferred booking approval. 2026-11-16: these three
        # were declared NOWHERE but `gigs._ensure_approval_columns`, whose
        # own docstring says "the canonical schema declarations live in
        # db.py:setup_database() so this function is a defensive backstop"
        # -- it was the only declaration site, and a grep for the name in
        # this file returned nothing. A fresh deployment therefore had no
        # such column until some request happened to run that backstop, any
        # query reading them before that 500'd, and the function was
        # described in a way that invited someone to delete it. Declared
        # here now, which is what makes that comment true.
        "approval_requested_at TEXT",
        "approval_token TEXT",
        "hold_email_artists INTEGER DEFAULT 1",
        "hold_created_at DATETIME",
    ])

    # Add PRO certification columns to venues
    # Venue rating aggregates — mirror artists.avg_rating /
    # artists.review_count. Maintained by the bidirectional-review
    # writer in routes/reviews.py whenever an artist submits a venue
    # review (POST /api/artists/{id}/venues/{vid}/review).
    _add_columns(cursor, "venues", [
        "avg_rating REAL DEFAULT NULL",
        "review_count INTEGER DEFAULT 0",
    ])
    # 2026-09-29: venue-elected "we cover the artist's share of the platform
    # fee". Distinct from venue_payment_overrides.fee_pct_override, which is
    # an ADMIN tool for raising a venue's rate — this one is chosen by the
    # venue and only ever moves cost away from the artist. When on, the
    # effective split for this venue's bookings becomes 'venue_only'
    # regardless of the platform-wide platform_fee_split.
    _add_columns(cursor, "venues", [
        "absorbs_artist_fee INTEGER DEFAULT 0",
    ])
    # ── PRO licensing cost recovery (2026-12-23) ─────────────────────────
    # Some venues take their public performance license fees out of artist
    # pay. The annual fee per PRO lives on `pro_licenses.annual_fee_cents`;
    # these four decide whether and how much of it an act is asked to carry.
    #
    # `pro_per_show_cents` is THE FIGURE, and it is stored rather than
    # derived on the fly. The annual total, the percentage and the expected
    # show count are a CALCULATOR -- running proration (what is left to
    # recover divided by shows left in the year) would make the deduction on
    # show #3 differ from show #40, charge two bands differently for the same
    # room three weeks apart, leave a January contract unable to state a
    # number, and make a true-up impossible once somebody has been paid.
    # So the venue sets one per-show figure and every downstream surface --
    # contract, booking email, payout, 1099 -- sees one deterministic amount.
    #
    # `pro_recover_pct` is a percentage of the FEE, not of the pay: the
    # owner's own framing (2026-12-23), *"a % text field too, so the user can
    # say 50% of this fee should be deducted from artists pay"*.
    _add_columns(cursor, "venues", [
        "pro_recover_from_artist INTEGER DEFAULT 0",
        "pro_recover_pct INTEGER",
        "pro_expected_shows INTEGER",
        "pro_per_show_cents INTEGER",
    ])
    _add_columns(cursor, "venues", [
        "pro_certified INTEGER DEFAULT 0",
        "pro_certified_at TIMESTAMP",
        "payment_status VARCHAR DEFAULT 'active'",
        "payment_suspended_at TIMESTAMP",
        "payment_suspension_reason TEXT",
        "auto_flyers INTEGER DEFAULT 0",
        "default_flyer_template_id INTEGER",
        # Per-venue timezone (May 2026). IANA string, e.g. "America/Los_Angeles".
        # Auto-derived from venues.state on first access via
        # backend.utils.get_venue_timezone_str() if NULL/empty. Used to compute
        # `transactions.scheduled_process_at` in venue-local time → UTC.
        "timezone TEXT",
        # Jul 2026: soft-delete tombstone marker. See artists.deleted_at for
        # the full rationale. On venue delete: cancel future in-flight gigs
        # + notify counterparties + wipe owner-private data, but preserve
        # completed gigs, past transactions, and reviews so venue user's
        # history at other venues, artist's payment history, etc. all keep
        # showing the correct (now "[Deleted] X") name.
        "deleted_at TIMESTAMP DEFAULT NULL",
        # 2026-08-10: same-day booking approval gate, now per-venue.
        # Previously read from the OWNER's email_preferences
        # 'venue_booking_approval_request' row, which meant a user with
        # multiple venues had one global setting. This column moves the
        # POLICY to the venue where it belongs; the email_preferences
        # row now controls only whether the venue user gets an EMAIL
        # when the gate fires. Default 1 (require approval) matches the
        # previous safe default in _venue_requires_same_day_approval.
        "require_same_day_approval INTEGER DEFAULT 1",
        # 2026-11-20: how this venue fills its dates. Phase 1 of the
        # venue-controlled booking mode, for a venue that books every night
        # by hand rather than letting artists claim slots.
        #
        #   'artist_books' (default) — today's behavior: artists book open
        #                              slots directly, subject to the
        #                              approval / preferred / frequency
        #                              gates that already exist.
        #   'venue_books'            — artists cannot book. They mark
        #                              themselves AVAILABLE for a date
        #                              (a `gig_waitlist` row with
        #                              source='availability'), and the venue
        #                              picks who plays.
        #
        # TEXT with an explicit default rather than a boolean, because a
        # third mode is foreseeable and `is_venue_books=0` would then mean
        # two different things. The default is the current behavior, so
        # every existing venue and every un-updated client keeps working
        # exactly as before. The rule lives in ONE place:
        # `services/booking_mode.py`.
        "booking_mode TEXT DEFAULT 'artist_books'",
        # 2026-11-20: is the rate card SWITCHED ON, asked separately from
        # whether it has values in it.
        #
        # The owner: *"clicking this option off now, doesn't save. erasing
        # all of my 0 for these fields, I can then uncheck the checkbox and
        # it saves ... ideally, if they do have values in here, but they
        # uncheck the option, the option should be off. the values can be
        # stored but we don't use them."*
        #
        # Right, and the old behavior could not express that: the form's
        # checkbox was derived from `bool(rate_card)`, so "off" and "no
        # values" were the same state and turning it off meant deleting
        # the venue's prices. Now the flag is the switch and the rows are
        # just data.
        #
        # DEFAULT 0 with a one-shot backfill to 1 for every venue that
        # already has rows, which reproduces the derived meaning exactly --
        # so no venue's pricing changes the moment this ships.
        "rate_card_enabled INTEGER DEFAULT 0",
    ])

    # 2026-11-24: the name an ARTIST sees as this venue's contact.
    #
    # The owner, about a real venue manager who had set her account's
    # first/last name to "Wolfe Canyon" / "Taphouse" to stay anonymous:
    # *"i want to tell her she can use her real name, nobody will every be
    # able to find it or see it on the site."*
    #
    # That was true everywhere except ONE surface, and an audit pinned it:
    # the contract's PARTIES block prints
    # `users.first_name || ' ' || users.last_name` of the venue's account
    # owner as "Contact:", which the artist reads on screen and in the
    # signed PDF. Everywhere else -- messages (`COALESCE(v.venue_name,
    # a.name, ...)`), the public profile, discovery, the gig modal,
    # preferred requests -- artists see `venues.venue_name` and never a
    # person.
    #
    # So the contract reads this instead of the account name. Mirrors
    # `artists.booking_contact`, which exists for the same reason on the
    # other side. NULL means "fall back to the account name", which is
    # exactly what every existing venue does today.
    _add_columns(cursor, "venues", ["booking_contact TEXT"])

    # 2026-11-24, superseding the single field above. The owner:
    #
    #   *"if contracts use the master user's name, then this field we just
    #   created is meaningless. maybe instead of all this, if Contracts is
    #   the only place we see users' names, let's add a First Name, Last
    #   Name, Email, Phone in the Contracts section if the user chooses to
    #   use them... Pre fill them with the master users' name, email,
    #   phone. These are editable and should save if changed so they
    #   always use this. Now, the User, like Brittney can feel sure their
    #   name is never used. and the one place it could be used, they would
    #   see it and be able to change it."*
    #
    # He is right and `booking_contact` was half a fix: it replaced the
    # NAME on a contract and left the account holder's email and phone
    # printed beside it, which looks complete and is not. All four values
    # live together now, in the Contract Settings tab where they are
    # used, PREFILLED from the account so the venue sees exactly what
    # would go out and can change any of it.
    #
    # `booking_contact` is left in place -- SQLite column drops are
    # awkward and `_add_columns` is additive by design -- but nothing
    # reads it any more.
    _add_columns(cursor, "venues", [
        "contract_contact_first TEXT",
        "contract_contact_last TEXT",
        "contract_contact_email TEXT",
        "contract_contact_phone TEXT",
    ])

    # 2026-08-10: two one-shot data migrations for require_same_day_approval
    # used to live here, ~1,000 lines above the CREATE TABLE for
    # `platform_settings` they both read their "already done" marker from.
    # On an existing install that was invisible. On a FRESH one, both raised
    # "no such table: platform_settings", were swallowed by their own
    # except-and-warn, and left no marker -- so the first boot of a new
    # deploy printed two [MIGRATION] ... skipped warnings and the work only
    # happened on the second restart. They are empty on a new database, so
    # nothing was lost; the warnings were alarming for no reason and the
    # order was wrong. Moved below the settings seeding (2026-11-18), which
    # is where both tables they touch exist. Same family as the
    # venue_email_notifications ALTER ordering, fixed the same day.

    
    # ==========================================
    # GIG_SLOTS — every gig has one or more slots
    # ==========================================
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS gig_slots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            gig_id INTEGER NOT NULL,
            slot_number INTEGER NOT NULL,
            start_time VARCHAR NOT NULL,
            end_time VARCHAR NOT NULL,
            pay REAL DEFAULT 0,
            artist_id INTEGER,
            status VARCHAR DEFAULT 'open',
            artist_type VARCHAR,
            band_formats VARCHAR,
            styles VARCHAR,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (gig_id) REFERENCES gigs(id) ON DELETE CASCADE,
            FOREIGN KEY (artist_id) REFERENCES artists(id)
        )
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_gig_slots_gig ON gig_slots(gig_id)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_gig_slots_artist ON gig_slots(artist_id)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_gig_slots_status ON gig_slots(gig_id, status)")
    # Perf fix (Jun 2026): door_settle.py + payout queries filter by
    # (gig_id, artist_id, status='scheduled'). Add a covering composite.
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_gig_slots_gig_artist_status ON gig_slots(gig_id, artist_id, status)")
    # _add_columns kept for existing DBs that pre-date inline column definitions
    _add_columns(cursor, "gig_slots", [
        "artist_type VARCHAR",
        "band_formats VARCHAR",
        "styles VARCHAR",
        # 2026-11-19: per-slot, same shape as the gig-level column. A
        # multi-slot night can want an originals act early and a covers
        # band late, which is the whole reason the other three live here.
        "repertoire VARCHAR",
        # Jul 1 2026: gates candidates by artist.has_own_equipment. NULL
        # = venue didn't specify (no filter fires); TRUE = artist must
        # have equipment; FALSE = venue provides. Exposed on the venue
        # form only for MC-type slots (Open Mic MC / Karaoke MC), but
        # the backend honors it for any type so future extensions come
        # free.
        "requires_equipment BOOLEAN DEFAULT NULL",
    ])
    # ── Door deal / split-pay (Jun 2026) ─────────────────────────────────
    # `pay` on a slot is the venue-promised guarantee. For door deals,
    # the venue may also commit a percentage of door receipts on top of
    # (or in lieu of) the guarantee. After the show the venue files
    # door_receipts_cents via POST /api/gigs/{id}/slots/{sid}/settle;
    # backend computes final_pay = guarantee + (receipts * door_pct/100)
    # and updates the existing payout transaction.
    #   deal_type: 'flat' (default — only `pay` matters) | 'door'
    #              (compute settled_pay from inputs below)
    #   door_pct: int 0-100 — share of receipts paid to the artist
    #   guarantee_cents: floor pay regardless of receipts (can be 0)
    #   door_receipts_cents: total door collected (entered post-show)
    #   settled_pay_cents: the computed final pay (set on settle)
    #   settled_at: timestamp of settlement
    _add_columns(cursor, "gig_slots", [
        "deal_type VARCHAR DEFAULT 'flat'",
        "door_pct INTEGER DEFAULT 0",
        "guarantee_cents INTEGER DEFAULT 0",
        "door_receipts_cents INTEGER",
        "settled_pay_cents INTEGER",
        "settled_at TIMESTAMP",
        # apply_override (Jun 2026): per-slot opt-in toggle for whether
        # this slot honors the per-artist pay override. Default 0 = ignore
        # (door slots' guarantee is final). When 1, the override raises
        # the guarantee floor — "$10 + 50% door" becomes "$15 + 50% door"
        # for an artist with a $15 override. Flat slots ALWAYS honor
        # overrides regardless of this column.
        "apply_override INTEGER DEFAULT 0",
        # 2026-11-16: this slot's OWN pay ladder, in cents, same four
        # columns as on `gigs`. A two-band night -- an opener at 7, a
        # headliner at 10 -- is the ordinary shape of a multi-slot gig, and
        # different money for the two acts is the whole reason to post them
        # as separate slots. One ladder per gig made the headliner's rungs
        # unstorable: the create modal showed a fee box on every band slot
        # and kept only the FIRST slot's, so a $400 headliner was published,
        # quoted, booked and paid at the opener's $150. NULL on every slot
        # that does not price itself -- every slot from before this column,
        # and every slot a venue leaves on the gig's ladder. gig_pay.ladder_for
        # falls back to the gig there, so those resolve to exactly the figure
        # they resolved to before.
        "pay_solo INTEGER",
        "pay_duo INTEGER",
        "pay_trio INTEGER",
        "pay_full_band INTEGER",
        # The slot-level twin of gigs.approval_requested_at; see the note
        # there on why this was only ever created by a runtime backstop.
        "approval_requested_at TEXT",
        # 2026-11-15: the lineup the artist locked in at booking, one of
        # gig_pay.LINEUPS. It picks which rung of the gig's pay ladder
        # applies, and it is the figure the contract then states -- so
        # arriving as a duo on a full-band booking is a contract breach
        # rather than only a UI problem. NULL on a flat gig, and on every
        # booking made before this column existed.
        "booked_lineup VARCHAR",
    ])

    # Jul 2026 refactor: every gig must have at least one gig_slots row.
    # For any legacy gig without one (pre-multi-slot data), synthesize a
    # slot from the gig-level fields. Idempotent — running twice is a
    # no-op. Runs on every startup so any restored-from-backup or
    # externally-inserted legacy row gets normalized automatically.
    try:
        cursor.execute("""
            INSERT INTO gig_slots
                (gig_id, slot_number, start_time, end_time, pay,
                 artist_id, status, artist_type, band_formats, styles,
                 deal_type, door_pct, guarantee_cents, apply_override,
                 created_at)
            SELECT g.id, 1, g.start_time, g.end_time, COALESCE(g.pay, 0),
                   g.artist_id,
                   CASE WHEN g.artist_id IS NOT NULL AND g.status = 'booked' THEN 'booked'
                        ELSE 'open' END,
                   g.artist_type, g.band_formats, g.styles,
                   'flat', 0, 0, 0, CURRENT_TIMESTAMP
            FROM gigs g
            WHERE g.id NOT IN (SELECT DISTINCT gig_id FROM gig_slots)
        """)
        # Also normalize is_multi_slot=1 across the board — every gig is
        # slot-shaped now.
        cursor.execute("UPDATE gigs SET is_multi_slot=1 WHERE COALESCE(is_multi_slot, 0) = 0")
    except Exception:
        # Non-fatal — legacy migration; don't block startup if the
        # backfill fails for exotic reasons.
        try:
            cursor.connection.rollback()
        except Exception:
            pass

    # ==========================================
    # VENUE CONTRACTS (contract templates per venue)
    # ==========================================
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS venue_contracts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            venue_id INTEGER NOT NULL,
            contract_type TEXT NOT NULL,
            name TEXT NOT NULL DEFAULT 'Standard Contract',
            is_active INTEGER DEFAULT 1,
            require_for_booking INTEGER DEFAULT 0,
            pdf_file_path TEXT,
            contract_body TEXT,
            custom_fields TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (venue_id) REFERENCES venues(id)
        )
    """)
    
    # ==========================================
    # GIG CONTRACTS (per-booking contract instances)
    # ==========================================
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS gig_contracts (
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
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (gig_id) REFERENCES gigs(id),
            FOREIGN KEY (venue_contract_id) REFERENCES venue_contracts(id),
            FOREIGN KEY (venue_id) REFERENCES venues(id),
            FOREIGN KEY (artist_id) REFERENCES artists(id)
        )
    """)
    
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_venue_contracts_venue ON venue_contracts(venue_id)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_gig_contracts_gig ON gig_contracts(gig_id)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_gig_contracts_artist ON gig_contracts(artist_id)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_gig_contracts_status ON gig_contracts(status)")
    
    # Add contract hold columns
    _add_columns(cursor, "venue_contracts", [
        "per_gig_pdf INTEGER DEFAULT 0",
    ])
    _add_columns(cursor, "gig_contracts", [
        "hold_expires_at TEXT",
    ])
    
    # ==========================================
    # GIG_EMAIL_LOG (tracks automated emails sent to avoid duplicates)
    # ==========================================
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS gig_email_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            gig_id INTEGER NOT NULL,
            venue_id INTEGER NOT NULL,
            notification_key TEXT NOT NULL,
            sent_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            recipient_count INTEGER DEFAULT 0,
            FOREIGN KEY (gig_id) REFERENCES gigs(id),
            FOREIGN KEY (venue_id) REFERENCES venues(id),
            UNIQUE(gig_id, notification_key)
        )
    """)

    # notification_sent_log: tracks cancel/delete notification cleanup
    # separate from gig_email_log (which tracks scheduled blast emails)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS notification_sent_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            gig_id INTEGER NOT NULL,
            notification_key TEXT NOT NULL,
            sent_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    """)
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_nsl_gig ON notification_sent_log(gig_id)"
    )

    # ==========================================
    # ARTIST_MEDIA
    # ==========================================
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS artist_media (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            artist_id INTEGER NOT NULL,
            media_type VARCHAR,
            title VARCHAR,
            file_path VARCHAR,
            video_url VARCHAR,
            display_order INTEGER DEFAULT 0,
            -- Per-item caption / notes (audio rows on artist-edit show this above
            -- the audio player). Title is short (max ~65 chars); caption is for
            -- longer context / description.
            caption TEXT,
            FOREIGN KEY (artist_id) REFERENCES artists(id)
        )
    """)
    # 2026-10-07: YouTube auto-import. `source` marks who owns a row so the
    # sync only ever touches its own ('youtube'); anything the artist added
    # by hand stays 'manual' and is never reordered or removed by a sync.
    # `external_id` is the YouTube video id, used to dedupe.
    _add_columns(cursor, "artist_media", [
        "source TEXT DEFAULT 'manual'",
        "external_id TEXT",
    ])
    # A deleted auto-import must stay deleted. Keyed by video id rather than
    # by media row, because the row is gone — without this the next sync
    # resurrects whatever the artist just removed, and the feature spends
    # its life arguing with the user.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS artist_video_dismissals (
            artist_id INTEGER NOT NULL,
            external_id TEXT NOT NULL,
            dismissed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (artist_id, external_id)
        )
    """)

    # ==========================================
    # VENUE_MEDIA
    # ==========================================
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS venue_media (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            venue_id INTEGER NOT NULL,
            media_type VARCHAR NOT NULL,
            title VARCHAR,
            file_path VARCHAR,
            video_url VARCHAR,
            display_order INTEGER DEFAULT 0,
            -- Mirror of artist_media.caption; symmetrical because the same
            -- /api/media/{id} PUT updates either table by id.
            caption TEXT,
            FOREIGN KEY (venue_id) REFERENCES venues(id)
        )
    """)
    
    # ==========================================
    # PREFERRED_ARTISTS
    # ==========================================
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS preferred_artists (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            venue_id INTEGER NOT NULL,
            artist_id INTEGER NOT NULL,
            status VARCHAR DEFAULT 'pending',
            frequency_days_override INTEGER,
            pay_dollars_override INTEGER,
            pay_cents_override INTEGER,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (venue_id) REFERENCES venues(id),
            FOREIGN KEY (artist_id) REFERENCES artists(id),
            UNIQUE(venue_id, artist_id)
        )
    """)
    _add_columns(cursor, "preferred_artists", [
        "status VARCHAR DEFAULT 'pending'",
        "frequency_days_override INTEGER",
        "pay_dollars_override INTEGER",
        "pay_cents_override INTEGER",
        # 2026-10-08: optional note the artist writes when asking a venue for
        # preferred status. Until now the venue saw only a name, which is a
        # cold ask to a stranger with no way to make a case. Nullable on
        # purpose — most artists just want to book, and forcing a pitch would
        # add friction to the common path.
        "request_note TEXT",
        # 2026-10-08: the venue's reply when they approve or deny. Separate
        # from request_note — one is the artist's ask, the other the venue's
        # answer, and a denial especially wants a reason ("not right now,
        # try us in spring") rather than a bare rejection.
        "decision_note TEXT",
    ])
    
    # ==========================================
    # ADMIN AUDIT LOG
    # ==========================================
    # Audit fix (May 2026): every admin mutation should leave a record so we
    # can reconstruct manual interventions on real users / financial state.
    # `before_json` and `after_json` are best-effort snapshots of the row(s)
    # touched. `metadata_json` carries flow-specific context (e.g. reason
    # for force-cancel). Audit writes are best-effort and NEVER fail the
    # admin action that triggered them.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS admin_audit_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            admin_user_id INTEGER,
            admin_email TEXT,
            action TEXT NOT NULL,
            target_table TEXT,
            target_id TEXT,
            before_json TEXT,
            after_json TEXT,
            metadata_json TEXT,
            ip_address TEXT,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_admin_audit_log_admin_user ON admin_audit_log(admin_user_id)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_admin_audit_log_created_at ON admin_audit_log(created_at)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_admin_audit_log_target ON admin_audit_log(target_table, target_id)")

    # ==========================================
    # CONNECT ACCOUNT HEALTH (Jun 2026)
    # ==========================================
    # Per-artist cache of Stripe Connect account state. Refreshed
    # daily by services/connect_health.audit_all_accounts() — covers
    # the gap when account.updated webhooks miss (the June 19→22
    # outage made this need obvious). One row per artist with a
    # Connect account.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS connect_account_health (
            artist_id INTEGER PRIMARY KEY,
            stripe_connect_account_id TEXT NOT NULL,
            charges_enabled INTEGER,
            payouts_enabled INTEGER,
            details_submitted INTEGER,
            disabled_reason TEXT,
            currently_due_json TEXT,
            past_due_json TEXT,
            errors_json TEXT,
            requirements_count INTEGER DEFAULT 0,
            last_polled_at DATETIME,
            last_changed_at DATETIME,
            artist_emailed_at DATETIME,
            -- When the account FIRST became unhealthy in this run.
            -- Cleared back to NULL when account becomes healthy.
            -- Used to (a) email admin once per incident,
            -- (b) drive the 30-day auto-suspend timer.
            unhealthy_since DATETIME,
            -- One admin notification per incident (de-dup on
            -- per-artist basis between unhealthy → healthy cycles)
            admin_alerted_at DATETIME,
            -- Set when the 30-day auto-suspend fires for this account
            -- so we don't repeatedly trigger the "final warning" flow
            auto_suspended_at DATETIME
        )
    """)
    _add_columns(cursor, "connect_account_health", [
        "unhealthy_since DATETIME",
        "admin_alerted_at DATETIME",
        "auto_suspended_at DATETIME",
    ])
    # Hot queries: count of unhealthy accounts (admin dashboard) +
    # "accounts not polled recently" (scheduler picks next batch).
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_conn_health_payouts_enabled "
        "ON connect_account_health(payouts_enabled)"
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_conn_health_last_polled "
        "ON connect_account_health(last_polled_at)"
    )

    # ==========================================
    # SYSTEM ALERTS (Jun 2026)
    # ==========================================
    # Operational issues that need admin attention — surfaced as a banner
    # on admin.html. Self-clearing: when the underlying condition is
    # detected as resolved (e.g. a stripe webhook successfully verifies
    # again), `resolved_at` is set automatically. Admin can also manually
    # acknowledge to dismiss before auto-resolve catches up.
    #
    # Grouping: one ACTIVE row per (alert_type) at a time. Repeated
    # incidents increment `count` and bump `last_seen_at` instead of
    # spawning duplicate rows — keeps the banner from spamming when a
    # condition fires once per minute for an hour.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS system_alerts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            alert_type TEXT NOT NULL,
            severity TEXT NOT NULL,
            message TEXT NOT NULL,
            details TEXT,
            first_seen_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            last_seen_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            count INTEGER DEFAULT 1,
            resolved_at DATETIME,
            resolved_by TEXT,
            acknowledged_at DATETIME,
            acknowledged_by TEXT
        )
    """)
    # The partial index makes the "active alert per type" lookup an
    # index seek instead of a scan. Filtering on resolved_at IS NULL
    # at the index level matches the hot read pattern.
    cursor.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS idx_system_alerts_active_type
        ON system_alerts(alert_type) WHERE resolved_at IS NULL
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_system_alerts_resolved ON system_alerts(resolved_at)")

    # ==========================================
    # USED RESET TOKENS (H9 single-use guard, May 2026)
    # ==========================================
    # Reset password tokens carry a `jti` claim (random uuid). After a token
    # is consumed by /api/reset-password, its jti is recorded here. The route
    # rejects any token whose jti is already present — preventing replay if a
    # link is leaked (URL-bar history, email forwarding, browser sync, etc).
    # Rows older than RESET_TOKEN_MAX_AGE (1h) are pruned opportunistically
    # at write time; the index supports both lookup and pruning.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS used_reset_tokens (
            jti TEXT PRIMARY KEY,
            used_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_used_reset_tokens_used_at ON used_reset_tokens(used_at)")

    # ==========================================
    # LOGIN ATTEMPTS (per-(email, IP) lockout state) — Jul 1 2026
    # ==========================================
    # Audit fix Auth-R3: previously kept in a module-level Python dict, so
    # under the 2-uvicorn-worker topology attempts on worker A didn't
    # count on worker B (effective threshold doubled) and every restart
    # wiped state. DB-backed table is worker-safe + survives restarts.
    # Composite PK on (email, ip) matches the per-account/per-IP lockout
    # semantics kept from the May 2026 audit — a per-account-only lockout
    # would let attackers DoS victims by locking their email from any IP.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS login_attempts (
            email        TEXT NOT NULL,
            ip           TEXT NOT NULL,
            attempt_count INTEGER NOT NULL DEFAULT 0,
            locked_until DATETIME,
            updated_at   DATETIME DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY(email, ip)
        )
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_login_attempts_email ON login_attempts(email)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_login_attempts_locked_until ON login_attempts(locked_until)")

    # ==========================================
    # VANITY URLS (slug → entity) — May 2026
    # ==========================================
    # Public profile share URLs: gigsfill.com/fridayspast resolves to either
    # an artist or venue. One table holds both so the slug namespace is
    # shared (only one entity can own a given slug). Slugs are lowercased
    # at insertion. Lookup is by primary key for resolver-route latency.
    # See backend/routes/vanity.py for slug generation rules, reserved
    # words, and the resolver route.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS vanity_urls (
            slug         TEXT PRIMARY KEY,
            entity_type  TEXT NOT NULL CHECK(entity_type IN ('artist','venue')),
            entity_id    INTEGER NOT NULL,
            created_at   DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at   DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    """)
    cursor.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_vanity_entity ON vanity_urls(entity_type, entity_id)")

    # Vanity slug redirect log (May 2026 part 10): when a user renames their
    # vanity URL, the OLD slug is kept here as a redirect record for 90 days
    # so previously-shared links still work, AND so the slug can't be
    # immediately re-claimed by someone else (reputation-hijack defense).
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS vanity_url_redirects (
            old_slug      TEXT PRIMARY KEY,
            new_slug      TEXT NOT NULL,
            entity_type   TEXT NOT NULL,
            entity_id     INTEGER NOT NULL,
            created_at    DATETIME DEFAULT CURRENT_TIMESTAMP,
            expires_at    DATETIME NOT NULL,
            -- After expires_at + a cooldown (default 30d), the slug is fully
            -- released and can be claimed by anyone.
            reclaim_after DATETIME NOT NULL
        )
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_vanity_redirects_new_slug ON vanity_url_redirects(new_slug)")

    # Venue private notes per (venue, gig, artist) — May 2026 part 10i.
    # Powers the My Artists → Past Gigs modal's editable Notes column. These
    # are the VENUE's private notes about a specific past gig with an artist
    # (e.g. "great crowd response", "showed up late"), distinct from the
    # public gigs.notes field.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS venue_gig_notes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            venue_id  INTEGER NOT NULL,
            gig_id    INTEGER NOT NULL,
            artist_id INTEGER NOT NULL,
            notes     TEXT,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(venue_id, gig_id, artist_id)
        )
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_venue_gig_notes ON venue_gig_notes(venue_id, artist_id)")

    # Artist private notes per (artist, gig, venue) — May 2026 part 10j.
    # Mirror of venue_gig_notes for the artist-side My Venues → Past Gigs modal.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS artist_gig_notes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            artist_id INTEGER NOT NULL,
            gig_id    INTEGER NOT NULL,
            venue_id  INTEGER NOT NULL,
            notes     TEXT,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(artist_id, gig_id, venue_id)
        )
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_artist_gig_notes ON artist_gig_notes(artist_id, venue_id)")

    # The venue's running record of ONE ARTIST — 2026-12-22.
    #
    # `venue_gig_notes` directly above is a note per NIGHT, which answers
    # "how did that gig go" and not "what is this act like to deal with".
    # The owner's ask: *"a specific text box area where the user can just
    # keep a running notepad going with notes about artist. if they cancel
    # a gig, pain to deal with etc?"*
    #
    # A LOG, not a box, for the reason `venue_prospect_notes` is one:
    # working with an act is a sequence of things that happened, and a
    # single overwritable field means each one erases the last. Each entry
    # carries the date it is ABOUT (`note_date`, venue-local, defaulting to
    # today) separately from when it was typed (`created_at`) — so a venue
    # writing up Saturday's show on Monday files it under Saturday.
    #
    # `author_user_id` because a venue is a TEAM (see utils.get_all_entity_users):
    # "showed up late" is worth more when the reader knows which of them
    # wrote it. Nullable, since a row may outlive the person.
    #
    # No `gig_id`: notes here are about the ACT, and the per-night notes
    # already have a home. That also keeps this table out of the way of
    # `DELETE FROM gigs` — see the nine tables that FK to `gigs` with
    # ON DELETE NO ACTION, any surviving row of which fails the delete.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS venue_artist_notes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            venue_id  INTEGER NOT NULL,
            artist_id INTEGER NOT NULL,
            note_date TEXT,
            body      TEXT NOT NULL,
            author_user_id INTEGER,
            -- The derived line this note is attached to, as
            -- `venue_artist_log` spells it (`cancellation:12`), or NULL for
            -- a free-standing note. The owner asked for an Edit button on
            -- the automatic lines too (2026-12-22), and this is what it
            -- writes: the site's own sentence is a FACT and stays, the
            -- venue's words sit under it. Overwriting the sentence instead
            -- would let the record contradict the tables it is read from,
            -- which is the one thing deriving it was meant to prevent.
            source_key TEXT,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME,
            FOREIGN KEY (venue_id)  REFERENCES venues(id),
            FOREIGN KEY (artist_id) REFERENCES artists(id)
        )
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_venue_artist_notes "
                   "ON venue_artist_notes(venue_id, artist_id, id)")
    # A line the venue has removed from its own copy of the record. The
    # automatic half is DERIVED, so there is nothing to delete -- the night
    # was really cancelled and the review was really left -- and a Delete
    # that quietly dropped the source row would destroy the booking, the
    # review or the message it was read from. So Delete hides the LINE, per
    # (venue, artist), and the screen offers it back: this is a reliability
    # record, and a venue that hides four cancellations and forgets is worse
    # served than one that cannot hide them at all.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS venue_artist_log_hides (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            venue_id   INTEGER NOT NULL,
            artist_id  INTEGER NOT NULL,
            source_key TEXT NOT NULL,
            author_user_id INTEGER,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (venue_id, artist_id, source_key),
            FOREIGN KEY (venue_id)  REFERENCES venues(id),
            FOREIGN KEY (artist_id) REFERENCES artists(id)
        )
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_venue_artist_log_hides "
                   "ON venue_artist_log_hides(venue_id, artist_id)")

    # ==========================================
    # NOTIFICATIONS
    # ==========================================
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            notification_type VARCHAR NOT NULL,
            title VARCHAR NOT NULL,
            message TEXT NOT NULL,
            gig_id INTEGER,
            venue_id INTEGER,
            artist_id INTEGER,
            cancellation_reason TEXT,
            is_read BOOLEAN DEFAULT FALSE,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id),
            FOREIGN KEY (gig_id) REFERENCES gigs(id),
            FOREIGN KEY (venue_id) REFERENCES venues(id),
            FOREIGN KEY (artist_id) REFERENCES artists(id)
        )
    """)
    _add_columns(cursor, "notifications", [
        "notification_type VARCHAR",
        "gig_id INTEGER",
        "venue_id INTEGER",
        "artist_id INTEGER",
        "cancellation_reason TEXT",
        "entity_type VARCHAR",
        "entity_id INTEGER",
        "action_token VARCHAR",
    ])
    
    # ==========================================
    # ENTITY_USERS
    # ==========================================
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS entity_users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            entity_type TEXT NOT NULL,
            entity_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            role TEXT DEFAULT 'member',
            added_by_user_id INTEGER,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id),
            FOREIGN KEY (added_by_user_id) REFERENCES users(id),
            UNIQUE(entity_type, entity_id, user_id)
        )
    """)
    _add_columns(cursor, "entity_users", [
        "added_by_user_id INTEGER",
        "created_at DATETIME DEFAULT CURRENT_TIMESTAMP",
    ])
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_entity_users_lookup ON entity_users(entity_type, entity_id)")
    # ==========================================
    # ENTITY_INVITATIONS
    # ==========================================
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS entity_invitations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            entity_type TEXT NOT NULL,
            entity_id INTEGER NOT NULL,
            entity_name TEXT NOT NULL,
            invited_email TEXT NOT NULL,
            -- NOT NULL, matching production and the second declaration of
            -- this table in `main.py` (whichever CREATE runs first wins, so
            -- the two must agree). A 2026-08-07 comment here claimed it was
            -- nullable "so delete_account can NULL the FK" -- it is not, and
            -- `routes/me.py` says so out loud: that policy belongs to
            -- `artist_invitations`, which IS nullable and IS NULLed, while
            -- this column is NOT NULL and the pending invites are DELETEd.
            invited_by_user_id INTEGER NOT NULL,
            inviter_first_name TEXT,
            inviter_last_name TEXT,
            token TEXT NOT NULL UNIQUE,
            status TEXT DEFAULT 'pending',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            responded_at DATETIME,
            FOREIGN KEY (invited_by_user_id) REFERENCES users(id)
        )
    """)

    # 2026-11-16. Did they open the invitation link? The owner, setting up
    # the first real venue: "can we add another column ... that shows if
    # they've clicked on the email, so user can see who is poking around if
    # they haven't officially logged in and created an account?"
    #
    # Recorded by GET /api/invitations/{token}, which the accept page calls
    # from JavaScript. That matters: a link scanner or a mail client
    # prefetching the URL fetches the static HTML and never runs the script,
    # so it never reaches the endpoint. Mail-client "opens" are not tracked
    # at all -- no pixel -- so this says exactly one thing, which is that a
    # browser loaded the invitation page.
    _add_columns(cursor, "entity_invitations", [
        "first_opened_at DATETIME",
        "last_opened_at DATETIME",
        "open_count INTEGER DEFAULT 0",
    ])
    
    # ==========================================
    # EMAIL_TEMPLATES
    # ==========================================
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS email_templates (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            template_key TEXT NOT NULL UNIQUE,
            subject TEXT,
            body TEXT,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    
    # ==========================================
    # EMAIL_PREFERENCES
    # ==========================================
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS email_preferences (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            notification_type TEXT NOT NULL,
            enabled BOOLEAN DEFAULT TRUE,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id),
            UNIQUE(user_id, notification_type)
        )
    """)
    
    # ==========================================
    # SMS_PREFERENCES
    # ==========================================
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS sms_preferences (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            notification_type TEXT NOT NULL,
            enabled BOOLEAN DEFAULT FALSE,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id),
            UNIQUE(user_id, notification_type)
        )
    """)
    
    # ==========================================
    # USER_SETTINGS (key-value per user, e.g. sms_carrier)
    # ==========================================
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS user_settings (
            user_id INTEGER NOT NULL,
            setting_key TEXT NOT NULL,
            setting_value TEXT,
            UNIQUE(user_id, setting_key)
        )
    """)
    
    # ==========================================
    # VENUE_EMAIL_NOTIFICATIONS (automated gig emails)
    # ==========================================
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS venue_email_notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            venue_id INTEGER NOT NULL,
            notification_key TEXT NOT NULL,
            enabled INTEGER DEFAULT 0,
            time_value INTEGER DEFAULT 1,
            time_unit TEXT DEFAULT 'weeks',
            radius_miles INTEGER DEFAULT NULL,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (venue_id) REFERENCES venues(id),
            UNIQUE(venue_id, notification_key)
        )
    """)

    # Columns added after this table shipped. 2026-11-18: this block used
    # to sit ~5,600 characters EARLIER in the file, before the CREATE above.
    # On an existing install the ALTERs worked, which is why nothing
    # complained -- but on a FRESH database the table did not exist yet, every
    # ALTER failed, and the eight columns were simply never added: no
    # blast_all_*, no blink_*, no waive_frequency, no cancel_notify_*. A new
    # deploy would have come up with the open-gig radius blast and the
    # cancelled-gig blast quietly inert. Found by tests/test_orm_mirrors_
    # schema.py, which compares models.py against a schema built from
    # scratch.
    _add_columns(cursor, "venue_email_notifications", [
        "radius_miles INTEGER DEFAULT NULL",
        "blast_all_radius INTEGER DEFAULT NULL",      # miles for open-gig radius blast (NULL = disabled)
        "blast_all_enabled INTEGER DEFAULT 0",        # whether radius blast is enabled for this row
        "blink_enabled INTEGER DEFAULT 0",            # whether to blink gig bubble after email fires
        "blink_color TEXT DEFAULT NULL",              # hex color for blink (NULL = use system default)
        # Jul 2026: per-open-gig-notification override. When a 4w/2w/1w/36h
        # reminder fires, the scheduler sets gigs.frequency_exempt=1 so
        # preferred artists can book even if inside their frequency window.
        # Venues that want the reminder to fire but keep frequency limits
        # in place set waive_frequency=0. Default 1 = current behavior.
        "waive_frequency INTEGER DEFAULT 1",
        # Jul 2026: Cancelled-gig-blast folded into the 4w/2w/1w/36h rows.
        # fire_cancelled_gig_blast now picks the smallest window that covers
        # days-until-gig AND has at least one cancel_* flag ON. If
        # cancel_notify_preferred=1 → email that row's preferred artists.
        # If cancel_notify_all_enabled=1 → also email non-preferred within
        # cancel_notify_all_radius. waive_frequency on the same row is
        # honored (sets gigs.frequency_exempt=1).
        "cancel_notify_preferred INTEGER DEFAULT 0",
        "cancel_notify_all_enabled INTEGER DEFAULT 0",
        "cancel_notify_all_radius INTEGER DEFAULT 20",
    ])
    
    
    # ==========================================
    # VENUE_EMAIL_HISTORY
    # ==========================================
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS venue_email_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            venue_id INTEGER NOT NULL,
            venue_name TEXT NOT NULL,
            -- 2026-08-07: nullable so delete_account NULLs the sender
            -- without wiping the venue's outbound-email audit log.
            user_id INTEGER,
            subject TEXT NOT NULL,
            body TEXT NOT NULL,
            recipient_count INTEGER NOT NULL,
            sent_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            recipients_json TEXT,
            FOREIGN KEY (venue_id) REFERENCES venues(id),
            FOREIGN KEY (user_id) REFERENCES users(id)
        )
    """)
    
    # ==========================================
    # PAYMENT_METHODS
    # ==========================================
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS payment_methods (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            payment_type VARCHAR NOT NULL,
            account_identifier VARCHAR NOT NULL,
            account_display_name VARCHAR,
            is_preferred BOOLEAN DEFAULT FALSE,
            is_verified BOOLEAN DEFAULT FALSE,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id)
        )
    """)
    
    # ==========================================
    # ENTITY_PAYMENT_SETTINGS (For Venues and Artists)
    # ==========================================
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS entity_payment_settings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            entity_type VARCHAR NOT NULL,
            entity_id INTEGER NOT NULL,
            default_payment_method VARCHAR DEFAULT 'stripe',
            stripe_account_id VARCHAR,
            stripe_publishable_key VARCHAR,
            stripe_secret_key VARCHAR,
            stripe_onboarding_complete BOOLEAN DEFAULT FALSE,
            paypal_email VARCHAR,
            venmo_username VARCHAR,
            zelle_email VARCHAR,
            cashapp_cashtag VARCHAR,
            bank_account_last4 VARCHAR,
            bank_routing_last4 VARCHAR,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(entity_type, entity_id)
        )
    """)
    
    _add_columns(cursor, "entity_payment_settings", [
        # 2026-10-08: which microdeposit flow Stripe chose. Two variants exist
        # — `amounts` (the venue types the two deposit values) and
        # `descriptor_code` (a 6-character code on a single $0.01 deposit) —
        # and the form has to ask for the right one. Without this stored, the
        # venue was parked in a pending state with no way to finish.
        "ach_pending_microdeposit_type TEXT",
        "stripe_customer_id VARCHAR",
        "stripe_payment_method_id VARCHAR",
        "stripe_connect_account_id VARCHAR",
        "stripe_connect_onboarding_complete BOOLEAN DEFAULT FALSE",
        # 2026-11-17: where an act's PREVIOUS payout account went when the
        # pointer moved off it -- switching an act onto another of the
        # owner's accounts, or clearing it during an ownership transfer. The
        # `acct_...` still exists on Stripe and may still hold a balance, so
        # nulling the live column without recording it anywhere orphans a
        # real account. Nothing reads this at runtime; it exists so support
        # can find the account again.
        "previous_stripe_connect_account_id VARCHAR",
        # Persistent token embedded in the onboarding email URL. Per
        # entity, unguessable, reusable. The redirect endpoint
        # /api/stripe/onboarding/<token> mints a FRESH Stripe
        # AccountLink on each click — Stripe AccountLinks are
        # single-use + short-lived (~10 min), so embedding one
        # directly in email broke as soon as the artist clicked it
        # twice or after a delay (Stripe redirected to refresh_url
        # → gigsfill.com login screen).
        "stripe_onboarding_token VARCHAR",
        # 2026-09-29 (ACH microdeposits). When a bank can't be verified
        # instantly via Financial Connections, Stripe falls back to
        # microdeposits: the SetupIntent parks in `requires_action` and the
        # venue must confirm a test deposit 1-2 business days later (either two
        # amounts or a single deposit with a descriptor code — Stripe's choice). The
        # payment method exists at that point but CANNOT be charged, so it
        # must not become the active one — we hold the SetupIntent here and
        # the `setup_intent.succeeded` webhook promotes it once verified.
        "ach_pending_setup_intent_id VARCHAR",
        "ach_pending_verification_url TEXT",
        "ach_pending_bank_last4 VARCHAR",
    ])
    
    # ==========================================
    # TRANSACTIONS
    # ==========================================
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            gig_id INTEGER NOT NULL,
            -- 2026-08-07: from/to nullable so account-delete can NULL
            -- the FK and preserve the financial audit trail (same policy
            -- as artist_reviews.reviewer_user_id / venue_reviews).
            from_user_id INTEGER,
            to_user_id INTEGER,
            artist_id INTEGER,
            amount_cents INTEGER NOT NULL,
            venue_charge_cents INTEGER NOT NULL,
            artist_payout_cents INTEGER NOT NULL,
            commission_cents INTEGER NOT NULL,
            credit_card_fee_cents INTEGER DEFAULT 0,
            payment_method_type VARCHAR,
            payment_method_from VARCHAR,
            payment_method_to VARCHAR,
            status VARCHAR DEFAULT 'pending',
            scheduled_process_at DATETIME,
            processed_at DATETIME,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            notes TEXT,
            stripe_payment_intent_id VARCHAR,
            stripe_transfer_id VARCHAR,
            external_transaction_id VARCHAR,
            FOREIGN KEY (gig_id) REFERENCES gigs(id),
            FOREIGN KEY (from_user_id) REFERENCES users(id),
            FOREIGN KEY (to_user_id) REFERENCES users(id)
        )
    """)
    _add_columns(cursor, "transactions", [
        "credit_card_fee_cents INTEGER DEFAULT 0",
        "scheduled_process_at DATETIME",
        "stripe_payment_intent_id VARCHAR",
        "stripe_transfer_id VARCHAR",
        "external_transaction_id VARCHAR",
        "artist_id INTEGER",
        "charge_attempts INTEGER DEFAULT 0",
        # 2026-11-20: failures that are OURS, counted apart from the
        # venue's. `charge_attempts` reaching MAX_CHARGE_ATTEMPTS suspends
        # the venue and tells its artists the payment bounced, so only a
        # failure the venue can actually fix belongs in it.
        #
        # Found the hard way: every `PaymentIntent.create` omitted
        # `payment_method_types`, which Stripe defaults to card-only, so a
        # venue paying by bank got "The PaymentMethod provided
        # (us_bank_account) is not allowed for this PaymentIntent" every
        # night. That is a configuration bug on this side, and it was two
        # daily retries away from suspending a venue over it.
        #
        # Also a dimension of the idempotency key. The key is attempt
        # scoped, and Stripe caches a failed response under a key for 24h
        # (see the Refire note at the PaymentIntent call), so a retry that
        # bumped no counter would replay the cached error and the fix
        # would not take effect.
        "platform_error_attempts INTEGER DEFAULT 0",
        "last_charge_attempt_at DATETIME",
        "charge_failure_reason TEXT",
        "cancel_reason TEXT",
        "cancelled_at DATETIME",
        "platform_fee_charged_cents INTEGER DEFAULT 0",
        # 2026-09-29: snapshot of venues.absorbs_artist_fee AT BOOKING TIME.
        # The flag must not be re-read at payout: a venue could advertise
        # "we cover fees", get the booking, then toggle it off before the
        # payout fires and the artist would quietly net less than the
        # listing promised. _recompute_gig_fees reads this column off the
        # parent row rather than the live venue setting.
        "venue_absorbed_artist_fee INTEGER DEFAULT 0",
        "transaction_type VARCHAR DEFAULT 'single'",
        "parent_transaction_id INTEGER",
        # Links an accrued self-pay fee to the monthly invoice that billed
        # it. parent_transaction_id is not reusable here: an invoice is not
        # a transactions row (transactions.gig_id is NOT NULL and an invoice
        # spans many gigs), it lives in self_pay_invoices.
        "self_pay_invoice_id INTEGER",
        # Jun 2026 audit: replace the "notes LIKE 'Slot {id}%'"
        # disambiguation pattern with a real column. The notes-LIKE
        # filter shipped in door_settle.py and cancel_slot_payment
        # to handle "same artist booked two slots on the same gig"
        # — it works but is fragile (notes also carries audit
        # suffixes, regex-style chars in the notes break the LIKE
        # match). Code that needs to know which slot a child row
        # represents now reads transactions.slot_id directly.
        # Booking writes it; legacy rows (NULL) fall back to the
        # notes parse via the helper in services/payment_helpers.
        "slot_id INTEGER",
        # Jun 2026: bank-settlement state cached from the hourly poller.
        # Lets the artist UI render an honest 3-state label instead of
        # the binary "Processing/Paid":
        #   bank_settlement_status='pending'   → 'At Stripe (review hold)'
        #   bank_settlement_status='available' → 'Available — payout queued'
        #                                          (plus payout_expected_at)
        #   our status='paid'                  → 'Paid (in artist bank)'
        # The poller updates these every hour; UI just reads.
        "bank_settlement_status TEXT",
        "bank_settlement_status_at DATETIME",
        "payout_expected_at DATETIME",
    ])
    
    # ==========================================
    # PAYMENT_CANCELLATIONS
    # ==========================================
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS payment_cancellations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            transaction_id INTEGER NOT NULL,
            gig_id INTEGER NOT NULL,
            cancelled_by_user_id INTEGER NOT NULL,
            cancellation_reason TEXT NOT NULL,
            cancelled_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (transaction_id) REFERENCES transactions(id),
            FOREIGN KEY (gig_id) REFERENCES gigs(id),
            FOREIGN KEY (cancelled_by_user_id) REFERENCES users(id)
        )
    """)
    
    # ==========================================
    # PLATFORM_SETTINGS
    # ==========================================
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS platform_settings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            setting_key VARCHAR NOT NULL UNIQUE,
            setting_value VARCHAR NOT NULL,
            description TEXT,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_by INTEGER,
            FOREIGN KEY (updated_by) REFERENCES users(id)
        )
    """)
    
    # Insert default platform settings
    default_settings = [
        ("commission_percentage", "5", "Platform commission percentage"),
        ("credit_card_fee_percentage", "3.5", "Credit card processing fee percentage"),
        ("payment_processing_hour", "17", "Hour of day (24h) to process payments (17 = 5pm)"),
        ("payment_processing_delay_days", "1", "Days after gig to process payment"),
        ("platform_email", "", "Email address for sending notifications"),
        ("platform_email_password", "", "App password for email"),
        ("platform_smtp_server", "smtp.gmail.com", "SMTP server address"),
        ("platform_smtp_port", "587", "SMTP port"),
        ("support_email", "", "Support email address"),
        ("support_email_password", "", "Support email app password"),
        ("support_smtp_server", "smtp.gmail.com", "Support SMTP server"),
        ("support_smtp_port", "587", "Support SMTP port"),
        ("support_display_name", "", "Display name for support emails"),
        ("admin_alert_email", "", "Email address for admin system alerts (chargebacks, failures, etc)"),
        # Admin payment accounts
        ("admin_stripe_publishable_key", "", "Stripe publishable key"),
        ("admin_stripe_secret_key", "", "Stripe secret key"),
        ("admin_stripe_webhook_secret", "", "Stripe webhook secret"),
        # 2026-10-06: the two sides are independent and are the source of
        # truth. `platform_fee_percent` is kept, maintained as their sum,
        # because ~20 call sites legitimately only want the total.
        # `platform_fee_split` is legacy; it is still read as a fallback for
        # databases that have not been backfilled yet.
        # 2026-10-12: artists are free. The venue carries the whole fee, and
        # it is bounded both ways — floor $5, cap $30 per gig. These are the
        # seeds for a fresh database only; an existing install keeps whatever
        # admin has set.
        ("platform_fee_venue_percent", "5", "Platform fee % charged to the venue (added on top of gig pay)"),
        ("platform_fee_artist_percent", "0", "Platform fee % deducted from the artist's payout"),
        ("platform_fee_percent", "5", "DERIVED: venue % + artist %. Maintained automatically; do not set directly."),
        ("platform_fee_split", "split", "LEGACY (pre-2026-10-06). Only read when the two percent keys are absent."),
        ("platform_min_fee", "5", "Minimum platform fee in dollars"),
        ("platform_max_fee", "0", "Optional promotional cap per gig in dollars (0 = no cap). NOT a safety limit — see platform_fee_tiers."),
        # Left at the owner's $5. It briefly went to $6 because a $5
        # min_margin lifted a $0-guarantee booking to $5.72 and made the
        # advertised "$5 minimum" untrue; dropping the buffer to 50c removed
        # the collision instead, which is the better fix — a safety net
        # should not move the price list.
        # 2026-11-06. A flat percent with a fixed-dollar cap loses money above
        # a crossover point, because Stripe's cut keeps scaling after the fee
        # stops. At 5% / $50 that crossover was $1,523.81 of gig pay. Replaced
        # by a declining marginal schedule: the rate falls on bigger gigs (the
        # discount the cap was reaching for) while the fee still grows, so it
        # never drops under cost. Blank = fall back to a single flat percent.
        # Self-pay venues (see venue_payment_overrides.billing_mode). GigsFill
        # never touches their gig money, so there is no percentage base it can
        # verify — a venue types in whatever pay figure it likes. A FLAT fee is
        # therefore the default: nothing to under-report. The percentage option
        # exists because a venue still has to publish a real pay figure to
        # attract artists, so it is defensible, just not self-policing.
        ("self_pay_fee_type", "flat", "Self-pay venue billing: 'flat' or 'percent'"),
        ("self_pay_flat_fee", "5", "Self-pay flat fee per booking, in dollars"),
        ("self_pay_fee_percent", "5", "Self-pay fee as a percent of gig pay"),
        # Billing of those accrued fees. Self-pay fees are deliberately NOT
        # charged per booking: at a $5 flat fee Stripe's 2.9% + 30c is 8.9%
        # of the charge, where one monthly invoice of $40 pays 3.6%. The
        # fees sit as transactions rows with status='fee_accrued' until the
        # monthly run sweeps them into one invoice.
        ("self_pay_billing_enabled", "true",
         "Run the monthly self-pay invoice sweep. 'false' keeps accruing but never bills."),
        ("self_pay_billing_day", "1",
         "Day of month the previous month's accrued fees are invoiced (1-28)."),
        ("self_pay_min_invoice", "10",
         "Dollars. A period totalling less than this rolls forward into the next "
         "invoice instead of being charged — a $5 invoice loses 8.9% to Stripe's "
         "fixed fee, two of them billed together lose 4.6%. 0 = always bill."),
        ("platform_fee_tiers", "500:10,1500:7,0:5",
         "Marginal fee schedule, 'upto:percent' cheapest-first; upto 0 = and above. "
         "Blank = flat platform_fee_venue_percent + platform_fee_artist_percent. "
         "'0:10' is a flat 10%."),
        # A LOSS-PREVENTION BUFFER, not a profit target — those are different
        # jobs and conflating them distorts pricing. `platform_min_fee` is the
        # smallest fee to charge (a pricing choice); this is the thin margin
        # that stops a booking going negative (a safety mechanism). Set to $5
        # at first, which forced a $60 gig's fee from $5 to $7.66 to
        # manufacture $5 of profit — repricing small gigs nobody asked to
        # reprice. 50c keeps the guarantee without touching the schedule:
        # with sane tiers this never binds at all.
        ("platform_fee_min_margin", "0.50",
         "Cents-level buffer a booking must clear after processor costs, so no "
         "booking can lose money whatever the tiers/cap/override say. Loss "
         "prevention only — set the actual price with platform_fee_tiers and "
         "platform_min_fee. A 0 fee stays 0 (free trials)."),
        # Real processor costs, so the backstop and every net-revenue estimate
        # use one set of numbers that can be corrected without a deploy.
        ("stripe_connect_fee_percent", "0.25",
         "Stripe Connect payout fee percent (Express, US)"),
        ("stripe_connect_per_payout_fee", "0.25",
         "Stripe Connect fixed fee per payout in dollars"),
        ("payments_enabled", "1", "DEPRECATED (Jul 1 2026 — Test Mode removed). Kept for historical rows; code always treats payments as live."),
        ("payout_time", "17:00", "Daily payout time in 24hr format (HH:MM)"),
        ("platform_timezone", "America/Los_Angeles", "Platform timezone for scheduling (IANA format)"),
        ("admin_paypal_email", "", "PayPal business email"),
        ("admin_paypal_client_id", "", "PayPal client ID"),
        ("admin_paypal_client_secret", "", "PayPal client secret"),
        ("admin_venmo_username", "", "Venmo business username"),
        ("admin_venmo_link", "", "Venmo business profile link"),
        ("admin_zelle_email", "", "Zelle email"),
        ("admin_zelle_phone", "", "Zelle phone"),
        ("admin_cashapp_cashtag", "", "Cash App $cashtag"),
        ("far_booking_alert_miles", "50", "Distance (mi) beyond which a booking flags a far-away-artist alert to the venue + soft notice to the artist"),
        # Rate limits — integer "requests per minute" per source IP. Read live by
        # backend/rate_limiter.py via callable getters; admin can edit from
        # Platform Settings UI without a restart. Keep in sync with rate_limiter.py:_DEFAULTS.
        ("rate_login",          "5",  "Login attempts per minute per IP"),
        ("rate_signup",         "3",  "Account creations per minute per IP"),
        ("rate_password_reset", "3",  "Password reset requests per minute per IP"),
        ("rate_support",        "2",  "Support tickets per minute per IP"),
        ("rate_email_send",     "10", "Email-sending actions (invites, messages, recommendations) per minute per IP"),
        ("rate_aff_track",      "30", "Affiliate click tracking pings per minute per IP"),
        # Part 10p (Phase 3): async bounce detection via IMAP polling of the
        # platform email inbox. When enabled, the scheduler reads UNSEEN DSN
        # messages every 30 minutes, parses the failed recipient, and marks
        # any matching artist_invitations row status='bounced' with the SMTP
        # diagnostic in bounce_reason. Off by default — admin must explicitly
        # configure IMAP server + opt in.
        ("bounce_check_enabled",       "false", "Enable async bounce polling via IMAP (off by default)"),
        ("bounce_check_imap_server",   "",      "IMAP server hostname for bounce inbox (e.g. imap.gmail.com)"),
        ("bounce_check_imap_port",     "993",   "IMAP SSL port (typically 993)"),
        ("bounce_check_imap_username", "",      "IMAP username (defaults to platform_email if blank)"),
        ("bounce_check_imap_password", "",      "IMAP password / app password (defaults to platform_email_password if blank)"),
        ("bounce_check_last_run_at",   "",      "Timestamp the scheduler last polled the bounce inbox (set by scheduler)"),
        ("bounce_check_last_result",   "",      "Summary of last poll: '<scanned> scanned, <bounced> bounced' or error reason"),
        # Jun 19 2026: open-gig notification consolidation. When true (default),
        # the hourly scheduler ENQUEUES open-gig notifications to
        # artist_email_digest_queue and the morning digest job sends one
        # consolidated email per artist (grouped by venue). When false, the
        # original per-gig per-window send path is used. Flag exists so we can
        # revert quickly if the digest pipeline has issues — flip to false in
        # admin Platform Settings without a code change.
        ("open_gig_daily_digest_enabled", "true", "Bundle open-gig notifications into one morning email per artist (recommended). Set to false to revert to per-gig per-window send."),
        ("open_gig_daily_digest_hour",    "6",    "Local-time hour (0-23) to send each artist's daily open-gig digest. Defaults to 6 (6 AM in the artist's own time zone)."),
        # 2026-12-01: the artist digest went WEEKLY, and the venue got one of
        # its own on the same clock. The owner: *"i think the artist get's one
        # daily. if so, let's back this down to once per week also, Monday
        # morning at 6am is a good time like the others, send the update
        # emails to artists and venue users."* The hour settings above and
        # below stay per side (an artist's 6am is their own zone, a venue's is
        # the room's), the DAY is shared, because "the others" -- the
        # availability nudge, the draft nag -- are all one weekly beat.
        ("open_gig_digest_frequency", "weekly",
         "How often each artist gets their gig digest: 'weekly' (Monday morning, recommended) or 'daily'."),
        ("weekly_digest_weekday", "0",
         "Day the weekly artist and venue digests go out. 0 = Monday ... 6 = Sunday."),
        ("venue_weekly_digest_enabled", "true",
         "Send each venue a Monday-morning update: what is booked over the next 30 days, and the nights still needing them."),
        # 2026-12-01: the hold. Default 'hold' means every automated send is
        # diverted to the admin address with the intended recipient in the
        # subject -- the owner, after a scheduler restart mailed seventeen
        # real artists a brand-new weekly email before he had read it:
        # *"make sure this never happens again while we're deve[loping]"*.
        # Set to 'live' when real sends should resume. A short ALWAYS_LIVE
        # list in services/dev_mail_hold.py keeps password resets and
        # address verifications flowing, because withholding those breaks
        # the site for a real user rather than protecting anybody.
        ("automated_email_mode", "hold",
         "Where automated email goes. 'hold' (default) diverts every send to the admin address with the real recipient in the subject -- use while developing. 'live' sends to real recipients."),
        ("venue_weekly_digest_hour", "6",
         "Local-time hour (0-23) to send each venue its weekly update, in the venue's own time zone. Defaults to 6."),
    ]

    for setting_key, setting_value, description in default_settings:
        try:
            cursor.execute(
                "INSERT INTO platform_settings (setting_key, setting_value, description) VALUES (?, ?, ?)",
                (setting_key, setting_value, description)
            )
        except sqlite3.IntegrityError:
            pass  # Setting already exists

    # 2026-11-19: "Indie" was replaced by "Rap" in the Styles list. The
    # owner chose to DROP it from the rows that carry it rather than
    # convert it -- Indie and Rap are unrelated genres, and relabelling
    # three real artists as Rap would have been worse than the loss.
    #
    # Doing it here rather than leaving it: the editor can no longer tick
    # a style it does not offer, so each artist would have lost Indie
    # silently on their next save. Better to make the change once, now,
    # than to have it happen to them later with no warning.
    #
    # The CSV surgery is deliberately in SQL and deliberately verbose: the
    # value can sit at the start, the middle, the end, or be the whole
    # string, and the naive `REPLACE(styles, 'Indie', '')` leaves a
    # double comma or a leading one, which then reads back as an empty
    # style. Ordered longest-pattern-first for that reason.
    try:
        _indie_marker = cursor.execute(
            "SELECT setting_value FROM platform_settings WHERE setting_key = 'migrate_indie_style_done'"
        ).fetchone()
        if not _indie_marker:
            _indie_total = 0
            for _tbl in ("artists", "gigs", "gig_slots"):
                cursor.execute(f"""
                    UPDATE {_tbl}
                    SET styles = TRIM(
                        CASE
                          WHEN styles = 'Indie' THEN ''
                          WHEN styles LIKE 'Indie,%' THEN SUBSTR(styles, 7)
                          WHEN styles LIKE '%,Indie' THEN SUBSTR(styles, 1, LENGTH(styles) - 6)
                          WHEN styles LIKE '%,Indie,%' THEN
                               REPLACE(styles, ',Indie,', ',')
                          ELSE styles
                        END)
                    WHERE styles LIKE '%Indie%'
                """)
                _n = cursor.rowcount or 0
                _indie_total += _n
            cursor.execute(
                "INSERT INTO platform_settings (setting_key, setting_value) VALUES ('migrate_indie_style_done', 'true')"
            )
            conn.commit()
            import logging as _lg
            _lg.getLogger("gigsfill.db").info(
                f"[MIGRATION] dropped the retired 'Indie' style from {_indie_total} row(s)"
            )
    except Exception as _indie_err:
        import logging as _lg
        _lg.getLogger("gigsfill.db").warning(
            f"[MIGRATION] Indie style migration skipped: {_indie_err}"
        )

    # 2026-11-19: the same default for GIGS. The owner: *"if you need to,
    # make all gigs have 'Covers' as default for repertoire."*
    #
    # Applied to `gig_slots` as well as `gigs`: the venue modal reads the
    # SLOT, so filling only the gig row would still show empty pills and
    # look like the field had not saved -- which is exactly the report
    # that prompted this.
    #
    # The consequence, stated rather than discovered later: a gig WITH a
    # repertoire filters on it in the blast, where a blank one matched
    # everybody. That is tolerable only because every existing artist was
    # defaulted to "Covers" in the same session, so they still match; an
    # originals-only act would no longer hear about these gigs.
    #
    # Note this is a DEFAULT, not a requirement -- the gig modal stopped
    # demanding a repertoire the same day, because on a gig an empty value
    # legitimately means "no preference".
    try:
        _grep_marker = cursor.execute(
            "SELECT setting_value FROM platform_settings WHERE setting_key = 'backfill_gig_repertoire_done'"
        ).fetchone()
        if not _grep_marker:
            _gn = 0
            for _tbl in ("gigs", "gig_slots"):
                cursor.execute(f"""
                    UPDATE {_tbl}
                    SET repertoire = 'Covers'
                    WHERE COALESCE(artist_type, '') = 'Live Band'
                      AND COALESCE(TRIM(repertoire), '') = ''
                """)
                _gn += cursor.rowcount or 0
            cursor.execute(
                "INSERT INTO platform_settings (setting_key, setting_value) VALUES ('backfill_gig_repertoire_done', 'true')"
            )
            conn.commit()
            import logging as _lg
            _lg.getLogger("gigsfill.db").info(
                f"[MIGRATION] backfilled repertoire='Covers' on {_gn} gig/slot row(s)"
            )
    except Exception as _grep_err:
        import logging as _lg
        _lg.getLogger("gigsfill.db").warning(
            f"[MIGRATION] gig repertoire backfill skipped: {_grep_err}"
        )

    # 2026-11-20: switch the rate card ON for every venue that already has
    # fees stored. Before today the form's checkbox was derived from "are
    # there any rows", so rows present MEANT enabled -- this makes the new
    # explicit flag agree with that, and nobody's pricing moves.
    try:
        _rc_marker = cursor.execute(
            "SELECT setting_value FROM platform_settings WHERE setting_key = 'backfill_rate_card_enabled_done'"
        ).fetchone()
        if not _rc_marker:
            cursor.execute("""
                UPDATE venues SET rate_card_enabled = 1
                 WHERE EXISTS (SELECT 1 FROM venue_default_fees f
                                WHERE f.venue_id = venues.id)
            """)
            _rc_n = cursor.rowcount or 0
            cursor.execute(
                "INSERT INTO platform_settings (setting_key, setting_value) VALUES ('backfill_rate_card_enabled_done', 'true')"
            )
            conn.commit()
            import logging as _lg
            _lg.getLogger("gigsfill.db").info(
                f"[MIGRATION] rate_card_enabled=1 on {_rc_n} venue(s) with stored fees"
            )
    except Exception as _rc_err:
        import logging as _lg
        _lg.getLogger("gigsfill.db").warning(
            f"[MIGRATION] rate_card_enabled backfill skipped: {_rc_err}"
        )

    # 2026-12-01: one-shot cleanup of `hold_offer` rows whose offer is
    # already settled. The owner: *"artist user addressed this, no need to
    # keep this notice as it is now irrelevant."*
    #
    # Those rows draw a "Respond to this offer" link on the artist's
    # Activity Center. Nothing deleted them, so every answered offer left
    # one behind -- three on one night alone. The code now clears them at
    # every door (accept, decline, expiry, revoke, series exhaustion), but
    # a fix that only stops NEW ones leaves the ones the owner is looking
    # at, so the existing rows go here.
    #
    # Settled means: the act is booked on that night, or its offer is
    # marked declined, or the gig is gone or cancelled. Rows with NO
    # `gig_id` are left alone -- a series offer spans a whole group and
    # there is nothing on the row to test it by, so clearing one would be
    # a guess.
    try:
        _ho_marker = cursor.execute(
            "SELECT setting_value FROM platform_settings WHERE setting_key = 'backfill_settled_hold_offers_done'"
        ).fetchone()
        if not _ho_marker:
            cursor.execute("""
                DELETE FROM notifications
                 WHERE notification_type = 'hold_offer'
                   AND gig_id IS NOT NULL
                   AND artist_id IS NOT NULL
                   AND (
                        EXISTS (SELECT 1 FROM gig_slots gs
                                 WHERE gs.gig_id = notifications.gig_id
                                   AND gs.artist_id = notifications.artist_id
                                   AND gs.status = 'booked')
                     OR EXISTS (SELECT 1 FROM gig_waitlist w
                                 WHERE w.gig_id = notifications.gig_id
                                   AND w.artist_id = notifications.artist_id
                                   AND w.offer_declined = 1)
                     OR NOT EXISTS (SELECT 1 FROM gigs g
                                     WHERE g.id = notifications.gig_id)
                     OR EXISTS (SELECT 1 FROM gigs g
                                 WHERE g.id = notifications.gig_id
                                   AND g.status = 'cancelled')
                   )
            """)
            _ho_n = cursor.rowcount or 0
            cursor.execute(
                "INSERT INTO platform_settings (setting_key, setting_value) VALUES ('backfill_settled_hold_offers_done', 'true')"
            )
            conn.commit()
            import logging as _lg
            _lg.getLogger("gigsfill.db").info(
                f"[MIGRATION] cleared {_ho_n} settled hold_offer notification(s)"
            )
    except Exception as _ho_err:
        import logging as _lg
        _lg.getLogger("gigsfill.db").warning(
            f"[MIGRATION] settled hold_offer cleanup skipped: {_ho_err}"
        )

    # 2026-12-01, second pass: the `hold_offer` rows the first one could
    # not reach. It was scoped to `artist_id IS NOT NULL`, and the oldest
    # rows predate this notification carrying an `artist_id` at all -- so
    # six from late June survived, four of them series offers with no
    # `gig_id` either. Two still read *"You've got 24 hours to accept or
    # decline"* on gig 539, which COMPLETED in July. Unstamped, so they
    # showed on both sides' Activity Centers.
    #
    # Two bounds, neither a guess. A gig that is completed, cancelled or
    # deleted cannot have an offer outstanding. And an offer prompt cannot
    # legitimately be older than the longest window the platform allows:
    # `venue_lineup.MAX_OFFER_WINDOW_HOURS` is 720, thirty days, so sixty
    # days is double the maximum. `date()` is used rather than a string
    # compare because `created_at` is written both naive and with a
    # `+00:00` suffix, and `date()` parses either.
    try:
        _ho2_marker = cursor.execute(
            "SELECT setting_value FROM platform_settings WHERE setting_key = 'backfill_old_hold_offers_done'"
        ).fetchone()
        if not _ho2_marker:
            cursor.execute("""
                DELETE FROM notifications
                 WHERE notification_type = 'hold_offer'
                   AND (
                        date(created_at) < date('now', '-60 days')
                     OR (gig_id IS NOT NULL
                         AND (NOT EXISTS (SELECT 1 FROM gigs g
                                           WHERE g.id = notifications.gig_id)
                           OR EXISTS (SELECT 1 FROM gigs g
                                       WHERE g.id = notifications.gig_id
                                         AND g.status IN ('completed','cancelled'))))
                   )
            """)
            _ho2_n = cursor.rowcount or 0
            cursor.execute(
                "INSERT INTO platform_settings (setting_key, setting_value) VALUES ('backfill_old_hold_offers_done', 'true')"
            )
            conn.commit()
            import logging as _lg
            _lg.getLogger("gigsfill.db").info(
                f"[MIGRATION] cleared {_ho2_n} stale hold_offer notification(s) "
                f"(finished/cancelled gigs, or older than twice the longest "
                f"offer window)"
            )
    except Exception as _ho2_err:
        import logging as _lg
        _lg.getLogger("gigsfill.db").warning(
            f"[MIGRATION] stale hold_offer cleanup skipped: {_ho2_err}"
        )

    # 2026-12-01: `showcase_venue_pitches` rows whose showcase is gone.
    #
    # `showcase_cleanup` deleted the showcase and its RSVPs and left the
    # pitches, which is invisible to the act (every artist-facing surface
    # reads them BY showcase) and live to the VENUE: `reply_token` still
    # resolves, and neither token reader joined the showcase, so the reply
    # page rendered with a blank date and a YES with a date typed in would
    # have driven `showcase_booking.confirm` to create a real gig --
    # charge, contract, the act booked -- for a night that no longer
    # exists. Two were live when this was found, one of them answered YES
    # with a pay figure agreed.
    #
    # No notice goes with this delete, and that is forced rather than
    # chosen: every variable in `notify_asked_venues_of_cancellation` is
    # read off the `artist_showcases` row, which is already gone for these
    # rows. The delete path tells the venues from now on, before the rows
    # go. The ask prompts are cleared alongside, so a venue is not left
    # with an Approve pair pointing at a 410.
    try:
        _vp_marker = cursor.execute(
            "SELECT setting_value FROM platform_settings WHERE setting_key = 'backfill_orphan_venue_pitches_done'"
        ).fetchone()
        if not _vp_marker:
            cursor.execute("""
                DELETE FROM notifications
                 WHERE notification_type = 'showcase_ask'
                   AND action_token IS NOT NULL
                   AND action_token IN (
                        SELECT p.reply_token FROM showcase_venue_pitches p
                         WHERE p.reply_token IS NOT NULL
                           AND NOT EXISTS (SELECT 1 FROM artist_showcases s
                                            WHERE s.id = p.showcase_id))
            """)
            _vp_nn = cursor.rowcount or 0
            cursor.execute("""
                DELETE FROM showcase_venue_pitches
                 WHERE NOT EXISTS (SELECT 1 FROM artist_showcases s
                                    WHERE s.id = showcase_venue_pitches.showcase_id)
            """)
            _vp_n = cursor.rowcount or 0
            cursor.execute(
                "INSERT INTO platform_settings (setting_key, setting_value) VALUES ('backfill_orphan_venue_pitches_done', 'true')"
            )
            conn.commit()
            import logging as _lg
            _lg.getLogger("gigsfill.db").info(
                f"[MIGRATION] removed {_vp_n} venue pitch row(s) whose showcase "
                f"was deleted, and {_vp_nn} ask prompt(s) pointing at them"
            )
    except Exception as _vp_err:
        import logging as _lg
        _lg.getLogger("gigsfill.db").warning(
            f"[MIGRATION] orphan venue pitch cleanup skipped: {_vp_err}"
        )

    # 2026-11-19: one-shot backfill for `artists.repertoire`. The owner:
    # *"for all existing bands that are signed up, you can auto-select
    # 'Covers' so we don't have any bands that are without a required
    # selection."*
    #
    # Repertoire became REQUIRED for Live Band on the same day, and the
    # artist editor locks the page until it is set. Without this every
    # existing Live Band artist would meet a locked profile on their next
    # visit. "Covers" is the owner's chosen default and the most common
    # answer; an act that plays its own songs edits it.
    #
    # Scoped to Live Band because the other five artist types have no
    # repertoire (a DJ plays recordings), and left alone wherever a value
    # already exists. Deleted rows are included deliberately: a restored
    # artist should come back valid rather than locked.
    try:
        _rep_marker = cursor.execute(
            "SELECT setting_value FROM platform_settings WHERE setting_key = 'backfill_artist_repertoire_done'"
        ).fetchone()
        if not _rep_marker:
            cursor.execute("""
                UPDATE artists
                SET repertoire = 'Covers'
                WHERE artist_type = 'Live Band'
                  AND COALESCE(TRIM(repertoire), '') = ''
            """)
            _rn = cursor.rowcount or 0
            cursor.execute(
                "INSERT INTO platform_settings (setting_key, setting_value) VALUES ('backfill_artist_repertoire_done', 'true')"
            )
            # Commit so the marker sticks even if a later step raises --
            # the same reason the backfill below this one commits here.
            conn.commit()
            import logging as _lg
            _lg.getLogger("gigsfill.db").info(
                f"[MIGRATION] backfilled repertoire='Covers' on {_rn} Live Band artist(s)"
            )
    except Exception as _rep_mig_err:
        import logging as _lg
        _lg.getLogger("gigsfill.db").warning(
            f"[MIGRATION] artist repertoire backfill skipped: {_rep_mig_err}"
        )

    # 2026-08-10: one-shot backfill for require_same_day_approval — copy
    # each venue's owner email_preferences row into the new column so
    # existing behavior is preserved on deploy. Guarded by a marker in
    # platform_settings so it only runs once per install. New venues
    # created after this migration inherit the DEFAULT (1 = require).
    try:
        _marker = cursor.execute(
            "SELECT setting_value FROM platform_settings WHERE setting_key = 'backfill_require_same_day_approval_done'"
        ).fetchone()
        if not _marker:
            # Owner's explicit opt-out (enabled=0) → 0. Anyone else (no row / enabled=1) → 1.
            cursor.execute("""
                UPDATE venues
                SET require_same_day_approval = COALESCE(
                    (SELECT ep.enabled FROM email_preferences ep
                     WHERE ep.user_id = venues.user_id
                       AND ep.notification_type = 'venue_booking_approval_request'
                     LIMIT 1),
                    1
                )
                WHERE deleted_at IS NULL
            """)
            _n = cursor.rowcount or 0
            cursor.execute(
                "INSERT INTO platform_settings (setting_key, setting_value) VALUES ('backfill_require_same_day_approval_done', 'true')"
            )
            # Commit here so the marker sticks even if a later step in
            # setup_database raises. Without this the marker was rolled
            # back on the first deploy and the backfill would rerun on
            # every restart — idempotent for the UPDATE, but noisy.
            conn.commit()
            import logging as _lg
            _lg.getLogger("gigsfill.db").info(
                f"[MIGRATION] backfilled require_same_day_approval on {_n} venues from owner email prefs"
            )
    except Exception as _mig_err:
        import logging as _lg
        _lg.getLogger("gigsfill.db").warning(
            f"[MIGRATION] require_same_day_approval backfill skipped: {_mig_err}"
        )

    # 2026-08-10: retire the per-user opt-out for the approval-request
    # email. It's now fully venue-scoped — the venue-level
    # require_same_day_approval toggle is the only control. Stale
    # email_preferences rows for this notification_type would otherwise
    # silently suppress the email for users who had opted out under the
    # old model, with no way to opt back in (since the UI row is gone).
    # One-shot delete, guarded by its own marker so the DELETE runs
    # exactly once.
    try:
        _marker2 = cursor.execute(
            "SELECT setting_value FROM platform_settings WHERE setting_key = 'retire_venue_booking_approval_request_pref_done'"
        ).fetchone()
        if not _marker2:
            cursor.execute(
                "DELETE FROM email_preferences WHERE notification_type = 'venue_booking_approval_request'"
            )
            _dn = cursor.rowcount or 0
            cursor.execute(
                "INSERT INTO platform_settings (setting_key, setting_value) VALUES ('retire_venue_booking_approval_request_pref_done', 'true')"
            )
            conn.commit()
            import logging as _lg
            _lg.getLogger("gigsfill.db").info(
                f"[MIGRATION] deleted {_dn} stale venue_booking_approval_request email prefs "
                "(notification is now fully venue-scoped)"
            )
    except Exception as _mig2_err:
        import logging as _lg
        _lg.getLogger("gigsfill.db").warning(
            f"[MIGRATION] retire_venue_booking_approval_request skipped: {_mig2_err}"
        )

    # 2026-10-06: derive the two-sided fee from the legacy single percent +
    # split mode, once, for databases that predate them. Done here rather
    # than in the defaults above because on an existing install those INSERTs
    # are no-ops, which would leave the new keys absent and the fee resolver
    # falling back to legacy forever. Writing the exact equivalent means the
    # upgrade charges precisely what it charged the day before.
    try:
        _rows = dict(cursor.execute(
            "SELECT setting_key, setting_value FROM platform_settings "
            "WHERE setting_key IN ('platform_fee_percent','platform_fee_split',"
            "'platform_fee_venue_percent','platform_fee_artist_percent')"
        ).fetchall())
        if not _rows.get("platform_fee_venue_percent") and \
           not _rows.get("platform_fee_artist_percent"):
            _total = float(_rows.get("platform_fee_percent") or 10)
            _mode = (_rows.get("platform_fee_split") or "split").strip()
            if _mode == "venue_only":
                _v, _a = _total, 0.0
            elif _mode == "artist_only":
                _v, _a = 0.0, _total
            else:
                _v = _a = _total / 2.0
            for _k, _val in (("platform_fee_venue_percent", _v),
                             ("platform_fee_artist_percent", _a)):
                cursor.execute(
                    "INSERT OR REPLACE INTO platform_settings "
                    "(setting_key, setting_value, description) VALUES (?, ?, ?)",
                    (_k, ("%g" % _val),
                     "Platform fee % for this side (backfilled from the legacy split)")
                )
    except Exception:
        # Never block startup on this; the resolver falls back to the legacy
        # keys, which is the behavior that was already in production.
        pass

    # Commit the settings NOW rather than relying on the commit at the end of
    # setup_database. `_add_columns` issues `cursor.connection.rollback()`
    # after every ALTER that fails, and on an established database every
    # column already exists, so every call rolls back — discarding anything
    # uncommitted on this shared connection. Two `_add_columns` calls run
    # after this point, which is why newly-added default settings silently
    # never appeared on existing installs. Same remedy already used for the
    # transactions unique index further down.
    try:
        conn.commit()
    except Exception:
        pass

    # ==========================================
    # FLYERS
    # ==========================================
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS flyers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            venue_id INTEGER,
            gig_id INTEGER,
            artist_id INTEGER,
            name TEXT,
            canvas_data TEXT DEFAULT '{}',
            thumbnail_data TEXT DEFAULT '',
            is_template INTEGER DEFAULT 0,
            size_preset TEXT DEFAULT 'instagram_post',
            width INTEGER DEFAULT 1080,
            height INTEGER DEFAULT 1350,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    """)
    _add_columns(cursor, "flyers", [
        "size_preset TEXT DEFAULT 'instagram_post'",
        "width INTEGER DEFAULT 1080",
        "height INTEGER DEFAULT 1350",
        "thumbnail_data TEXT DEFAULT ''",
    ])
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_flyers_venue_id ON flyers(venue_id)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_flyers_gig_id ON flyers(gig_id)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_flyers_is_template ON flyers(is_template)")

    # ==========================================
    # PUBLIC_ACTIVITY (Analytics)
    # ==========================================
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS public_activity (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_type TEXT NOT NULL,
            event_data TEXT,
            city TEXT,
            state TEXT,
            venue_id INTEGER,
            artist_id INTEGER,
            gig_id INTEGER,
            ip_hash TEXT,
            user_agent TEXT,
            session_id TEXT,
            referrer TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (venue_id) REFERENCES venues(id),
            FOREIGN KEY (artist_id) REFERENCES artists(id),
            FOREIGN KEY (gig_id) REFERENCES gigs(id)
        )
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_public_activity_event_type ON public_activity(event_type)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_public_activity_city ON public_activity(city)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_public_activity_created_at ON public_activity(created_at)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_public_activity_session ON public_activity(session_id)")

    # Traffic from an admin — i.e. the founder checking his own site. Kept
    # rather than discarded, because "did my own change work" is a real
    # question, but excluded from every number by default: one row of his
    # own browsing held 315 events and skewed every count on the tab.
    _add_columns(cursor, "public_activity", [
        "is_internal INTEGER DEFAULT 0",
        # Derived from the caller's address at ingest, which is then
        # discarded — see backend/services/geoip.py. A guess at the metro
        # area, deliberately separate from the `city`/`state` columns above,
        # which hold the city a visitor actually typed into the gig search.
        "geo_city TEXT",
        "geo_region TEXT",
        "geo_country TEXT",
        "geo_country_code TEXT",
        # The owning network. The only thing that tells a crawler from a
        # person when the crawler sends an ordinary browser user-agent —
        # a Facebook proxy did exactly that on 2026-10-09.
        "net_org TEXT",
        # Classified once at ingest rather than re-derived in every query.
        # 1 when the user-agent is a known crawler OR the owning network is a
        # datacenter (see traffic_trails.is_bot and geoip.is_datacenter). Both
        # checks live in Python, so putting the verdict in a column keeps the
        # regexes in one place instead of copying them into SQL that would
        # quietly drift. Mirrors how `is_internal` already works. 2026-10-20.
        "is_bot INTEGER DEFAULT 0",
        # Race-free de-duplication. The endpoint also does a SELECT-then-INSERT
        # check, which catches events a second or two apart, but cannot catch
        # two that arrive in the SAME second: with two uvicorn workers each
        # reads before the other commits and both insert. Observed on
        # 2026-10-26, where a service-worker re-navigation fired every
        # top-level tracker twice. This column carries
        # session|event_type|payload|5s-bucket and a UNIQUE index makes the
        # second insert fail instead of racing. The two mechanisms are
        # complementary: the index cannot catch a pair that straddles a bucket
        # boundary, and the SELECT can.
        "dedupe_key TEXT",
        # WHO it was, when we know. Resolved from the session cookie at
        # ingest, so every `app_*` event — which can only happen behind a
        # login — carries the account that produced it. Anonymous homepage
        # traffic leaves it NULL, which is the normal case and not a gap.
        #
        # Why this is worth a column rather than a join: the trail panel used
        # to show a visit as a hashed address and a guessed metro, so a real
        # signed-up artist reading his own page was indistinguishable from a
        # stranger. `login_events.ip_hash` can recover the identity for rows
        # written before this column existed, but that is an inference from
        # a shared address and goes wrong on a household or an office; this
        # is the account itself. 2026-10-27.
        "user_id INTEGER",
    ])
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_public_activity_user "
                   "ON public_activity(user_id)")
    cursor.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_public_activity_dedupe "
                   "ON public_activity(dedupe_key) WHERE dedupe_key IS NOT NULL")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_public_activity_internal "
                   "ON public_activity(is_internal)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_public_activity_isbot "
                   "ON public_activity(is_bot)")

    # Somebody searched a city GigsFill has nothing in, and said they want
    # to hear when that changes. Two jobs: it turns a dead-end search into
    # a lead instead of a bounce, and the rows add up to a demand map —
    # the cities to go find venues in, ranked by people who already looked.
    # `role` records which button they came from, because an artist waiting
    # in a town and a venue waiting in a town are worth very different
    # follow-ups.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS coverage_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT NOT NULL,
            city TEXT,
            state TEXT,
            role TEXT,
            mile_radius INTEGER,
            session_id TEXT,
            notified_at DATETIME,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_coverage_city ON coverage_requests(city, state)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_coverage_created ON coverage_requests(created_at)")
    # One row per person per town. A repeat submit should read as "you're
    # already on the list", not quietly stack duplicates that inflate the
    # demand map.
    cursor.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_coverage_unique "
                   "ON coverage_requests(email, city, state)")

    # The venue outreach list — every room within driving distance that
    # already books live music, and where we are with each one. Admin-only:
    # a working list, not site content. Seeded once from
    # services/venue_prospect_seed.py and owned by whoever works it after
    # that, so a row deleted on purpose stays deleted.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS venue_prospects (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tier TEXT,
            name TEXT NOT NULL,
            city TEXT,
            address TEXT,
            nights TEXT,
            fit TEXT,
            phone TEXT,
            website TEXT,
            email TEXT,
            contact_name TEXT,
            status TEXT DEFAULT '',
            note TEXT DEFAULT '',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME
        )
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_venue_prospects_tier ON venue_prospects(tier)")
    # 'seed' (from the listings sweep), 'manual' (added by hand), or
    # 'inbound' — a venue that filled in the short form and asked to be
    # contacted. An inbound row is worth more than the other two put
    # together, so it is marked rather than inferred.
    # Test venues. Their gigs stay fully usable for the admin who owns them
    # — bookable, chargeable, everything — but never reach a stranger: 23
    # open $200 gigs at "Venue Demo" were being served by the public API and
    # were bookable by any artist who signed up, which would have had a real
    # musician arranging a Saturday around a test record.
    _add_columns(cursor, "venues", ["is_test INTEGER DEFAULT 0"])

    # 2026-11-23, the owner: *"Master show/hide preference so when new
    # venue is getting setup, they dont appear anywhere on gigsfill. so
    # they can build their page, create gigs, get their calendar set,
    # then when comfortable, the click this setting to Active and their
    # venue goes live on the site."*
    #
    # **DEFAULT 1, and the direction is the whole reason this is one
    # line.** `_add_columns` backfills every existing row with the
    # default, so a `DEFAULT 0` here would hide every venue already on
    # the platform the moment this deployed. The venues that must start
    # hidden are the NEW ones, and that is set where they are created:
    # `models.Venue.is_live` defaults to 0, and both creation paths
    # (`auth.py` signup and `venues.py` add-another) go through the ORM,
    # so neither can forget.
    #
    # NOT `is_test`. That flag means "this venue is not real" and does
    # three more things: it redirects the venue's mail to the platform
    # admin (`services/demo_mail`), makes a payment method impossible
    # (`billing_mode`), and drops it out of analytics. A venue setting
    # itself up is real -- it needs its mail delivered and its card
    # accepted -- so reusing that flag would have a venue go live with
    # no card and with its setup emails silently in the owner's inbox.
    # Same HIDING, different meaning: see `gig_visibility.venue_live_sql`,
    # which both flags feed.
    _add_columns(cursor, "venues", ["is_live INTEGER DEFAULT 1"])
    # Mirrors venues.is_test. Needed because a demo venue's calendar can only
    # show a booked gig by joining a real `artists` row for the name
    # (routes/gigs.py:1491), so placeholder bands have to exist — and without
    # this flag they would appear in the artist directory that real venues
    # browse. 2026-10-14.
    _add_columns(cursor, "artists", ["is_test INTEGER DEFAULT 0"])

    # Every successful login, not just the most recent one. `users.last_login`
    # is a single overwritten column, so it cannot answer the question that
    # matters about a demo handed to a prospect: did they come back? 2026-10-15.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS login_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            email TEXT,
            ip_hash TEXT,
            user_agent TEXT,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_login_events_user "
                   "ON login_events(user_id, created_at)")

    _add_columns(cursor, "venue_prospects", [
        "source TEXT DEFAULT 'seed'",
        # Hand-set call order within a drive-time group. NULL means "never
        # dragged", and those keep falling back to alphabetical, so the list
        # only becomes bespoke where someone has actually said so.
        "sort_order INTEGER",
    ])

    # Header video on the public profile — a short, silent, looping clip
    # behind the hero band. Kept as its own columns rather than another
    # `artist_media` type so it can never leak into the media gallery, and
    # so the existing hero image keeps working untouched as the poster
    # frame. See backend/services/hero_video.py.
    for _t in ("artists", "venues"):
        _add_columns(cursor, _t, [
            "hero_video_path TEXT",
            "hero_video_poster TEXT",
            "hero_video_uploaded_at DATETIME",
            # Slow zoom on a still hero — no upload, no transcode, no
            # bandwidth. For most profiles this is the better answer than
            # a video, so it gets its own switch.
            "hero_motion INTEGER DEFAULT 0",
        ])
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_venue_prospects_status ON venue_prospects(status)")

    # Contact log. The prospect row used to carry one overwritable `note`,
    # which is the wrong shape for the job: working a venue is a sequence of
    # conversations — called Tuesday, spoke to the manager Thursday, they
    # want to see it next week — and a single box means each one erases the
    # last. Each entry is dated, because "when did I last call them" is the
    # question this list exists to answer.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS venue_prospect_notes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            prospect_id INTEGER NOT NULL,
            note_date TEXT,
            body TEXT NOT NULL,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (prospect_id) REFERENCES venue_prospects(id) ON DELETE CASCADE
        )
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_vp_notes_prospect "
                   "ON venue_prospect_notes(prospect_id, note_date)")
    # Carry across anything typed into the old single-note box so no
    # conversation is lost to the change in shape.
    try:
        cursor.execute("""
            INSERT INTO venue_prospect_notes (prospect_id, note_date, body)
            SELECT vp.id, date(COALESCE(vp.updated_at, CURRENT_TIMESTAMP)), vp.note
            FROM venue_prospects vp
            WHERE COALESCE(vp.note, '') != ''
              AND NOT EXISTS (SELECT 1 FROM venue_prospect_notes n
                              WHERE n.prospect_id = vp.id)
        """)
        if cursor.rowcount:
            cursor.connection.commit()
            print(f"✅ Migrated {cursor.rowcount} venue prospect notes into the log")
    except Exception as _e:
        print(f"⚠️  Prospect note migration skipped: {_e}")
    try:
        from backend.services.venue_prospect_seed import seed_if_empty
        _planted = seed_if_empty(cursor)
        if _planted:
            # Commit NOW. `_add_columns` issues a rollback after every failed
            # ALTER, and on an established database every column already
            # exists — so every later call would discard this seed. Same trap
            # that silently dropped new default settings for months.
            cursor.connection.commit()
            print(f"✅ Seeded {_planted} venue prospects")
    except Exception as _e:
        print(f"⚠️  Venue prospect seed skipped: {_e}")

    # ==========================================
    # VENUE PAYMENT OVERRIDES (Admin Free Trial)
    # ==========================================
    cursor.execute("""
        -- Jun 19 2026: queue of pending open-gig notifications collapsed
        -- into a single daily email per artist. Detection (the hourly
        -- scheduler — process_open_gig_notifications) enqueues here
        -- instead of sending. The morning digest job (send_daily_artist_digest)
        -- groups by user, renders one email per venue, sends, and marks
        -- sent_at. Unique constraint on (user_id, gig_id, notification_key)
        -- means re-detection across hours/days is a no-op.
        CREATE TABLE IF NOT EXISTS artist_email_digest_queue (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            artist_id INTEGER NOT NULL,
            gig_id INTEGER NOT NULL,
            venue_id INTEGER NOT NULL,
            notification_key TEXT NOT NULL,
            via_radius INTEGER DEFAULT 0,
            queued_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            sent_at DATETIME,
            UNIQUE(user_id, gig_id, notification_key)
        )
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_digest_queue_unsent ON artist_email_digest_queue(sent_at) WHERE sent_at IS NULL")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_digest_queue_user ON artist_email_digest_queue(user_id, sent_at)")

    # 2026-08-08 audit fix (finding #9): rendered digest snapshots so
    # the user-profile Notifications tab's preview/resend show what
    # was actually sent, not a re-computed reconstruction against
    # current gig fields. `send_daily_artist_digest` writes one row
    # per user per send batch; my_digest_preview / my_digest_resend
    # read from here. Kept separate from the per-gig queue since the
    # subject/body_html are per-batch, not per-row.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS artist_email_digest_snapshot (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            sent_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            subject TEXT,
            body_html TEXT,
            open_count INTEGER DEFAULT 0,
            booked_count INTEGER DEFAULT 0,
            nearby_count INTEGER DEFAULT 0
        )
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_digest_snapshot_user ON artist_email_digest_snapshot(user_id, sent_at DESC)")

    # VENUE WEEKLY DIGEST — the claim, and what went out.
    #
    # 2026-12-01. `UNIQUE(venue_id, week)` is the whole point: the send is
    # claimed by an atomic INSERT OR IGNORE before anything is mailed, so a
    # venue gets at most ONE of these a week however often the hourly tick
    # runs and whichever of two scheduler processes gets there first. The
    # draft nag keys the same idea on `gig_email_log`'s (gig, key) through
    # `_claim_once`, which needs an anchor GIG; a digest is about the venue
    # and its anchor would change mid-week as nights get booked, which is a
    # second send.
    #
    # `week` is ISO '%G-W%V' resolved in the VENUE's own zone, so the Monday
    # a week turns over is the venue's Monday.
    #
    # The body is kept so the operator can read what a venue was actually
    # sent -- `email_log` records the subject and template key but not the
    # content -- and is NULLed out after 120 days by the sender, which keeps
    # the claim row (tiny, and needed for ever) without keeping the HTML.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS venue_digest_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            venue_id INTEGER NOT NULL,
            week TEXT NOT NULL,
            subject TEXT,
            body_html TEXT,
            booked_count INTEGER DEFAULT 0,
            attention_count INTEGER DEFAULT 0,
            recipient_count INTEGER DEFAULT 0,
            sent_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(venue_id, week)
        )
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_venue_digest_log_venue "
                   "ON venue_digest_log(venue_id, sent_at DESC)")
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS venue_default_fees (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            venue_id INTEGER NOT NULL,
            artist_type VARCHAR NOT NULL,
            lineup VARCHAR,
            pay_cents INTEGER NOT NULL,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (venue_id) REFERENCES venues(id)
        )
    """)
    # 2026-11-15: a venue's standing rate card -- one cell per
    # (artist_type, lineup). Nine cells, not 24: only 'Live Band' splits
    # into Solo/Duo/Trio/Full Band, and the other five artist types carry
    # one fee each with lineup NULL.
    #
    # Read ONLY when creating a gig, to prefill that gig's own ladder.
    # Nothing reads it at display or booking time -- see
    # backend/services/gig_pay.py for why the gig keeps its own copy.
    #
    # No UNIQUE constraint: `set_rate_card` replaces a venue's rows
    # wholesale, so a partial unique index would only add an engine
    # difference to maintain across SQLite and Postgres for a guarantee the
    # write path already provides.
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_venue_default_fees_venue
            ON venue_default_fees(venue_id)
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS venue_payment_overrides (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            venue_id INTEGER NOT NULL UNIQUE,
            payments_suspended BOOLEAN DEFAULT TRUE,
            suspended_by INTEGER,
            suspended_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            notes TEXT,
            FOREIGN KEY (venue_id) REFERENCES venues(id),
            FOREIGN KEY (suspended_by) REFERENCES users(id)
        )
    """)
    # Additive columns for the off-platform-pay flagging system:
    # - fee_pct_override: if NOT NULL, overrides platform_fee_percent
    #   for THIS venue's bookings (admin tool to recoup lost revenue
    #   from venues that route real pay off-platform via $0 listings).
    # - zero_pay_booking_count: running counter of bookings made with
    #   amount_cents=0 (flat-$0 or pure-door no-guarantee). Auto-bumped
    #   by _flag_zero_pay_booking() on every such booking event.
    # - last_zero_pay_at: timestamp of the most recent $0 booking so
    #   admin can sort flagged venues by recency.
    # - billing_mode: how this venue is billed. NULL/'full_service' is the
    #   default — GigsFill charges the venue's card for gig pay + fee and
    #   pays the artist. 'self_pay' means the venue pays its artists
    #   DIRECTLY, outside the platform, and GigsFill charges only a
    #   platform fee for the booking tools. Added 2026-11-09.
    #
    #   `payments_suspended` keeps its existing meaning — "do not move money
    #   for this venue's gigs" — and is read in several places, so it is
    #   left alone. The two combine:
    #     suspended=1, billing_mode NULL        -> free trial, no fee at all
    #     suspended=1, billing_mode 'self_pay'  -> self-pay, a fee accrues
    #   Self-pay therefore reuses the booking path that already skips Stripe
    #   rather than introducing a second one.
    _add_columns(cursor, "venue_payment_overrides", [
        "fee_pct_override REAL",
        "zero_pay_booking_count INTEGER DEFAULT 0",
        "last_zero_pay_at DATETIME",
        "billing_mode TEXT",
        "billing_mode_set_by INTEGER",
        "billing_mode_set_at DATETIME",
    ])

    conn.commit()
    conn.close()
    
    # Create additional tables with separate connection (avoids lock issues)
    conn2 = _setup_conn()
    c2 = conn2.cursor()
    
    # EMAIL LOG — every message that leaves, recorded where it leaves from.
    #
    # 2026-11-13. There was no record of platform mail at all. `gig_email_log`
    # is the scheduler's blast dedup, `venue_email_history` covers only the
    # Email Center, and everything else -- booking confirmations, payment
    # notices, verification, reminders, holds -- existed solely as journald
    # lines that rotate away. The owner: "it would be good for me to easily
    # see what emails went out, when and to whom."
    #
    # Written by `email_service._smtp_send`, which is the one function every
    # one of the 32 send sites passes through, so a new feature cannot send
    # mail without appearing here. Logging never raises: a failure to record
    # a message must not stop it being sent.
    c2.execute("""
        CREATE TABLE IF NOT EXISTS email_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sent_at DATETIME NOT NULL,
            to_email TEXT,
            from_email TEXT,
            subject TEXT,
            -- Known when the send came through send_notification_email;
            -- NULL for hand-built messages (the gig reminder, password
            -- resets) that call the transport directly.
            template_key TEXT,
            user_id INTEGER,
            -- 'sent' or 'failed'. A failure is the row worth having.
            status TEXT NOT NULL DEFAULT 'sent',
            error TEXT,
            -- 'zoho' (the HTTPS API, which is production) or 'smtp'.
            transport TEXT
        )
    """)
    c2.execute("CREATE INDEX IF NOT EXISTS idx_email_log_sent ON email_log (sent_at DESC)")
    c2.execute("CREATE INDEX IF NOT EXISTS idx_email_log_to ON email_log (to_email)")
    c2.execute("CREATE INDEX IF NOT EXISTS idx_email_log_tpl ON email_log (template_key)")

    # VENUE BILLING MODE HISTORY — what arrangement a venue was on, when.
    #
    # 2026-11-12. `venue_payment_overrides.billing_mode` answers "what is it
    # now"; this answers "what was it at 9:59pm last Friday", which is the
    # question that decides whether a gig gets charged to the venue's card
    # or billed as a self-pay booking fee.
    #
    # The rule the owner set: **the arrangement in force when the gig ENDS
    # governs that gig.** A venue watching the show can change its mind up
    # to the last minute and the site honours it; changing it afterwards
    # does not reach back. Deriving that from `billing_mode_set_at` alone
    # works only until a venue changes twice, so the changes are kept.
    #
    # Append-only. Nothing updates or deletes a row here: it is the audit
    # trail for an arrangement about money, and `mode_at()` reads it.
    c2.execute("""
        CREATE TABLE IF NOT EXISTS venue_billing_mode_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            venue_id INTEGER NOT NULL,
            -- 'full_service' or 'self_pay'. A free trial is NOT a mode here;
            -- it lives in venue_payment_overrides.payments_suspended with a
            -- NULL billing_mode and is handled on its own branch.
            mode TEXT NOT NULL,
            changed_at DATETIME NOT NULL,
            changed_by INTEGER,
            -- 'venue' | 'admin' | 'backfill', so a disputed charge can be
            -- traced to who moved the switch.
            source TEXT,
            FOREIGN KEY (venue_id) REFERENCES venues(id)
        )
    """)
    c2.execute("""CREATE INDEX IF NOT EXISTS idx_vbmh_venue_time
                  ON venue_billing_mode_history (venue_id, changed_at)""")
    # Backfill: a venue already on self-pay has no history, and mode_at()
    # would read "full_service" for every past moment and charge a card that
    # was never meant to be charged. One row each, stamped at the time the
    # mode was set (or now, for the rows that predate that column).
    try:
        c2.execute("""
            INSERT INTO venue_billing_mode_history (venue_id, mode, changed_at, source)
            SELECT vpo.venue_id, 'self_pay',
                   COALESCE(vpo.billing_mode_set_at, CURRENT_TIMESTAMP), 'backfill'
              FROM venue_payment_overrides vpo
             WHERE LOWER(COALESCE(vpo.billing_mode, '')) = 'self_pay'
               AND NOT EXISTS (SELECT 1 FROM venue_billing_mode_history h
                                WHERE h.venue_id = vpo.venue_id)
        """)
    except Exception as _bf:
        print(f"[schema] billing-mode backfill skipped: {_bf}")

    # VENUE PAYMENT REMINDER LOG — the morning-of "who pays tonight" mail.
    # UNIQUE on gig_id is the whole dedup: the scheduler loop runs every ten
    # minutes and would otherwise send this six times an hour.
    c2.execute("""
        CREATE TABLE IF NOT EXISTS venue_payment_reminder_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            gig_id INTEGER NOT NULL UNIQUE,
            venue_id INTEGER,
            mode TEXT,
            sent_at DATETIME NOT NULL,
            FOREIGN KEY (gig_id) REFERENCES gigs(id) ON DELETE CASCADE
        )
    """)

    # SELF-PAY INVOICES — one month of a self-pay venue's accrued platform
    # fees, billed in a single charge. See services/self_pay_billing.py.
    c2.execute("""
        CREATE TABLE IF NOT EXISTS self_pay_invoices (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            venue_id INTEGER NOT NULL,
            -- Inclusive date bounds, 'YYYY-MM-DD'. The period a fee belongs
            -- to is decided by the booking's created_at, not the gig date:
            -- the fee is for the act of booking through GigsFill, which has
            -- already happened, and gig dates run months ahead.
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            fee_count INTEGER NOT NULL DEFAULT 0,
            amount_cents INTEGER NOT NULL DEFAULT 0,
            -- open      : built, not yet charged (or rolled forward under the
            --             minimum - see rolled_forward)
            -- paid      : card charged and cleared
            -- failed    : every retry exhausted; venue suspended
            -- void      : admin cancelled it; its fees return to fee_accrued
            status TEXT NOT NULL DEFAULT 'open',
            attempts INTEGER NOT NULL DEFAULT 0,
            last_attempt_at DATETIME,
            failure_reason TEXT,
            stripe_payment_intent_id TEXT,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            paid_at DATETIME,
            notes TEXT,
            FOREIGN KEY (venue_id) REFERENCES venues(id)
        )
    """)
    c2.execute("CREATE INDEX IF NOT EXISTS idx_self_pay_inv_venue "
               "ON self_pay_invoices(venue_id, period_start)")
    c2.execute("CREATE INDEX IF NOT EXISTS idx_self_pay_inv_status "
               "ON self_pay_invoices(status)")
    # One invoice per venue per period. A re-run of the monthly sweep -- a
    # restart, a manual "bill now", two scheduler processes -- must not be
    # able to bill the same month twice.
    c2.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_self_pay_inv_period "
               "ON self_pay_invoices(venue_id, period_start, period_end)")

    # ══════════════════════════════════════════════════════════════
    # ARTIST SHOWCASES — demand before a venue
    # ══════════════════════════════════════════════════════════════
    #
    # An artist announces "we want to play Ventura on Feb 22; who's in?",
    # collects named yes/no/maybe answers from their own people, and walks
    # into a venue with a headcount instead of a promise. See
    # services/artist_contacts.py and routes/showcases.py.
    #
    # Nothing here charges anyone. A reservation is free and is not a
    # ticket: GigsFill's venues make their money at the bar and want
    # bodies, not a ticketed door, and taking money for a show that may
    # not happen is a refund, chargeback and merchant-of-record problem
    # this does not need in order to be useful.

    # The artist's OWN mailing list. Never merged into any platform list,
    # never mailed by a scheduler, never visible to another artist or a
    # venue. artist_id is a hard wall on every read.
    c2.execute("""
        CREATE TABLE IF NOT EXISTS artist_contacts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            artist_id INTEGER NOT NULL,
            email TEXT NOT NULL,
            name TEXT,
            phone TEXT,
            city TEXT,
            state TEXT,
            zip TEXT,
            -- 'paste' (typed or pasted in), 'rsvp' (they answered a
            -- showcase), 'import' (a file)
            source TEXT DEFAULT 'paste',
            -- Unsubscribes are permanent and survive a re-import of the
            -- same list, which artists will do.
            unsubscribed_at DATETIME,
            unsubscribe_reason TEXT,
            bounced INTEGER DEFAULT 0,
            last_emailed_at DATETIME,
            deleted_at DATETIME,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (artist_id) REFERENCES artists(id)
        )
    """)
    c2.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_artist_contacts_unique "
               "ON artist_contacts(artist_id, email)")
    c2.execute("CREATE INDEX IF NOT EXISTS idx_artist_contacts_artist "
               "ON artist_contacts(artist_id)")

    c2.execute("""
        CREATE TABLE IF NOT EXISTS artist_showcases (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            artist_id INTEGER NOT NULL,
            -- The public URL. Random, not sequential: the page is
            -- unauthenticated by design and a guessable id would let
            -- anyone walk every artist's list of who is coming.
            slug TEXT NOT NULL,
            title TEXT,
            pitch TEXT,
            city TEXT,
            state TEXT,
            -- EITHER a fixed date, OR free text like "early July" for the
            -- announce-before-you-have-a-date case. Both may be set once
            -- a date firms up.
            target_date TEXT,
            window_text TEXT,
            venue_name TEXT,
            venue_id INTEGER,
            gig_id INTEGER,
            -- The artist's own calendar row this came from. Distinct from
            -- gig_id: external and GigsFill gig ids overlap, so one column
            -- holding either would silently point at the wrong row.
            external_gig_id INTEGER,
            target_headcount INTEGER,
            -- 'YYYY-MM-DD'. The last day someone may reply. An open-ended
            -- "are you coming?" gets answered later, which means never --
            -- and the artist needs the headcount BEFORE they walk into a
            -- venue, not on the night. After it passes the page says so
            -- and the RSVP endpoint refuses.
            rsvp_deadline TEXT,
            -- gathering | confirmed | cancelled | past
            status TEXT DEFAULT 'gathering',
            closed_at DATETIME,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (artist_id) REFERENCES artists(id)
        )
    """)
    c2.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_showcase_slug "
               "ON artist_showcases(slug)")
    c2.execute("CREATE INDEX IF NOT EXISTS idx_showcase_artist "
               "ON artist_showcases(artist_id, status)")
    # CREATE TABLE IF NOT EXISTS will not add a column to a table that
    # already exists, and this one shipped on 2026-11-10 without it.
    _add_columns(c2, "artist_showcases", [
        "rsvp_deadline TEXT",
        "external_gig_id INTEGER",
        # 'HH:MM'. "February 27" tells someone whether they are free;
        # "7:00 PM - 10:00 PM" tells them whether they can come after
        # dinner, which is the question they actually have.
        "start_time TEXT",
        "end_time TEXT",
        # Set when the artist lands a room and turns the showcase into a
        # real date. Kept alongside status so "confirmed when?" is
        # answerable later.
        "confirmed_at DATETIME",
        # The street, once there is a room. city/state above are the town
        # the artist WANTED to play and exist from the moment the
        # showcase does; this is only ever written by announce_venue, and
        # it is mandatory there -- "it's at The Mint" is not an answer to
        # "where do I go on Friday".
        "venue_address TEXT",
    ])
    c2.execute("CREATE INDEX IF NOT EXISTS idx_showcase_ext_gig "
               "ON artist_showcases(external_gig_id)")

    c2.execute("""
        CREATE TABLE IF NOT EXISTS showcase_rsvps (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            showcase_id INTEGER NOT NULL,
            contact_id INTEGER,
            name TEXT,
            email TEXT NOT NULL,
            -- yes | no | maybe. Changeable: someone who said maybe in
            -- January and yes in February is one person, one row.
            answer TEXT NOT NULL DEFAULT 'yes',
            party_size INTEGER DEFAULT 1,
            zip TEXT,
            note TEXT,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (showcase_id) REFERENCES artist_showcases(id)
        )
    """)
    _add_columns(c2, "showcase_rsvps", [
        # WHERE this reply came from, which the artist has to be able to
        # separate (2026-11-21, the owner: the public profile's gig modal
        # now takes replies from anyone who finds the page).
        #
        #   'list'   -- the artist asked them: a blast link, a one-tap
        #               token, or the share URL they handed out
        #   'public' -- a walk-up off the artist's public calendar
        #
        # Not one number, because the number is the whole product: it is
        # what an artist carries to a venue, and "40 people who know us
        # said yes" is a claim they can defend while "52 replies" is not
        # once a stranger can add to it. Written by the ENDPOINT, never
        # from the request body -- a client-supplied source is a claim the
        # client makes about itself.
        "source TEXT DEFAULT 'list'",
    ])
    c2.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_rsvp_unique "
               "ON showcase_rsvps(showcase_id, email)")
    c2.execute("CREATE INDEX IF NOT EXISTS idx_rsvp_showcase "
               "ON showcase_rsvps(showcase_id, answer)")

    # One row per send, for the rate limit and so an artist can see what
    # they have already sent to whom.
    c2.execute("""
        CREATE TABLE IF NOT EXISTS artist_blasts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            artist_id INTEGER NOT NULL,
            showcase_id INTEGER,
            subject TEXT,
            body TEXT,
            recipient_count INTEGER DEFAULT 0,
            sent_count INTEGER DEFAULT 0,
            failed_count INTEGER DEFAULT 0,
            sent_at DATETIME,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (artist_id) REFERENCES artists(id)
        )
    """)
    c2.execute("CREATE INDEX IF NOT EXISTS idx_artist_blasts_artist "
               "ON artist_blasts(artist_id, created_at)")
    # 2026-11-11: WHO was picked, as a JSON array of artist_contacts ids.
    # NULL means everyone mailable, which is not the same as an empty
    # list and must stay distinguishable: the next send offers last
    # time's selection back, and "everyone" has to come back as everyone
    # even after the list has grown.
    _add_columns(c2, "artist_blasts", ["recipient_ids TEXT"])

    # Venues an artist has pitched with a showcase's headcount. One row
    # per send, so the artist can see who they have already asked -- the
    # fastest way to look unprofessional is to pitch the same booker
    # twice in a week without knowing it.
    c2.execute("""
        CREATE TABLE IF NOT EXISTS showcase_venue_pitches (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            artist_id INTEGER NOT NULL,
            showcase_id INTEGER NOT NULL,
            venue_name TEXT,
            venue_email TEXT NOT NULL,
            contact_name TEXT,
            subject TEXT,
            body TEXT,
            yes_count INTEGER DEFAULT 0,
            maybe_count INTEGER DEFAULT 0,
            sent INTEGER DEFAULT 0,
            failure_reason TEXT,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (artist_id) REFERENCES artists(id)
        )
    """)
    c2.execute("CREATE INDEX IF NOT EXISTS idx_venue_pitch_showcase "
               "ON showcase_venue_pitches(showcase_id)")
    # 2026-11-24: a pitch is a question, so it has an answer. The token
    # is minted before the body renders -- the YES / NO buttons carry it
    # -- and is what the public reply page is allowed to read a pitch by.
    _add_columns(c2, "showcase_venue_pitches", [
        "reply_token TEXT",
        "reply TEXT",                 # 'yes' | 'no', NULL until answered
        "replied_at DATETIME",
        "reply_note TEXT",            # the venue's own line back
    ])
    c2.execute("CREATE INDEX IF NOT EXISTS idx_venue_pitch_reply_token "
               "ON showcase_venue_pitches(reply_token)")
    # 2026-11-24: the terms the venue agreed to on the way to saying yes.
    #
    # The owner: *"have the full gig creation fields here so the venue
    # user fills in pay, can edit the times if they want, choose the
    # lineup they want... make this complete so when Yes is clicked, the
    # gig is actually created on the site... so the gig is in a pending
    # state until this is all done."*
    #
    # They live HERE rather than on a `gigs` row because a gig needs a
    # venue with an owner, and the venue saying yes has no account yet.
    # The pending gig is the artist's own `artist_external_gigs` row --
    # the table that exists for a gig not booked through GigsFill -- and
    # these columns are the agreement that turns it into a real gig the
    # moment the venue's account exists: `venue-create-gigs-init.js`
    # prefills its Confirm screen from them instead of asking twice.
    #
    # `agreed_pay` is REAL and NULLABLE on purpose: NULL is "not
    # answered", 0 is a charity night, a figure is a figure. See
    # `pay_has_three_states` -- `float(x or 0)` collapses the first two.
    # 2026-11-24: WHICH venue opened this pitch.
    #
    # A pitch is addressed to an EMAIL, and the venue that answers it may
    # have no GigsFill account at all -- or an account under a different
    # address, which is the case the owner hit. So until Confirm there was
    # nothing tying the agreed night to a venue, and the only route to it
    # was the `?pitch=` link: *"i chose Venue Demo, it took me to the
    # calendar and that's it. so, i don't see the gig, or anything."*
    #
    # Written the first time `proposal()` resolves for a venue, so the
    # night is findable from that venue's calendar afterwards even if the
    # dialog is dismissed, the link is lost, or the browser eats it.
    _add_columns(c2, "showcase_venue_pitches", ["claimed_venue_id INTEGER"])
    c2.execute("CREATE INDEX IF NOT EXISTS idx_venue_pitch_claimed "
               "ON showcase_venue_pitches(claimed_venue_id)")
    _add_columns(c2, "showcase_venue_pitches", [
        "agreed_pay REAL",
        "agreed_start_time TEXT",     # venue-local naive, like gigs.start_time
        "agreed_end_time TEXT",
        "agreed_band_formats TEXT",   # from the ARTIST's own lineups only
        "agreed_artist_type TEXT",
        "agreed_at DATETIME",
    ])

    # SUPPORT TICKETS
    c2.execute("""
        CREATE TABLE IF NOT EXISTS support_tickets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            user_email TEXT,
            user_name TEXT,
            category TEXT NOT NULL,
            subject TEXT NOT NULL,
            description TEXT NOT NULL,
            status TEXT DEFAULT 'open',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id)
        )
    """)
    # Seed autoincrement so ticket IDs start at 100000.
    # Postgres: use ALTER SEQUENCE. SQLite: seed sqlite_sequence.
    if _IS_POSTGRES:
        try:
            c2.execute("SELECT setval(pg_get_serial_sequence('support_tickets','id'), 99999, true)")
        except Exception:
            pass  # Table may be freshly created; sequence will start at 1 and skip is cosmetic.
    else:
        c2.execute("""
            INSERT OR IGNORE INTO sqlite_sequence (name, seq)
            VALUES ('support_tickets', 99999)
        """)

    # The replies on a ticket, both sides of the thread.
    #
    # Declared here since 2026-12-18. Until then the ONLY thing that
    # created it was `_ensure_support_replies_table` in routes/admin.py,
    # called from four ADMIN endpoints -- while the two USER-facing paths
    # in main.py (`GET /api/support/ticket/{id}`, the link in the
    # confirmation email, and `POST .../reply`) read and wrote it with no
    # guard at all. So on a fresh deploy the first person to open their own
    # ticket got a 500, and stayed broken until an admin happened to open
    # the Support tab. Found by diffing the live database's objects against
    # a schema built from this file: live had five tables this never
    # created, and this was the one whose creator a user cannot reach.
    c2.execute("""
        CREATE TABLE IF NOT EXISTS support_ticket_replies (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ticket_id INTEGER NOT NULL,
            sender_type TEXT NOT NULL DEFAULT 'admin',
            sender_name TEXT,
            sender_email TEXT,
            body TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (ticket_id) REFERENCES support_tickets(id)
        )
    """)
    
    # COMING SOON EMAIL CAPTURE
    c2.execute("""
        CREATE TABLE IF NOT EXISTS coming_soon_emails (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT NOT NULL UNIQUE,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # RECOMMENDATIONS (Recommend GigsFill to others)
    c2.execute("""
        CREATE TABLE IF NOT EXISTS recommendations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            user_name TEXT,
            recipient_email TEXT NOT NULL,
            recipient_name TEXT,
            message TEXT,
            sent_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id)
        )
    """)
    
    # ARTIST INVITATIONS (Venues invite artists to join GigsFill)
    c2.execute("""
        CREATE TABLE IF NOT EXISTS artist_invitations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            venue_id INTEGER NOT NULL,
            venue_name TEXT NOT NULL,
            invited_email TEXT NOT NULL,
            -- 2026-08-07: nullable so delete_account can NULL the FK
            -- while preserving the invitation record for other users.
            invited_by_user_id INTEGER,
            inviter_name TEXT,
            message TEXT,
            -- Status state machine:
            --   pending          → email sent, no action yet
            --   bounced          → SMTP returned 5xx (write bounce_reason)
            --   signed_up        → invitee created a GigsFill account via the token link
            --   preferred_requested → invitee requested preferred status after signup
            --   preferred_approved  → venue approved their preferred request
            --   preferred_denied    → venue denied
            --   declined         → invitee clicked the decline link in the email
            --   expired          → token_expires_at passed
            status TEXT DEFAULT 'pending',
            sent_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            signed_up_at TIMESTAMP,
            signed_up_user_id INTEGER,
            resent_count INTEGER DEFAULT 0,
            last_resent_at TIMESTAMP,
            -- Part 10p: token-based multi-venue invite tracking. One click in the
            -- modal writes N×M rows (N emails × M venues); all rows for one
            -- (email, click) share the same token AND invite_group_id. The token
            -- consumes once (any signup or accept-preferred via that token
            -- updates all sibling rows together). invite_group_id is also kept
            -- on rows where the email was already a GigsFill user — even though
            -- there's no signup link to click, the popup flow still uses it to
            -- group "which venues did Janelle invite Jenny for".
            token TEXT,
            token_expires_at TIMESTAMP,
            invite_group_id TEXT,
            bounce_reason TEXT,
            declined_at TIMESTAMP,
            preferred_requested_at TIMESTAMP,
            FOREIGN KEY (venue_id) REFERENCES venues(id),
            FOREIGN KEY (invited_by_user_id) REFERENCES users(id)
        )
    """)
    # Part 10p audit fix: indexes for the token-based lookups + per-email queries.
    # The live DB was migrated via ALTER+CREATE INDEX; fresh installs need these
    # at table-creation time. Without them, by-token lookups and the 24h dedup
    # check degrade to full table scans as the table grows.
    c2.execute("CREATE INDEX IF NOT EXISTS idx_artist_invitations_token ON artist_invitations(token)")
    c2.execute("CREATE INDEX IF NOT EXISTS idx_artist_invitations_invite_group ON artist_invitations(invite_group_id)")
    c2.execute("CREATE INDEX IF NOT EXISTS idx_artist_invitations_email ON artist_invitations(LOWER(invited_email))")

    conn2.commit()
    conn2.close()
    
    # Third connection for W9 and additional tables
    conn_w9 = _setup_conn()
    c_w9 = conn_w9.cursor()
    
    # ==========================================
    # W9 TAX FORMS
    # ==========================================
    c_w9.execute("""
        CREATE TABLE IF NOT EXISTS w9_forms (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            entity_type TEXT NOT NULL,
            entity_id INTEGER NOT NULL,
            tax_name TEXT NOT NULL,
            business_name TEXT,
            tax_classification TEXT NOT NULL,
            other_classification TEXT,
            exempt_payee_code TEXT,
            fatca_exemption_code TEXT,
            address_line_1 TEXT,
            address_line_2 TEXT,
            city TEXT,
            state TEXT,
            zip_code TEXT,
            tin_type TEXT NOT NULL,
            tin_encrypted TEXT NOT NULL,
            tin_last4 TEXT NOT NULL,
            certified_at TIMESTAMP,
            tax_year INTEGER,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(entity_type, entity_id, tax_year)
        )
    """)
    
    # ==========================================
    # VENUE TAX SETTINGS
    # ==========================================
    c_w9.execute("""
        CREATE TABLE IF NOT EXISTS venue_tax_settings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            venue_id INTEGER NOT NULL UNIQUE,
            require_w9 INTEGER DEFAULT 0,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (venue_id) REFERENCES venues(id)
        )
    """)
    
    # ==========================================
    # 1099 RECORDS
    # ==========================================
    c_w9.execute("""
        CREATE TABLE IF NOT EXISTS tax_1099s (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            venue_id INTEGER NOT NULL,
            artist_id INTEGER NOT NULL,
            tax_year INTEGER NOT NULL,
            total_earnings_cents INTEGER NOT NULL DEFAULT 0,
            gig_count INTEGER DEFAULT 0,
            artist_name TEXT,
            artist_tin_last4 TEXT,
            artist_address TEXT,
            venue_name TEXT,
            venue_address TEXT,
            venue_tin_last4 TEXT,
            status TEXT DEFAULT 'generated',
            sent_at TIMESTAMP,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(venue_id, artist_id, tax_year),
            FOREIGN KEY (venue_id) REFERENCES venues(id),
            FOREIGN KEY (artist_id) REFERENCES artists(id)
        )
    """)
    
    # ==========================================
    # PRO LICENSES (performing rights org licenses per venue)
    # ==========================================
    c_w9.execute("""
        CREATE TABLE IF NOT EXISTS pro_licenses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            venue_id INTEGER NOT NULL,
            pro_name TEXT NOT NULL,
            license_number TEXT,
            expiration_date TEXT,
            license_file_path TEXT,
            -- What this one PRO costs the venue per year, in cents
            -- (2026-12-23). Four PROs means four fees, and the recovery
            -- settings on `venues` work off their SUM -- a venue carrying
            -- ASCAP and BMI pays two licenses, not one.
            annual_fee_cents INTEGER,
            -- Remind this venue before this one expires (2026-12-23).
            -- DEFAULT 1 and NULL is read as 1 everywhere, because the
            -- owner asked for it on by default -- *"so the user is
            -- reminded that this license is expiring"* -- and a row
            -- written before the column existed must not read as
            -- "they switched it off".
            expiry_alerts INTEGER DEFAULT 1,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(venue_id, pro_name),
            FOREIGN KEY (venue_id) REFERENCES venues(id)
        )
    """)

    # One row per reminder actually sent, which is the whole rate limit
    # (2026-12-23). Keyed on the LICENSE, its expiration DATE and the
    # tier, so pushing a renewal out by a year legitimately re-arms all
    # three notices while a sweep that runs hourly sends each of them
    # once. A per-entity claim keyed on something that moves is not a
    # rate limit -- see the `remind_unfinalized_picks` tombstone in
    # `payout_scheduler.py`; this key cannot drift.
    #
    # NO foreign key to `pro_licenses`, deliberately. Every FK to a
    # parent in this tree is `ON DELETE NO ACTION`, so a surviving child
    # row makes the parent's DELETE fail outright -- and `pro_licenses`
    # rows really are deleted, by a venue removing a custom license and
    # by `entity_delete`. These rows are cleaned explicitly in both
    # places instead.
    c_w9.execute("""
        CREATE TABLE IF NOT EXISTS pro_license_alerts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            pro_license_id INTEGER NOT NULL,
            venue_id INTEGER NOT NULL,
            expiration_date TEXT NOT NULL,
            tier TEXT NOT NULL,
            sent_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(pro_license_id, expiration_date, tier)
        )
    """)
    
    conn_w9.commit()
    conn_w9.close()
    
    # Add performance indexes
    conn3 = _setup_conn()
    c3 = conn3.cursor()
    
    # Core lookup indexes
    c3.execute("CREATE INDEX IF NOT EXISTS idx_artists_user_id ON artists(user_id)")
    c3.execute("CREATE INDEX IF NOT EXISTS idx_venues_user_id ON venues(user_id)")
    c3.execute("CREATE INDEX IF NOT EXISTS idx_gigs_venue_id ON gigs(venue_id)")
    c3.execute("CREATE INDEX IF NOT EXISTS idx_gigs_artist_id ON gigs(artist_id)")
    c3.execute("CREATE INDEX IF NOT EXISTS idx_gigs_status ON gigs(status)")
    c3.execute("CREATE INDEX IF NOT EXISTS idx_gigs_date ON gigs(date)")
    c3.execute("CREATE INDEX IF NOT EXISTS idx_gigs_venue_date ON gigs(venue_id, date)")
    c3.execute("CREATE INDEX IF NOT EXISTS idx_gigs_artist_status ON gigs(artist_id, status)")
    c3.execute("CREATE INDEX IF NOT EXISTS idx_gigs_venue_status ON gigs(venue_id, status)")
    c3.execute("CREATE INDEX IF NOT EXISTS idx_preferred_artists_venue ON preferred_artists(venue_id)")
    c3.execute("CREATE INDEX IF NOT EXISTS idx_preferred_artists_artist ON preferred_artists(artist_id)")
    c3.execute("CREATE INDEX IF NOT EXISTS idx_preferred_artists_status ON preferred_artists(status)")
    c3.execute("CREATE INDEX IF NOT EXISTS idx_preferred_artists_venue_artist ON preferred_artists(venue_id, artist_id)")
    c3.execute("CREATE INDEX IF NOT EXISTS idx_notifications_user_id ON notifications(user_id)")
    c3.execute("CREATE INDEX IF NOT EXISTS idx_notifications_user_read ON notifications(user_id, is_read)")
    c3.execute("CREATE INDEX IF NOT EXISTS idx_entity_users_user ON entity_users(user_id)")
    c3.execute("CREATE INDEX IF NOT EXISTS idx_entity_users_entity ON entity_users(entity_type, entity_id)")
    c3.execute("CREATE INDEX IF NOT EXISTS idx_entity_invitations_email ON entity_invitations(invited_email)")
    c3.execute("CREATE INDEX IF NOT EXISTS idx_entity_invitations_entity ON entity_invitations(entity_type, entity_id)")
    c3.execute("CREATE INDEX IF NOT EXISTS idx_users_email ON users(email)")
    c3.execute("CREATE INDEX IF NOT EXISTS idx_artist_media_artist ON artist_media(artist_id)")
    c3.execute("CREATE INDEX IF NOT EXISTS idx_venue_media_venue ON venue_media(venue_id)")
    c3.execute("CREATE INDEX IF NOT EXISTS idx_gig_email_log_gig ON gig_email_log(gig_id)")
    # Add sent_for_date to gig_email_log if not present — allows re-sending when venue changes timing
    _add_columns(c3, "gig_email_log", ["sent_for_date TEXT"])

    # DATA FIX: The open_gig scheduler incorrectly stamped radius_blast_token on gigs
    # for open_gig_4w/2w/1w/36h notifications. That makes is_blast_open=1 on the artist
    # calendar turning all gigs amber. Clear the token from any open gig that was NOT
    # explicitly blasted via the radius_blast process (i.e. last_notification_key is NOT
    # 'radius_blast' or 'cancelled_blast').
    # Audit fix (May 2026 part 10g): ALSO clear frequency_exempt in the same
    # sweep. frequency_exempt=1 is only ever set together with radius_blast_token
    # (see gigs.py:5496/5954/6045). The earlier version of this cleanup nulled
    # the token but left frequency_exempt=1 — an impossible state that made the
    # gig modal treat the gig as bookable by non-preferred artists (the modal's
    # not_preferred check was gated on `not gig_freq_exempt`). Keep the two
    # columns consistent: no token → no exemption.
    try:
        c3.execute("""
            UPDATE gigs
            SET radius_blast_token = NULL,
                frequency_exempt = 0
            WHERE status = 'open'
              AND (radius_blast_token IS NOT NULL OR COALESCE(frequency_exempt, 0) = 1)
              AND id NOT IN (
                  SELECT gig_id FROM gig_email_log
                  WHERE notification_key IN ('radius_blast', 'cancelled_blast')
              )
        """)
        cleared = c3.rowcount
        if cleared:
            import logging as _log
            _log.getLogger("gigsfill.db").info(f"DB fix: cleared radius_blast_token + frequency_exempt from {cleared} non-blast open gigs")
    except Exception as _e:
        pass
    c3.execute("CREATE INDEX IF NOT EXISTS idx_support_tickets_user ON support_tickets(user_id)")
    c3.execute("CREATE INDEX IF NOT EXISTS idx_w9_forms_entity ON w9_forms(entity_type, entity_id)")
    c3.execute("CREATE INDEX IF NOT EXISTS idx_tax_1099s_venue_year ON tax_1099s(venue_id, tax_year)")
    c3.execute("CREATE INDEX IF NOT EXISTS idx_tax_1099s_artist_year ON tax_1099s(artist_id, tax_year)")

    # Affiliate 1099s — separate table because the issuer is the platform
    # (not a venue), payee is a USER (not an artist), and amounts come from
    # affiliate_payouts.status='paid' rather than transactions. Mirrors the
    # tax_1099s shape so the same admin "Send 1099" / status-tracking flow
    # can be reused.
    # Added: May 2026 part 9c — admin-side affiliate 1099 generator
    # previously built an in-memory list and returned JSON without persisting
    # anything; no proof of issuance for IRS audit, no idempotency, no PDF.
    c3.execute("""
        CREATE TABLE IF NOT EXISTS affiliate_tax_1099s (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            affiliate_user_id INTEGER NOT NULL,
            tax_year INTEGER NOT NULL,
            total_earnings_cents INTEGER NOT NULL DEFAULT 0,
            payout_count INTEGER DEFAULT 0,
            recipient_name TEXT,
            recipient_tin_last4 TEXT,
            recipient_address TEXT,
            payer_name TEXT,
            payer_tin_last4 TEXT,
            payer_address TEXT,
            status TEXT DEFAULT 'generated',
            sent_at TIMESTAMP,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(affiliate_user_id, tax_year),
            FOREIGN KEY (affiliate_user_id) REFERENCES users(id)
        )
    """)
    c3.execute("CREATE INDEX IF NOT EXISTS idx_aff_1099s_year ON affiliate_tax_1099s(tax_year)")
    c3.execute("CREATE INDEX IF NOT EXISTS idx_aff_1099s_user ON affiliate_tax_1099s(affiliate_user_id, tax_year)")
    c3.execute("CREATE INDEX IF NOT EXISTS idx_pro_licenses_venue ON pro_licenses(venue_id)")
    c3.execute("CREATE INDEX IF NOT EXISTS idx_pro_license_alerts_venue ON pro_license_alerts(venue_id)")
    
    conn3.commit()
    conn3.close()
    
    # ─── MIGRATION: ensure flyers.venue_id is nullable (for admin site-wide templates) ───
    # SQLite path only: the `PRAGMA + executescript` idiom is SQLite-specific.
    # On Postgres, use plain `ALTER TABLE ... ALTER COLUMN ... DROP NOT NULL`
    # which is idempotent and doesn't require the recreate dance.
    if _IS_POSTGRES:
        try:
            from sqlalchemy import text as _pt
            with engine.begin() as _pg:
                _pg.execute(_pt("ALTER TABLE flyers ALTER COLUMN venue_id DROP NOT NULL"))
        except Exception as _pge:
            import logging as _log
            _log.getLogger("gigsfill.db").info(f"flyers venue_id drop-not-null skip (PG): {_pge}")
    else:
        try:
            import sqlite3 as _sqlite3
            _mc = _sqlite3.connect(str(db_path))
            _mc.row_factory = _sqlite3.Row
            _cur = _mc.cursor()
            # Check if venue_id has a NOT NULL constraint on flyers table
            _tbl_info = _cur.execute("PRAGMA table_info(flyers)").fetchall()
            _venue_col = next((r for r in _tbl_info if r['name'] == 'venue_id'), None)
            if _venue_col and _venue_col['notnull'] == 1:
                # Recreate table without NOT NULL on venue_id
                _cur.executescript("""
                    PRAGMA foreign_keys=OFF;
                    BEGIN;
                    CREATE TABLE IF NOT EXISTS flyers_new (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        venue_id INTEGER,
                        gig_id INTEGER,
                        artist_id INTEGER,
                        name TEXT,
                        canvas_data TEXT DEFAULT '{}',
                        thumbnail_data TEXT DEFAULT '',
                        is_template INTEGER DEFAULT 0,
                        size_preset TEXT DEFAULT 'instagram_post',
                        width INTEGER DEFAULT 1080,
                        height INTEGER DEFAULT 1350,
                        created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
                    );
                    INSERT INTO flyers_new SELECT id, venue_id, gig_id, artist_id, name, canvas_data,
                        COALESCE(thumbnail_data,''), is_template,
                        COALESCE(size_preset,'instagram_post'), COALESCE(width,1080), COALESCE(height,1350),
                        created_at, updated_at FROM flyers;
                    DROP TABLE flyers;
                    ALTER TABLE flyers_new RENAME TO flyers;
                    COMMIT;
                    PRAGMA foreign_keys=ON;
                """)
                _mc.commit()
            _mc.close()
        except Exception as _e:
            import logging as _log
            _log.getLogger("gigsfill.db").warning(f"flyers migration: {_e}")
    
    # ==========================================
    # NEW TABLES: reviews, messages, availability
    # ==========================================
    conn4 = _setup_conn()
    c4 = conn4.cursor()

    c4.execute("""
        CREATE TABLE IF NOT EXISTS artist_reviews (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            -- NULLABLE, and it has to be: a GENERAL review (a venue rating
            -- an artist who played, with no one gig in mind) is stored as
            -- `gig_id IS NULL`, which is also how the code finds and
            -- replaces it. 2026-11-17: this said NOT NULL, so on any
            -- database created from this DDL the venue's Rate Artist button
            -- would 500 on every attempt -- `routes/reviews.py` inserts
            -- NULL. Production never hit it because its table predates this
            -- line and CREATE TABLE IF NOT EXISTS never rewrites one; a
            -- fresh deployment or a Postgres migration would have.
            gig_id INTEGER,
            venue_id INTEGER NOT NULL,
            artist_id INTEGER NOT NULL,
            -- NULLABLE since 2026-12-16, and the whole Jul 2026 "preserve the
            -- authored review" policy depends on it. Account deletion
            -- (routes/me.delete_account, admin_delete_user) clears the author
            -- link and KEEPS the row, so a venue does not lose its five-star
            -- reviews because whoever wrote them closed their account. That
            -- policy had NEVER ONCE EXECUTED: the column was NOT NULL here
            -- and in production, so `SET reviewer_user_id = NULL` raised
            -- IntegrityError every time and the hard-delete fallback beside
            -- it was the only path -- which is the exact bug the Jul 2026
            -- audit wrote that policy to fix. Production's two tables were
            -- rebuilt by hand the same day (1 and 2 rows, verified row-for-
            -- row, indexes recreated), so fresh and live now AGREE; the
            -- fallback stays as the safety net for an unmigrated database
            -- and is the only thing the rating recompute beside it serves.
            reviewer_user_id INTEGER,
            rating INTEGER NOT NULL CHECK(rating BETWEEN 1 AND 5),
            review_text TEXT DEFAULT '',
            is_visible INTEGER DEFAULT 1,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(gig_id, venue_id, artist_id),
            FOREIGN KEY (gig_id) REFERENCES gigs(id),
            FOREIGN KEY (venue_id) REFERENCES venues(id),
            FOREIGN KEY (artist_id) REFERENCES artists(id)
        )
    """)
    c4.execute("CREATE INDEX IF NOT EXISTS idx_reviews_artist ON artist_reviews(artist_id)")
    c4.execute("CREATE INDEX IF NOT EXISTS idx_reviews_venue ON artist_reviews(venue_id)")
    c4.execute("CREATE INDEX IF NOT EXISTS idx_reviews_gig ON artist_reviews(gig_id)")

    c4.execute("""
        CREATE TABLE IF NOT EXISTS review_link_tokens (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            token TEXT UNIQUE NOT NULL,
            direction TEXT NOT NULL,
            gig_id INTEGER NOT NULL,
            venue_id INTEGER,
            artist_id INTEGER,
            user_id INTEGER,
            expires_at DATETIME NOT NULL,
            used_at DATETIME,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # Jul 2026 audit (D-M2): onboarding_visits was referenced by
    # routes/onboarding.py but never created here. Prod picked it up
    # ambiently; fresh installs got 500s on any onboarding endpoint.
    c4.execute("""
        CREATE TABLE IF NOT EXISTS onboarding_visits (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            entity_type TEXT NOT NULL,
            entity_id INTEGER NOT NULL,
            task_key TEXT NOT NULL,
            visited_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(entity_type, entity_id, task_key)
        )
    """)
    c4.execute("CREATE INDEX IF NOT EXISTS idx_onboarding_visits_entity ON onboarding_visits(entity_type, entity_id)")

    # 2026-12-23: `pro_licensing` was added to VENUE_TASKS so a new venue is
    # routed to Settings -> PRO Licensing, which is where the panel moved to.
    # Adding a row to that list makes `all_complete` false again for every
    # venue that had already finished the checklist -- which re-opens the
    # setup popup at them, the exact nag the 2026-11-16 pass went to some
    # lengths to stop. So every venue that existed BEFORE the step did is
    # seeded as having visited it.
    #
    # The date bound is what keeps this from swallowing the new venues the
    # step exists for; `INSERT OR IGNORE` against the table's
    # UNIQUE(entity_type, entity_id, task_key) is what makes re-running it on
    # every startup a no-op. A venue with no `created_at` is an old row, so
    # COALESCE sends it to the seeded side.
    c4.execute("""
        INSERT OR IGNORE INTO onboarding_visits
            (entity_type, entity_id, task_key, visited_at)
        SELECT 'venue', id, 'pro_licensing', CURRENT_TIMESTAMP
          FROM venues
         WHERE COALESCE(created_at, '') < '2026-12-24'
    """)

    # Jul 2026: demo request queue — prospects submit up to 3 preferred
    # time slots; admin gets an email with 3 one-click HMAC-signed accept
    # links, or handles from the admin panel. Preferred slots are stored
    # as JSON so we don't need extra join tables for a simple 3-column
    # structure.
    c4.execute("""
        CREATE TABLE IF NOT EXISTS demo_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            first_name TEXT,
            last_name TEXT,
            email TEXT NOT NULL,
            phone TEXT,
            entity_type TEXT,
            entity_name TEXT,
            city TEXT,
            state TEXT,
            notes TEXT,
            preferred_slots_json TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            scheduled_slot_index INTEGER,
            scheduled_at TEXT,
            admin_notes TEXT,
            reminder_sent_at TEXT,
            history_json TEXT,
            slots_version INTEGER DEFAULT 1,
            meeting_url TEXT,
            admin_suggested_slots_json TEXT,
            outcome_notes TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            responded_at TIMESTAMP
        )
    """)
    # 2026-10-07: a message thread hanging off a demo, so a prospect who
    # cannot get into the call has somewhere to say so and the organiser can
    # answer with a phone number. Both sides write here; `sender` is
    # 'prospect' or 'admin'. Deliberately its own table rather than more
    # columns on demo_requests — this is a list that grows, and the row
    # already carries a history_json for state changes, which is a different
    # thing from correspondence.
    c4.execute("""
        CREATE TABLE IF NOT EXISTS demo_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            demo_request_id INTEGER NOT NULL,
            sender TEXT NOT NULL,
            body TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            read_by_admin INTEGER DEFAULT 0,
            FOREIGN KEY (demo_request_id) REFERENCES demo_requests(id)
        )
    """)
    c4.execute("CREATE INDEX IF NOT EXISTS idx_demo_messages_req "
               "ON demo_messages(demo_request_id, id)")
    # Commit immediately: `_add_columns` rolls this shared connection back
    # after every ALTER that fails, and on an established database every
    # column already exists, so a later call would discard this DDL. Same
    # remedy as the transactions unique index further down.
    try:
        conn4.commit()
    except Exception:
        pass

    # Additive migration: add first_name/last_name + reminder_sent_at to existing installs
    try:
        _dr_cols = {r[1] for r in c4.execute("PRAGMA table_info(demo_requests)").fetchall()}
        if "first_name" not in _dr_cols:
            c4.execute("ALTER TABLE demo_requests ADD COLUMN first_name TEXT")
        if "last_name" not in _dr_cols:
            c4.execute("ALTER TABLE demo_requests ADD COLUMN last_name TEXT")
        # Jul 2026: morning-of reminder. Naive UTC timestamp — stamped
        # when the reminder emails go out so we don't double-send.
        if "reminder_sent_at" not in _dr_cols:
            c4.execute("ALTER TABLE demo_requests ADD COLUMN reminder_sent_at TEXT")
        # 2026-10-07: separate stamp for the admin's 30-minutes-out nudge.
        # Distinct from reminder_sent_at, which is the morning-of email to
        # the prospect — one must not suppress the other.
        if "admin_30m_reminder_sent_at" not in _dr_cols:
            c4.execute("ALTER TABLE demo_requests ADD COLUMN admin_30m_reminder_sent_at TEXT")
        # Jul 18 2026: per-row Teams / Zoom / Meet URL override. When set,
        # this URL is embedded into confirmation + reminder emails + the
        # ICS attachment for THIS demo; otherwise the platform-wide
        # `demo_meeting_url` setting is used as the default.
        if "meeting_url" not in _dr_cols:
            c4.execute("ALTER TABLE demo_requests ADD COLUMN meeting_url TEXT")
        # Jul 18 2026: admin-suggested counter-slots on decline. When
        # admin declines a demo and picks 1-3 alternative times, they
        # land here as a JSON list; the decline email then shows those
        # to the prospect as one-click accept buttons (mirroring the
        # admin's own accept email from the prospect side).
        if "admin_suggested_slots_json" not in _dr_cols:
            c4.execute("ALTER TABLE demo_requests ADD COLUMN admin_suggested_slots_json TEXT")
        # Jul 18 2026: post-demo internal notes. Populated from the
        # outcome modal when admin marks Completed / No Show — free
        # text about how the demo went, follow-up needed, etc. Never
        # shown to the prospect; strictly internal.
        if "outcome_notes" not in _dr_cols:
            c4.execute("ALTER TABLE demo_requests ADD COLUMN outcome_notes TEXT")
        # Jul 18 2026: prospect-driven cancel + reschedule from confirmation email.
        # `history_json` is an append-only JSON array of prior actions
        # (scheduled/rescheduled/cancelled) so we retain an audit trail across
        # many rounds. `slots_version` increments every time preferred_slots
        # changes — it's encoded in admin accept tokens so a stale email link
        # (from before a reschedule) can be rejected with a helpful message.
        if "history_json" not in _dr_cols:
            c4.execute("ALTER TABLE demo_requests ADD COLUMN history_json TEXT")
        if "slots_version" not in _dr_cols:
            c4.execute("ALTER TABLE demo_requests ADD COLUMN slots_version INTEGER DEFAULT 1")
        # Dec 9 2026: the IANA zone the requester picked their times IN.
        # The stored times themselves stay naive PACIFIC -- nine readers
        # depend on that -- so this is for display and for the one case the
        # state cannot answer: a requester who gave no state and chose a
        # zone from the pulldown. NULL means "ask the state", which is
        # correct for every row written before this column existed.
        if "timezone" not in _dr_cols:
            c4.execute("ALTER TABLE demo_requests ADD COLUMN timezone TEXT")
    except Exception:
        pass
    c4.execute("CREATE INDEX IF NOT EXISTS idx_demo_requests_status ON demo_requests(status, created_at)")
    # Reminder scanner index — every scheduler tick reads pending
    # scheduled demos whose reminder hasn't fired yet.
    c4.execute("CREATE INDEX IF NOT EXISTS idx_demo_requests_pending_reminder ON demo_requests(status, reminder_sent_at) WHERE status='scheduled' AND reminder_sent_at IS NULL")

    # Jul 19 2026: lightweight "Send us a note" contact form for
    # not-yet-signed-up visitors — separate from support tickets (which
    # require a login) and from demo_requests (which forces a meeting).
    # Anonymous submitters land here with just name + email + message.
    c4.execute("""
        CREATE TABLE IF NOT EXISTS contact_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            email TEXT NOT NULL,
            message TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'new',
            admin_notes TEXT,
            source_ip TEXT,
            replies_json TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            responded_at TIMESTAMP
        )
    """)
    # `replies_json` may not exist on installs created before Jul 19 — add it.
    try:
        _cm_cols = {r[1] for r in c4.execute("PRAGMA table_info(contact_messages)").fetchall()}
        if "replies_json" not in _cm_cols:
            c4.execute("ALTER TABLE contact_messages ADD COLUMN replies_json TEXT")
    except Exception:
        pass
    c4.execute("CREATE INDEX IF NOT EXISTS idx_contact_messages_status ON contact_messages(status, created_at DESC)")

    c4.execute("""
        CREATE TABLE IF NOT EXISTS venue_reviews (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            gig_id INTEGER,
            venue_id INTEGER NOT NULL,
            artist_id INTEGER NOT NULL,
            -- NULLABLE since 2026-12-16, and the whole Jul 2026 "preserve the
            -- authored review" policy depends on it. Account deletion
            -- (routes/me.delete_account, admin_delete_user) clears the author
            -- link and KEEPS the row, so a venue does not lose its five-star
            -- reviews because whoever wrote them closed their account. That
            -- policy had NEVER ONCE EXECUTED: the column was NOT NULL here
            -- and in production, so `SET reviewer_user_id = NULL` raised
            -- IntegrityError every time and the hard-delete fallback beside
            -- it was the only path -- which is the exact bug the Jul 2026
            -- audit wrote that policy to fix. Production's two tables were
            -- rebuilt by hand the same day (1 and 2 rows, verified row-for-
            -- row, indexes recreated), so fresh and live now AGREE; the
            -- fallback stays as the safety net for an unmigrated database
            -- and is the only thing the rating recompute beside it serves.
            reviewer_user_id INTEGER,
            rating INTEGER NOT NULL CHECK(rating BETWEEN 1 AND 5),
            review_text TEXT DEFAULT '',
            is_visible INTEGER DEFAULT 1,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # The uniqueness `review_links.submit_review_via_token` NAMES in its
    # `ON CONFLICT(gig_id, venue_id, artist_id)` upsert.
    #
    # 2026-12-16: it was declared as a table-level `UNIQUE(...)` inside the
    # CREATE above, and PRODUCTION'S TABLE DOES NOT HAVE IT -- the table
    # predates that line and `CREATE TABLE IF NOT EXISTS` never rewrites an
    # existing one (the same trap the `gig_id` comment on `artist_reviews`
    # records, and the mirror image of `idx_transactions_gig_artist`, which
    # production has and this file does not create). So the artist's review
    # of the venue, submitted from the link in a settlement email, raised
    # `OperationalError: ON CONFLICT clause does not match any PRIMARY KEY or
    # UNIQUE constraint` -- reproducible only in production, and never
    # exercised, since the direction had minted no token since Mar 2026.
    # `artist_reviews` was unaffected: its UNIQUE is real there.
    #
    # Declared as a NAMED index rather than left in the CREATE because that is
    # the only form that reaches a table already in existence. ON CONFLICT
    # resolves against it exactly as it would a table constraint (verified
    # against a copy of production). The clause came OUT of the CREATE in the
    # same change, so one database never ends up with two unique indexes on
    # the same three columns -- unlike a non-unique neighbour, two of THOSE
    # really are duplicates.
    #
    # Note the NULL rule this does not change: a general review is stored
    # `gig_id IS NULL`, and SQLite treats NULLs as distinct in a UNIQUE index,
    # so the ON CONFLICT above can never fire for one. That is why
    # `routes/reviews.py` deletes-then-inserts instead; a token always carries
    # a real gig_id, so this index covers the path that needs it.
    c4.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS idx_venue_reviews_pair
            ON venue_reviews(gig_id, venue_id, artist_id)
    """)

    # ==========================================
    # GIG TEMPLATES — Reusable slot config per venue.
    # ==========================================
    # Venues often program the same shape every week (Friday: 7-9pm Live
    # Band, 9pm-12am DJ). A template stores the slot definitions as JSON
    # so the venue can apply it to any new gig with one click. Field is
    # opaque to the backend — the FE serializes the same shape it sends
    # into POST /api/venues/{id}/gigs (start_time/end_time/pay/
    # artist_type/band_formats/styles per slot).
    # 2026-08-01: artist-owned external gigs (gigs at venues NOT on
    # GigsFill). Artist adds these from their own calendar so their public
    # profile reflects a complete schedule and prospective bookers see
    # they're active. Not surfaced on venue calendars or the city public
    # calendar — those stay GigsFill-native. No pay/status/booking fields;
    # this is a "record what I'm doing" tool, not a booking transaction.
    c4.execute("""
        CREATE TABLE IF NOT EXISTS artist_external_gigs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            artist_id INTEGER NOT NULL,
            venue_name TEXT NOT NULL,
            venue_city TEXT,
            venue_state TEXT,
            venue_address TEXT,
            date TEXT NOT NULL,
            start_time TEXT,
            end_time TEXT,
            notes TEXT,
            created_by_user_id INTEGER,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (artist_id) REFERENCES artists(id)
        )
    """)
    try: c4.execute("CREATE INDEX IF NOT EXISTS idx_artist_external_gigs_artist_date ON artist_external_gigs(artist_id, date)")
    except Exception: pass
    # 2026-08-01: Artist Type / Lineup / Styles tags so the modal can mirror
    # the venue Create Gig visual language and the public calendar can show
    # what kind of gig it was. Stored as scalar text (Artist Type — one of
    # 'Live Band', 'DJ', etc.) + JSON arrays of strings (lineup, styles).
    _add_columns(c4, "artist_external_gigs", [
        "artist_type TEXT",
        "lineup_json TEXT",
        "styles_json TEXT",
        # 2026-08-02: optional flyer upload. Path is relative to
        # /opt/gigsfill/uploads/ext_flyers/. Cron sweep prunes rows where
        # date < now-30d and clears the columns.
        #
        # `flyer_public` is RETIRED (2026-11-10) and no code reads it. It
        # gated the public flyer endpoint behind a "visible to the public"
        # checkbox, which only created a state where an artist had a flyer
        # and could not work out why nobody saw it. Uploading is now the
        # decision to show it. The column stays because dropping one in
        # SQLite means rebuilding the table for no gain; leave it alone.
        "flyer_path TEXT",
        "flyer_public INTEGER DEFAULT 1",
        "flyer_uploaded_at TIMESTAMP",
    ])

    c4.execute("""
        CREATE TABLE IF NOT EXISTS gig_templates (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            venue_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            slots_json TEXT NOT NULL,
            notes TEXT DEFAULT '',
            created_by_user_id INTEGER,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (venue_id) REFERENCES venues(id)
        )
    """)
    c4.execute("CREATE INDEX IF NOT EXISTS idx_gig_templates_venue ON gig_templates(venue_id)")

    c4.execute("""
        CREATE TABLE IF NOT EXISTS gig_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            gig_id INTEGER NOT NULL,
            sender_user_id INTEGER NOT NULL,
            sender_type TEXT NOT NULL CHECK(sender_type IN ('venue', 'artist', 'admin')),
            sender_name TEXT NOT NULL DEFAULT '',
            body TEXT NOT NULL,
            is_read INTEGER DEFAULT 0,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (gig_id) REFERENCES gigs(id),
            FOREIGN KEY (sender_user_id) REFERENCES users(id)
        )
    """)
    # 2026-11-18 audit: both of these were created only by
    # `routes/messages.py:_ensure_gig_messages_table`, a lazy ALTER that runs
    # on four of its own endpoints -- so on a fresh install they existed only
    # once somebody had opened a message thread. `routes/gig_modal.py` reads
    # `sender_entity_id` without triggering that ensure, inside a try/except,
    # which on a new database quietly answered "no prior messages" for every
    # artist. Declared here so the column exists before any reader asks.
    #   sender_entity_id — the artist_id or venue_id that sent it, so a thread
    #                      belongs to an ENTITY and not just a user login.
    #   target_artist_id — for venue→artist messages, which artist it is for,
    #                      which is what keeps a multi-slot gig's threads apart.
    _add_columns(c4, "gig_messages", [
        "sender_entity_id INTEGER",
        "target_artist_id INTEGER",
    ])
    # One-time backfill: which SIDE an old preferred-status notification
    # belongs to (2026-11-17).
    #
    # A request writes two rows -- one for the venue, one for the artist --
    # with the same `notification_type` AND the same `venue_id`. New rows
    # carry `entity_type`/`entity_id` so the two Activity Centers can tell
    # them apart; every row written before that carries NULL, and the venue's
    # center showed BOTH, each with Approve/Deny. Reported twice, the second
    # time after the stamping was already live -- because stamping only fixes
    # rows written after it.
    #
    # The title is the only thing that distinguishes them in legacy data, and
    # both strings are fixed literals from routes/preferred_artists.py.
    # Idempotent: WHERE entity_type IS NULL.
    try:
        c4.execute("""
            UPDATE notifications SET entity_type = 'venue', entity_id = venue_id
             WHERE notification_type = 'preferred_request'
               AND entity_type IS NULL AND venue_id IS NOT NULL
               AND title = 'New Preferred Artist Request'
        """)
        c4.execute("""
            UPDATE notifications SET entity_type = 'artist', entity_id = artist_id
             WHERE notification_type = 'preferred_request'
               AND entity_type IS NULL AND artist_id IS NOT NULL
               AND title = 'Preferred Status Requested'
        """)
    except Exception as _bf:
        print(f"[DB] preferred_request side backfill skipped: {_bf}")

    # Pre-booking messages: a venue and an artist, with NO gig between them
    # (2026-11-17). Deliberately its own table rather than a nullable
    # `gig_messages.gig_id` -- a conversation about whether to book has no
    # gig by definition, while a gig thread wants that NOT NULL and its FK.
    # One authorization rule each instead of one table with two. See the
    # PRE-BOOKING section of routes/messages.py.
    c4.execute("""
        CREATE TABLE IF NOT EXISTS venue_artist_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            venue_id INTEGER NOT NULL,
            artist_id INTEGER NOT NULL,
            sender_user_id INTEGER NOT NULL,
            sender_type TEXT NOT NULL CHECK(sender_type IN ('venue', 'artist', 'admin')),
            sender_name TEXT NOT NULL DEFAULT '',
            body TEXT NOT NULL,
            is_read INTEGER DEFAULT 0,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (venue_id) REFERENCES venues(id),
            FOREIGN KEY (artist_id) REFERENCES artists(id),
            FOREIGN KEY (sender_user_id) REFERENCES users(id)
        )
    """)
    c4.execute("""CREATE INDEX IF NOT EXISTS idx_vam_pair
                  ON venue_artist_messages(venue_id, artist_id, id)""")
    c4.execute("""CREATE INDEX IF NOT EXISTS idx_vam_unread
                  ON venue_artist_messages(is_read, sender_type)""")

    # ── Paying the band: the manager's own ledger (2026-11-17) ───────────────
    #
    # The owner: *"for a venue that pays the gig themselves, either with Free
    # Trial or Venue Pays setting... Status should be user assignable so they
    # can keep track if the venue paid them or not"*, and then the splits
    # tool: *"this could be a useful function for managers... give the band
    # manager an easy way to calculate and track payments to band members
    # after payment has been made. None of this is required, just a tool."*
    #
    # NO MONEY MOVES THROUGH ANY OF THIS. GigsFill neither sends nor verifies
    # these payments; the three tables are a record the band keeps for itself,
    # which is why they hold handles (a Venmo @name is a public identifier,
    # not a credential) and never bank or card details.

    # The act's own money notes for one gig: whether a self-paying venue has
    # actually paid them, and the tips they took that night. The STATUS is
    # only meaningful where GigsFill is not the payer -- for a full-service
    # gig the transaction row is the truth and the status is ignored -- while
    # TIPS apply to any gig, because the band splits tips on a GigsFill-paid
    # night exactly as on any other.
    c4.execute("""
        CREATE TABLE IF NOT EXISTS artist_gig_payment_status (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            artist_id INTEGER NOT NULL,
            gig_id INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK(status IN ('pending', 'paid')),
            marked_at DATETIME,
            marked_by_user_id INTEGER,
            -- 2026-11-17: tips taken that night, entered by the band and
            -- divided along with the gig pay. Not money GigsFill has ever
            -- seen, which is why it is typed rather than derived.
            tips_cents INTEGER DEFAULT 0,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME,
            UNIQUE(artist_id, gig_id),
            FOREIGN KEY (artist_id) REFERENCES artists(id),
            FOREIGN KEY (gig_id) REFERENCES gigs(id)
        )
    """)

    # The band's pay roster, typed once and reused on every gig. Seeded from
    # `entity_users` the first time it is read, because that list already IS
    # the band (the availability calendar treats it the same way), but it is a
    # copy rather than a view: a hired sideman has no GigsFill account, and a
    # member who leaves the account should not vanish from last month's
    # splits.
    c4.execute("""
        CREATE TABLE IF NOT EXISTS artist_band_members (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            artist_id INTEGER NOT NULL,
            user_id INTEGER,
            name TEXT NOT NULL,
            payment_method TEXT DEFAULT 'venmo',
            payment_method_other TEXT,
            payment_handle TEXT,
            sort_order INTEGER DEFAULT 0,
            is_active INTEGER DEFAULT 1,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME,
            FOREIGN KEY (artist_id) REFERENCES artists(id)
        )
    """)
    c4.execute("""CREATE INDEX IF NOT EXISTS idx_abm_artist
                  ON artist_band_members(artist_id, is_active, sort_order)""")
    _add_columns(c4, "artist_gig_payment_status", [
        "tips_cents INTEGER DEFAULT 0",
    ])

    # What each person is owed for ONE gig. Per-gig rather than per-member
    # because the line-up changes -- a duo night is two lines, and the
    # percentages move with it -- and because the name, handle and method are
    # snapshotted here, so changing a handle today does not rewrite what was
    # paid in March.
    c4.execute("""
        CREATE TABLE IF NOT EXISTS gig_band_splits (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            artist_id INTEGER NOT NULL,
            gig_id INTEGER NOT NULL,
            member_id INTEGER,
            name TEXT NOT NULL DEFAULT '',
            payment_method TEXT DEFAULT 'venmo',
            payment_method_other TEXT,
            payment_handle TEXT,
            percent REAL DEFAULT 0,
            amount_cents INTEGER DEFAULT 0,
            paid INTEGER DEFAULT 0,
            paid_date DATE,
            sort_order INTEGER DEFAULT 0,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME,
            FOREIGN KEY (artist_id) REFERENCES artists(id),
            FOREIGN KEY (gig_id) REFERENCES gigs(id)
        )
    """)
    c4.execute("""CREATE INDEX IF NOT EXISTS idx_gbs_gig
                  ON gig_band_splits(artist_id, gig_id, sort_order)""")

    c4.execute("CREATE INDEX IF NOT EXISTS idx_messages_gig ON gig_messages(gig_id)")
    c4.execute("CREATE INDEX IF NOT EXISTS idx_messages_sender ON gig_messages(sender_user_id)")
    c4.execute("CREATE INDEX IF NOT EXISTS idx_messages_unread ON gig_messages(is_read, gig_id)")
    # Jul 2026 audit fix: the FK on gig_messages.gig_id has no ON DELETE
    # CASCADE. SQLite can't ALTER TABLE to change a foreign key without
    # recreating the table (destructive), so instead we install a trigger
    # that mimics the cascade. Every delete path currently re-implements
    # this cleanup by hand; verified 3 orphan rows in prod (ids 49,50,51
    # for deleted gig 487) because the admin cleanup script omitted the
    # table. The trigger closes that hole permanently.
    # Postgres path: use real ON DELETE CASCADE via ALTER (below).
    if _IS_POSTGRES:
        try:
            c4.execute("""
                ALTER TABLE gig_messages
                DROP CONSTRAINT IF EXISTS gig_messages_gig_id_fkey
            """)
            c4.execute("""
                ALTER TABLE gig_messages
                ADD CONSTRAINT gig_messages_gig_id_fkey
                FOREIGN KEY (gig_id) REFERENCES gigs(id) ON DELETE CASCADE
            """)
        except Exception as _pgca:
            import logging as _pgca_log
            _pgca_log.getLogger("gigsfill.db").warning(
                f"gig_messages CASCADE ALTER skip: {_pgca}"
            )
    else:
        try:
            c4.execute("""
                CREATE TRIGGER IF NOT EXISTS trg_cascade_gig_messages_on_gig_delete
                BEFORE DELETE ON gigs
                FOR EACH ROW BEGIN
                    DELETE FROM gig_messages WHERE gig_id = OLD.id;
                END
            """)
        except Exception as _trgm:
            import logging as _trgm_log
            _trgm_log.getLogger("gigsfill.db").warning(
                f"trg_cascade_gig_messages create skip: {_trgm}"
            )
    # Clean up any pre-existing orphan gig_messages rows (safe to run every
    # startup — no-op after first pass). Commit explicitly to survive any
    # later rolled-back exception (see uidx_transactions rationale above).
    try:
        c4.execute("""
            DELETE FROM gig_messages
            WHERE gig_id NOT IN (SELECT id FROM gigs)
        """)
        conn4.commit()
    except Exception:
        pass

    # artist_availability: retired 2026-10-05 when artist-level blackouts were
    # removed. The table is kept (empty, unreferenced) rather than dropped —
    # DROP TABLE is irreversible, the additive _add_columns pattern here has no
    # story for removals, and an empty table costs nothing. Nothing reads or
    # writes it; services/member_availability.py replaced it entirely.

    # Per-user member-level availability (May 21 2026). Sibling to
    # artist_availability — that's band-wide ("the band can't perform"),
    # this is per-member ("Jim Smith can't perform on these dates").
    #   - artist_id NULL → applies to every artist this user is a member of
    #   - artist_id set  → applies only to that specific artist
    # Booking-time: band-level rows hard-block; user-level rows surface
    # as a soft warning that the booking artist can confirm through.
    c4.execute("""
        CREATE TABLE IF NOT EXISTS user_availability (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            artist_id INTEGER,
            blackout_start DATE NOT NULL,
            blackout_end DATE NOT NULL,
            reason TEXT DEFAULT '',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id),
            FOREIGN KEY (artist_id) REFERENCES artists(id)
        )
    """)
    c4.execute("CREATE INDEX IF NOT EXISTS idx_user_availability_user ON user_availability(user_id)")
    c4.execute("CREATE INDEX IF NOT EXISTS idx_user_availability_artist ON user_availability(artist_id)")
    c4.execute("CREATE INDEX IF NOT EXISTS idx_user_availability_dates ON user_availability(blackout_start, blackout_end)")

    # ── Member days off (2026-10-04) ───────────────────────────────────────
    # Replaces the date-range + reason forms that fed user_availability.
    # Members now click days on a band calendar, so the natural unit is one
    # row per day and a click is a single INSERT or DELETE — no range
    # splitting, no partial-overlap edits, no reason to type.
    #
    #   artist_id = 0 → every band this user plays in. Set from their own
    #                   profile: "I am out of town that weekend" is a fact
    #                   about the person.
    #   artist_id = N → that band only. Set from the band's own calendar,
    #                   which is how someone booked with one band marks
    #                   themselves unavailable to another.
    #
    # 0 rather than NULL for "all bands" so the UNIQUE index actually bites:
    # both SQLite and Postgres treat NULLs as distinct, so a nullable column
    # here would happily store the same day twice and the toggle would
    # desync from what the calendar shows.
    c4.execute("""
        CREATE TABLE IF NOT EXISTS member_days_off (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            artist_id INTEGER NOT NULL DEFAULT 0,
            day DATE NOT NULL,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id)
        )
    """)
    c4.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_member_days_off_unique "
               "ON member_days_off(user_id, artist_id, day)")
    # The band calendar reads every member's days for a month, so the lookup
    # is by day first.
    c4.execute("CREATE INDEX IF NOT EXISTS idx_member_days_off_day ON member_days_off(day)")
    c4.execute("CREATE INDEX IF NOT EXISTS idx_member_days_off_artist ON member_days_off(artist_id, day)")

    # ── Availability reminder state (2026-10-07) ──────────────────────────
    # One row per member who has been reminded. Two timestamps, because a
    # reminder has two valid outcomes and only one of them is "they marked
    # some days":
    #
    #   last_sent_at — rate limit. Never remind the same person twice in a
    #                  week however many bands they are in.
    #   last_ack_at  — they clicked "I'm all clear" in the email. A member who
    #                  is genuinely free for months has nothing to mark, and
    #                  without this the reminder would chase them forever on
    #                  exactly the evidence that they are available. Suppresses
    #                  for ACK_QUIET_DAYS.
    c4.execute("""
        CREATE TABLE IF NOT EXISTS availability_reminders (
            user_id INTEGER PRIMARY KEY,
            last_sent_at DATETIME,
            last_ack_at DATETIME,
            send_count INTEGER NOT NULL DEFAULT 0,
            FOREIGN KEY (user_id) REFERENCES users(id)
        )
    """)


    # One-time: expand the old ranges into day rows. Idempotent — the UNIQUE
    # index makes a re-run a no-op, and it only fires while the old table
    # still has rows, so it costs nothing on every subsequent boot.
    try:
        _old = c4.execute("SELECT user_id, artist_id, blackout_start, blackout_end "
                          "FROM user_availability").fetchall()
        if _old:
            from datetime import date as _date, timedelta as _td
            for _r in _old:
                _uid, _aid, _s, _e = _r[0], _r[1], str(_r[2])[:10], str(_r[3])[:10]
                try:
                    _d = _date.fromisoformat(_s)
                    _last = _date.fromisoformat(_e)
                except ValueError:
                    continue
                # A corrupt range (end before start, or an absurd span) must
                # not spin here.
                if _last < _d or (_last - _d).days > 366:
                    continue
                while _d <= _last:
                    try:
                        c4.execute(
                            "INSERT OR IGNORE INTO member_days_off (user_id, artist_id, day) "
                            "VALUES (?, ?, ?)",
                            (_uid, _aid if _aid else 0, _d.isoformat()))
                    except Exception:
                        pass
                    _d += _td(days=1)
    except Exception:
        pass


    # ── Setlist (2026-09-05) ───────────────────────────────────────────────
    # Per-artist song list shown as a public tab on artist-profile.html and
    # editable from artist-edit.html. One row per song. `display_order` drives
    # the artist's custom sort; public view lets the visitor pick song A-Z /
    # artist A-Z / custom.
    c4.execute("""
        CREATE TABLE IF NOT EXISTS artist_setlist (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            artist_id INTEGER NOT NULL,
            song_title TEXT NOT NULL,
            original_artist TEXT,
            display_order INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (artist_id) REFERENCES artists(id) ON DELETE CASCADE
        )
    """)
    c4.execute("CREATE INDEX IF NOT EXISTS idx_setlist_artist ON artist_setlist(artist_id, display_order)")

    # One live money row per (gig, artist). Named exactly as PRODUCTION has
    # it, because production's copy was created by hand and no code in this
    # repo ever made it: the `_unique`-suffixed index below used to be the
    # one declared here, and the DROP further down retired it as a
    # "redundant duplicate" of idx_transactions_gig_artist_status. It is not
    # a duplicate -- a UNIQUE index is a CONSTRAINT, not a copy of the
    # non-unique composite beside it -- so that DROP left a fresh database
    # with no such rule while the live one enforced it, and the gig-790
    # collision of 2026-12-06 was reproducible only in production.
    # IF NOT EXISTS makes this a no-op there. Keep the DROP below: with both
    # names present the two WOULD be real duplicates, doing double writes.
    # The predicate must stay in step with
    # gig_cleanup._retire_free_trial_row, which closes a cancelled booking's
    # preserved audit row out as `payment_cancelled` precisely to leave this
    # index and free the night for a re-book.
    try:
        c4.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS idx_transactions_gig_artist
            ON transactions(gig_id, artist_id)
            WHERE status NOT IN ('cancelled', 'payment_cancelled')
        """)
    except Exception as _uix_err:
        # A pre-existing duplicate pair would make this fail; say so rather
        # than swallowing it, since the constraint is what production runs on.
        import logging as _uix_log
        _uix_log.getLogger("gigsfill.db").warning(
            f"idx_transactions_gig_artist not created: "
            f"{type(_uix_err).__name__}: {_uix_err}"
        )

    # Perf indexes (Jun 2026 — audit fixes):
    # - transactions composite covers door_settle.py WHERE (gig_id, artist_id, status)
    # - users(calendar_token) covers /api/calendar/{token}.ics lookup (Google polls hourly)
    # - the slug resolver needs nothing here: slugs live in their OWN table,
    #   `vanity_urls(slug PRIMARY KEY, entity_type, entity_id)`, so lookup BY
    #   slug rides the primary key and lookup by entity rides the UNIQUE
    #   `idx_vanity_entity(entity_type, entity_id)` -- both query shapes
    #   `routes/vanity.py` uses. Two `CREATE INDEX ... ON artists(vanity_slug)`
    #   / `venues(vanity_slug)` statements were here, and **no such column has
    #   ever existed on either table** -- wrapped in `try/except: pass`, they
    #   failed silently on every boot since Jun 2026 and were the only two of
    #   this file's 161 declared indexes absent from production (found
    #   2026-12-16 by diffing the declared set against `sqlite_master`). They
    #   cost nothing, which is exactly why nobody noticed; the comment naming
    #   three columns that do not exist is the part that would have cost the
    #   next reader an afternoon.
    # - gig_waitlist(gig_id, offer_sent, offer_expires_at) covers sequential offer cycle
    # - notifications(user_id, created_at DESC) covers /api/notifications sort
    try:
        c4.execute("CREATE INDEX IF NOT EXISTS idx_transactions_gig_artist_status ON transactions(gig_id, artist_id, status)")
    except Exception:
        pass
    # Hot path: payout_scheduler hourly sweep does
    #   SELECT * FROM transactions WHERE status='scheduled' AND scheduled_process_at <= ?
    # At 10K artists × N transactions/month this grows fast. The
    # composite (status, scheduled_process_at) makes the sweep an
    # index-range scan instead of a table scan.
    try:
        c4.execute("CREATE INDEX IF NOT EXISTS idx_transactions_status_scheduled ON transactions(status, scheduled_process_at)")
    except Exception:
        pass
    # Jul 2026 audit fix: partial UNIQUE index prevents two concurrent
    # bookings on the same gig from both creating a venue_charge parent
    # (which would silently double-charge). The existing post-INSERT
    # race-loser cleanup at gigs.py:720 already handles this in the happy
    # path, but it's not atomic — under Postgres two transactions can
    # both pass the SELECT and both INSERT before either commits. This
    # partial index makes the second INSERT fail with IntegrityError,
    # which _create_booking_transaction now catches and re-reads the
    # canonical parent. Both SQLite and Postgres support partial WHERE.
    try:
        c4.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS uidx_transactions_venue_charge_per_gig "
            "ON transactions(gig_id) "
            "WHERE transaction_type = 'venue_charge' AND status != 'payment_cancelled'"
        )
        # Explicit commit here: without it, a later silent rollback in the
        # setup flow (any subsequent statement that raises inside a caught
        # try/except leaves the connection in a rolled-back state at the
        # eventual conn4.commit() call below, dropping my index change).
        # Committing right after guarantees the DDL sticks.
        conn4.commit()
    except Exception as _uix:
        import logging as _uix_log
        _uix_log.getLogger("gigsfill.db").warning(
            f"uidx_transactions_venue_charge_per_gig create skip: {type(_uix).__name__}: {_uix}"
        )

    # Jul 2026 full-site audit: five missing indexes that were causing
    # full-table scans on hot paths + one partial UNIQUE that closes
    # the double-booking race on gig_slots.
    for _idx_stmt in (
        "CREATE INDEX IF NOT EXISTS idx_transactions_parent ON transactions(parent_transaction_id) WHERE parent_transaction_id IS NOT NULL",
        "CREATE INDEX IF NOT EXISTS idx_transactions_self_pay_invoice ON transactions(self_pay_invoice_id) WHERE self_pay_invoice_id IS NOT NULL",
        "CREATE INDEX IF NOT EXISTS idx_transactions_stripe_pi ON transactions(stripe_payment_intent_id)",
        "CREATE INDEX IF NOT EXISTS idx_payment_methods_user ON payment_methods(user_id)",
        "CREATE INDEX IF NOT EXISTS idx_venue_reviews_venue ON venue_reviews(venue_id, is_visible)",
        "CREATE INDEX IF NOT EXISTS idx_gig_email_log_key ON gig_email_log(notification_key, gig_id)",
        # Partial UNIQUE on the hold state — prevents two concurrent
        # accepts on the same slot both writing 'booked' (CLAUDE.md
        # race protection warning that turned out to be un-enforced).
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_gig_slots_hold ON gig_slots(gig_id, artist_id) WHERE status IN ('booked','pending_contract','awaiting_venue_contract','pending_venue_approval')",
    ):
        try:
            c4.execute(_idx_stmt)
        except Exception as _ie:
            import logging as _ie_log
            _ie_log.getLogger("gigsfill.db").warning(
                f"index create skip ({_idx_stmt[:70]}...): {type(_ie).__name__}: {_ie}"
            )
    conn4.commit()

    # Drop the OLD NAME for the unique index created above, which a database
    # migrated from before 2026-12-07 may still carry. Two indexes with the
    # same columns and predicate really would be double writes. This does NOT
    # drop the constraint -- `idx_transactions_gig_artist` is the live name.
    try:
        c4.execute("DROP INDEX IF EXISTS idx_transactions_gig_artist_unique")
        conn4.commit()
    except Exception:
        pass
    try:
        c4.execute("CREATE INDEX IF NOT EXISTS idx_users_calendar_token ON users(calendar_token)")
    except Exception:
        pass
    try:
        c4.execute("CREATE INDEX IF NOT EXISTS idx_waitlist_offer_cycle ON gig_waitlist(gig_id, offer_sent, offer_expires_at)")
    except Exception:
        pass
    try:
        c4.execute("CREATE INDEX IF NOT EXISTS idx_notifications_user_created ON notifications(user_id, created_at)")
    except Exception:
        pass

    extra_settings = [
        ("stripe_processing_fee_percent", "2.9", "Stripe processing fee percentage"),
        ("stripe_per_transaction_fee", "0.30", "Stripe per-transaction fee in dollars"),
    ]
    for setting_key, setting_value, desc in extra_settings:
        try:
            c4.execute(
                "INSERT INTO platform_settings (setting_key, setting_value, description) VALUES (?, ?, ?)",
                (setting_key, setting_value, desc)
            )
        except sqlite3.IntegrityError:
            pass

    # ==========================================
    # GIG WAITLIST
    # ==========================================
    c4.execute("""
        CREATE TABLE IF NOT EXISTS gig_waitlist (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            gig_id INTEGER NOT NULL,
            artist_id INTEGER NOT NULL,
            notified INTEGER DEFAULT 0,
            notified_at DATETIME,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(gig_id, artist_id),
            FOREIGN KEY (gig_id) REFERENCES gigs(id) ON DELETE CASCADE,
            FOREIGN KEY (artist_id) REFERENCES artists(id) ON DELETE CASCADE
        )
    """)
    c4.execute("CREATE INDEX IF NOT EXISTS idx_waitlist_gig ON gig_waitlist(gig_id)")
    c4.execute("CREATE INDEX IF NOT EXISTS idx_waitlist_artist ON gig_waitlist(artist_id)")
    _add_columns(c4, "gig_waitlist", [
        "offer_sent INTEGER DEFAULT 0",
        "offer_sent_at DATETIME",
        "offer_expires_at DATETIME",
        "offer_token TEXT",
        "offer_declined INTEGER DEFAULT 0",
        # Jun 2026: the Hold feature reuses gig_waitlist instead of
        # creating a parallel table. `source='cancellation'` (default,
        # legacy) is the post-cancellation backfill flow. `source='hold'`
        # is venue-initiated at gig creation. `position` is the explicit
        # offer order set by venue at creation (0 = top of waitlist).
        # `reminder_sent_at` tracks the 12h nudge sent during the 24h
        # offer window.
        "source TEXT DEFAULT 'cancellation'",
        "position INTEGER DEFAULT 0",
        "reminder_sent_at DATETIME",
        # added_post_creation=1 for rows added by venue AFTER gig
        # creation via the hold-mgmt panel's '+ Add artist' button.
        # These are reorderable + removable; rows with added=0 (the
        # original waitlist set at gig creation time) are locked.
        "added_post_creation INTEGER DEFAULT 0",
        # 2026-11-20, Phase 3 of venue-controlled booking. A hand-booking
        # venue reads its `source='availability'` rows and PICKS who
        # plays each night -- silently, over days, revisable -- and only
        # then presses Finalize. The owner's hardest requirement is that
        # *"they shouldn't receive any confirmation until Aztec says this
        # schedule is final"*, so picking has to be a stored decision
        # that sends nothing.
        #
        # These three columns are that state, and they are additive and
        # inert by the same argument that made `source='availability'`
        # inert: nothing else in the codebase reads them. `picked_at`
        # NULL means "raised their hand, not chosen". `finalized_at`
        # records the moment the row stopped being a private intention
        # and became a real offer -- at which point `source` flips to
        # 'hold' and the existing hold machinery owns it.
        #
        # See backend/services/venue_lineup.py for the state machine.
        "picked_at DATETIME",
        "picked_slot_id INTEGER",
        "finalized_at DATETIME",
        # 2026-11-23. The venue edited a night acts had already said they
        # could play, and the owner: *"i think we should make them choose
        # yes the change is fine they can still play, or no now they
        # cant play. if no, venue gets alerted and the gig goes back to
        # green and Open."*
        #
        # `reaffirm_needed_at` is stamped when the night changes under an
        # availability row, and cleared when the act answers. While it is
        # set the answer is STALE: the act said yes to a different night.
        # So `finalize` refuses the pick (naming it, like every other
        # skip) and the venue's board shows the pick as unconfirmed --
        # otherwise silence reads as consent for a night nobody agreed
        # to, which is the trap this whole column exists to close.
        #
        # `reaffirmed_at` is the yes. Kept rather than just clearing the
        # first column, because "answered again, on the new shape" is
        # what the board needs to show and what makes a second edit
        # distinguishable from a first.
        "reaffirm_needed_at DATETIME",
        "reaffirmed_at DATETIME",
        # 2026-12-07. The artist's own words when they turn an offer
        # down. The owner: *"when artist declines offer, the splash page
        # just confirms it, but we don't let them enter a reason that the
        # venue will see"*.
        #
        # Free text and OPTIONAL. A decline the act cannot submit without
        # filling in a box is worse than a decline with no reason -- the
        # venue needs the NO far more than it needs the why, and a
        # required field on an email landing page is where somebody gives
        # up and the night sits held.
        #
        # NOT `reason` on `_notify_venue_decline`, which is already taken
        # and means something else: the KIND of ending (`declined` vs
        # `expired`), which decides whether the venue is told the act said
        # no or simply ran out of time.
        "decline_reason TEXT",
    ])

    # gig_cancelled_artists (May 2026 part 9):
    # Track every artist who has cancelled a slot on a gig, so the blast
    # filter can exclude ALL of them — not just the most recent. The legacy
    # `gigs.last_cancelled_artist_id` single-int column overwrites itself on
    # successive cancellations and silently re-includes earlier cancellers
    # in blasts (multi-slot gigs hit this constantly).
    c4.execute("""
        CREATE TABLE IF NOT EXISTS gig_cancelled_artists (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            gig_id INTEGER NOT NULL,
            artist_id INTEGER NOT NULL,
            cancelled_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(gig_id, artist_id),
            FOREIGN KEY (gig_id) REFERENCES gigs(id) ON DELETE CASCADE,
            FOREIGN KEY (artist_id) REFERENCES artists(id) ON DELETE CASCADE
        )
    """)
    c4.execute("CREATE INDEX IF NOT EXISTS idx_cancelled_artists_gig ON gig_cancelled_artists(gig_id)")
    # WHO cancelled — 2026-12-22. This table has always recorded both
    # directions, deliberately: the venue-cancels branch of `cancel_gig`
    # writes it too so the re-blast does not reach the act just removed
    # from the night (see the May 2026 comment at that call site). So the
    # row means "this artist came off this gig", and reading it as "this
    # artist cancelled" is an accurate-sounding sentence saying the
    # opposite of the truth — about a real act's reliability, on the
    # venue's own notes screen.
    #
    # `cancelled_by` is 'artist' | 'venue' | NULL, taken from the value
    # `cancel_gig` has always FORCED to match the caller's real role (it
    # refuses a venue user claiming `cancelled_by="artist"`), so it is an
    # attribution rather than a claim. NULL means a row written before
    # this column existed, and `venue_artist_log` words those neutrally
    # rather than guessing — a guess here is a false accusation.
    _add_columns(c4, "gig_cancelled_artists", [
        "cancelled_by TEXT",
    ])

    # `venue_artist_notes` shipped the same morning without this, so the
    # live table needs the ALTER as well as the CREATE above -- a
    # CREATE TABLE IF NOT EXISTS never alters a table that already exists.
    _add_columns(c4, "venue_artist_notes", [
        "source_key TEXT",
    ])
    # Created HERE and not beside the CREATE TABLE: on a database that
    # already carries the table the column only arrives on the line above,
    # so an index declared earlier would name a column that does not exist.
    try:
        c4.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_venue_artist_notes_src "
                   "ON venue_artist_notes(venue_id, artist_id, source_key) "
                   "WHERE source_key IS NOT NULL")
    except Exception as _vansrc_err:
        import logging as _lg
        _lg.getLogger("gigsfill.db").warning(
            f"[MIGRATION] idx_venue_artist_notes_src skipped: {_vansrc_err}"
        )

    # PRO licensing cost recovery (2026-12-23). `pro_licenses` is created
    # far above with `annual_fee_cents` in its body, which does nothing to a
    # table that already exists -- every live venue's row predates the
    # column. The recovery settings on `venues` go in with the rest of that
    # table's columns; this is the one table whose CREATE had to be edited
    # as well as ALTERed.
    _add_columns(c4, "pro_licenses", [
        "annual_fee_cents INTEGER",
        # SQLite's ADD COLUMN applies its DEFAULT to the rows already
        # there, so every live license is opted IN by this migration --
        # which is the owner's ask. The readers still COALESCE, for a
        # row some other path inserts without naming the column.
        "expiry_alerts INTEGER DEFAULT 1",
        # And this one goes in at 0, so no venue's suggested per-show
        # figure moves because of a migration. No live row carries an
        # annual fee yet, which is what makes that safe as well as right.
        "include_in_recovery INTEGER DEFAULT 0",
    ])
    # The deduction as it was AT BOOKING, on the artist's payout row.
    # `amount_cents` already carries the NET pay, so this column is not
    # what the payout reads -- it is how the artist's Payments tab, the
    # venue's ledger and support can answer "why is this $193 and not
    # $200" a year later, when the venue's settings have moved on. Same
    # snapshot reasoning as `venue_absorbed_artist_fee`: an arrangement
    # the act booked under may not be re-read after the fact.
    _add_columns(c4, "transactions", [
        "pro_license_deduction_cents INTEGER",
    ])

    # Correspondence with a user, as a thread.
    #
    # Nothing recorded who we had actually emailed a *person*. Every email
    # log in this schema is keyed to something else — `gig_email_log` to a
    # gig (and stores only a recipient count, not an identity),
    # `venue_email_history` to a venue, the digest tables to an artist.
    # So "have I talked to this person, and what did I say" had no answer
    # anywhere, which is exactly the question you ask before emailing
    # somebody a second time.
    #
    # `kind` is what makes this worth having rather than a notes field:
    #   'admin'  — we emailed them from the admin panel (body is verbatim)
    #   'user'   — they replied
    #   'note'   — an internal note, never sent
    #   'system' — an automated send (digest, reminder, confirmation)
    # Only the first three are written today. The fourth is why the column
    # exists now rather than later: when a system sender starts logging
    # here it is one INSERT, not a migration, and the thread stops lying
    # by omission about what this person has received from us.
    c4.execute("""
        CREATE TABLE IF NOT EXISTS user_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            kind TEXT NOT NULL DEFAULT 'admin',
            sender_name TEXT,
            subject TEXT,
            body TEXT NOT NULL,
            emailed INTEGER DEFAULT 0,
            admin_user_id INTEGER,
            read_by_admin INTEGER DEFAULT 1,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        )
    """)
    c4.execute("CREATE INDEX IF NOT EXISTS idx_user_messages_user ON user_messages(user_id, id)")

    # A conversation, so a back-and-forth from a year ago stays separate
    # from one started today.
    #
    # Without this every send was its own subject line and its own
    # beginning: replying to somebody opened a second conversation beside
    # the first, and neither the admin panel nor the recipient's inbox
    # could tell they were related. The subject belongs to the thread, not
    # to the message — which is also what makes mail clients group them.
    c4.execute("""
        CREATE TABLE IF NOT EXISTS user_message_threads (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            subject TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            last_message_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        )
    """)
    c4.execute("CREATE INDEX IF NOT EXISTS idx_user_threads_user "
               "ON user_message_threads(user_id, last_message_at DESC)")
    _add_columns(c4, "user_messages", ["thread_id INTEGER"])
    c4.execute("CREATE INDEX IF NOT EXISTS idx_user_messages_thread "
               "ON user_messages(thread_id, id)")

    # An artist telling a venue "I can't play that night", from the
    # Not Available button in a gig reminder email.
    #
    # This is the only artist-initiated suppression in the system. Every
    # other exclusion is something the venue did (a ban), something the
    # schedule implies (already booked, cancelled), or a global per-type
    # opt-out. Without it the only way to stop hearing about one gig is to
    # switch that whole class of email off, which costs the artist every
    # other gig in town.
    #
    # It must be honoured by EVERY path that emails about a gig — the
    # manual reminder, the cancellation blast, the scheduler's 4w/2w/1w
    # windows and the daily digest. Honouring it in only some of them
    # makes the button a lie, which is worse than not offering it.
    c4.execute("""
        CREATE TABLE IF NOT EXISTS gig_artist_declines (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            gig_id INTEGER NOT NULL,
            artist_id INTEGER NOT NULL,
            user_id INTEGER,
            source TEXT DEFAULT 'email',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(gig_id, artist_id),
            FOREIGN KEY (gig_id) REFERENCES gigs(id) ON DELETE CASCADE,
            FOREIGN KEY (artist_id) REFERENCES artists(id) ON DELETE CASCADE
        )
    """)
    c4.execute("CREATE INDEX IF NOT EXISTS idx_gig_declines_gig ON gig_artist_declines(gig_id)")
    c4.execute("CREATE INDEX IF NOT EXISTS idx_gig_declines_artist ON gig_artist_declines(artist_id)")

    # Every manual reminder a venue fires, so the cooldown has something to
    # measure against.
    #
    # `gig_email_log` cannot do this job: it is UNIQUE(gig_id,
    # notification_key), which allows exactly one row ever and so can only
    # express "sent / not sent". A cooldown needs the history.
    c4.execute("""
        CREATE TABLE IF NOT EXISTS gig_reminder_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            gig_id INTEGER NOT NULL,
            venue_id INTEGER NOT NULL,
            user_id INTEGER,
            audience TEXT,
            source TEXT DEFAULT 'manual',
            recipient_count INTEGER DEFAULT 0,
            sent_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (gig_id) REFERENCES gigs(id) ON DELETE CASCADE
        )
    """)
    c4.execute("CREATE INDEX IF NOT EXISTS idx_gig_reminder_gig ON gig_reminder_log(gig_id, sent_at)")
    # `source` arrived after the table did (2026-10-12).
    _add_columns(c4, "gig_reminder_log", ["source TEXT DEFAULT 'manual'"])

    # waitlist_offered: persists token after artist is removed from gig_waitlist
    # so respond_to_offer still works after the row is deleted
    c4.execute("""
        CREATE TABLE IF NOT EXISTS waitlist_offered (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            gig_id INTEGER NOT NULL,
            artist_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            offer_token TEXT UNIQUE NOT NULL,
            offer_expires_at DATETIME NOT NULL,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    """)
    c4.execute("CREATE INDEX IF NOT EXISTS idx_wlo_token ON waitlist_offered(offer_token)")
    c4.execute("CREATE INDEX IF NOT EXISTS idx_wlo_gig ON waitlist_offered(gig_id)")

    # venue_artist_bans: permanent ban — artist can never book at this venue
    c4.execute("""
        CREATE TABLE IF NOT EXISTS venue_artist_bans (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            venue_id INTEGER NOT NULL,
            artist_id INTEGER NOT NULL,
            banned_by INTEGER NOT NULL,
            reason TEXT,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(venue_id, artist_id),
            FOREIGN KEY (venue_id) REFERENCES venues(id) ON DELETE CASCADE,
            FOREIGN KEY (artist_id) REFERENCES artists(id) ON DELETE CASCADE
        )
    """)
    c4.execute("CREATE INDEX IF NOT EXISTS idx_bans_venue ON venue_artist_bans(venue_id)")
    c4.execute("CREATE INDEX IF NOT EXISTS idx_bans_artist ON venue_artist_bans(artist_id)")

    conn4.commit()
    conn4.close()

    # Populate email templates from email_templates.py
    _populate_email_templates(db_path)

    # ==========================================
    # AFFILIATE PROGRAM
    # ==========================================
    conn_aff = _setup_conn()
    c_aff = conn_aff.cursor()

    # affiliate_code column on users
    _add_columns(c_aff, "users", [
        "affiliate_code TEXT",
        "last_login TIMESTAMP",
        # password_changed_at: when set, every session token issued before this
        # timestamp is treated as invalid (forces re-login on every device after
        # password change / reset). See verify_session_token in auth.py.
        "password_changed_at TIMESTAMP",
    ])

    # Backfill affiliate codes for existing users who don't have one
    existing = c_aff.execute("SELECT id FROM users WHERE affiliate_code IS NULL").fetchall()
    import secrets as _secrets
    for (uid,) in existing:
        for _ in range(20):
            code = "AFF-" + _secrets.token_hex(4).upper()
            try:
                c_aff.execute("UPDATE users SET affiliate_code = ? WHERE id = ?", (code, uid))
                break
            except Exception:
                continue
    conn_aff.commit()

    # Unique index on affiliate_code
    c_aff.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_users_affiliate_code ON users(affiliate_code)")

    # Emails sent via Recommend GigsFill
    # Jul 1 2026 R4 audit: `COLLATE NOCASE` is SQLite-only. Drop it on
    # Postgres; enforce case-insensitivity at query time via LOWER()
    # comparisons where the callers use recipient_email in a WHERE clause.
    _collate_clause = "" if _IS_POSTGRES else " COLLATE NOCASE"
    c_aff.execute(f"""
        CREATE TABLE IF NOT EXISTS affiliate_recommend_emails (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sender_user_id INTEGER NOT NULL,
            recipient_email TEXT NOT NULL{_collate_clause},
            recipient_name TEXT,
            sent_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            affiliate_code TEXT NOT NULL,
            clicked INTEGER DEFAULT 0,
            clicked_at TIMESTAMP,
            FOREIGN KEY (sender_user_id) REFERENCES users(id)
        )
    """)
    c_aff.execute("CREATE INDEX IF NOT EXISTS idx_aff_email_recipient ON affiliate_recommend_emails(recipient_email)")
    c_aff.execute("CREATE INDEX IF NOT EXISTS idx_aff_email_sender ON affiliate_recommend_emails(sender_user_id)")

    # Links affiliate user → referred venue
    c_aff.execute("""
        CREATE TABLE IF NOT EXISTS affiliate_referrals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            affiliate_user_id INTEGER NOT NULL,
            venue_id INTEGER NOT NULL UNIQUE,
            linked_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            link_method TEXT NOT NULL DEFAULT 'cookie',  -- cookie | email_match | manual
            initial_rate_percent REAL NOT NULL DEFAULT 1.0,
            reduced_rate_percent REAL NOT NULL DEFAULT 0.5,
            reduced_after_days INTEGER NOT NULL DEFAULT 365,
            manually_linked_by INTEGER,
            FOREIGN KEY (affiliate_user_id) REFERENCES users(id),
            FOREIGN KEY (venue_id) REFERENCES venues(id)
        )
    """)
    c_aff.execute("CREATE INDEX IF NOT EXISTS idx_aff_referrals_user ON affiliate_referrals(affiliate_user_id)")

    # Per-transaction accrued earnings
    c_aff.execute("""
        CREATE TABLE IF NOT EXISTS affiliate_earnings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            affiliate_user_id INTEGER NOT NULL,
            venue_id INTEGER NOT NULL,
            transaction_id INTEGER NOT NULL UNIQUE,
            gig_fee_cents INTEGER NOT NULL,
            rate_percent REAL NOT NULL,
            earned_cents INTEGER NOT NULL,
            quarter TEXT NOT NULL,
            accrued_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            payout_id INTEGER,
            FOREIGN KEY (affiliate_user_id) REFERENCES users(id),
            FOREIGN KEY (venue_id) REFERENCES venues(id),
            FOREIGN KEY (transaction_id) REFERENCES transactions(id)
        )
    """)
    c_aff.execute("CREATE INDEX IF NOT EXISTS idx_aff_earnings_user ON affiliate_earnings(affiliate_user_id)")
    c_aff.execute("CREATE INDEX IF NOT EXISTS idx_aff_earnings_quarter ON affiliate_earnings(quarter)")
    c_aff.execute("CREATE INDEX IF NOT EXISTS idx_aff_earnings_txn ON affiliate_earnings(transaction_id)")

    # Jul 2026 audit fix: affiliate_referrals / affiliate_earnings /
    # affiliate_payouts had ON DELETE CASCADE declared in models.py but
    # NOT in the raw db.py CREATE TABLE — models.py is only used by ORM
    # readers, not for schema, so the FKs on live data lack cascade. Match
    # the intent via triggers on SQLite / ALTER on Postgres. Cascading
    # affiliate rows when a user is deleted is intentional (see
    # delete_account's explicit DELETEs on affiliate_referrals /
    # affiliate_earnings / affiliate_payouts by affiliate_user_id).
    if _IS_POSTGRES:
        for _stmt in (
            "ALTER TABLE affiliate_referrals DROP CONSTRAINT IF EXISTS affiliate_referrals_affiliate_user_id_fkey",
            "ALTER TABLE affiliate_referrals ADD CONSTRAINT affiliate_referrals_affiliate_user_id_fkey FOREIGN KEY (affiliate_user_id) REFERENCES users(id) ON DELETE CASCADE",
            "ALTER TABLE affiliate_referrals DROP CONSTRAINT IF EXISTS affiliate_referrals_venue_id_fkey",
            "ALTER TABLE affiliate_referrals ADD CONSTRAINT affiliate_referrals_venue_id_fkey FOREIGN KEY (venue_id) REFERENCES venues(id) ON DELETE CASCADE",
            "ALTER TABLE affiliate_earnings DROP CONSTRAINT IF EXISTS affiliate_earnings_affiliate_user_id_fkey",
            "ALTER TABLE affiliate_earnings ADD CONSTRAINT affiliate_earnings_affiliate_user_id_fkey FOREIGN KEY (affiliate_user_id) REFERENCES users(id) ON DELETE CASCADE",
            "ALTER TABLE affiliate_earnings DROP CONSTRAINT IF EXISTS affiliate_earnings_transaction_id_fkey",
            "ALTER TABLE affiliate_earnings ADD CONSTRAINT affiliate_earnings_transaction_id_fkey FOREIGN KEY (transaction_id) REFERENCES transactions(id) ON DELETE CASCADE",
            "ALTER TABLE affiliate_payouts DROP CONSTRAINT IF EXISTS affiliate_payouts_affiliate_user_id_fkey",
            "ALTER TABLE affiliate_payouts ADD CONSTRAINT affiliate_payouts_affiliate_user_id_fkey FOREIGN KEY (affiliate_user_id) REFERENCES users(id) ON DELETE CASCADE",
        ):
            try: c_aff.execute(_stmt)
            except Exception as _e:
                import logging as _pge
                _pge.getLogger("gigsfill.db").warning(f"affiliate CASCADE ALTER skip: {_e}")
    else:
        # SQLite triggers — one per (parent, child) delete direction.
        for _stmt in (
            """CREATE TRIGGER IF NOT EXISTS trg_cascade_aff_ref_on_user_del
               BEFORE DELETE ON users FOR EACH ROW BEGIN
                 DELETE FROM affiliate_referrals WHERE affiliate_user_id = OLD.id;
               END""",
            """CREATE TRIGGER IF NOT EXISTS trg_cascade_aff_ref_on_venue_del
               BEFORE DELETE ON venues FOR EACH ROW BEGIN
                 DELETE FROM affiliate_referrals WHERE venue_id = OLD.id;
               END""",
            """CREATE TRIGGER IF NOT EXISTS trg_cascade_aff_earn_on_user_del
               BEFORE DELETE ON users FOR EACH ROW BEGIN
                 DELETE FROM affiliate_earnings WHERE affiliate_user_id = OLD.id;
               END""",
            """CREATE TRIGGER IF NOT EXISTS trg_cascade_aff_earn_on_txn_del
               BEFORE DELETE ON transactions FOR EACH ROW BEGIN
                 DELETE FROM affiliate_earnings WHERE transaction_id = OLD.id;
               END""",
            """CREATE TRIGGER IF NOT EXISTS trg_cascade_aff_payouts_on_user_del
               BEFORE DELETE ON users FOR EACH ROW BEGIN
                 DELETE FROM affiliate_payouts WHERE affiliate_user_id = OLD.id;
               END""",
        ):
            try: c_aff.execute(_stmt)
            except Exception as _e:
                import logging as _sqe
                _sqe.getLogger("gigsfill.db").warning(f"affiliate CASCADE trigger skip: {_e}")

    # Quarterly payout records
    c_aff.execute("""
        CREATE TABLE IF NOT EXISTS affiliate_payouts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            affiliate_user_id INTEGER NOT NULL,
            quarter TEXT NOT NULL,
            total_cents INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'processing',
            stripe_transfer_id TEXT,
            paid_at TIMESTAMP,
            notes TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(affiliate_user_id, quarter),
            FOREIGN KEY (affiliate_user_id) REFERENCES users(id)
        )
    """)
    c_aff.execute("CREATE INDEX IF NOT EXISTS idx_aff_payouts_user ON affiliate_payouts(affiliate_user_id)")
    # 2026-12-18: a payout row is an IMMUTABLE PROMISE -- a fixed amount
    # covering a fixed set of earnings. The Stripe idempotency key is
    # `aff_payout_{id}`, scoped to this row, and Stripe REJECTS a reused key
    # whose parameters changed; so a retry that re-sums the earnings (which
    # only grow) would be refused for ever. Recording which earnings the
    # promised amount covers is what lets a retry send the same figure AND
    # link the same rows. NULL on a legacy row = fall back to this run's SUM.
    _add_columns(c_aff, "affiliate_payouts", [
        "snapshot_max_earning_id INTEGER",
    ])



    # Stripe Connect for affiliate payouts (reuse entity_payment_settings pattern)
    # Ensure recipient_name column exists in existing DBs
    _add_columns(c_aff, "affiliate_recommend_emails", [
        "recipient_name TEXT",
        # 2026-10-15: a recommend sent while the affiliate program is OFF is
        # recorded (the daily send cap counts it, and the admin can still see
        # it) but can never earn a commission. Signup attribution matches on
        # recipient_email alone, so without this flag, re-enabling the program
        # later would retroactively credit every venue that signed up from an
        # email sent during the off period.
        "attributable INTEGER DEFAULT 1",
        # Audit fix (May 2026 part 9c): cap resends per recipient row
        # so an affiliate can't spam the same person every 6 seconds.
        "resend_count INTEGER DEFAULT 0",
        "last_resent_at DATETIME",
        # 2026-10-05: a refused recipient is recorded rather than discarded,
        # so a dead address is distinguishable from one that simply ignored
        # the email. A bounced row never claims the address — see the
        # already-recommended check in routes/affiliate.py.
        "bounce_reason TEXT",
        "bounced_at DATETIME",
        # 2026-12-01: the sender hiding a dead row from their own list. The
        # owner: *"we need a delete button so users can remove dead
        # weight"*.
        #
        # SOFT, and that is the whole point. A row's EXISTENCE is what makes
        # another sender's row read "Claimed by other" -- the
        # `prior_sender_count` subquery in routes/affiliate.py counts earlier
        # sends to the same address by anyone else -- so a hard delete
        # silently promotes somebody else's claim to an address this sender
        # reached first. That is the attribution trap, and it runs in the
        # direction nobody would notice. Hidden from the owner's list,
        # counted for ever by everything that reasons about who got there
        # first.
        "deleted_at DATETIME",
    ])
    _add_columns(c_aff, "entity_payment_settings", [
        "affiliate_stripe_connect_account_id TEXT",
        "affiliate_stripe_connect_onboarding_complete INTEGER DEFAULT 0",
    ])

    # Affiliate settings in platform_settings
    aff_defaults = [
        ("affiliate_rate_percent",         "1.0",   "Affiliate payout rate (%)"),
        ("affiliate_reduced_rate_percent",  "0.5",   "Reduced affiliate rate after cutoff (%)"),
        ("affiliate_reduced_after_days",    "365",   "Days after venue signup before rate reduces"),
        ("affiliate_min_payout_cents",      "5000",  "Minimum quarterly payout threshold (cents)"),
        ("affiliate_1099_threshold_cents",  "60000", "Annual earnings threshold for 1099 (cents)"),
        # FALSE on a fresh database. The program was reviewed on its
        # economics and retired on 2026-10-15 (a $300 gig nets $4.56 of
        # margin and the 1% commission is $3 of it), and production has
        # carried 'false' since 2026-03-12 -- but this default was still
        # "true", so any NEW deploy switched the program back ON and the
        # "Affiliate Perk" block in the Recommend dialog would promise a
        # commission nobody would ever be paid. `affiliate-gate.js` hides
        # every affiliate surface correctly; it just obeys this switch,
        # and the switch was wrong at birth. Found filming the Tell Your
        # Venues video against a throwaway database (2026-12-29).
        #
        # The INSERT below is guarded, so production's own row is
        # untouched: this only ever decides what a fresh install gets.
        ("affiliate_enabled",               "false", "Enable affiliate program"),
        ("affiliate_daily_send_cap",        "50",    "Max recommend-emails per affiliate per 24h (0=unlimited)"),
    ]
    for key, val, desc in aff_defaults:
        try:
            c_aff.execute(
                "INSERT INTO platform_settings (setting_key, setting_value, description) VALUES (?, ?, ?)",
                (key, val, desc)
            )
        except Exception:
            pass

    conn_aff.commit()
    conn_aff.close()

    # ==========================================
    # AUDIT FIX (May 2026 part 6): Idempotency / per-artist approval tables
    # These were created lazily by their callers (gigs.py:_ensure_approval_columns,
    # stripe_connect.py:stripe_webhook); both used SQLite-only PRAGMA
    # introspection that silently failed on Postgres. Declaring here so the
    # tables exist at process start regardless of which codepath runs first.
    # ==========================================
    conn_idem = get_db_connection()
    c_idem = conn_idem.cursor()
    try:
        c_idem.execute("""
            CREATE TABLE IF NOT EXISTS pending_approval_tokens (
                token TEXT PRIMARY KEY,
                gig_id INTEGER NOT NULL,
                artist_id INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                expires_at TEXT,
                reminder_tier_sent INTEGER DEFAULT 0,
                last_weekly_reminder_at TEXT
            )
        """)
        # Additive migration (Jul 2026 audit B-C2): add expires_at to
        # existing installs so replayable approval tokens can't sit
        # valid forever.
        # 2026-09-16: reminder_tier_sent tracks 3d/2d/1d approval-reminder
        # emails so the scheduler doesn't double-send. Values:
        #   0 = none sent; 1 = 3-day sent; 2 = 2-day sent; 3 = 1-day sent.
        # 2026-09-22: last_weekly_reminder_at covers the gap BEFORE the
        # 3d tier opens. A request made 3 weeks out used to get one email
        # at request time then silence for ~18 days. Now it gets a weekly
        # nudge until the gig comes inside 72h, at which point the tier
        # ladder above takes over. NULL means no weekly has fired yet, in
        # which case created_at is the baseline for the first one.
        try:
            _pat_cols = {r[1] for r in c_idem.execute("PRAGMA table_info(pending_approval_tokens)").fetchall()}
            if "expires_at" not in _pat_cols:
                c_idem.execute("ALTER TABLE pending_approval_tokens ADD COLUMN expires_at TEXT")
            if "reminder_tier_sent" not in _pat_cols:
                c_idem.execute("ALTER TABLE pending_approval_tokens ADD COLUMN reminder_tier_sent INTEGER DEFAULT 0")
            if "last_weekly_reminder_at" not in _pat_cols:
                c_idem.execute("ALTER TABLE pending_approval_tokens ADD COLUMN last_weekly_reminder_at TEXT")
        except Exception:
            pass
        c_idem.execute("CREATE INDEX IF NOT EXISTS idx_pending_approval_gig_artist ON pending_approval_tokens(gig_id, artist_id)")
        c_idem.execute("""
            CREATE TABLE IF NOT EXISTS stripe_webhook_events (
                id TEXT PRIMARY KEY,
                event_type TEXT,
                received_at TEXT
            )
        """)
        conn_idem.commit()
    finally:
        conn_idem.close()

def _add_columns(cursor, table, columns):
    """Add columns if they don't exist (ignores duplicate column name).

    Audit fix (May 2026 part 7): catch a broader Exception so Postgres
    `psycopg2.errors.DuplicateColumn` ALSO gets swallowed. Previously only
    `sqlite3.OperationalError` was caught — on PG, every restart after the
    columns existed crashed `setup_database()` and the service refused to
    start. Also issue a rollback after the failed ALTER so the surrounding
    connection isn't left in an aborted-transaction state.

    2026-11-06: commit BEFORE attempting the ALTERs, because that rollback is
    indiscriminate — it discards everything uncommitted on the shared
    connection, not just the statement that failed.

    This made the database impossible to build from scratch. On a fresh file
    `_add_columns(cursor, "venue_email_notifications", ...)` runs before that
    table is created, its ALTER fails, the rollback fires, and every
    `CREATE TABLE` issued since the last commit is thrown away — including
    `preferred_artists`, so `setup_database()` then died on
    `CREATE INDEX ... ON preferred_artists` with "no such table". Existing
    installs never saw it: the tables were already there from an earlier run.

    Committing first makes the pending DDL durable, so a failed ALTER rolls
    back only itself — and a failed ALTER has changed nothing anyway. The
    same remedy is already applied by hand at two points inside
    `setup_database()`; doing it here covers all ~40 call sites instead.
    """
    # Durable-first: see above. Harmless on an established database, where
    # there is nothing pending to commit.
    try:
        cursor.connection.commit()
    except Exception:
        pass
    for col in columns:
        try:
            cursor.execute(f"ALTER TABLE {table} ADD COLUMN {col}")
        except Exception:
            # Column already exists OR ALTER not supported in this context.
            # Roll back the cursor's transaction (PG poisons subsequent
            # statements until rollback after a failed DDL).
            try:
                cursor.connection.rollback()
            except Exception:
                pass

def _populate_email_templates(db_path):
    """Populate email templates - upsert to add any missing templates"""
    conn = _setup_conn()
    cursor = conn.cursor()
    
    try:
        from backend.email_templates import TEMPLATES
        
        for template_key, template in TEMPLATES.items():
            try:
                cursor.execute("""
                    INSERT INTO email_templates (template_key, subject, body)
                    VALUES (?, ?, ?)
                    ON CONFLICT(template_key) DO UPDATE SET
                        subject = excluded.subject,
                        body = excluded.body,
                        updated_at = CURRENT_TIMESTAMP
                """, (template_key, template['subject'], template['body']))
            except Exception:
                pass
        
        conn.commit()
    except ImportError:
        pass
    except Exception:
        pass
    finally:
        conn.close()

# Audit fix (May 2026 part 10c): SQLAlchemy event listener that translates
# every text() query from SQLite syntax to PostgreSQL syntax when running
# on PG. Attached AFTER all helper definitions to avoid forward-ref issues.
# No-op on SQLite (the function is never registered).
if _IS_POSTGRES:
    @event.listens_for(engine, "before_cursor_execute")
    def _pg_translate_text_sql(conn_ev, cursor, statement, parameters, context, executemany):
        # SQLAlchemy already converts our `?` to `%s` for psycopg2 because we
        # built the engine from a postgresql:// URL; what we need to add are
        # the SQLite-specific function patterns (datetime(), strftime(),
        # julianday(), last_insert_rowid(), INSERT OR IGNORE).
        # Avoid double-translating `?` (SQLAlchemy already did it) by only
        # rewriting the function patterns.
        new_statement = _sqlite_to_pg_funcs_only(statement)
        return new_statement, parameters

    def _sqlite_to_pg_funcs_only(sql: str) -> str:
        """Same as _sqlite_to_pg but skips the `?` → `%s` step since
        SQLAlchemy handled that for ORM-issued queries already. Kept in
        sync with `_sqlite_to_pg` (Jul 1 2026 audit R2 caught drift after
        the localtime/time-col rewriters were added only to `_sqlite_to_pg`;
        ORM `text()` queries in preferred_artists.py bypassed them)."""
        if not sql:
            return sql
        import re as _re
        s = sql
        s = _re.sub(
            r'\bINTEGER\s+PRIMARY\s+KEY\s+AUTOINCREMENT\b',
            'SERIAL PRIMARY KEY', s, flags=_re.IGNORECASE
        )
        if _re.search(r'\bINSERT\s+OR\s+IGNORE\b', s, _re.IGNORECASE):
            s = _re.sub(r'\bINSERT\s+OR\s+IGNORE\b', 'INSERT', s, flags=_re.IGNORECASE)
            if not _re.search(r'\bON\s+CONFLICT\b', s, _re.IGNORECASE):
                s = s.rstrip(' ;\n\r\t') + " ON CONFLICT DO NOTHING"
        if _re.search(r'\bINSERT\s+OR\s+REPLACE\b', s, _re.IGNORECASE):
            s = _re.sub(r'\bINSERT\s+OR\s+REPLACE\b', 'INSERT', s, flags=_re.IGNORECASE)
        def _dt_interval(m):
            sign, n, unit = m.group(1), m.group(2), m.group(3).lower()
            unit_map = {'day': 'days', 'days': 'days', 'hour': 'hours', 'hours': 'hours',
                        'minute': 'minutes', 'minutes': 'minutes',
                        'second': 'seconds', 'seconds': 'seconds',
                        'month': 'months', 'months': 'months',
                        'year': 'years', 'years': 'years'}
            unit = unit_map.get(unit, unit)
            return f"(CURRENT_TIMESTAMP {sign} INTERVAL '{n} {unit}')"
        s = _re.sub(
            r"datetime\(\s*'now'\s*,\s*'\s*([+-])\s*(\d+)\s+(\w+)\s*'\s*\)",
            _dt_interval, s, flags=_re.IGNORECASE
        )
        s = _re.sub(
            r"date\(\s*'now'\s*,\s*'\s*([+-])\s*(\d+)\s+(\w+)\s*'\s*\)",
            lambda m: f"(CURRENT_DATE {m.group(1)} INTERVAL '{m.group(2)} {m.group(3)}')",
            s, flags=_re.IGNORECASE
        )
        s = _re.sub(r"datetime\(\s*'now'\s*\)", 'CURRENT_TIMESTAMP', s, flags=_re.IGNORECASE)
        s = _re.sub(r"date\(\s*'now'\s*\)", 'CURRENT_DATE', s, flags=_re.IGNORECASE)
        s = _re.sub(
            r"julianday\(\s*'now'\s*\)",
            "julianday(CURRENT_TIMESTAMP)", s, flags=_re.IGNORECASE
        )
        s = _re.sub(
            r"julianday\(([^)]+)\)\s*-\s*julianday\(([^)]+)\)",
            r"EXTRACT(EPOCH FROM ((\1)::timestamp - (\2)::timestamp))/86400.0",
            s, flags=_re.IGNORECASE
        )
        s = _re.sub(r'\blast_insert_rowid\(\s*\)', 'lastval()', s, flags=_re.IGNORECASE)
        s = _re.sub(
            r"strftime\(\s*'%Y'\s*,\s*([^)]+)\)",
            r"to_char((\1)::timestamp, 'YYYY')", s, flags=_re.IGNORECASE
        )
        s = _re.sub(
            r"strftime\(\s*'%Y-%m'\s*,\s*([^)]+)\)",
            r"to_char((\1)::timestamp, 'YYYY-MM')", s, flags=_re.IGNORECASE
        )
        s = _re.sub(
            r"strftime\(\s*'%Y-%m-%d'\s*,\s*([^)]+)\)",
            r"to_char((\1)::timestamp, 'YYYY-MM-DD')", s, flags=_re.IGNORECASE
        )
        # Jul 1 2026 additions (mirrors _sqlite_to_pg):
        # date/time('now','localtime') → CURRENT_DATE / current-time text
        s = _re.sub(
            r"date\(\s*'now'\s*,\s*'\s*localtime\s*'\s*\)",
            'CURRENT_DATE', s, flags=_re.IGNORECASE
        )
        s = _re.sub(
            r"time\(\s*'now'\s*,\s*'\s*localtime\s*'\s*\)",
            "to_char(CURRENT_TIMESTAMP, 'HH24:MI:SS')", s, flags=_re.IGNORECASE
        )
        # time(col, '+N unit') / date(col, '+N unit') with expression-safe
        # column matcher (accepts dotted identifiers or brief expressions).
        s = _re.sub(
            r"time\(\s*([a-zA-Z_][a-zA-Z_0-9\.]*)\s*,\s*'\s*([+-])\s*(\d+)\s+(\w+)\s*'\s*\)",
            lambda m: f"to_char((({m.group(1)})::timestamp {m.group(2)} INTERVAL '{m.group(3)} {m.group(4)}'), 'HH24:MI:SS')",
            s, flags=_re.IGNORECASE
        )
        s = _re.sub(
            r"date\(\s*([a-zA-Z_][a-zA-Z_0-9\.]*)\s*,\s*'\s*([+-])\s*(\d+)\s+(\w+)\s*'\s*\)",
            lambda m: f"((({m.group(1)})::date {m.group(2)} INTERVAL '{m.group(3)} {m.group(4)}'))",
            s, flags=_re.IGNORECASE
        )
        # GROUP_CONCAT(x) / GROUP_CONCAT(x, 'sep') → STRING_AGG (audit R3).
        s = _re.sub(
            r"\bGROUP_CONCAT\(\s*([^,)]+)\s*,\s*'([^']*)'\s*\)",
            r"STRING_AGG((\1)::text, '\2')", s, flags=_re.IGNORECASE
        )
        s = _re.sub(
            r"\bGROUP_CONCAT\(\s*([^,)]+?)\s*\)",
            r"STRING_AGG((\1)::text, ',')", s, flags=_re.IGNORECASE
        )
        # INSTR(a, b) → POSITION(b IN a). Note argument order flip.
        s = _re.sub(
            r"\bINSTR\(\s*([^,)]+?)\s*,\s*([^)]+?)\s*\)",
            r"POSITION((\2) IN (\1))", s, flags=_re.IGNORECASE
        )
        return s


# Run setup if this module is executed directly
if __name__ == "__main__":
    setup_database()

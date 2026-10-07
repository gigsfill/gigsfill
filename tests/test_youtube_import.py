"""YouTube auto-import.

Uses YouTube's public per-channel Atom feed — no key, no quota, no OAuth.
The rules that matter are the ones that stop the import fighting the artist:
add-only, deletions stick, their ordering survives.
"""

import pytest
from sqlalchemy import text

from backend.services import youtube_import as yi
from backend.services.youtube_import import YouTubeImportError

FEED = b"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns:yt="http://www.youtube.com/xml/schemas/2015"
      xmlns="http://www.w3.org/2005/Atom">
  <title>Fridays Past</title>
  <entry><yt:videoId>aaaaaaaaaaa</yt:videoId><title>Newest</title>
         <published>2026-10-01T00:00:00+00:00</published></entry>
  <entry><yt:videoId>bbbbbbbbbbb</yt:videoId><title>Middle</title>
         <published>2026-09-01T00:00:00+00:00</published></entry>
  <entry><yt:videoId>ccccccccccc</yt:videoId><title>Oldest</title>
         <published>2026-08-01T00:00:00+00:00</published></entry>
</feed>"""


def _fetch(url, timeout=None):
    return FEED


@pytest.fixture
def yt_db(db):
    # conftest builds no artist_media table.
    db.execute(text("""CREATE TABLE IF NOT EXISTS artist_media (
        id INTEGER PRIMARY KEY AUTOINCREMENT, artist_id INTEGER NOT NULL,
        media_type VARCHAR, title VARCHAR, file_path VARCHAR, video_url VARCHAR,
        display_order INTEGER DEFAULT 0, caption TEXT)"""))
    for col in ("source TEXT DEFAULT 'manual'", "external_id TEXT"):
        try:
            db.execute(text(f"ALTER TABLE artist_media ADD COLUMN {col}"))
        except Exception:
            db.rollback()
    for col in ("youtube_url TEXT", "youtube_autoimport INTEGER DEFAULT 0",
                "youtube_channel_id TEXT", "youtube_synced_at TEXT"):
        try:
            db.execute(text(f"ALTER TABLE artists ADD COLUMN {col}"))
        except Exception:
            db.rollback()
    db.execute(text("""CREATE TABLE IF NOT EXISTS artist_video_dismissals (
        artist_id INTEGER NOT NULL, external_id TEXT NOT NULL,
        dismissed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (artist_id, external_id))"""))
    db.execute(text(
        "INSERT INTO users (id, email, password_hash) VALUES (801, 'y@b.c', 'x')"))
    db.execute(text(
        "INSERT INTO artists (id, user_id, name, youtube_channel_id) "
        "VALUES (80, 801, 'Fridays Past', 'UC88UKZ03_QdB4zJQJF7Wi1A')"))
    db.commit()
    return db


def _videos(db, artist_id=80):
    return db.execute(text(
        "SELECT title, video_url, display_order, source, external_id "
        "FROM artist_media WHERE artist_id = :a AND media_type='video' "
        "ORDER BY display_order"), {"a": artist_id}).mappings().all()


# ------------------------------------------------------------ channel ids

def test_a_channel_url_needs_no_page_fetch():
    def boom(*a, **k):
        raise AssertionError("should not fetch for a /channel/ URL")
    assert yi.resolve_channel_id(
        "https://www.youtube.com/channel/UC88UKZ03_QdB4zJQJF7Wi1A",
        fetch=boom) == "UC88UKZ03_QdB4zJQJF7Wi1A"


def test_a_handle_url_is_resolved_from_the_page():
    page = b'<meta itemprop="channelId" content="UC88UKZ03_QdB4zJQJF7Wi1A">'
    assert yi.resolve_channel_id("https://www.youtube.com/@fridayspast",
                                 fetch=lambda *a, **k: page) == "UC88UKZ03_QdB4zJQJF7Wi1A"


@pytest.mark.parametrize("url", [
    "", None,
    "https://www.youtube.com/",                  # no channel in it
    "https://www.youtube.com/watch?v=abc123",    # a single video
])
def test_an_unusable_link_says_so_rather_than_importing_silence(url):
    with pytest.raises(YouTubeImportError):
        yi.resolve_channel_id(url)


# ------------------------------------------------------------------ sync

def test_the_first_sync_imports_the_feed(yt_db):
    res = yi.sync_artist(yt_db, 80, fetch=_fetch)
    assert res["added"] == 3
    rows = _videos(yt_db)
    assert [r["title"] for r in rows] == ["Newest", "Middle", "Oldest"]
    assert all(r["source"] == "youtube" for r in rows)


def test_syncing_twice_adds_nothing(yt_db):
    yi.sync_artist(yt_db, 80, fetch=_fetch)
    assert yi.sync_artist(yt_db, 80, fetch=_fetch)["added"] == 0
    assert len(_videos(yt_db)) == 3


def test_a_hand_added_video_is_not_duplicated(yt_db):
    """Matched by the id inside the URL — hand-added rows have no
    external_id, and the first sync must not clone someone's own work."""
    yt_db.execute(text(
        "INSERT INTO artist_media (artist_id, media_type, title, video_url, "
        "display_order, source) VALUES (80, 'video', 'My own', "
        "'https://www.youtube.com/watch?v=aaaaaaaaaaa', 1, 'manual')"))
    yt_db.commit()
    res = yi.sync_artist(yt_db, 80, fetch=_fetch)
    assert res["added"] == 2
    urls = [r["video_url"] for r in _videos(yt_db)]
    assert len([u for u in urls if "aaaaaaaaaaa" in u]) == 1


def test_a_deleted_import_is_not_resurrected(yt_db):
    yi.sync_artist(yt_db, 80, fetch=_fetch)
    yi.dismiss(yt_db, 80, "aaaaaaaaaaa")
    yt_db.execute(text("DELETE FROM artist_media WHERE external_id='aaaaaaaaaaa'"))
    yt_db.commit()
    assert yi.sync_artist(yt_db, 80, fetch=_fetch)["added"] == 0
    assert "aaaaaaaaaaa" not in [r["external_id"] for r in _videos(yt_db)]


def test_the_artists_own_videos_are_never_touched(yt_db):
    """Add-only: a sync must not reorder, retitle or remove manual rows."""
    yt_db.execute(text(
        "INSERT INTO artist_media (artist_id, media_type, title, video_url, "
        "display_order, source) VALUES (80, 'video', 'Hand picked', "
        "'https://vimeo.com/1', 1, 'manual')"))
    yt_db.commit()
    yi.sync_artist(yt_db, 80, fetch=_fetch)
    mine = [r for r in _videos(yt_db) if r["source"] == "manual"][0]
    assert mine["title"] == "Hand picked"
    assert mine["display_order"] == 1, "the artist's ordering moved"


def test_imports_append_after_existing_videos(yt_db):
    yt_db.execute(text(
        "INSERT INTO artist_media (artist_id, media_type, title, video_url, "
        "display_order, source) VALUES (80, 'video', 'Mine', "
        "'https://vimeo.com/9', 7, 'manual')"))
    yt_db.commit()
    yi.sync_artist(yt_db, 80, fetch=_fetch)
    imported = [r for r in _videos(yt_db) if r["source"] == "youtube"]
    assert all(r["display_order"] > 7 for r in imported)


def test_the_cap_holds(yt_db, monkeypatch):
    monkeypatch.setattr(yi, "MAX_IMPORTED", 2)
    res = yi.sync_artist(yt_db, 80, fetch=_fetch)
    assert res["added"] == 2
    assert len([r for r in _videos(yt_db) if r["source"] == "youtube"]) == 2


def test_a_feed_that_will_not_parse_raises_rather_than_wiping_anything(yt_db):
    with pytest.raises(YouTubeImportError):
        yi.sync_artist(yt_db, 80, fetch=lambda *a, **k: b"<not xml")
    assert _videos(yt_db) == []

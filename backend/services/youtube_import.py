"""Pull an artist's recent YouTube videos onto their profile.

Uses YouTube's **public per-channel Atom feed**
(`/feeds/videos.xml?channel_id=…`), which needs no API key, no quota and no
OAuth — just an HTTP GET. The Data API would need a key and a daily quota
for something the feed gives away.

Three rules the sync obeys, because an import that fights the artist is
worse than no import:

1. **Add only.** It never reorders, retitles or removes anything. Rows it
   created carry `source='youtube'`; everything else is the artist's and is
   not touched. A video that drops off the feed stays on the profile.
2. **Deletions stick.** Removing an imported video records a dismissal keyed
   by the YouTube video id, so the next sync does not put it back.
3. **Capped.** At most `MAX_IMPORTED` imported rows per artist, so a prolific
   channel cannot bury the handful of videos someone chose themselves.

Instagram is deliberately absent: the Basic Display API shut down in
December 2024, and its replacement needs a Meta app, App Review, per-artist
OAuth and a Business/Creator account — weeks of work for a connect flow most
artists would never finish.
"""

import re
import urllib.request
import xml.etree.ElementTree as ET

FEED_URL = "https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}"
WATCH_URL = "https://www.youtube.com/watch?v={video_id}"
MAX_IMPORTED = 10
TIMEOUT = 15

_NS = {
    "a": "http://www.w3.org/2005/Atom",
    "yt": "http://www.youtube.com/xml/schemas/2015",
}

# A channel id is always 24 chars starting "UC".
_CHANNEL_RE = re.compile(r"(UC[A-Za-z0-9_-]{22})")


class YouTubeImportError(Exception):
    """Something the artist can act on — a bad URL, an unreachable channel."""


def _get(url, timeout=TIMEOUT):
    req = urllib.request.Request(url, headers={"User-Agent": "GigsFill/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def resolve_channel_id(youtube_url, fetch=_get):
    """Channel id from whatever the artist pasted into their profile.

    `/channel/UC…` carries it directly. A `/@handle`, `/c/name` or `/user/name`
    URL does not, so the page is fetched once and the id read out of it —
    which is why the result is cached on the artist row rather than redone
    every sync. A bare `youtube.com` or a single-video link yields nothing,
    and the caller is expected to say so rather than import silence.
    """
    url = (youtube_url or "").strip()
    if not url:
        raise YouTubeImportError("No YouTube link on this profile yet.")
    if not url.lower().startswith("http"):
        url = "https://" + url

    m = re.search(r"/channel/(UC[A-Za-z0-9_-]{22})", url)
    if m:
        return m.group(1)

    if not re.search(r"/(@[^/?#]+|c/[^/?#]+|user/[^/?#]+)", url):
        raise YouTubeImportError(
            "That YouTube link doesn't point at a channel. Paste your channel "
            "URL — it looks like youtube.com/@yourname or /channel/UC…"
        )
    try:
        body = fetch(url).decode("utf-8", "replace")
    except Exception as e:
        raise YouTubeImportError(f"Couldn't reach that YouTube page ({e}).")
    m = _CHANNEL_RE.search(body)
    if not m:
        raise YouTubeImportError("Couldn't find a channel at that YouTube link.")
    return m.group(1)


def fetch_recent(channel_id, limit=MAX_IMPORTED, fetch=_get):
    """[{video_id, title, published, url}], newest first."""
    if not channel_id:
        return []
    try:
        raw = fetch(FEED_URL.format(channel_id=channel_id))
    except Exception as e:
        raise YouTubeImportError(f"Couldn't read that channel's feed ({e}).")
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as e:
        raise YouTubeImportError(f"That channel's feed didn't parse ({e}).")

    out = []
    for entry in root.findall("a:entry", _NS):
        vid = entry.find("yt:videoId", _NS)
        title = entry.find("a:title", _NS)
        published = entry.find("a:published", _NS)
        if vid is None or not (vid.text or "").strip():
            continue
        out.append({
            "video_id": vid.text.strip(),
            "title": (title.text or "").strip() if title is not None else "",
            "published": (published.text or "")[:10] if published is not None else "",
            "url": WATCH_URL.format(video_id=vid.text.strip()),
        })
        if len(out) >= limit:
            break
    return out


def sync_artist(db, artist_id, limit=MAX_IMPORTED, fetch=_get):
    """Import this artist's recent videos. Returns a summary dict.

    Add-only by construction: it reads what is already present (by video id
    and by URL, since hand-added rows have no external_id) plus what has been
    dismissed, and inserts only the remainder. Nothing existing is updated.
    """
    from sqlalchemy import text

    row = db.execute(text(
        "SELECT youtube_url, youtube_channel_id FROM artists WHERE id = :id"
    ), {"id": artist_id}).mappings().first()
    if not row:
        raise YouTubeImportError("Artist not found.")

    channel_id = (row["youtube_channel_id"] or "").strip()
    if not channel_id:
        channel_id = resolve_channel_id(row["youtube_url"], fetch=fetch)
        db.execute(text("UPDATE artists SET youtube_channel_id = :c WHERE id = :id"),
                   {"c": channel_id, "id": artist_id})
        db.commit()

    videos = fetch_recent(channel_id, limit=limit, fetch=fetch)

    have_ids = set()
    have_urls = set()
    for m in db.execute(text(
        "SELECT external_id, video_url FROM artist_media "
        "WHERE artist_id = :id AND media_type = 'video'"
    ), {"id": artist_id}).mappings().all():
        if m["external_id"]:
            have_ids.add(m["external_id"])
        # Hand-added rows carry no external_id, so match the video id inside
        # the URL too — otherwise the first sync duplicates everything the
        # artist already added by pasting links.
        if m["video_url"]:
            vm = re.search(r"(?:v=|youtu\.be/|/embed/)([A-Za-z0-9_-]{11})", m["video_url"])
            if vm:
                have_urls.add(vm.group(1))

    dismissed = {r[0] for r in db.execute(text(
        "SELECT external_id FROM artist_video_dismissals WHERE artist_id = :id"
    ), {"id": artist_id}).fetchall()}

    imported_count = db.execute(text(
        "SELECT COUNT(*) FROM artist_media WHERE artist_id = :id "
        "AND media_type = 'video' AND source = 'youtube'"
    ), {"id": artist_id}).scalar() or 0

    next_order = db.execute(text(
        "SELECT COALESCE(MAX(display_order), 0) FROM artist_media "
        "WHERE artist_id = :id AND media_type = 'video'"
    ), {"id": artist_id}).scalar() or 0

    added, skipped = [], []
    for v in videos:
        vid = v["video_id"]
        # Say *why* each one was left out. "4 skipped" invites the question
        # "skipped how?"; a video already on the profile and one the artist
        # deliberately deleted are very different answers.
        if vid in have_ids or vid in have_urls:
            skipped.append({**v, "reason": "Already on your profile"})
            continue
        if vid in dismissed:
            skipped.append({**v, "reason": "You removed this one before"})
            continue
        if imported_count >= MAX_IMPORTED:
            skipped.append({**v, "reason": f"Over the {MAX_IMPORTED}-video limit"})
            continue
        next_order += 1
        imported_count += 1
        db.execute(text(
            "INSERT INTO artist_media (artist_id, media_type, title, video_url, "
            "display_order, source, external_id) "
            "VALUES (:a, 'video', :t, :u, :o, 'youtube', :x)"
        ), {"a": artist_id, "t": v["title"][:200] or "YouTube video",
            "u": v["url"], "o": next_order, "x": vid})
        added.append(v)

    db.execute(text("UPDATE artists SET youtube_synced_at = CURRENT_TIMESTAMP "
                    "WHERE id = :id"), {"id": artist_id})
    db.commit()
    return {"channel_id": channel_id, "found": len(videos),
            "added": len(added), "skipped": len(skipped),
            "titles": [v["title"] for v in added],
            "added_items": added,
            "skipped_items": skipped}


def dismiss(db, artist_id, external_id):
    """Remember that this video was removed, so a sync won't re-add it."""
    from sqlalchemy import text
    if not external_id:
        return
    db.execute(text(
        "INSERT OR IGNORE INTO artist_video_dismissals (artist_id, external_id) "
        "VALUES (:a, :x)"
    ), {"a": artist_id, "x": external_id})
    db.commit()

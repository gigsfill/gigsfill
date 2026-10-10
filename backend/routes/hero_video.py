"""Upload and remove the header video on an artist or venue profile.

Owner-gated through the same `check_artist_access` / `check_venue_access`
helpers every other state-changing route uses, so secondary users on a
multi-user account work without a special case.

The transcode runs **after** the response is sent. A 10-second clip takes
a few seconds of CPU, and the API is two uvicorn workers on a 2 GB box —
holding one of them for the length of an ffmpeg run would stall half the
site for everyone. The uploader gets an immediate "processing" answer and
the video appears on the profile when it lands.
"""

import logging
import os
from datetime import datetime

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, UploadFile, File
from sqlalchemy import text

from backend.db import get_db, SessionLocal
from backend.routes.auth import get_current_user
from backend.services import hero_video as hv
from backend.utils import check_artist_access, check_venue_access

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["hero-video"])

WEB_DIR = "/app/static/uploads/hero-video"

ENTITIES = {
    "artist": {"table": "artists", "guard": check_artist_access},
    "venue":  {"table": "venues",  "guard": check_venue_access},
}


def _entity(kind):
    cfg = ENTITIES.get(kind)
    if not cfg:
        raise HTTPException(404, "Unknown profile type.")
    return cfg


def _current_paths(db, table, entity_id):
    row = db.execute(text(
        f"SELECT hero_video_path, hero_video_poster FROM {table} WHERE id = :id"
    ), {"id": entity_id}).mappings().first()
    return (row or {}).get("hero_video_path"), (row or {}).get("hero_video_poster")


def _disk_path(web_path):
    """Map a stored web path back to a file on disk, or None.

    Only ever resolves inside the hero-video directory: the stored value
    comes from our own transcode, but a path from the database should
    never be able to point the delete at something else.
    """
    if not web_path or not web_path.startswith(WEB_DIR + "/"):
        return None
    name = os.path.basename(web_path)
    candidate = os.path.join(hv.UPLOAD_DIR, name)
    if os.path.dirname(os.path.abspath(candidate)) != os.path.abspath(hv.UPLOAD_DIR):
        return None
    return candidate


def _process(kind, entity_id, tmp_path, old_video, old_poster):
    """Transcode and attach. Runs after the response; owns its own session."""
    table = ENTITIES[kind]["table"]
    db = SessionLocal()
    try:
        result = hv.transcode(tmp_path)
        video_web = f"{WEB_DIR}/{os.path.basename(result['video'])}"
        poster_web = (f"{WEB_DIR}/{os.path.basename(result['poster'])}"
                      if result.get("poster") else None)
        db.execute(text(
            f"UPDATE {table} SET hero_video_path = :v, hero_video_poster = :p, "
            f"hero_video_uploaded_at = :t WHERE id = :id"
        ), {"v": video_web, "p": poster_web,
            "t": datetime.utcnow().isoformat(timespec="seconds"), "id": entity_id})
        db.commit()
        # Only once the new one is safely attached — a failed transcode must
        # never leave the profile with no header at all.
        hv.remove_files(_disk_path(old_video), _disk_path(old_poster))
        logger.info(f"[HERO VIDEO] attached to {kind} {entity_id}: "
                    f"{result['bytes']/1024/1024:.2f} MB, {result['seconds']}s")
    except hv.HeroVideoError as e:
        logger.warning(f"[HERO VIDEO] {kind} {entity_id} rejected: {e}")
    except Exception as e:
        db.rollback()
        logger.error(f"[HERO VIDEO] {kind} {entity_id} failed: {e}", exc_info=True)
    finally:
        db.close()
        hv.remove_files(tmp_path)


@router.post("/{kind}s/{entity_id}/hero-video")
async def upload_hero_video(kind: str, entity_id: int, background: BackgroundTasks,
                            file: UploadFile = File(...),
                            user=Depends(get_current_user), db=Depends(get_db)):
    """Accept a clip, answer immediately, transcode in the background."""
    cfg = _entity(kind)
    cfg["guard"](db, entity_id, user.id)

    if not hv.available():
        raise HTTPException(503, "Video processing isn't available on this server yet.")

    head = await file.read(16)
    await file.seek(0)
    kind_sniffed = hv.sniff_container(head)
    if not kind_sniffed:
        raise HTTPException(400, "That doesn't look like a video. MP4, MOV or WebM please.")

    try:
        tmp_path, size = hv.save_upload(file.file, suffix="." + kind_sniffed)
    except hv.HeroVideoError as e:
        raise HTTPException(400, str(e))

    old_video, old_poster = _current_paths(db, cfg["table"], entity_id)
    background.add_task(_process, kind, entity_id, tmp_path, old_video, old_poster)

    logger.info(f"[HERO VIDEO] {kind} {entity_id} queued {size/1024/1024:.1f} MB")
    return {
        "ok": True,
        "processing": True,
        "max_seconds": hv.MAX_SECONDS,
        "message": f"Got it — we're trimming this to the first {hv.MAX_SECONDS} seconds "
                   "and shrinking it for the web. It'll show up on your profile in a moment.",
    }


@router.delete("/{kind}s/{entity_id}/hero-video")
async def delete_hero_video(kind: str, entity_id: int,
                            user=Depends(get_current_user), db=Depends(get_db)):
    """Remove the header video. The hero image underneath comes back."""
    cfg = _entity(kind)
    cfg["guard"](db, entity_id, user.id)

    old_video, old_poster = _current_paths(db, cfg["table"], entity_id)
    db.execute(text(
        f"UPDATE {cfg['table']} SET hero_video_path = NULL, hero_video_poster = NULL, "
        f"hero_video_uploaded_at = NULL WHERE id = :id"), {"id": entity_id})
    db.commit()
    hv.remove_files(_disk_path(old_video), _disk_path(old_poster))
    return {"ok": True}

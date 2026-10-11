"""Turn whatever someone uploads into a header video the page can afford.

A header video is decoration, not content. Accepting that settles almost
every hard question: it runs silent (browsers block autoplay with sound
anyway), it loops, and it is short. Once those are fixed, a phone video
that arrived as 90 MB leaves as roughly 1 MB, and the "video is too big"
problem stops existing.

**Trim, don't reject.** An upload longer than `MAX_SECONDS` is cut to the
first `MAX_SECONDS`, not refused. Someone who gets an error telling them to
go and edit their video mostly just gives up, and a header nobody uploads
is worth less than a header starting a few seconds early. The upload UI
says which seconds will be used, so people can choose a clip that starts
well.

**Reference point:** dropcue.app ships an 8.5-second 1920×1080 hero at
**3.29 MB** from a Cloudflare edge. We encode at 1280 wide — all the band
actually needs — which lands near a third of that, off a single droplet
with no CDN in front of it. Their number is a ceiling to beat, not a
target to match.

Everything here shells out to ffmpeg with `-threads 1` and a hard timeout:
the API runs two uvicorn workers on a 2 GB box, so a transcode that eats
cores or hangs would take the site with it. Callers run it in the
background for the same reason.
"""

import logging
import os
import resource
import shutil
import subprocess
import tempfile
import uuid

logger = logging.getLogger(__name__)

MAX_SECONDS = 10
TARGET_WIDTH = 1280
CRF = 30                 # visually fine for a backdrop; 23 would be 3x the bytes
MAX_INPUT_BYTES = 60 * 1024 * 1024
FFMPEG_TIMEOUT = 180     # a 10s clip takes seconds; this only catches a hang

UPLOAD_DIR = os.environ.get(
    "GIGSFILL_HERO_VIDEO_DIR",
    os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "app", "static", "uploads", "hero-video"),
)

# Container magic. The extension and Content-Type are both client-controlled,
# so the bytes decide — same rule the image uploader has followed since the
# Jun 2026 audit.
_MAGIC_OFFSET_4 = (b"ftyp",)                       # MP4/MOV: 'ftyp' at byte 4
_MAGIC_HEAD = {b"\x1a\x45\xdf\xa3": "webm"}        # Matroska/WebM


class HeroVideoError(Exception):
    """Something the uploader can act on."""


def available():
    """True when ffmpeg and ffprobe are both on PATH."""
    return bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def sniff_container(head: bytes):
    """'mp4' | 'webm' | None, from the first bytes of the file."""
    if not head or len(head) < 12:
        return None
    for magic, kind in _MAGIC_HEAD.items():
        if head.startswith(magic):
            return kind
    if head[4:8] in _MAGIC_OFFSET_4:
        return "mp4"
    return None


# Hard ceiling on the child process. The API is two uvicorn workers on a
# 2 GB box with roughly 700 MB free; an ffmpeg that ran away would have the
# kernel pick an OOM victim, and that could be the API rather than the
# transcode. A capped child dies on its own and surfaces as "we couldn't
# read that video" instead of taking the site with it.
# 768 MB measured: 512 MB makes x264 fail its own malloc on a 1080p source
# ("malloc of size 3325760 failed"), so the cap has to clear the encoder's
# own reservations rather than just look conservative. RLIMIT_AS counts
# reserved address space, not resident memory, so this is far less than
# 768 MB of actual RAM.
FFMPEG_MEM_BYTES = 768 * 1024 * 1024


def _limit_child():
    """Applied in the forked child, before exec."""
    try:
        resource.setrlimit(resource.RLIMIT_AS, (FFMPEG_MEM_BYTES, FFMPEG_MEM_BYTES))
    except (ValueError, OSError):
        pass        # a platform that won't take the limit still transcodes


def _run(args, timeout=FFMPEG_TIMEOUT):
    try:
        proc = subprocess.run(args, capture_output=True, timeout=timeout,
                              preexec_fn=_limit_child)
    except subprocess.TimeoutExpired:
        raise HeroVideoError("That video took too long to process. Try a shorter clip.")
    if proc.returncode != 0:
        tail = (proc.stderr or b"").decode("utf-8", "replace")[-400:]
        logger.error(f"[HERO VIDEO] ffmpeg failed: {tail}")
        raise HeroVideoError("We couldn't read that video file.")
    return proc


def probe(path):
    """{duration, width, height} — and proof there's a video stream at all."""
    proc = _run([
        "ffprobe", "-v", "error",
        "-select_streams", "v:0",
        "-show_entries", "stream=width,height:format=duration",
        "-of", "default=noprint_wrappers=1:nokey=0", path,
    ], timeout=30)
    out = {}
    for line in (proc.stdout or b"").decode("utf-8", "replace").splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    if "width" not in out or "height" not in out:
        raise HeroVideoError("That file doesn't contain a video track.")
    try:
        duration = float(out.get("duration") or 0)
    except ValueError:
        duration = 0.0
    return {"duration": duration,
            "width": int(out["width"]), "height": int(out["height"])}


def transcode(src_path, out_dir=None, basename=None):
    """Re-encode to the house recipe and pull a poster frame.

    Returns {video, poster, seconds, bytes, trimmed} with filesystem paths.
    The caller stores web paths, not these.
    """
    if not available():
        raise HeroVideoError("Video processing isn't available on this server yet.")

    info = probe(src_path)
    trimmed = info["duration"] > MAX_SECONDS + 0.25

    out_dir = out_dir or UPLOAD_DIR
    os.makedirs(out_dir, exist_ok=True)
    stem = basename or f"hero-{uuid.uuid4().hex[:16]}"
    video_path = os.path.join(out_dir, stem + ".mp4")
    poster_path = os.path.join(out_dir, stem + ".jpg")

    # -an strips audio outright: this never plays with sound, so shipping an
    # audio track would be bytes nobody can hear.
    # scale caps the width but never upscales, and -2 keeps height even,
    # which H.264 requires.
    # +faststart moves the index to the front so playback starts before the
    # whole file has arrived.
    _run([
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-i", src_path,
        "-t", str(MAX_SECONDS),
        "-an",
        "-vf", f"scale='min({TARGET_WIDTH},iw)':-2,fps=30",
        "-c:v", "libx264", "-profile:v", "main", "-pix_fmt", "yuv420p",
        "-crf", str(CRF), "-preset", "medium",
        "-movflags", "+faststart",
        "-threads", "1",
        video_path,
    ])

    # Poster from half a second in — frame zero is often a fade from black,
    # and the poster is what everyone sees before the video decodes.
    try:
        _run([
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-ss", "0.5", "-i", video_path, "-frames:v", "1",
            "-q:v", "3", "-threads", "1", poster_path,
        ], timeout=60)
    except HeroVideoError:
        poster_path = None

    size = os.path.getsize(video_path)
    out_info = probe(video_path)
    logger.info(f"[HERO VIDEO] {os.path.basename(video_path)}: "
                f"{size/1024/1024:.2f} MB, {out_info['duration']:.1f}s, "
                f"{out_info['width']}x{out_info['height']}"
                + (" (trimmed)" if trimmed else ""))
    return {
        "video": video_path,
        "poster": poster_path,
        "seconds": round(out_info["duration"], 1),
        "bytes": size,
        "trimmed": trimmed,
    }


def save_upload(file_obj, suffix=".upload"):
    """Spool an upload to a temp file, refusing anything over the cap.

    Streamed in chunks and checked as it goes, so a 2 GB upload can't be
    read into memory before being rejected.
    """
    fd, tmp = tempfile.mkstemp(suffix=suffix)
    total = 0
    try:
        with os.fdopen(fd, "wb") as out:
            while True:
                chunk = file_obj.read(1024 * 256)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_INPUT_BYTES:
                    raise HeroVideoError(
                        f"That video is over {MAX_INPUT_BYTES // (1024*1024)} MB. "
                        "Trim it first, or send a shorter clip.")
                out.write(chunk)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return tmp, total


def remove_files(*paths):
    """Delete generated files, ignoring ones already gone."""
    for p in paths:
        if not p:
            continue
        try:
            os.unlink(p)
        except OSError:
            pass

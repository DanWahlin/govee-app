"""Saved video naming, lookup, cleanup and HTTP byte ranges."""
import logging
import re
import time
import uuid
from pathlib import Path

CAPTURES = Path(__file__).resolve().parent / "captures"
CAPTURE_TYPES = {".webm": "video/webm", ".mp4": "video/mp4"}
UNSAVED_SECONDS = 24 * 3600
log = logging.getLogger("shows")


def byte_range(header, size):
    """(start, end) for a single `Range: bytes=` request, None for the whole file, or False if unsatisfiable."""
    match = re.fullmatch(r"bytes=(\d*)-(\d*)", (header or "").strip())
    if not match or not any(match.groups()):
        return None
    first, last = match.groups()
    if first:
        start, end = int(first), min(int(last), size - 1) if last else size - 1
    else:
        start, end = max(0, size - int(last)), size - 1
    return (start, end) if size and start <= end else False


def capture_name(query):
    return re.sub(r"[^a-z0-9]+", "-", query.get("save", [""])[0].lower()).strip("-")[:60]


def capture_path(query):
    """A new file for a camera capture. The playlist item uses it only after the user saves the item."""
    name = capture_name(query)
    ext = "." + query.get("ext", [""])[0]
    if not name or ext not in CAPTURE_TYPES:
        return None
    return CAPTURES / f"{name}-{uuid.uuid4().hex[:8]}{ext}"


def is_capture_of(item_id, name):
    """True if `name` is a video that the app recorded for this playlist item."""
    types = "|".join(ext[1:] for ext in CAPTURE_TYPES)
    return (isinstance(name, str) and re.fullmatch(rf"{re.escape(item_id)}-[0-9a-f]{{8}}\.({types})", name) is not None
            and (CAPTURES / name).is_file())


def saved_capture(query):
    """The newest capture that an earlier version of the app saved under this name, or None."""
    name = capture_name(query)
    files = [CAPTURES / f"{name}{ext}" for ext in CAPTURE_TYPES] if name else []
    return max((f for f in files if f.is_file()), key=lambda f: f.stat().st_mtime, default=None)


def item_capture(item):
    if item.get("capture") and (CAPTURES / item["capture"]).is_file():
        return CAPTURES / item["capture"]
    source = saved_capture({"save": [item["id"]]})
    if not source and item.get("legacy_capture"):
        source = saved_capture({"save": [item["name"]]})
    return source


def videos():
    return [f for f in CAPTURES.iterdir() if f.suffix in CAPTURE_TYPES and f.is_file()] if CAPTURES.is_dir() else []


def remove_unused(items):
    """Remove videos that no playlist item uses. A new video can wait for the user to save it."""
    used = {item_capture(item) for item in items}
    for video in videos():
        if video not in used and time.time() - video.stat().st_mtime > UNSAVED_SECONDS:
            video.unlink()
            log.info("Removed the unused video %s", video.name)

"""Saved video naming, legacy lookup and HTTP byte ranges."""
import re

from config import ROOT

CAPTURES = ROOT / "captures"
CAPTURE_TYPES = {".webm": "video/webm", ".mp4": "video/mp4"}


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
    """Where to keep a camera capture: one file per playlist item, replaced by the next capture."""
    name = capture_name(query)
    ext = "." + query.get("ext", [""])[0]
    if not name or ext not in CAPTURE_TYPES:
        return None
    return CAPTURES / f"{name}{ext}"


def saved_capture(query):
    """The newest saved capture for a playlist item, or None."""
    name = capture_name(query)
    files = [CAPTURES / f"{name}{ext}" for ext in CAPTURE_TYPES] if name else []
    return max((f for f in files if f.is_file()), key=lambda f: f.stat().st_mtime, default=None)


def item_capture(item):
    source = saved_capture({"save": [item["id"]]})
    if not source and item.get("legacy_capture"):
        source = saved_capture({"save": [item["name"]]})
    return source

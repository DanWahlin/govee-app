"""Once a day, back up the playlists and saved videos, then remove videos that no scene uses."""
import datetime
import logging
import os
import re
import shutil

import captures

KEEP_BACKUPS = 30
CHECK_SECONDS = 3600
log = logging.getLogger("shows")


def daily_backup(hub, today):
    """Back up and clean up one time each day. Do nothing if the backup folder for `today` exists."""
    folder = hub.cfg_path.with_name("backups")
    target = folder / today.isoformat()
    if target.exists():
        return
    folder.mkdir(mode=0o700, exist_ok=True)
    partial = folder / "partial"
    shutil.rmtree(partial, ignore_errors=True)
    (partial / "captures").mkdir(mode=0o700, parents=True)
    with hub.lock:
        (partial / hub.cfg_path.name).write_bytes(hub.cfg_path.read_bytes())
    for video in captures.videos():
        copy = partial / "captures" / video.name
        try:
            # The app never changes a finished video, so a hard link is a safe copy that uses no space.
            os.link(video, copy)
        except OSError:
            shutil.copy2(video, copy)
    partial.rename(target)
    log.info("Saved the daily backup")
    dated = sorted(d for d in folder.iterdir() if re.fullmatch(r"\d{4}-\d\d-\d\d", d.name))
    for old in dated[:-KEEP_BACKUPS]:
        shutil.rmtree(old)
    with hub.lock:
        items = [item for group in hub.cfg["groups"] for item in group["playlist"]]
    captures.remove_unused(items)


def run(hub, stopped):
    while True:
        try:
            daily_backup(hub, datetime.date.today())
        except OSError as err:
            log.error("Daily backup failed: %s", err)
        if stopped.wait(CHECK_SECONDS):
            return

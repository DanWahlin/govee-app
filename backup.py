"""Back up the playlists and saved videos after a change, and remove videos that no scene uses."""
import datetime
import logging
import os
import re
import shutil

import captures

KEEP_BACKUPS = 30
CHECK_SECONDS = 3600
log = logging.getLogger("shows")


def back_up_changes(hub, now):
    """Back up if the playlists are different from the newest backup, then clean up."""
    folder = hub.cfg_path.with_name("backups")
    with hub.lock:
        config = hub.cfg_path.read_bytes()
        items = hub.items()
    saved = backups(folder)
    newest = saved[-1] / hub.cfg_path.name if saved else None
    if not newest or not newest.is_file() or newest.read_bytes() != config:
        make_backup(folder, f"{now:%Y-%m-%d_%H%M}", hub.cfg_path.name, config)
        for old in backups(folder)[:-KEEP_BACKUPS]:
            shutil.rmtree(old)
    captures.remove_unused(items)


def backups(folder):
    """The backup folders, oldest first. Other folders are not backups and stay as they are."""
    return sorted(d for d in folder.glob("*") if re.fullmatch(r"\d{4}-\d\d-\d\d(_\d{4})?", d.name))


def make_backup(folder, name, config_name, config):
    folder.mkdir(mode=0o700, exist_ok=True)
    partial = folder / "partial"
    shutil.rmtree(partial, ignore_errors=True)
    (partial / "captures").mkdir(mode=0o700, parents=True)
    (partial / config_name).write_bytes(config)
    for video in captures.videos():
        copy = partial / "captures" / video.name
        try:
            # The app never changes a finished video, so a hard link is a safe copy that uses no space.
            os.link(video, copy)
        except OSError:
            shutil.copy2(video, copy)
    partial.rename(folder / name)
    log.info("Saved the backup %s", name)


def run(hub, stopped):
    while True:
        try:
            back_up_changes(hub, datetime.datetime.now())
        except OSError as err:
            log.error("Backup failed: %s", err)
        if stopped.wait(CHECK_SECONDS):
            return

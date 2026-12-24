"""Load, upgrade and atomically store show configurations."""
import json
import logging
import os
import shutil
import tempfile
import uuid
from pathlib import Path

from animation import parse_color
from seasons import all_items, new_playlist

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config.json"
DEFAULT_STEP_SECONDS = 60
DEFAULT_PLAYLIST_NAME = "Main"
LAN_ANIMATION_ENABLED = True
log = logging.getLogger("shows")


def load_config(path, devices, find_scene):
    cfg = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    migrated = "groups" not in cfg and "devices" in cfg
    if migrated:
        cfg = _migrate(cfg, devices, find_scene)
    cfg.setdefault("groups", [])
    cfg.setdefault("prevent_sleep_while_active", True)
    seen = set()
    for group in cfg["groups"]:
        if "revision" not in group:
            group["revision"] = 0
            migrated = True
        if "playlists" not in group:
            group["playlists"] = [new_playlist(DEFAULT_PLAYLIST_NAME)]
            group["playlist_id"] = group["playlists"][0]["id"]
            migrated = True
        for item in all_items(group):
            if not item.get("id") or item["id"] in seen:
                item["id"] = uuid.uuid4().hex
                item["legacy_capture"] = True
                migrated = True
            seen.add(item["id"])
    if migrated:
        backup = path.with_suffix(".json.bak")
        if not backup.exists():
            shutil.copyfile(path, backup)
    if migrated or not path.exists():
        save_config(path, cfg)
    return cfg


def _migrate(old, devices, find_scene):
    by_name = {d["deviceName"]: d["device"] for d in devices.values()}
    names = [old["devices"]["net"], *old["devices"]["followers"]]
    missing = [n for n in names if n not in by_name]
    if missing:
        raise SystemExit(f"Can't convert config.json; devices not found: {', '.join(missing)}")
    leader = by_name[old["devices"]["net"]]
    playlist = []
    for item in old.get("playlist", []):
        scene = find_scene(leader, "diy", name=item["scene"])
        if not scene:
            raise ValueError(f"Cannot migrate scene {item['scene']!r}. Original configuration unchanged.")
        playlist.append({"kind": "diy", "name": scene["name"], "value": scene["value"],
                         "enabled": item.get("enabled", True),
                         "colors": [parse_color(c) for c in item["colors"]]})
    step = old.get("step_seconds") or (old["playlist"][0].get("seconds", 60) if old.get("playlist") else 60)
    log.info("Converted config.json to groups format")
    return {
        "prevent_sleep_while_active": old.get("prevent_sleep_while_active", True),
        "groups": [{
            "id": "ramada", "name": "Ramada", "leader": leader,
            "followers": [by_name[n] for n in old["devices"]["followers"]],
            "step_seconds": int(step), "follow_schedule": old.get("follow_schedule", True),
            "playlist": playlist,
        }],
    }


def save_config(path, cfg):
    text = json.dumps(cfg, indent=2) + "\n"
    tmp = tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", suffix=".tmp", delete=False)
    try:
        with tmp:
            tmp.write(text)
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)

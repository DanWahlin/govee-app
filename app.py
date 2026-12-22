#!/usr/bin/env python3
"""Govee Light Shows: group Govee lights, run a scene playlist on a lead light,
and match colors on the follower lights. Control it all from a web page.

Usage:
  python3 app.py                  open http://127.0.0.1:8787
  python3 app.py --port 9000
  python3 app.py --host 0.0.0.0   allow phones on your network (no login; home network only)
"""
import argparse
import collections
import contextlib
import json
import logging
import os
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from animation import AnalysisUnavailable, MAX_MEDIA_BYTES, analyze, cue_at, parse_color, save_clip, validate_timeline
from effects import BLOCK_EFFECTS, BLOCK_STEP_SECONDS, EFFECTS, block_frame, effect_frame
from follower_lan import FollowerLan
from govee import Govee, GoveeError, has, load_key, segment_count

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config.json"
STATIC = ROOT / "static"
CAPTURES = ROOT / "captures"
CAPTURE_TYPES = {".webm": "video/webm", ".mp4": "video/mp4"}
MIN_STEP_SECONDS = 30
MAX_STEP_SECONDS = 3600
DEFAULT_STEP_SECONDS = 60
STATE_POLL_SECONDS = 60
SCENE_CACHE_SECONDS = 600
DAILY_LIMIT = 10000
LAN_INTERVAL_SECONDS = 0.5
EFFECT_INTERVAL_SECONDS = 0.1
IDLE_TICK_SECONDS = 0.5
LAN_ANIMATION_ENABLED = True
FOLLOWER_CHOICES = ("follower_scenes", "follower_effects")
FOLLOWER_FIXED = "follower_fixed"
# Real-light tests: these models light only some strands in LAN segment mode, but block
# commands reach every strand if they arrive slowly.
BLOCK_EFFECT_SKUS = {"H80D1"}
BLOCK_COMMAND_GAP_SECONDS = 0.3
log = logging.getLogger("shows")


def can_lead(dev):
    return has(dev, "powerSwitch") and (has(dev, "diyScene") or has(dev, "lightScene"))


def can_follow(dev):
    return has(dev, "powerSwitch") and (has(dev, "segmentedColorRgb") or has(dev, "colorRgb"))


def follower_choices(group, item):
    """Each follower's Govee scene or LAN effect for an item: the item's own choice, then the
    group default. A follower in the item's follower_fixed list uses fixed colors."""
    fixed = set(item.get(FOLLOWER_FIXED, []))
    scenes, effects = {}, {}
    for f in group["followers"]:
        if f in fixed:
            continue
        for source in (item, group):
            if f in source.get("follower_scenes", {}):
                scenes[f] = source["follower_scenes"][f]
                break
            if f in source.get("follower_effects", {}):
                effects[f] = source["follower_effects"][f]
                break
    return scenes, effects


def effects_for(dev):
    """The LAN effects a light can play: block effects, segment effects, or none."""
    if not segment_count(dev):
        return {}
    return BLOCK_EFFECTS if dev.get("sku") in BLOCK_EFFECT_SKUS else EFFECTS


class Hub:
    """Owns the Govee client, the device list, the config file, and every group show."""

    def __init__(self, cfg_path, api):
        self.cfg_path = cfg_path
        self.api = api
        self.lan = FollowerLan()
        self.lock = threading.RLock()
        self.devices = {}
        self.scene_cache = {}
        self.caffeinate = None
        self.refresh_devices()
        self.cfg = self._load_config()
        self.shows = {}
        for group in self.cfg["groups"]:
            self._start_show(group)

    # ----- devices and scenes -----
    def refresh_devices(self):
        devices = {d["device"]: d for d in self.api.devices()}
        with self.lock:
            self.devices = devices

    def device(self, device_id):
        dev = self.devices.get(device_id)
        if not dev:
            raise GoveeError(f"Device {device_id} is not in your Govee account")
        return dev

    def name(self, device_id):
        dev = self.devices.get(device_id)
        return dev["deviceName"] if dev else f"Missing device ({device_id})"

    def scenes(self, device_id, fresh=False):
        cached = self.scene_cache.get(device_id)
        if cached and not fresh and time.time() - cached[0] < SCENE_CACHE_SECONDS:
            return cached[1]
        dev = self.device(device_id)
        scenes = []
        if has(dev, "diyScene"):
            scenes += [{"kind": "diy", "name": n, "value": v} for n, v in self.api.diy_scenes(dev).items()]
        if has(dev, "lightScene"):
            scenes += [{"kind": "scene", "name": n, "value": v} for n, v in self.api.light_scenes(dev)]
        self.scene_cache[device_id] = (time.time(), scenes)
        return scenes

    def find_scene(self, device_id, kind, value=None, name=None):
        for s in self.scenes(device_id):
            if s["kind"] == kind and (s["value"] == value if value is not None else s["name"] == name):
                return s
        return None

    # ----- config -----
    def _load_config(self):
        cfg = json.loads(self.cfg_path.read_text(encoding="utf-8")) if self.cfg_path.exists() else {}
        if "groups" not in cfg and "devices" in cfg:
            cfg = self._migrate(cfg)
        cfg.setdefault("groups", [])
        cfg.setdefault("prevent_sleep_while_active", True)
        self.cfg = cfg
        self.save()
        return cfg

    def _migrate(self, old):
        by_name = {d["deviceName"]: d["device"] for d in self.devices.values()}
        names = [old["devices"]["net"], *old["devices"]["followers"]]
        missing = [n for n in names if n not in by_name]
        if missing:
            raise SystemExit(f"Can't convert config.json; devices not found: {', '.join(missing)}")
        leader = by_name[old["devices"]["net"]]
        playlist = []
        for item in old.get("playlist", []):
            scene = self.find_scene(leader, "diy", name=item["scene"])
            if scene:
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

    def save(self):
        with self.lock:
            tmp = self.cfg_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.cfg, indent=2) + "\n", encoding="utf-8")
            os.replace(tmp, self.cfg_path)

    def group_cfg(self, group_id):
        for g in self.cfg["groups"]:
            if g["id"] == group_id:
                return g
        raise KeyError("Group not found")

    # ----- groups -----
    def _start_show(self, group):
        show = GroupShow(self, group["id"])
        self.shows[group["id"]] = show
        threading.Thread(target=show.run, daemon=True, name=f"show-{group['id']}").start()

    def _validate_members(self, leader, followers, group_id=None):
        if leader not in self.devices:
            raise ValueError("Pick a lead light")
        if not can_lead(self.devices[leader]):
            raise ValueError(f"{self.name(leader)} can't play scenes")
        if len(set(followers)) != len(followers):
            raise ValueError("A light is listed more than one time")
        if leader in followers:
            raise ValueError("The lead light can't also be a follower")
        for f in followers:
            if f not in self.devices or not can_follow(self.devices[f]):
                raise ValueError(f"{self.name(f)} can't follow colors")
        for g in self.cfg["groups"]:
            if g["id"] == group_id:
                continue
            used = {g["leader"], *g["followers"]}
            for d in [leader, *followers]:
                if d in used:
                    raise ValueError(f"{self.name(d)} is already in the {g['name']} group")

    def create_group(self, body):
        name = str(body.get("name", "")).strip()[:40]
        if not name:
            raise ValueError("Give the group a name")
        leader = body.get("leader")
        followers = list(body.get("followers") or [])
        with self.lock:
            self._validate_members(leader, followers)
            slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "group"
            group = {"id": f"{slug}-{uuid.uuid4().hex[:4]}", "name": name, "leader": leader,
                     "followers": followers, "step_seconds": DEFAULT_STEP_SECONDS,
                     "follow_schedule": True, "playlist": []}
            self.cfg["groups"].append(group)
            self.save()
            self._start_show(group)
        return group["id"]

    def update_group(self, group_id, body):
        show = self.shows[group_id]
        with self.lock:
            group = self.group_cfg(group_id)
            if "name" in body:
                name = str(body["name"]).strip()[:40]
                if not name:
                    raise ValueError("Give the group a name")
                group["name"] = name
            if "leader" in body or "followers" in body:
                leader = body.get("leader", group["leader"])
                followers = list(body.get("followers", group["followers"]))
                self._validate_members(leader, followers, group_id)
                if leader != group["leader"]:
                    kept = [p for p in group["playlist"] if self.find_scene(leader, p["kind"], p["value"])]
                    dropped = len(group["playlist"]) - len(kept)
                    group["playlist"] = kept
                    show.reset_index()
                    if dropped:
                        show.add_event(f"Removed {dropped} scenes that the new lead light doesn't have")
                group["leader"], group["followers"] = leader, followers
                for item in [group, *group["playlist"]]:
                    for key in (*FOLLOWER_CHOICES, FOLLOWER_FIXED):
                        if key in item:
                            item[key] = type(item[key])(f for f in item[key] if f in followers) \
                                if key == FOLLOWER_FIXED else {f: s for f, s in item[key].items() if f in followers}
                            if not item[key]:
                                del item[key]
                show.add_event("Group lights updated")
            if "step_seconds" in body:
                seconds = self._scene_length(body["step_seconds"])
                group["step_seconds"] = seconds
                show.retime()
                show.add_event(f"Scene length set to {seconds // 60} minute{'s' if seconds != 60 else ''}" if seconds % 60 == 0
                               else f"Scene length set to {seconds} seconds")
            if any(key in body for key in FOLLOWER_CHOICES):
                self._set_follower_defaults(group, show, body)
            if "follow_schedule" in body:
                group["follow_schedule"] = bool(body["follow_schedule"])
                show.add_event("Follow Govee schedule " + ("on" if group["follow_schedule"] else "off"))
            if "playlist" in body:
                self._set_playlist(group, show, body["playlist"])
            self.save()

    def _set_playlist(self, group, show, items):
        if not isinstance(items, list):
            raise ValueError("Invalid playlist")
        playlist = []
        for item in items:
            scene = self.find_scene(group["leader"], item.get("kind"), item.get("value"))
            if not scene:
                raise ValueError(f"{self.name(group['leader'])} doesn't have the scene {item.get('name') or 'you picked'}")
            colors = [parse_color(c) for c in item.get("colors", [])]
            if not colors:
                raise ValueError(f"{scene['name']}: use at least 1 color")
            saved = {"kind": scene["kind"], "name": scene["name"], "value": scene["value"],
                     "enabled": bool(item.get("enabled", True)), "colors": colors}
            timeline = item.get("timeline")
            lan_playback = item.get("lan_playback", False)
            if not isinstance(lan_playback, bool) or (lan_playback and timeline is None):
                raise ValueError(f"{scene['name']}: LAN playback needs a color timeline")
            if timeline is not None:
                saved["timeline"] = validate_timeline(timeline)
                saved["lan_playback"] = lan_playback
            saved.update(self._follower_choices(group, scene["name"], item))
            length = item.get("length_seconds")
            if length is not None:
                saved["length_seconds"] = self._scene_length(length)
            playlist.append(saved)
        show.replace_playlist(group["playlist"], playlist)
        group["playlist"] = playlist
        show.add_event("Playlist saved")

    def _follower_choices(self, group, name, body):
        """Validated follower_scenes, follower_effects, and follower_fixed from body, without empty ones."""
        scenes = self._follower_scenes(group, name, body.get("follower_scenes"))
        effects = self._follower_effects(group, name, body.get("follower_effects"))
        fixed = body.get(FOLLOWER_FIXED) or []
        if not isinstance(fixed, list) or any(f not in group["followers"] for f in fixed):
            raise ValueError(f"{name}: invalid fixed-color lights")
        if (set(scenes) & set(effects)) or (set(fixed) & (set(scenes) | set(effects))):
            raise ValueError(f"{name}: pick one choice for each light")
        choices = {"follower_scenes": scenes, "follower_effects": effects, FOLLOWER_FIXED: sorted(set(fixed))}
        return {key: value for key, value in choices.items() if value}

    def _set_follower_defaults(self, group, show, body):
        if body.get(FOLLOWER_FIXED):
            raise ValueError("Group defaults: fixed colors is the default when no choice is set")
        defaults = self._follower_choices(group, "Group defaults",
                                          {key: body.get(key, group.get(key)) for key in FOLLOWER_CHOICES})
        for key in FOLLOWER_CHOICES:
            group.pop(key, None)
        group.update(defaults)
        show.commands.put({"action": "reapply"})
        show.add_event("Follower defaults saved")

    @staticmethod
    def _scene_length(value):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value != int(value):
            raise ValueError("Scene length must be a whole number of seconds")
        if not MIN_STEP_SECONDS <= value <= MAX_STEP_SECONDS:
            raise ValueError(f"Scene length must be {MIN_STEP_SECONDS}-{MAX_STEP_SECONDS} seconds")
        return int(value)

    def _follower_effects(self, group, item_name, choices):
        if not choices:
            return {}
        if not isinstance(choices, dict):
            raise ValueError(f"{item_name}: invalid follower effects")
        for device_id, effect in choices.items():
            if device_id not in group["followers"]:
                raise ValueError(f"{item_name}: {self.name(device_id)} is not in this group")
            if effect not in effects_for(self.devices.get(device_id, {})):
                raise ValueError(f"{item_name}: {self.name(device_id)} can't play that LAN effect")
        return dict(choices)

    def _follower_scenes(self, group, item_name, choices):
        if not choices:
            return {}
        if not isinstance(choices, dict):
            raise ValueError(f"{item_name}: invalid follower scenes")
        saved = {}
        for device_id, choice in choices.items():
            if device_id not in group["followers"]:
                raise ValueError(f"{item_name}: {self.name(device_id)} is not in this group")
            if not isinstance(choice, dict):
                raise ValueError(f"{item_name}: invalid scene for {self.name(device_id)}")
            scene = self.find_scene(device_id, choice.get("kind"), choice.get("value"))
            if not scene:
                raise ValueError(f"{self.name(device_id)} doesn't have the scene {choice.get('name') or 'you picked'}")
            saved[device_id] = {"kind": scene["kind"], "name": scene["name"], "value": scene["value"]}
        return saved

    def delete_group(self, group_id):
        with self.lock:
            group = self.group_cfg(group_id)
            self.cfg["groups"].remove(group)
            self.save()
            show = self.shows.pop(group_id)
        show.close()

    def update_awake(self):
        if not self.cfg.get("prevent_sleep_while_active"):
            return
        awake = any(s.status != "idle" for s in self.shows.values())
        with self.lock:
            if awake and self.caffeinate is None:
                self.caffeinate = subprocess.Popen(["caffeinate", "-i"])
            elif not awake and self.caffeinate is not None:
                self.caffeinate.terminate()
                self.caffeinate = None

    def on_wait(self, seconds):
        thread = threading.current_thread().name
        show = self.shows.get(thread.removeprefix("show-"))
        if show:
            show.waiting_until = time.time() + seconds

    def snapshot(self):
        with self.lock:
            group_of = {}
            for g in self.cfg["groups"]:
                group_of[g["leader"]] = g["id"]
                for f in g["followers"]:
                    group_of[f] = g["id"]
            devices = [{
                "id": d["device"], "name": d["deviceName"], "sku": d["sku"],
                "segments": segment_count(d), "can_lead": can_lead(d), "can_follow": can_follow(d),
                "group": group_of.get(d["device"]),
            } for d in sorted(self.devices.values(), key=lambda d: d["deviceName"].lower())
                if can_lead(d) or can_follow(d)]
            return {
                "devices": devices,
                "groups": [self.shows[g["id"]].snapshot() for g in self.cfg["groups"] if g["id"] in self.shows],
                "usage": {"today": self.api.calls_today, "limit": DAILY_LIMIT},
                "animation_prototype": LAN_ANIMATION_ENABLED,
                "follower_effects": {**EFFECTS, **BLOCK_EFFECTS} if LAN_ANIMATION_ENABLED else {},
            }


class GroupShow:
    def __init__(self, hub, group_id):
        self.hub = hub
        self.id = group_id
        self.lock = threading.RLock()
        self.commands = queue.Queue()
        self.events = collections.deque(maxlen=60)
        self.closed = threading.Event()
        self.status = "idle"          # idle | playing | paused
        self.index = None
        self.step_started = None
        self.next_change = None
        self.paused_remaining = None
        self.leader_power = None
        self.leader_online = None
        self.last_poll = 0.0
        self.waiting_until = None
        self.error = None
        self.animation = None
        self.effects = None
        self.add_event("Ready")

    @property
    def cfg(self):
        return self.hub.group_cfg(self.id)

    def add_event(self, text, level="info"):
        with self.lock:
            self.events.appendleft({"time": time.time(), "text": text, "level": level})
        getattr(log, "warning" if level == "error" else "info")("[%s] %s", self.id, text)

    def enabled_indexes(self):
        return [i for i, s in enumerate(self.cfg["playlist"]) if s["enabled"]]

    def neighbor(self, start, step):
        enabled = self.enabled_indexes()
        if not enabled:
            return None
        if start is None or start not in enabled:
            return enabled[0] if step >= 0 else enabled[-1]
        return enabled[(enabled.index(start) + step) % len(enabled)]

    # ----- called from the hub while it holds the config lock -----
    def reset_index(self):
        with self.lock:
            self.index = None
            self.animation = None

    def length(self, index):
        """Seconds that a playlist item plays: its own length, or the group default."""
        playlist = self.cfg["playlist"]
        item = playlist[index] if index is not None and index < len(playlist) else {}
        return item.get("length_seconds") or self.cfg["step_seconds"]

    def retime(self):
        with self.lock:
            if self.next_change and self.step_started:
                self.next_change = self.step_started + self.length(self.index)

    def replace_playlist(self, old, new):
        with self.lock:
            current = old[self.index] if self.index is not None and self.index < len(old) else None
            new_index = next((i for i, s in enumerate(new) if current and s["value"] == current["value"]
                              and s["kind"] == current["kind"]), None)
            self.index = new_index
            if new_index is not None and self.next_change and self.step_started:
                self.next_change = self.step_started + (new[new_index].get("length_seconds")
                                                        or self.cfg["step_seconds"])
        if new_index is not None and (new[new_index]["colors"] != current["colors"] or
                                      follower_choices(self.cfg, new[new_index]) != follower_choices(self.cfg, current)):
            self.commands.put({"action": "reapply"})

    def close(self):
        self.closed.set()
        self.commands.put({"action": "noop"})

    # ----- light actions (show thread only) -----
    def show_step(self, index, power_on):
        cfg = self.cfg
        step = cfg["playlist"][index]
        colors = [int(c[1:], 16) for c in step["colors"]]
        leader = self.hub.device(cfg["leader"])
        own_scenes, own_effects = follower_choices(cfg, step)
        own_effects = {f: e for f, e in own_effects.items()
                       if e in effects_for(self.hub.devices.get(f, {}))} if LAN_ANIMATION_ENABLED else {}
        scene_followers = [(self.hub.device(f), own_scenes[f]) for f in cfg["followers"] if f in own_scenes]
        followers = [self.hub.device(f) for f in cfg["followers"] if f not in own_scenes]
        self.end_effects()
        with self.lock:
            self.animation = None
        timeline = step.get("timeline") if LAN_ANIMATION_ENABLED and step.get("lan_playback") else None
        lan_wanted = [dev for dev in followers if timeline or dev["device"] in own_effects]
        found = set()
        if lan_wanted:
            found, error = self.hub.lan.discover(dev["device"] for dev in lan_wanted)
            missing = [dev["deviceName"] for dev in lan_wanted if dev["device"].upper() not in found]
            if missing:
                self.add_event(f"Fixed palette for {', '.join(missing)}. "
                               f"{error or 'Not found on the LAN; check LAN Control.'}", "error")
        effect_targets = {dev["device"]: (own_effects[dev["device"]], segment_count(dev)) for dev in followers
                          if dev["device"] in own_effects and dev["device"].upper() in found}
        targets = {dev["device"] for dev in followers
                   if timeline and dev["device"] not in effect_targets and dev["device"].upper() in found}
        lan_targets = targets | set(effect_targets)
        # Set the fixed fallback before starting the lead so cloud requests cannot
        # delay the first LAN cue.
        if lan_targets:
            self.set_followers(followers, colors, power_on, lan_targets)
        if power_on:
            self.hub.api.power(leader, True)
        self.start_scene(leader, step)
        for dev, scene in scene_followers:
            with self.follower_errors(dev):
                if power_on:
                    self.hub.api.power(dev, True)
                self.start_scene(dev, scene)
        if not lan_targets:
            self.set_followers(followers, colors, power_on, lan_targets)
        segment_targets = [f for f, (effect, _) in effect_targets.items() if effect in EFFECTS]
        if segment_targets:
            self.hub.lan.segment_mode(segment_targets, True)
        with self.lock:
            self.index = index
            self.step_started = time.time()
            self.next_change = self.step_started + self.length(index)
            self.waiting_until = None
            self.error = None
            started = time.monotonic()
            if targets:
                self.animation = {"timeline": timeline, "started": started, "next": started,
                                  "targets": targets, "sent": {}, "failed": set()}
            if effect_targets:
                self.effects = {"targets": effect_targets, "colors": step["colors"],
                                "started": started, "next": started, "failed": set(),
                                "blocks": {f: {"step": -1, "shown": [None] * count, "queue": [], "next_send": 0}
                                           for f, (effect, count) in effect_targets.items()
                                           if effect in BLOCK_EFFECTS}}
        self.add_event(f"Now showing {step['name']}")

    def end_effects(self):
        """Return effect lights to normal control. Call before any new light command."""
        with self.lock:
            running, self.effects = self.effects, None
        segment_targets = [f for f, (effect, _) in running["targets"].items() if effect in EFFECTS] if running else []
        if segment_targets:
            self.hub.lan.segment_mode(segment_targets, False)

    def start_scene(self, dev, scene):
        if scene["kind"] == "diy":
            self.hub.api.diy_scene(dev, scene["value"])
        else:
            self.hub.api.light_scene(dev, scene["value"])

    @contextlib.contextmanager
    def follower_errors(self, dev):
        """A follower the cloud can't reach is skipped so the rest of the show keeps playing."""
        try:
            yield
        except GoveeError as err:
            self.add_event(f"Skipped {dev['deviceName']}: {err}", "error")

    def set_followers(self, followers, colors, power_on, lan_targets):
        for dev in followers:
            with self.follower_errors(dev):
                self.set_follower(dev, colors, power_on, dev["device"] in lan_targets)

    def set_follower(self, dev, colors, power_on, on_lan):
        if power_on:
            self.hub.api.power(dev, True)
        if on_lan:
            return
        count = segment_count(dev)
        if not count:
            self.hub.api.color(dev, colors[0])
            return
        groups = {}
        for seg in range(count):
            groups.setdefault(colors[seg % len(colors)], []).append(seg)
        for rgb, segs in groups.items():
            self.hub.api.segments(dev, segs, rgb)

    def paint_animation(self):
        with self.lock:
            motion = self.animation
            now = time.monotonic()
            if not motion or now < motion["next"]:
                return
            motion["next"] = now + LAN_INTERVAL_SECONDS
            cue = cue_at(motion["timeline"], int((now - motion["started"]) * 1_000))
            color = cue["colors"][0]
            targets = [f for f in self.cfg["followers"]
                       if f in motion["targets"] and f not in motion["failed"] and motion["sent"].get(f) != color]
        if not targets:
            return
        results = self.hub.lan.paint(targets, color)
        with self.lock:
            for target, error in results.items():
                if error is None:
                    motion["sent"][target] = color
                else:
                    motion["failed"].add(target)
                    self.add_event(f"Stopped LAN updates for {self.hub.name(target)}: {error}", "error")

    def paint_effects(self):
        with self.lock:
            running = self.effects
            now = time.monotonic()
            if not running or now < running["next"]:
                return
            running["next"] = now + EFFECT_INTERVAL_SECONDS
            elapsed = now - running["started"]
            frames = {device_id: effect_frame(effect, running["colors"], count, elapsed)
                      for device_id, (effect, count) in running["targets"].items()
                      if effect in EFFECTS and device_id not in running["failed"]}
            sends = self._next_block_commands(running, elapsed, now)
        for device_id, rgb, blocks in sends:
            if self.hub.lan.paint_blocks(device_id, rgb, blocks) is None:
                with self.lock:
                    shown = running["blocks"][device_id]["shown"]
                    for b in blocks:
                        shown[b] = rgb
        for device_id, frame in frames.items():
            error = self.hub.lan.paint_segments(device_id, frame)
            if error:
                with self.lock:
                    running["failed"].add(device_id)
                self.add_event(f"Stopped LAN effect for {self.hub.name(device_id)}: {error}", "error")

    def _next_block_commands(self, running, elapsed, now):
        """Queue the blocks that differ from what the light shows, and release one command per gap.

        Blocks that fail to send stay different, so the next step sends them again."""
        sends = []
        for device_id, state in running["blocks"].items():
            effect, count = running["targets"][device_id]
            step = int(elapsed // BLOCK_STEP_SECONDS[effect])
            if step != state["step"]:
                state["step"] = step
                groups = {}
                for b, rgb in enumerate(block_frame(effect, running["colors"], count, step)):
                    if state["shown"][b] != rgb:
                        groups.setdefault(rgb, []).append(b)
                state["queue"] = list(groups.items())
            if state["queue"] and now >= state["next_send"]:
                state["next_send"] = now + BLOCK_COMMAND_GAP_SECONDS
                sends.append((device_id, *state["queue"].pop(0)))
        return sends

    def play(self, index, power_on):
        if index is None:
            self.add_event("Add or turn on a scene in the playlist first", "error")
            return
        self.show_step(index, power_on or self.status == "idle")
        with self.lock:
            self.status = "playing"
            self.leader_power = 1
            self.paused_remaining = None
        self.hub.update_awake()

    def stop(self, turn_off_leader):
        cfg = self.cfg
        self.end_effects()
        with self.lock:
            self.animation = None
        if turn_off_leader:
            self.hub.api.power(self.hub.device(cfg["leader"]), False)
        for follower_id in cfg["followers"]:
            self.hub.api.power(self.hub.device(follower_id), False)
        with self.lock:
            self.status = "idle"
            self.next_change = None
            self.paused_remaining = None
            if turn_off_leader:
                self.leader_power = 0
        self.hub.update_awake()

    def handle(self, cmd):
        action = cmd["action"]
        if action == "start":
            self.add_event("Show started from the app")
            self.play(self.neighbor(self.index, 0), True)
        elif action == "stop":
            self.stop(turn_off_leader=True)
            self.add_event("Show stopped; group lights off")
        elif action in ("next", "prev"):
            self.play(self.neighbor(self.index, 1 if action == "next" else -1), self.status == "idle")
        elif action == "goto":
            if cmd["index"] < len(self.cfg["playlist"]):
                self.play(cmd["index"], self.status == "idle")
        elif action == "reapply" and self.status != "idle" and self.index is not None:
            paused = self.status == "paused"
            self.play(self.index, False)
            if paused:
                with self.lock:
                    self.status = "paused"
                    self.paused_remaining = self.length(self.index)
                    self.next_change = None
        elif action == "pause" and self.status == "playing":
            with self.lock:
                self.status = "paused"
                self.paused_remaining = max(0, self.next_change - time.time())
                self.next_change = None
            self.add_event("Paused on the current scene")
        elif action == "resume" and self.status == "paused":
            with self.lock:
                self.status = "playing"
                self.next_change = time.time() + (self.paused_remaining or 0)
                self.paused_remaining = None
            self.add_event("Resumed")

    def poll_leader(self):
        cfg = self.cfg
        state = self.hub.api.state(self.hub.device(cfg["leader"]))
        online = state.get("online") is not False
        power = state.get("powerSwitch") if online else None
        with self.lock:
            self.leader_online = online
            self.leader_power = power
        if not cfg["follow_schedule"]:
            return
        if power == 1 and self.status == "idle" and self.enabled_indexes():
            self.add_event("Lead light turned on by schedule; starting show")
            self.play(self.neighbor(None, 1), True)
        elif power == 0 and self.status != "idle":
            self.add_event("Lead light turned off by schedule; stopping show")
            self.stop(turn_off_leader=False)

    def run(self):
        while not self.closed.is_set():
            try:
                try:
                    tick = EFFECT_INTERVAL_SECONDS if self.effects else IDLE_TICK_SECONDS
                    cmd = self.commands.get(timeout=tick)
                except queue.Empty:
                    cmd = None
                if self.closed.is_set():
                    break
                if cmd:
                    self.handle(cmd)
                now = time.time()
                if now - self.last_poll >= STATE_POLL_SECONDS:
                    self.last_poll = now
                    self.poll_leader()
                if self.status == "playing" and self.next_change and now >= self.next_change:
                    self.play(self.neighbor(self.index, 1), False)
                self.paint_animation()
                self.paint_effects()
            except KeyError:
                break  # group was deleted
            except GoveeError as err:
                with self.lock:
                    self.error = str(err)
                    self.waiting_until = None
                self.add_event(f"Govee error: {err}", "error")
                time.sleep(5)
            except Exception as err:  # keep the show thread alive
                log.exception("Unexpected error in %s", self.id)
                with self.lock:
                    self.error = str(err)
                time.sleep(5)
        with self.lock:
            self.status = "idle"
        self.hub.update_awake()

    def snapshot(self):
        cfg = self.cfg
        with self.lock:
            now = time.time()
            playlist = cfg["playlist"]
            current = playlist[self.index] if self.index is not None and self.index < len(playlist) else None
            remaining = (self.next_change - now) if self.next_change else self.paused_remaining
            return {
                "id": self.id,
                "name": cfg["name"],
                "status": self.status,
                "follow_schedule": cfg["follow_schedule"],
                "step_seconds": cfg["step_seconds"],
                "length": current.get("length_seconds") or cfg["step_seconds"] if current else cfg["step_seconds"],
                "leader": {"id": cfg["leader"], "name": self.hub.name(cfg["leader"]),
                           "power": self.leader_power, "online": self.leader_online},
                "followers": [{"id": f, "name": self.hub.name(f),
                               "segments": segment_count(self.hub.devices.get(f, {})),
                               "effects": list(effects_for(self.hub.devices.get(f, {})))} for f in cfg["followers"]],
                "index": self.index,
                "current": current and {**current, **dict(zip(FOLLOWER_CHOICES, follower_choices(cfg, current)))},
                "follower_defaults": {key: cfg.get(key, {}) for key in FOLLOWER_CHOICES},
                "remaining": max(0, remaining) if remaining is not None else None,
                "waiting": max(0, self.waiting_until - now) if self.waiting_until and self.waiting_until > now else None,
                "error": self.error,
                "playlist": playlist,
                "animation": ({"targets": sorted(self.animation["targets"]),
                               "sent": dict(self.animation["sent"]),
                               "failed": sorted(self.animation["failed"])} if self.animation else None),
                "effects": ({"targets": {f: effect for f, (effect, _) in self.effects["targets"].items()},
                             "failed": sorted(self.effects["failed"])} if self.effects else None),
                "events": list(self.events)[:25],
            }


COMMANDS = {"start", "stop", "next", "prev", "goto", "pause", "resume"}


def make_handler(hub):
    analysis_slot = threading.BoundedSemaphore()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def send_json(self, data, status=HTTPStatus.OK):
            body = json.dumps(data).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def read_json(self):
            if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
                raise ValueError("Use application/json")
            length = int(self.headers.get("Content-Length") or 0)
            if length > 200_000:
                raise ValueError("Request is too large")
            return json.loads(self.rfile.read(length) or b"{}")

        def do_GET(self):
            url = urlparse(self.path)
            try:
                if url.path == "/api/state":
                    return self.send_json(hub.snapshot())
                if url.path == "/api/captures":
                    saved = [f.stem for f in CAPTURES.glob("*") if f.suffix in CAPTURE_TYPES] if CAPTURES.is_dir() else []
                    return self.send_json({"saved": sorted(set(saved))})
                if url.path == "/api/scenes":
                    device_id = parse_qs(url.query).get("device", [""])[0]
                    if device_id not in hub.devices:
                        return self.send_json({"error": "Unknown device"}, HTTPStatus.NOT_FOUND)
                    return self.send_json({"scenes": hub.scenes(device_id)})
            except GoveeError as err:
                return self.send_json({"error": str(err)}, HTTPStatus.BAD_GATEWAY)
            if url.path.startswith("/captures/"):
                return self.send_capture(url.path.removeprefix("/captures/"))
            name = "index.html" if url.path in ("/", "/index.html") else url.path.lstrip("/")
            file = (STATIC / name).resolve()
            if STATIC not in file.parents or not file.is_file():
                return self.send_error(HTTPStatus.NOT_FOUND)
            types = {".html": "text/html", ".css": "text/css", ".js": "text/javascript", ".svg": "image/svg+xml"}
            body = file.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", types.get(file.suffix, "application/octet-stream") + "; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def send_capture(self, name):
            file = (CAPTURES / name).resolve()
            if file.parent != CAPTURES.resolve() or file.suffix not in CAPTURE_TYPES or not file.is_file():
                return self.send_error(HTTPStatus.NOT_FOUND)
            body = file.read_bytes()
            # Browsers ask for byte ranges to seek in a video.
            span = byte_range(self.headers.get("Range"), len(body))
            if span is False:
                self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                self.send_header("Content-Range", f"bytes */{len(body)}")
                self.send_header("Content-Length", "0")
                return self.end_headers()
            start, end = span or (0, len(body) - 1)
            self.send_response(HTTPStatus.PARTIAL_CONTENT if span else HTTPStatus.OK)
            self.send_header("Content-Type", CAPTURE_TYPES[file.suffix])
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Accept-Ranges", "bytes")
            if span:
                self.send_header("Content-Range", f"bytes {start}-{end}/{len(body)}")
            self.send_header("Content-Length", str(end - start + 1))
            self.end_headers()
            try:
                self.wfile.write(body[start:end + 1])
            except (BrokenPipeError, ConnectionResetError):
                pass  # the browser stopped loading the video

        def do_POST(self):
            url = urlparse(self.path)
            parts = url.path.strip("/").split("/")
            if parts == ["api", "animation", "analyze"]:
                return self.analyze_media(parse_qs(url.query))
            if parts == ["api", "captures", "analyze"]:
                return self.analyze_saved(parse_qs(url.query))
            try:
                body = self.read_json()
                if parts == ["api", "groups"]:
                    group_id = hub.create_group(body)
                    return self.send_json({**hub.snapshot(), "created": group_id})
                if len(parts) == 3 and parts[:2] == ["api", "groups"]:
                    hub.update_group(parts[2], body)
                elif len(parts) == 4 and parts[:2] == ["api", "groups"] and parts[3] == "command":
                    show = hub.shows[parts[2]]
                    action = body.get("action")
                    if action not in COMMANDS:
                        raise ValueError("Unknown action")
                    cmd = {"action": action}
                    if action == "goto":
                        cmd["index"] = int(body["index"])
                        if not 0 <= cmd["index"] < len(show.cfg["playlist"]):
                            raise ValueError("Scene index out of range")
                    show.commands.put(cmd)
                elif len(parts) == 4 and parts[:2] == ["api", "groups"] and parts[3] == "delete":
                    hub.delete_group(parts[2])
                elif parts == ["api", "devices", "refresh"]:
                    hub.refresh_devices()
                    hub.scene_cache.clear()
                else:
                    return self.send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)
            except KeyError:
                return self.send_json({"error": "Group not found"}, HTTPStatus.NOT_FOUND)
            except (ValueError, TypeError) as err:
                return self.send_json({"error": str(err)}, HTTPStatus.BAD_REQUEST)
            except GoveeError as err:
                return self.send_json({"error": str(err)}, HTTPStatus.BAD_GATEWAY)
            self.send_json(hub.snapshot())

        def analyze_saved(self, query):
            source = saved_capture(query)
            if not source:
                return self.send_json({"error": "No saved video for this item."}, HTTPStatus.NOT_FOUND)
            if not analysis_slot.acquire(blocking=False):
                return self.send_json({"error": "Another clip is being analyzed. Try again when it finishes."},
                                      HTTPStatus.SERVICE_UNAVAILABLE)
            try:
                with open(source, "rb") as media:
                    result = analyze(media, camera=True)
                return self.send_json({**result, "video": f"/captures/{source.name}"})
            except ValueError as err:
                return self.send_json({"error": str(err)}, HTTPStatus.BAD_REQUEST)
            except AnalysisUnavailable as err:
                return self.send_json({"error": str(err)}, HTTPStatus.SERVICE_UNAVAILABLE)
            finally:
                analysis_slot.release()

        def analyze_media(self, query):
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                return self.send_json({"error": "Invalid file size"}, HTTPStatus.BAD_REQUEST)
            if length > MAX_MEDIA_BYTES:
                return self.send_json({"error": "Choose a file up to 64 MiB."},
                                      HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
            if length <= 0 or self.headers.get("Content-Type") != "application/octet-stream":
                return self.send_json({"error": "Send one GIF, MP4, or MOV file."}, HTTPStatus.BAD_REQUEST)
            if not analysis_slot.acquire(blocking=False):
                return self.send_json({"error": "Another clip is being analyzed. Try again when it finishes."},
                                      HTTPStatus.SERVICE_UNAVAILABLE)
            try:
                self.connection.settimeout(15)
                with tempfile.TemporaryFile() as media:
                    while length:
                        chunk = self.rfile.read(min(length, 128 * 1024))
                        if not chunk:
                            raise ValueError("The clip upload did not finish.")
                        media.write(chunk)
                        length -= len(chunk)
                    media.seek(0)
                    target = capture_path(query)
                    result = analyze(media, camera=bool(target))
                    if target:
                        CAPTURES.mkdir(exist_ok=True)
                        try:
                            media.seek(0)
                            save_clip(media, target)
                        except Exception:  # the analysis already read the clip; keep it as recorded
                            log.warning("Could not rewrite the clip; saving it as recorded", exc_info=True)
                            media.seek(0)
                            with open(target, "wb") as out:
                                shutil.copyfileobj(media, out)
                        result["video"] = f"/captures/{target.name}"
                    return self.send_json(result)
            except (BrokenPipeError, ConnectionResetError):
                log.info("The client closed the clip analysis request")
            except TimeoutError:
                return self.send_json({"error": "The clip upload timed out."}, HTTPStatus.REQUEST_TIMEOUT)
            except ValueError as err:
                return self.send_json({"error": str(err)}, HTTPStatus.BAD_REQUEST)
            except AnalysisUnavailable as err:
                return self.send_json({"error": str(err)}, HTTPStatus.SERVICE_UNAVAILABLE)
            finally:
                analysis_slot.release()

    return Handler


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


def _capture_name(query):
    return re.sub(r"[^a-z0-9]+", "-", query.get("save", [""])[0].lower()).strip("-")[:60]


def capture_path(query):
    """Where to keep a camera capture: one file per playlist item, replaced by the next capture."""
    name = _capture_name(query)
    ext = "." + query.get("ext", [""])[0]
    if not name or ext not in CAPTURE_TYPES:
        return None
    return CAPTURES / f"{name}{ext}"


def saved_capture(query):
    """The newest saved capture for a playlist item, or None."""
    name = _capture_name(query)
    files = [CAPTURES / f"{name}{ext}" for ext in CAPTURE_TYPES] if name else []
    return max((f for f in files if f.is_file()), key=lambda f: f.stat().st_mtime, default=None)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--config", type=Path, default=CONFIG_PATH)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    api = Govee(load_key())
    hub = Hub(args.config, api)
    api.on_wait = hub.on_wait

    server = ThreadingHTTPServer((args.host, args.port), make_handler(hub))
    log.info("Govee Light Shows running at http://127.0.0.1:%s", args.port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if hub.caffeinate:
            hub.caffeinate.terminate()
        for show in hub.shows.values():
            show.end_effects()
        hub.lan.close()


if __name__ == "__main__":
    main()

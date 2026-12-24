"""Device catalog, group configuration and show coordination."""
from copy import deepcopy
import re
import threading
import time
import uuid

import config
from config import DEFAULT_PLAYLIST_NAME, DEFAULT_STEP_SECONDS, load_config, save_config
from effects import BLOCK_EFFECTS, EFFECTS, effect_metadata
from follower_lan import FollowerLan
from govee import GoveeError, has, segment_count
from lights import DETAILS_FILE, LightDetails, LightTest, check_light
from playback import GroupShow
from playlist import FOLLOWER_CHOICES, FOLLOWER_FIXED, PlaylistValidator, RevisionConflict
from power import SleepInhibitor
import seasons

SCENE_CACHE_SECONDS = 600
DAILY_LIMIT = 10000


def can_lead(dev):
    return has(dev, "powerSwitch") and (has(dev, "diyScene") or has(dev, "lightScene"))


def can_follow(dev):
    return has(dev, "powerSwitch") and (has(dev, "segmentedColorRgb") or has(dev, "colorRgb"))


class Hub:
    """Owns the Govee client, the device list, the config file, and every group show."""

    def __init__(self, cfg_path, api, account=None):
        self.cfg_path = cfg_path
        self.api = api
        self.lock = threading.RLock()
        self.devices = {}
        self.cfg = {}
        self.details = LightDetails(cfg_path.with_name(DETAILS_FILE), account)
        self.light_test = LightTest(self)
        self.scene_cache = {}
        self.sleep_lock = SleepInhibitor()
        self.refresh_devices()
        self.validator = PlaylistValidator(self)
        self.cfg = load_config(self.cfg_path, self.devices, self.find_scene)
        self._apply_details()
        self.lan = FollowerLan()
        self.shows = {}
        for group in self.cfg["groups"]:
            self._start_show(group)

    # ----- devices and scenes -----
    def refresh_devices(self):
        devices = {d["device"]: d for d in self.api.devices()}
        with self.lock:
            self.details.apply(devices, self.cfg.get("lights", {}))
            self.devices = devices
            self.scene_cache.clear()
            self.version = uuid.uuid4().hex

    def _apply_details(self):
        with self.lock:
            self.details.apply(self.devices, self.cfg.get("lights", {}))
            self.version = uuid.uuid4().hex

    def update_details(self):
        self.details.update()
        self._apply_details()

    def sign_in(self, email, password, code):
        """Return False if the user must enter the code from the Govee email."""
        if not self.details.account.sign_in(email, password, code):
            return False
        self.update_details()
        return True

    def sign_out(self):
        self.details.account.sign_out()
        self.update_details()

    def save_light(self, device_id, segments, backwards):
        """Save the user's corrections. A value that agrees with Govee stays automatic."""
        dev = self.device(device_id)
        check_light(dev, segments, backwards)
        light = {**({"segments": segments} if segments != self.details.automatic(dev) else {}),
                 **({"reversed": True} if backwards else {})}
        with self.lock:
            lights = {**self.cfg.get("lights", {}), device_id: light}
            self.save({**self.cfg, "lights": {key: value for key, value in lights.items() if value}})
            self._apply_details()
        self.light_test.finish()

    def check_not_in_use(self, device_id):
        with self.lock:
            for show in self.shows.values():
                if device_id == show.cfg["leader"]:
                    # A show that follows the schedule would start when the test turns on the light.
                    raise ValueError("A lead light plays its own scenes, so it has no test")
                if device_id in show.cfg["followers"] and show.status != "idle":
                    raise ValueError("Stop the show before you test this light")

    def device(self, device_id):
        dev = self.devices.get(device_id)
        if not dev:
            raise GoveeError(f"Device {device_id} is not in your Govee account")
        return dev

    def name(self, device_id):
        dev = self.devices.get(device_id)
        return dev["deviceName"] if dev else f"Missing device ({device_id})"

    def scenes(self, device_id):
        cached = self.scene_cache.get(device_id)
        if cached and time.time() - cached[0] < SCENE_CACHE_SECONDS:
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

    def save(self, cfg):
        with self.lock:
            save_config(self.cfg_path, cfg)
            self.cfg = cfg
            self.version = uuid.uuid4().hex

    def group_cfg(self, group_id):
        for g in self.cfg["groups"]:
            if g["id"] == group_id:
                return g
        raise KeyError("Group not found")

    def items(self):
        """The scenes of all playlists in all groups."""
        return [item for group in self.cfg["groups"] for item in seasons.all_items(group)]

    # ----- groups -----
    def _start_show(self, group):
        show = GroupShow(self, group["id"])
        self.shows[group["id"]] = show
        show.start()

    def _validate_members(self, leader, followers, group_id=None):
        if not isinstance(followers, list):
            raise ValueError("Choose a list of followers")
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

    @staticmethod
    def _group_name(body):
        name = body.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Give the group a name")
        return name.strip()[:40]

    def create_group(self, body):
        name = self._group_name(body)
        leader = body.get("leader")
        followers = body.get("followers", [])
        with self.lock:
            self._validate_members(leader, followers)
            slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "group"
            playlist = seasons.new_playlist(DEFAULT_PLAYLIST_NAME)
            group = {"id": f"{slug}-{uuid.uuid4().hex[:12]}", "revision": 0, "name": name, "leader": leader,
                     "followers": list(followers), "step_seconds": DEFAULT_STEP_SECONDS,
                     "follow_schedule": True, "playlists": [playlist],
                     "playlist_id": playlist["id"], "playlist": []}
            self.save({**self.cfg, "groups": [*self.cfg["groups"], group]})
            self._start_show(group)
        return group["id"]

    def update_group(self, group_id, body):
        # Validate a private copy. Loading uncached scenes can involve slow cloud requests.
        with self.lock:
            previous = self.group_cfg(group_id)
            if "revision" in body and body["revision"] != previous["revision"]:
                raise RevisionConflict()
            show = self.shows[group_id]
        membership = "leader" in body or "followers" in body
        group = deepcopy(previous) if membership else previous.copy()
        events = []
        if "name" in body:
            group["name"] = self._group_name(body)
        if membership:
            leader = body.get("leader", group["leader"])
            followers = body.get("followers", group["followers"])
            self._validate_members(leader, followers, group_id)
            if leader != group["leader"]:
                before = len(seasons.all_items(group))
                for holder in seasons.holders(group):
                    holder["playlist"] = [p for p in holder["playlist"] if self.find_scene(leader, p["kind"], p["value"])]
                dropped = before - len(seasons.all_items(group))
                if dropped:
                    events.append(f"Removed {dropped} scenes that the new lead light doesn't have")
            group["leader"], group["followers"] = leader, list(followers)
            for item in [group, *seasons.all_items(group)]:
                for key in (*FOLLOWER_CHOICES, FOLLOWER_FIXED):
                    if key in item:
                        item[key] = ([f for f in item[key] if f in followers] if key == FOLLOWER_FIXED
                                     else {f: s for f, s in item[key].items() if f in followers})
                        if not item[key]:
                            del item[key]
            events.append("Group lights updated")
        if "step_seconds" in body:
            seconds = self.validator.scene_length(body["step_seconds"])
            group["step_seconds"] = seconds
            events.append(f"Scene length set to {seconds} seconds")
        if any(key in body for key in FOLLOWER_CHOICES):
            self.validator.set_defaults(group, body)
            events.append("Follower defaults saved")
        if "follow_schedule" in body:
            if not isinstance(body["follow_schedule"], bool):
                raise ValueError("Invalid schedule setting")
            group["follow_schedule"] = body["follow_schedule"]
            events.append("Follow Govee schedule " + ("on" if group["follow_schedule"] else "off"))
        if "shuffle" in body:
            if not isinstance(body["shuffle"], bool):
                raise ValueError("Invalid shuffle setting")
            group["shuffle"] = body["shuffle"]
            events.append("Shuffle " + ("on" if group["shuffle"] else "off"))
        if "playlist" in body or "playlist_edit" in body:
            if "playlist" in body and "playlist_edit" in body:
                raise ValueError("Send a playlist or a playlist edit, not both")
            playlist_id = body.get("playlist_id", group["playlist_id"])
            edited = {**group, "playlist": seasons.items_of(group, playlist_id)}
            seasons.set_items(group, playlist_id, self.validator.apply_edit(edited, body["playlist_edit"])
                              if "playlist_edit" in body else self.validator.validate(edited, body["playlist"]))
            events.append(f"{seasons.find(group, playlist_id)['name']} playlist saved")
        if "playlists_edit" in body:
            seasons.edit_playlists(group, body["playlists_edit"], seasons.show_day())
            if body["playlists_edit"]["op"] != "use":
                events.append("List of playlists saved")
        with self.lock, show.lock:
            if self.group_cfg(group_id) is not previous:
                raise RevisionConflict()
            if membership:
                self._validate_members(leader, followers, group_id)
            self._replace_group(show, previous, group, events)
        self.update_awake()

    def _replace_group(self, show, previous, group, events=()):
        """Save the changed group. The caller holds the config lock and the show lock."""
        group["revision"] += 1
        self.save({**self.cfg, "groups": [group if g is previous else g for g in self.cfg["groups"]]})
        show.config_changed(previous, group)
        for message in events:
            show.add_event(message)
        if group["playlist_id"] != previous["playlist_id"]:
            show.add_event(f"Changed to the {seasons.find(group, group['playlist_id'])['name']} playlist")

    def follow_dates(self, group_id):
        """Change the playlist if today's date selects a different one."""
        with self.lock:
            previous = self.group_cfg(group_id)
            group = previous.copy()
            seasons.follow_dates(group, seasons.show_day())
            if group.get("season") != previous.get("season"):
                show = self.shows[group_id]
                with show.lock:
                    self._replace_group(show, previous, group)

    def command_all(self, action):
        """Start or pause the shows that can do it, or stop all of them."""
        for show in list(self.shows.values()):
            if action == "start" and show.status != "playing" and show.enabled_indexes():
                show.submit({"action": "resume" if show.status == "paused" else "start"})
            elif action == "stop" or (action == "pause" and show.status == "playing"):
                show.submit({"action": action})

    def delete_group(self, group_id, revision=None):
        with self.lock:
            group = self.group_cfg(group_id)
            if revision is not None and revision != group["revision"]:
                raise RevisionConflict()
            self.save({**self.cfg, "groups": [g for g in self.cfg["groups"] if g is not group]})
            show = self.shows.pop(group_id)
        show.close()
        self.update_awake()

    def update_awake(self):
        with self.lock:
            active = bool(self.cfg.get("prevent_sleep_while_active")) and any(
                s.status != "idle" for s in self.shows.values())
            self.sleep_lock.hold(active)

    def close(self):
        self.light_test.finish()
        for show in list(self.shows.values()):
            show.close()
        self.update_awake()
        self.lan.close()

    def snapshot(self, version=None):
        with self.lock:
            compact = version == self.version
            state = {
                "version": self.version,
                "groups": [show.snapshot(compact) for show in self.shows.values()],
                "usage": {"today": self.api.calls_today, "limit": DAILY_LIMIT},
            }
            if compact:
                return state
            group_of = {}
            for g in self.cfg["groups"]:
                group_of[g["leader"]] = g["id"]
                for f in g["followers"]:
                    group_of[f] = g["id"]
            devices = [{
                "id": d["device"], "name": d["deviceName"], "sku": d["sku"],
                "segments": segment_count(d), "auto_segments": self.details.automatic(d),
                "reversed": d["reversed"], "can_lead": can_lead(d), "can_follow": can_follow(d),
                "group": group_of.get(d["device"]),
            } for d in sorted(self.devices.values(), key=lambda d: d["deviceName"].lower())
                if can_lead(d) or can_follow(d)]
            return {
                **state,
                "devices": devices,
                "light_details": self.details.status(),
                "animation_prototype": config.LAN_ANIMATION_ENABLED,
                "follower_effects": {**EFFECTS, **BLOCK_EFFECTS} if config.LAN_ANIMATION_ENABLED else {},
                "effect_metadata": effect_metadata() if config.LAN_ANIMATION_ENABLED else {},
            }

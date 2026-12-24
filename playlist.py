"""Playlist validation and follower selection shared by editing and playback."""
import uuid

import config
from animation import parse_color, validate_timeline
from captures import is_capture_of
from effects import BLOCK_EFFECTS, EFFECTS
from govee import segment_count

MIN_STEP_SECONDS = 30
MAX_STEP_SECONDS = 3600

FOLLOWER_CHOICES = ("follower_scenes", "follower_effects")
FOLLOWER_FIXED = "follower_fixed"
ICICLE_SKUS = {"H80D1", "H70D1", "H70D2"}


class RevisionConflict(Exception):
    def __init__(self):
        super().__init__("This group changed on another device. Reopen it before saving.")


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


def is_icicle(dev):
    """Icicle lights, including models that are not in the list but have "icicle" in the name."""
    return dev.get("sku") in ICICLE_SKUS or "icicle" in dev.get("deviceName", "").lower()


def effects_for(dev):
    """The LAN effects a light can play: block effects, segment effects, or none.

    Real-light tests on H80D1: icicles light only some strands in LAN segment mode, but block
    commands reach every strand if they arrive slowly.
    """
    if not segment_count(dev):
        return {}
    return BLOCK_EFFECTS if is_icicle(dev) else EFFECTS


def follower_outputs(group, item, devices):
    scenes, effects = follower_choices(group, item)
    supported = {f: e for f, e in effects.items() if e in effects_for(devices.get(f, {}))} if config.LAN_ANIMATION_ENABLED else {}
    return scenes, supported


class PlaylistValidator:
    def __init__(self, hub):
        self.hub = hub

    def apply_edit(self, group, edit):
        """Change one item, the order, or a batch of reviewed colors without resending all timelines."""
        if not isinstance(edit, dict):
            raise ValueError("Invalid playlist edit")
        items = list(group["playlist"])
        op = edit.get("op")
        if op == "add":
            item = edit.get("item")
            if not isinstance(item, dict) or "id" in item:
                raise ValueError("Expected a new playlist item")
            return items + self.validate(group, [item], new=True)
        indexes = {item["id"]: index for index, item in enumerate(items)}
        if op == "update":
            updates = edit.get("items")
            if not isinstance(updates, list) or not updates:
                raise ValueError("Choose at least one scene")
            changed = []
            for update in updates:
                if not isinstance(update, dict) or update.get("id") not in indexes:
                    raise RevisionConflict()
                old = items[indexes[update["id"]]]
                changed.append({**old, **update})
            for item in self.validate(group, changed):
                items[indexes[item["id"]]] = item
            return items
        if op not in ("remove", "move") or edit.get("id") not in indexes:
            raise ValueError("Invalid playlist operation or scene")
        item = items.pop(indexes[edit["id"]])
        if op == "move":
            to = edit.get("to")
            if type(to) is not int or not 0 <= to <= len(items):
                raise ValueError("Invalid playlist position")
            items.insert(to, item)
        return items

    def validate(self, group, items, *, new=False):
        if not isinstance(items, list):
            raise ValueError("Invalid playlist")
        previous = {} if new else {p["id"]: p for p in group["playlist"]}
        if not all(isinstance(item, dict) for item in items):
            raise ValueError("Invalid playlist item")
        supplied = {item.get("id") for item in items}
        seen = set()
        playlist = []
        for item in items:
            if not isinstance(item.get("colors"), list):
                raise ValueError("Invalid playlist item")
            scene = self.hub.find_scene(group["leader"], item.get("kind"), item.get("value"))
            if not scene:
                raise ValueError(f"{self.hub.name(group['leader'])} doesn't have the scene {item.get('name') or 'you picked'}")
            colors = [parse_color(c) for c in item.get("colors", [])]
            if not colors:
                raise ValueError(f"{scene['name']}: use at least 1 color")
            item_id = item.get("id")
            if item_id is None:
                # Older local callers may supply a complete playlist without IDs.
                item_id = next((k for k, p in previous.items() if k not in seen
                                and (p["kind"], p["value"]) == (scene["kind"], scene["value"])
                                and k not in supplied), None)
                item_id = item_id or uuid.uuid4().hex
            elif (item_id in seen or item_id not in previous or
                  any(previous[item_id][k] != scene[k] for k in ("kind", "value"))):
                raise ValueError("Unknown or duplicate playlist item ID")
            seen.add(item_id)
            if not isinstance(item.get("enabled", True), bool):
                raise ValueError("Invalid playlist switch")
            saved = {"id": item_id, "kind": scene["kind"], "name": scene["name"], "value": scene["value"],
                     "enabled": item.get("enabled", True), "colors": colors}
            if previous.get(item_id, {}).get("legacy_capture"):
                saved["legacy_capture"] = True
            capture = item.get("capture")
            if capture is not None:
                if capture != previous.get(item_id, {}).get("capture") and not is_capture_of(item_id, capture):
                    raise ValueError(f"{scene['name']}: the recorded video is not available. Record it again.")
                saved["capture"] = capture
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
                saved["length_seconds"] = self.scene_length(length)
            playlist.append(saved)
        return playlist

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

    def set_defaults(self, group, body):
        if body.get(FOLLOWER_FIXED):
            raise ValueError("Group defaults: fixed colors is the default when no choice is set")
        defaults = self._follower_choices(group, "Group defaults",
                                          {key: body.get(key, group.get(key)) for key in FOLLOWER_CHOICES})
        for key in FOLLOWER_CHOICES:
            group.pop(key, None)
        group.update(defaults)

    @staticmethod
    def scene_length(value):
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
                raise ValueError(f"{item_name}: {self.hub.name(device_id)} is not in this group")
            if effect not in effects_for(self.hub.devices.get(device_id, {})):
                raise ValueError(f"{item_name}: {self.hub.name(device_id)} can't play that LAN effect")
        return dict(choices)

    def _follower_scenes(self, group, item_name, choices):
        if not choices:
            return {}
        if not isinstance(choices, dict):
            raise ValueError(f"{item_name}: invalid follower scenes")
        saved = {}
        for device_id, choice in choices.items():
            if device_id not in group["followers"]:
                raise ValueError(f"{item_name}: {self.hub.name(device_id)} is not in this group")
            if not isinstance(choice, dict):
                raise ValueError(f"{item_name}: invalid scene for {self.hub.name(device_id)}")
            scene = self.hub.find_scene(device_id, choice.get("kind"), choice.get("value"))
            if not scene:
                raise ValueError(f"{self.hub.name(device_id)} doesn't have the scene {choice.get('name') or 'you picked'}")
            saved[device_id] = {"kind": scene["kind"], "name": scene["name"], "value": scene["value"]}
        return saved

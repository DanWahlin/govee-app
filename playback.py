"""Run one light show, including scene scheduling and LAN effects."""
import collections
import contextlib
import logging
import queue
import random
import threading
import time

import config
from animation import cue_at
from effects import BLOCK_EFFECTS, BLOCK_STEP_SECONDS, EFFECTS, block_frame, effect_frame
from govee import GoveeError, public_segment_count, request_wait, segment_count
from playlist import FOLLOWER_CHOICES, effects_for, follower_choices, follower_outputs, is_icicle

STATE_POLL_SECONDS = 60
DATE_CHECK_SECONDS = 60

LAN_INTERVAL_SECONDS = 0.5
EFFECT_INTERVAL_SECONDS = 0.1
IDLE_TICK_SECONDS = 0.5

BLOCK_COMMAND_GAP_SECONDS = 0.3
# Waits before each new try of a scheduled scene change that failed. The last value repeats.
RETRY_SECONDS = (10, 30, 60, 120, 300)
MOVES = ("next", "prev", "goto")
log = logging.getLogger("shows")


class PlaybackInterrupted(Exception):
    """A stop or shutdown request superseded the pending scene."""


class GroupShow:
    def __init__(self, hub, group_id):
        self.hub = hub
        self.id = group_id
        self.lock = threading.RLock()
        self.commands = queue.Queue()
        self.events = collections.deque(maxlen=60)
        self.closed = threading.Event()
        self.interrupt = threading.Event()
        self.worker = None
        self.poll_thread = None
        self.poll_generation = 0
        self.status = "idle"          # idle | playing | paused
        self.index = None
        self.order = []               # scene IDs in the shuffled order
        self.step_started = None
        self.next_change = None
        self.paused_remaining = None
        self.leader_power = None
        self.leader_online = None
        # Lead power that the app requested. None after a reading confirms it.
        self.requested_power = None
        self.retries = 0
        self.last_poll = 0.0
        self.last_date_check = 0.0
        self.waiting_until = None
        self.error = None
        self.animation = None
        self.effects = None
        self.lan_missing = []
        self.add_event("Ready")

    def start(self):
        self.worker = threading.Thread(target=self.run, daemon=True, name=f"show-{self.id}")
        self.worker.start()

    def submit(self, command):
        if command["action"] == "stop":
            self.interrupt.set()
        self.commands.put(command)

    def wait_for_cloud(self, seconds):
        if seconds > 0:
            self.waiting_until = time.time() + seconds
        try:
            if self.interrupt.wait(seconds):
                raise PlaybackInterrupted()
        finally:
            self.waiting_until = None

    @property
    def cfg(self):
        return self.hub.group_cfg(self.id)

    def add_event(self, text, level="info"):
        with self.lock:
            self.events.appendleft({"time": time.time(), "text": text, "level": level})
        getattr(log, "warning" if level == "error" else "info")("[%s] %s", self.id, text)

    def enabled_indexes(self):
        return [i for i, s in enumerate(self.cfg["playlist"]) if s["enabled"]]

    def play_order(self, first):
        """The positions of the enabled scenes in the order that they play. A new random order starts with `first`."""
        with self.lock:
            enabled = self.enabled_indexes()
            if not self.cfg.get("shuffle"):
                return enabled
            positions = {self.cfg["playlist"][i]["id"]: i for i in enabled}
            if set(self.order) != set(positions):
                self.order = random.sample(list(positions), len(positions))
                self.order.sort(key=lambda item_id: positions[item_id] != first)
            return [positions[item_id] for item_id in self.order]

    def reshuffle(self):
        """Make a new random order when the last scene of the order starts. The scene before it goes to
        the end, so that no scene plays again too soon and Previous still works."""
        with self.lock:
            if self.index is None or len(self.order) < 3 or self.order[-1] != self.cfg["playlist"][self.index]["id"]:
                return
            *rest, before, current = self.order
            self.order = [current, *random.sample(rest, len(rest)), before]

    def neighbor(self, start, step):
        order = self.play_order(start)
        if not order:
            return None
        if start is None or start not in order:
            return order[0] if step >= 0 else order[-1]
        return order[(order.index(start) + step) % len(order)]

    # ----- called from the hub while it holds the config lock -----
    def length(self, index):
        """Seconds that a playlist item plays: its own length, or the group default."""
        playlist = self.cfg["playlist"]
        item = playlist[index] if index is not None and index < len(playlist) else {}
        return item.get("length_seconds") or self.cfg["step_seconds"]

    def _idle(self):
        self.end_effects()
        self.animation = None
        self.status = "idle"
        self.order = []
        self.retries = 0
        self.next_change = self.paused_remaining = self.waiting_until = None

    def config_changed(self, old, new):
        self.poll_generation += 1
        old_index = self.index
        current = old["playlist"][self.index] if self.index is not None else None
        self.index = next((i for i, p in enumerate(new["playlist"]) if current and p["id"] == current["id"]), None)
        if old["leader"] != new["leader"]:
            self.index = self.leader_power = self.leader_online = self.requested_power = None
            self.last_poll = 0
        elif current and self.index is None and self.status != "idle" and self.enabled_indexes():
            # The next row shifts into the removed row's position. Skip disabled rows and wrap. A different
            # playlist starts from its first scene.
            self.end_effects()
            self.animation = None
            self.next_change = None
            enabled = self.enabled_indexes()
            self.index = (next((i for i in enabled if i >= old_index), enabled[0])
                          if old["playlist_id"] == new["playlist_id"] else self.neighbor(None, 1))
            self.commands.put({"action": "replay"})
            return
        if self.index is None or not any(p["enabled"] for p in new["playlist"]):
            if self.status != "idle":
                self._idle()
                self.add_event("Playback stopped. The current scene was removed or no scenes are enabled.")
            return
        if self.status == "idle":
            return
        item = new["playlist"][self.index]
        if self.next_change is not None and (item.get("length_seconds") != current.get("length_seconds")
                                             or old["step_seconds"] != new["step_seconds"]):
            self.next_change = self.step_started + self.length(self.index)
        membership_changed = old["followers"] != new["followers"]
        if membership_changed:
            self.end_effects()
            self.animation = None
        if (membership_changed or item["colors"] != current["colors"]
                or follower_choices(old, current) != follower_choices(new, item)):
            self.commands.put({"action": "update_followers"})

    def close(self):
        self.closed.set()
        self.interrupt.set()
        with self.lock:
            self._idle()
        self.commands.put({"action": "noop"})
        if self.worker:
            self.worker.join(timeout=1)

    # ----- light actions (show thread only) -----
    def show_step(self, index, power_on, lead=True):
        """Start a scene. With lead=False, send only the follower output of the scene that plays now."""
        cfg = self.cfg
        step = cfg["playlist"][index]
        colors = [int(c[1:], 16) for c in step["colors"]]
        leader = self.hub.device(cfg["leader"])
        self.hub.light_test.release([cfg["leader"], *cfg["followers"]])
        own_scenes, own_effects = follower_outputs(cfg, step, self.hub.devices)
        scene_followers, followers = [], []
        for device_id in cfg["followers"]:
            with self.device_errors(device_id):
                dev = self.hub.device(device_id)
                if device_id in own_scenes:
                    scene_followers.append((dev, own_scenes[device_id]))
                else:
                    followers.append(dev)
        timeline = step.get("timeline") if config.LAN_ANIMATION_ENABLED and step.get("lan_playback") else None
        lan_wanted = [dev for dev in followers if timeline or dev["device"] in own_effects]
        found, missing = set(), []
        if lan_wanted:
            found, error = self.hub.lan.discover((dev["device"] for dev in lan_wanted), self.interrupt)
            if self.interrupt.is_set():
                return False
            missing = [dev for dev in lan_wanted if dev["device"].upper() not in found]
            if missing:
                self.add_event(f"Fixed palette for {', '.join(dev['deviceName'] for dev in missing)}. "
                               f"{error or 'Not found on the LAN; check LAN Control.'}", "error")
        effect_targets = {dev["device"]: (own_effects[dev["device"]], segment_count(dev)) for dev in followers
                          if dev["device"] in own_effects and dev["device"].upper() in found}
        targets = {dev["device"] for dev in followers
                   if timeline and dev["device"] not in effect_targets and dev["device"].upper() in found}
        lan_targets = targets | set(effect_targets)
        previous = self.effects, self.animation
        self.end_effects()
        with self.lock:
            self.animation = None
        # Set the fixed fallback before starting the lead so cloud requests cannot
        # delay the first LAN cue.
        if lan_targets:
            self.set_followers(followers, colors, power_on, lan_targets)
        if lead:
            try:
                if power_on:
                    self.hub.api.power(leader, True)
                self.start_scene(leader, step)
            except GoveeError:
                self.restore_effects(cfg, *previous)
                raise
        for dev, scene in scene_followers:
            with self.device_errors(dev["device"]):
                if power_on:
                    self.hub.api.power(dev, True)
                self.start_scene(dev, scene)
        if not lan_targets:
            self.set_followers(followers, colors, power_on, lan_targets)
        with self.lock:
            if self.interrupt.is_set():
                return False
            latest = self.cfg
            if latest is not cfg:
                index = next((i for i, item in enumerate(latest["playlist"]) if item["id"] == step["id"]), None)
                if index is None or latest["leader"] != cfg["leader"] or not self.enabled_indexes():
                    if self.status == "idle" and latest["playlist_id"] != cfg["playlist_id"]:
                        self.commands.put({"action": "start"})  # The playlist changed while the show started.
                    return False
                if latest["followers"] != cfg["followers"] or latest["playlist"][index] != step or any(
                        latest.get(k) != cfg.get(k) for k in FOLLOWER_CHOICES):
                    self.commands.put({"action": "goto", "item_id": step["id"]} if lead
                                      else {"action": "update_followers"})
                    return False
            segment_targets = [f for f, (effect, _) in effect_targets.items() if effect in EFFECTS]
            if segment_targets:
                self.hub.lan.segment_mode(segment_targets, True)
            self.index = index
            self.waiting_until = None
            if lead:
                self.step_started = time.time()
                self.next_change = self.step_started + self.length(index)
                self.error = None
                self.retries = 0
            self.lan_missing = [dev["device"] for dev in missing]
            now = time.monotonic()
            # Followers that join a scene continue at its current position.
            started = now if lead else now - (time.time() - self.step_started)
            if targets:
                self.animation = {"timeline": timeline, "started": started, "next": now,
                                  "targets": targets, "sent": {}, "failed": set()}
            if effect_targets:
                self.effects = {"targets": effect_targets, "colors": step["colors"],
                                "started": started, "next": now, "failed": set(),
                                "blocks": {f: {"step": -1, "shown": [None] * count, "queue": [], "next_send": 0}
                                           for f, (effect, count) in effect_targets.items()
                                           if effect in BLOCK_EFFECTS}}
        self.add_event(f"Now showing {step['name']}" if lead else "Follower lights updated")
        return True

    def end_effects(self):
        """Return effect lights to normal control. Call before any new light command."""
        with self.lock:
            running, self.effects = self.effects, None
        segment_targets = [f for f, (effect, _) in running["targets"].items() if effect in EFFECTS] if running else []
        if segment_targets:
            self.hub.lan.segment_mode(segment_targets, False)

    def restore_effects(self, cfg, effects, animation):
        """Continue the follower output of the current scene after the next scene failed to start."""
        with self.lock:
            if self.interrupt.is_set() or self.status == "idle" or self.cfg is not cfg:
                return
            self.effects, self.animation = effects, animation
            if animation:
                animation["sent"] = {}
            if effects:
                # The failed scene can have changed these lights, so send every block again.
                for state in effects["blocks"].values():
                    state.update(step=-1, shown=[None] * len(state["shown"]), queue=[])
                segment_targets = [f for f, (effect, _) in effects["targets"].items() if effect in EFFECTS]
                if segment_targets:
                    self.hub.lan.segment_mode(segment_targets, True)

    def start_scene(self, dev, scene):
        if scene["kind"] == "diy":
            self.hub.api.diy_scene(dev, scene["value"])
        else:
            self.hub.api.light_scene(dev, scene["value"])

    @contextlib.contextmanager
    def device_errors(self, device_id, failures=None):
        """One unavailable light must not prevent commands to the rest of the group."""
        try:
            yield
        except GoveeError as err:
            name = self.hub.name(device_id)
            if failures is not None:
                failures.append(name)
            self.add_event(f"Skipped {name}: {err}", "error")

    def set_followers(self, followers, colors, power_on, lan_targets):
        for dev in followers:
            with self.device_errors(dev["device"]):
                self.set_follower(dev, colors, power_on, dev["device"] in lan_targets)

    def set_follower(self, dev, colors, power_on, on_lan):
        if power_on:
            self.hub.api.power(dev, True)
        if on_lan:
            return
        count, public = segment_count(dev), public_segment_count(dev)
        if not count or count > public:
            # The cloud API can't reach segments above its own count, so give them the first color.
            self.hub.api.color(dev, colors[0])
        count = min(count, public)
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
        with self.lock:
            if self.animation is not motion:
                return
            results = self.hub.lan.paint(targets, color)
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
            frames = {device_id: self._in_direction(device_id, effect_frame(effect, running["colors"], count, elapsed))
                      for device_id, (effect, count) in running["targets"].items()
                      if effect in EFFECTS and device_id not in running["failed"]}
            sends = self._next_block_commands(running, elapsed, now)
        for device_id, rgb, blocks in sends:
            with self.lock:
                if self.effects is not running:
                    return
                if self.hub.lan.paint_blocks(device_id, rgb, blocks) is None:
                    shown = running["blocks"][device_id]["shown"]
                    for b in blocks:
                        shown[b] = rgb
        for device_id, frame in frames.items():
            with self.lock:
                if self.effects is not running:
                    return
                error = self.hub.lan.paint_segments(device_id, frame)
                if error:
                    running["failed"].add(device_id)
                    self.add_event(f"Stopped LAN effect for {self.hub.name(device_id)}: {error}", "error")

    def _in_direction(self, device_id, frame):
        return frame[::-1] if self.hub.devices.get(device_id, {}).get("reversed") else frame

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
                frame = self._in_direction(device_id, block_frame(effect, running["colors"], count, step))
                for b, rgb in enumerate(frame):
                    if state["shown"][b] != rgb:
                        groups.setdefault(rgb, []).append(b)
                state["queue"] = list(groups.items())
            if state["queue"] and now >= state["next_send"]:
                state["next_send"] = now + BLOCK_COMMAND_GAP_SECONDS
                sends.append((device_id, *state["queue"].pop(0)))
        return sends

    def play(self, index, power_on):
        if index is None:
            with self.lock:
                self._idle()
            self.hub.update_awake()
            self.add_event("Add or turn on a scene in the playlist first", "error")
            return
        power_on = power_on or self.status == "idle"
        if power_on:
            self.requested_power = None if self.leader_power == 1 else 1
        if not self.show_step(index, power_on):
            return
        with self.lock:
            if self.closed.is_set() or self.index is None or self.next_change is None:
                return
            self.status = "playing"
            self.leader_power = 1
            self.paused_remaining = None
            self.reshuffle()
        self.hub.update_awake()

    def advance(self):
        """Start the next scene, unless the lead light is off. A scene command turns a light on, so
        without this check a scene change could undo Govee's schedule before the next power reading."""
        if self.cfg["follow_schedule"]:
            self.poll_generation += 1
            self.last_poll = time.time()
            self.apply_leader_state(self.hub.api.state(self.hub.device(self.cfg["leader"])))
            if self.status != "playing":
                return
        self.play(self.neighbor(self.index, 1), False)

    def stop(self):
        cfg = self.cfg
        with self.lock:
            self._idle()
            self.error = None
        self.hub.update_awake()
        failed = []
        for device_id in [cfg["leader"], *cfg["followers"]]:
            with self.device_errors(device_id, failed):
                self.hub.api.power(self.hub.device(device_id), False)
                if device_id == cfg["leader"]:
                    self.leader_power = 0
        if failed:
            self.error = f"Show stopped. Could not turn off: {', '.join(failed)}."
        else:
            self.add_event("Show stopped; group lights off")

    def handle(self, cmd):
        action = cmd["action"]
        if action == "leader_state":
            if cmd["generation"] == self.poll_generation:
                self.apply_leader_state(cmd["state"])
            return
        self.poll_generation += 1
        if action == "start":
            self.add_event("Show started from the app")
            self.play(self.neighbor(self.index, 0), True)
        elif action == "stop":
            self.interrupt.clear()
            self.requested_power = 0
            self.stop()
        elif action in MOVES:
            self.move(cmd)
        elif action == "update_followers" and self.status != "idle" and self.index is not None:
            self.show_step(self.index, False, lead=False)
        elif action == "replay" and self.status != "idle" and self.index is not None:
            paused = self.status == "paused"
            self.play(self.index, False)
            if paused and self.status == "playing":
                with self.lock:
                    self.status = "paused"
                    self.paused_remaining = self.length(self.index)
                    self.next_change = None
        elif action == "pause":
            with self.lock:
                if self.status != "playing" or self.next_change is None:
                    return
                self.status = "paused"
                self.paused_remaining = max(0, self.next_change - time.time())
                self.next_change = None
            self.add_event("Paused on the current scene")
        elif action == "resume":
            with self.lock:
                if self.status != "paused":
                    return
                self.status = "playing"
                self.next_change = time.time() + (self.paused_remaining or 0)
                self.paused_remaining = None
            self.add_event("Resumed")

    def move(self, cmd):
        """Change the scene. Join the changes that wait in the queue, so quick presses start only the last scene."""
        moves = [cmd]
        while self.commands.queue and self.commands.queue[0]["action"] in MOVES:
            moves.append(self.commands.get_nowait())
        index, found = self.index, False
        for cmd in moves:
            if cmd["action"] == "goto":
                target = next((i for i, p in enumerate(self.cfg["playlist"]) if p["id"] == cmd["item_id"]), None)
                if target is None:
                    continue  # The scene was removed after this request.
                index = target
            else:
                index = self.neighbor(index, 1 if cmd["action"] == "next" else -1)
            found = True
        if found:
            self.play(index, self.status == "idle")

    def poll_leader(self):
        if self.poll_thread and self.poll_thread.is_alive():
            return
        generation = self.poll_generation
        leader = self.cfg["leader"]

        def read_power():
            # A slow status request must not stall LAN frames or override a newer command.
            request_wait.set(self.wait_for_cloud)
            try:
                state = self.hub.api.state(self.hub.device(leader))
            except PlaybackInterrupted:
                return
            except GoveeError as err:
                self.add_event(f"Cannot read lead light: {err}", "error")
                return
            self.commands.put({"action": "leader_state", "generation": generation, "state": state})

        self.last_poll = time.time()
        self.poll_thread = threading.Thread(target=read_power, daemon=True, name=f"power-{self.id}")
        self.poll_thread.start()

    def apply_leader_state(self, state):
        online = state.get("online") is not False
        power = state.get("powerSwitch") if online else None
        with self.lock:
            self.leader_online = online
            self.leader_power = power
        requested = self.requested_power
        if power is not None and (power == requested or requested == 1):
            self.requested_power = None
        if requested is not None and power != requested:
            # Govee can report the old power for a while. After Stop, wait for "off" so that a lead
            # light that stays on can't start the show again. After Start, ignore one "off".
            return
        if not self.cfg["follow_schedule"]:
            return
        if power == 1 and self.status == "idle" and self.enabled_indexes():
            self.add_event("Lead light turned on by schedule; starting show")
            self.play(self.neighbor(None, 1), True)
        elif power == 0 and self.status != "idle":
            self.add_event("Lead light turned off by schedule; stopping show")
            # A scene sent just before this reading can have turned the lead light on again. Turn it
            # off too, and wait for "off" before a new "on" can start the show.
            self.requested_power = 0
            self.stop()

    def run(self):
        request_wait.set(self.wait_for_cloud)
        while not self.closed.is_set():
            try:
                try:
                    tick = EFFECT_INTERVAL_SECONDS if self.effects else IDLE_TICK_SECONDS
                    cmd = self.commands.get(timeout=tick)
                except queue.Empty:
                    cmd = None
                if self.closed.is_set():
                    break
                if self.interrupt.is_set() and (not cmd or cmd["action"] != "stop"):
                    continue
                if cmd:
                    self.handle(cmd)
                if self.interrupt.is_set():
                    continue
                now = time.time()
                if now - self.last_date_check >= DATE_CHECK_SECONDS:
                    self.last_date_check = now
                    self.hub.follow_dates(self.id)
                deadline = self.next_change
                if self.status == "playing" and deadline and now >= deadline:
                    self.advance()
                elif now - self.last_poll >= STATE_POLL_SECONDS:
                    self.poll_leader()
                self.paint_animation()
                self.paint_effects()
            except PlaybackInterrupted:
                continue
            except KeyError:
                if self.closed.is_set() or self.id not in self.hub.shows:
                    break
                log.exception("Missing field in show %s", self.id)
                self.interrupt.wait(5)
            except GoveeError as err:
                self.scene_failed(err)
            except Exception as err:  # keep the show thread alive
                log.exception("Unexpected error in %s", self.id)
                self.scene_failed(err)
                self.interrupt.wait(5)
        with self.lock:
            self._idle()
        self.hub.update_awake()

    def scene_failed(self, err):
        """Show the error. If a scene change is due, wait longer before each new try."""
        retry = ""
        with self.lock:
            self.error = str(err)
            self.waiting_until = None
            if self.status == "playing" and (self.next_change is None or self.next_change <= time.time()):
                delay = RETRY_SECONDS[min(self.retries, len(RETRY_SECONDS) - 1)]
                self.retries += 1
                self.next_change = time.time() + delay
                retry = f" (next try in {delay} seconds)"
        self.add_event(f"Show error: {err}{retry}", "error")

    def snapshot(self, compact=False):
        with self.lock:
            cfg = self.cfg
            now = time.time()
            playlist = cfg["playlist"]
            current = playlist[self.index] if self.index is not None and self.index < len(playlist) else None
            remaining = (self.next_change - now) if self.next_change else self.paused_remaining
            if current:
                current = {k: v for k, v in current.items() if k != "timeline"}
                current.update(zip(FOLLOWER_CHOICES, follower_outputs(cfg, current, self.hub.devices)))
            state = {
                "id": self.id,
                "status": self.status,
                "length": current.get("length_seconds") or cfg["step_seconds"] if current else cfg["step_seconds"],
                "leader": {"id": cfg["leader"], "name": self.hub.name(cfg["leader"]),
                           "power": self.leader_power, "online": self.leader_online},
                "index": self.index,
                "next": self.neighbor(self.index, 1) if self.status != "idle" else None,
                "current": current,
                "remaining": max(0, remaining) if remaining is not None else None,
                "waiting": max(0, self.waiting_until - now) if self.waiting_until and self.waiting_until > now else None,
                "error": self.error,
                "animation": ({"targets": sorted(self.animation["targets"]),
                               "sent": dict(self.animation["sent"]),
                               "failed": sorted(self.animation["failed"])} if self.animation else None),
                "effects": ({"targets": {f: effect for f, (effect, _) in self.effects["targets"].items()},
                             "elapsed": time.monotonic() - self.effects["started"],
                             "failed": sorted(self.effects["failed"])} if self.effects else None),
                "lan_missing": self.lan_missing,
                "events": list(self.events)[:25],
            }
            if compact:
                return state
            defaults, default_effects = follower_outputs(cfg, {}, self.hub.devices)
            return {
                **state,
                "revision": cfg["revision"],
                "name": cfg["name"],
                "follow_schedule": cfg["follow_schedule"],
                "step_seconds": cfg["step_seconds"],
                "shuffle": cfg.get("shuffle", False),
                "playlist": playlist,
                "playlist_id": cfg["playlist_id"],
                "playlists": cfg["playlists"],
                "followers": [{"id": f, "name": self.hub.name(f),
                               "allows_timeline": f not in defaults and f not in default_effects,
                               "segments": segment_count(self.hub.devices.get(f, {})),
                               "reversed": self.hub.devices.get(f, {}).get("reversed", False),
                               "icicles": is_icicle(self.hub.devices.get(f, {})),
                               "effects": list(effects_for(self.hub.devices.get(f, {})))} for f in cfg["followers"]],
                "follower_defaults": {key: cfg.get(key, {}) for key in FOLLOWER_CHOICES},
            }

"""What the app knows about each light, and a test pattern to check it."""
import json
import logging
import threading
import time

from account import AccountError
from config import save_config
from follower_lan import MAX_BLOCKS
from govee import public_segment_count, segment_count

DETAILS_FILE = "light-details.json"
UPDATE_SECONDS = 24 * 3600
MIN_SEGMENTS = 2  # Govee uses lower values as placeholders
MAX_SEGMENTS = MAX_BLOCKS

FIRST, MIDDLE, LAST, OFF = (0, 0, 255), (50, 50, 50), (255, 0, 0), (0, 0, 0)
REPAINT_SECONDS = 2  # LAN commands have no reply, so repeat them
COMMAND_GAP_SECONDS = 0.3
TEST_SECONDS = 300
log = logging.getLogger("shows")


def _count(value):
    try:
        count = int(str(value))
    except ValueError:
        return None
    return count if MIN_SEGMENTS <= count <= MAX_SEGMENTS else None


class LightDetails:
    """The segment counts from the Govee account, saved so that they also work offline."""

    def __init__(self, path, account=None):
        self.path = path
        self.account = account
        self.error = None
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.updated = float(saved["updated"])
            self.counts = {device_id: _count(value) for device_id, value in saved["segments"].items() if _count(value)}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            self.updated, self.counts = 0, {}

    def update(self):
        """Read the account. On a failure, keep the saved counts."""
        self.error = None
        if not self.account or not self.account.signed_in:
            return
        try:
            values = self.account.segment_values()
            counts = {**self.counts, **{device_id: _count(value) for device_id, value in values.items() if _count(value)}}
            updated = time.time()
            save_config(self.path, {"updated": updated, "segments": counts})
            self.updated, self.counts = updated, counts
        except AccountError as err:
            self.error = str(err)
        except OSError as err:
            self.error = f"Could not save the light details: {err.strerror}."
        if self.error:
            log.warning("Light details not updated: %s", self.error)

    def seconds_to_update(self):
        return min(UPDATE_SECONDS, max(0, self.updated + UPDATE_SECONDS - time.time()))

    def automatic(self, dev):
        """Return the segment count without the user's correction."""
        public = public_segment_count(dev)
        return self.counts.get(dev["device"].upper(), public) if public else 0

    def apply(self, devices, settings):
        """Add the segment count and the direction to each device."""
        for device_id, dev in devices.items():
            own = settings.get(device_id, {})
            dev["segments"] = own.get("segments") or self.automatic(dev)
            dev["reversed"] = own.get("reversed", False)

    def status(self):
        return {"signed_in": bool(self.account and self.account.signed_in),
                "updated": self.updated or None, "error": self.error}


def check_light(dev, segments, backwards):
    if not segment_count(dev):
        raise ValueError(f"{dev['deviceName']} has no segments")
    if type(segments) is not int or not MIN_SEGMENTS <= segments <= MAX_SEGMENTS:
        raise ValueError(f"Use {MIN_SEGMENTS} to {MAX_SEGMENTS} segments")
    if not isinstance(backwards, bool):
        raise ValueError("Invalid direction")


class LightTest:
    """Shows the first and last segment of one light, until the user finishes or a show starts."""

    def __init__(self, hub):
        self.hub = hub
        self.lock = threading.Lock()
        self.pattern = None

    def show(self, device_id, segments, backwards):
        dev = self.hub.device(device_id)
        check_light(dev, segments, backwards)
        with self.lock:
            self.hub.check_not_in_use(device_id)
            pattern = self.pattern
            if not pattern or not pattern.is_alive() or pattern.dev["device"] != device_id:
                self._end()
                found, error = self.hub.lan.discover([device_id])
                if device_id.upper() not in found:
                    raise ValueError(error or "The light did not answer on the local network. "
                                              "Make sure that it has power and that LAN Control is on in Govee Home.")
                self.hub.api.power(dev, True)
                pattern = self.pattern = _Pattern(self.hub, dev)
                pattern.update(segments, backwards)
                pattern.start()
            else:
                pattern.update(segments, backwards)

    def finish(self):
        with self.lock:
            self._end()

    def release(self, device_ids):
        """A show takes these lights, so stop the pattern but leave the light on."""
        with self.lock:
            if self.pattern and self.pattern.dev["device"] in device_ids:
                self._end(power_off=False)

    def _end(self, power_off=True):
        pattern, self.pattern = self.pattern, None
        if pattern and pattern.is_alive():
            pattern.power_off = power_off
            pattern.done.set()
            pattern.changed.set()
            pattern.join()


class _Pattern(threading.Thread):
    """Block commands address the real segments of all lights, so a wrong count is visible."""

    def __init__(self, hub, dev):
        super().__init__(daemon=True, name="light-test")
        self.hub = hub
        self.dev = dev
        self.power_off = True
        self.done = threading.Event()
        self.changed = threading.Event()

    def update(self, segments, backwards):
        self.choice = segments, backwards
        self.deadline = time.monotonic() + TEST_SECONDS
        self.changed.set()

    def run(self):
        while not self.done.is_set() and time.monotonic() < self.deadline:
            self.changed.clear()
            self.paint()
            self.changed.wait(REPAINT_SECONDS)
        if self.power_off:
            try:
                self.hub.api.power(self.dev, False)
            except RuntimeError as err:
                log.warning("Could not turn off %s after the test: %s", self.dev["deviceName"], err)

    def paint(self):
        segments, backwards = self.choice
        ends = (segments - 1, 0) if backwards else (0, segments - 1)
        for rgb, blocks in ((OFF, range(segments, MAX_SEGMENTS)), (MIDDLE, range(1, segments - 1)),
                            (FIRST, ends[:1]), (LAST, ends[1:])):
            if blocks:
                self.hub.lan.paint_blocks(self.dev["device"], rgb, blocks)
                if self.done.wait(COMMAND_GAP_SECONDS):
                    return

"""Small Govee Platform API client with a per-device rate limiter."""
import collections
import http.client
import json
import logging
import re
import threading
import time
import uuid
from pathlib import Path

HOST = "openapi.api.govee.com"
BASE = "/router/api/v1/"
PER_DEVICE_PER_MINUTE = 9  # Govee allows about 10 calls per device per minute
log = logging.getLogger("govee")


class GoveeError(RuntimeError):
    pass


def load_key(env_path=Path.home() / ".env"):
    for line in Path(env_path).read_text(encoding="utf-8").splitlines():
        m = re.fullmatch(r"\s*(?:export\s+)?GOVEE_API_KEY\s*=\s*(.*?)\s*", line)
        if m and m[1].strip("'\""):
            return m[1].strip("'\"")
    raise SystemExit(f"GOVEE_API_KEY was not found in {env_path}")


class Govee:
    def __init__(self, key, on_wait=None):
        self.key = key
        self.on_wait = on_wait
        self._calls = collections.defaultdict(collections.deque)
        self._lock = threading.Lock()
        self.day = time.strftime("%Y-%m-%d")
        self.calls_today = 0

    def _count(self):
        with self._lock:
            today = time.strftime("%Y-%m-%d")
            if today != self.day:
                self.day, self.calls_today = today, 0
            self.calls_today += 1

    def _throttle(self, device_id):
        while True:
            with self._lock:
                calls = self._calls[device_id]
                now = time.monotonic()
                while calls and now - calls[0] >= 60:
                    calls.popleft()
                if len(calls) < PER_DEVICE_PER_MINUTE:
                    calls.append(now)
                    return
                wait = 60 - (now - calls[0]) + 0.1
            if self.on_wait:
                self.on_wait(wait)
            time.sleep(wait)

    def _call(self, path, payload=None, retries=2):
        if payload and "device" in payload:
            self._throttle(payload["device"])
        body = None if payload is None else json.dumps({"requestId": str(uuid.uuid4()), "payload": payload})
        for attempt in range(retries + 1):
            self._count()
            conn = http.client.HTTPSConnection(HOST, timeout=10)
            try:
                conn.request("GET" if body is None else "POST", BASE + path, body=body,
                             headers={"Govee-API-Key": self.key, "Content-Type": "application/json"})
                resp = conn.getresponse()
                raw = resp.read()
                if resp.status == 429:
                    wait = 20 * (attempt + 1)
                    log.warning("Govee rate limit on %s; waiting %ss", path, wait)
                    if self.on_wait:
                        self.on_wait(wait)
                    time.sleep(wait)
                    continue
                if resp.status != 200:
                    raise GoveeError(f"HTTP {resp.status} on {path}")
                data = json.loads(raw)
                if data.get("code") != 200:
                    raise GoveeError(f"Govee code {data.get('code')}: {data.get('msg') or data.get('message')}")
                return data
            except (OSError, http.client.HTTPException, ValueError) as err:
                if attempt == retries:
                    raise GoveeError(f"No valid response on {path}: {err}") from None
                time.sleep(2)
            finally:
                conn.close()
        raise GoveeError(f"Gave up on {path} after rate limiting")

    def devices(self):
        return self._call("user/devices").get("data", [])

    def diy_scenes(self, dev):
        data = self._call("device/diy-scenes", {"sku": dev["sku"], "device": dev["device"]})
        caps = data.get("payload", {}).get("capabilities", [])
        return {o["name"]: o["value"] for c in caps for o in c.get("parameters", {}).get("options", [])}

    def light_scenes(self, dev):
        data = self._call("device/scenes", {"sku": dev["sku"], "device": dev["device"]})
        caps = data.get("payload", {}).get("capabilities", [])
        return [(o["name"], o["value"]) for c in caps for o in c.get("parameters", {}).get("options", [])]

    def state(self, dev):
        data = self._call("device/state", {"sku": dev["sku"], "device": dev["device"]})
        return {c.get("instance"): (c.get("state") or {}).get("value")
                for c in data.get("payload", {}).get("capabilities", [])}

    def control(self, dev, cap_type, instance, value):
        self._call("device/control", {"sku": dev["sku"], "device": dev["device"],
                                      "capability": {"type": cap_type, "instance": instance, "value": value}})

    def power(self, dev, on):
        self.control(dev, "devices.capabilities.on_off", "powerSwitch", 1 if on else 0)

    def diy_scene(self, dev, scene_id):
        self.control(dev, "devices.capabilities.dynamic_scene", "diyScene", scene_id)

    def light_scene(self, dev, value):
        self.control(dev, "devices.capabilities.dynamic_scene", "lightScene", value)

    def color(self, dev, rgb):
        self.control(dev, "devices.capabilities.color_setting", "colorRgb", rgb)

    def segments(self, dev, segments, rgb):
        self.control(dev, "devices.capabilities.segment_color_setting", "segmentedColorRgb",
                     {"segment": segments, "rgb": rgb})


def has(dev, instance):
    return any(c.get("instance") == instance for c in dev.get("capabilities", []))


def segment_count(dev):
    for cap in dev.get("capabilities", []):
        if cap.get("instance") == "segmentedColorRgb":
            for field in cap.get("parameters", {}).get("fields", []):
                if field.get("fieldName") == "segment":
                    return field["elementRange"]["max"] + 1
    return 0

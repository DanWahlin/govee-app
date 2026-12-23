"""LAN color output for follower lights, using Govee's documented LAN API (UDP)."""
import base64
from functools import reduce
import json
import socket
import sys
import threading
import time

SCAN_ADDRESS = ("239.255.255.250", 4001)
REPLY_PORT = 4002
COMMAND_PORT = 4003
SCAN_SECONDS = 6
# A light that did not answer the last scan must not delay the other lights again.
MISSING_SCAN_SECONDS = 1.5
SCAN_REPEAT_SECONDS = 0.4
# A segment frame carries 3 bytes per segment in a packet whose length field is one byte.
MAX_FRAME_SEGMENTS = 84
BLOCK_MASK_BYTES = 7
MAX_BLOCKS = 8 * BLOCK_MASK_BYTES


def _message(cmd, data):
    return json.dumps({"msg": {"cmd": cmd, "data": data}}).encode()


def _segment_packet(*body):
    """Wrap a binary segment-mode command (with its XOR checksum) as a LAN message."""
    data = bytes(body)
    data += bytes([reduce(lambda a, b: a ^ b, data, 0)])
    return _message("razer", {"pt": base64.b64encode(data).decode()})


def _segment_mode_packet(on):
    return _segment_packet(0xBB, 0x00, 0x01, 0xB1, int(on))


def _segment_frame_packet(colors):
    colors = colors[:MAX_FRAME_SEGMENTS]
    return _segment_packet(0xBB, 0x00, 3 * len(colors) + 2, 0xB0, 0x00, len(colors),
                           *[c for rgb in colors for c in rgb])


def _block_packet(rgb, mask):
    """One ptReal command that sets every block (segment) in the bit mask to one color."""
    data = bytes([0x33, 0x05, 0x15, 0x01, *rgb, 0, 0, 0, 0, 0]) + mask.to_bytes(BLOCK_MASK_BYTES, "little")
    data += bytes([reduce(lambda a, b: a ^ b, data, 0)])
    # Some lights apply only the first command in a message, so send one per message.
    return _message("ptReal", {"command": [base64.b64encode(data).decode()]})


def _scan_adapters():
    """Return the address of each network adapter that must send a scan. 0.0.0.0 is the system's choice."""
    if sys.platform != "win32":
        return ["0.0.0.0"]
    # Windows can choose an adapter that has no connection.
    return [info[4][0] for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET, socket.SOCK_DGRAM)]


def _send_scan(sock, adapters):
    failed = []
    for adapter in adapters:
        try:
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(adapter))
            sock.sendto(_message("scan", {"account_topic": "reserve"}), SCAN_ADDRESS)
        except OSError as err:
            failed.append(err)
    if len(failed) == len(adapters):
        raise failed[0] if failed else OSError("This computer has no network adapter.")


class FollowerLan:
    def __init__(self):
        self.lock = threading.Lock()
        self.addresses = {}
        self.missing = set()
        self.sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    def _scan(self, wanted, cancel=None):
        found = {}
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as replies:
            replies.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if hasattr(socket, "SO_REUSEPORT"):
                replies.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
            replies.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
            replies.bind(("", REPLY_PORT))
            replies.settimeout(0.2)
            adapters = _scan_adapters()
            started = time.monotonic()
            next_scan = 0
            while not (wanted and wanted <= found.keys()):
                only_missing = wanted and wanted - found.keys() <= self.missing
                if time.monotonic() - started >= (MISSING_SCAN_SECONDS if only_missing else SCAN_SECONDS):
                    break
                if cancel and cancel.is_set():
                    break
                if time.monotonic() >= next_scan:
                    # Windows Firewall accepts the answers only if the scan leaves from the reply port.
                    _send_scan(replies, adapters)
                    next_scan = time.monotonic() + SCAN_REPEAT_SECONDS
                try:
                    packet, (ip, _) = replies.recvfrom(4096)
                    found[json.loads(packet)["msg"]["data"]["device"].upper()] = ip
                except (socket.timeout, ValueError, KeyError, TypeError):
                    pass
        return found

    def discover(self, wanted=(), cancel=None):
        """Return the IDs of lights that answer a LAN scan, and an error message or None."""
        wanted = {w.upper() for w in wanted}
        try:
            while not self.lock.acquire(timeout=0.2):
                if cancel and cancel.is_set():
                    return set(), "LAN discovery canceled"
            try:
                found = self._scan(wanted, cancel)
                if cancel and cancel.is_set():
                    return set(), "LAN discovery canceled"
                for device_id in wanted - found.keys():
                    self.addresses.pop(device_id, None)
                self.addresses.update(found)
                self.missing = (self.missing | wanted) - found.keys()
                return (wanted & found.keys() if wanted else set(found)), None
            finally:
                self.lock.release()
        except OSError as err:
            return set(), f"LAN discovery failed: {err}"

    def _send(self, device_ids, packet):
        """Send a packet to each light. UDP has no reply, so only local send errors appear."""
        results = {}
        for device_id in device_ids:
            ip = self.addresses.get(device_id.upper())
            if not ip:
                results[device_id] = "Not found on the LAN"
                continue
            try:
                self.sender.sendto(packet, (ip, COMMAND_PORT))
                results[device_id] = None
            except OSError as err:
                results[device_id] = str(err)
        return results

    def paint(self, device_ids, color):
        """Send one color to each whole light."""
        rgb = int(color[1:], 16)
        return self._send(device_ids, _message("colorwc", {
            "color": {"r": rgb >> 16, "g": (rgb >> 8) & 255, "b": rgb & 255}, "colorTemInKelvin": 0}))

    def segment_mode(self, device_ids, on):
        """Turn per-segment frame mode on or off. Off returns the light to its normal control."""
        return self._send(device_ids, _segment_mode_packet(on))

    def paint_segments(self, device_id, colors):
        """Send one frame: an (r, g, b) tuple per segment."""
        return self._send([device_id], _segment_frame_packet(colors))[device_id]

    def paint_blocks(self, device_id, rgb, blocks):
        """Set the listed blocks (segment numbers) of one light to one color."""
        return self._send([device_id], _block_packet(rgb, sum(1 << b for b in blocks)))[device_id]

    def close(self):
        self.sender.close()

"""Local HTTP interface for Light Shows."""
import gzip
import json
import logging
import os
import shutil
import tempfile
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlparse

import captures
import diy_gif
from account import AccountError
from animation import AnalysisUnavailable, MAX_MEDIA_BYTES, analyze, save_clip
from captures import CAPTURE_TYPES, byte_range, capture_path, item_capture, saved_capture
from config import ROOT
from govee import GoveeError
from playlist import RevisionConflict

log = logging.getLogger("shows")
STATIC = ROOT / "static"

COMMANDS = {"start", "stop", "next", "prev", "goto", "pause", "resume"}
COMMANDS_FOR_ALL = {"start", "stop", "pause"}
GZIP_MIN_BYTES = 8 * 1024


def make_handler(hub):
    analysis_slot = threading.BoundedSemaphore()
    gif_slot = threading.BoundedSemaphore()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def send_json(self, data, status=HTTPStatus.OK):
            body = json.dumps(data, separators=(",", ":")).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            if len(body) >= GZIP_MIN_BYTES and "gzip" in self.headers.get("Accept-Encoding", ""):
                body = gzip.compress(body, compresslevel=5)
                self.send_header("Content-Encoding", "gzip")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def read_json(self, max_bytes=8 * 1024 * 1024):
            if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
                raise ValueError("Use application/json")
            length = int(self.headers.get("Content-Length") or 0)
            if not 0 <= length <= max_bytes:
                raise ValueError("Request is too large")
            body = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(body, dict):
                raise ValueError("Expected a JSON object")
            return body

        def do_GET(self):
            url = urlparse(self.path)
            try:
                if url.path == "/api/state":
                    return self.send_json(hub.snapshot(self.headers.get("X-Show-Version")))
                if url.path == "/api/diy-gif/settings":
                    return self.gif_settings()
                if url.path == "/api/captures":
                    return self.send_json({"saved": [item["id"] for item in hub.items() if item_capture(item)]})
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
            types = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
                     ".js": "text/javascript; charset=utf-8", ".svg": "image/svg+xml", ".png": "image/png",
                     ".woff2": "font/woff2"}
            body = file.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", types.get(file.suffix, "application/octet-stream"))
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def send_capture(self, name):
            file = (captures.CAPTURES / name).resolve()
            if file.parent != captures.CAPTURES.resolve() or file.suffix not in CAPTURE_TYPES or not file.is_file():
                return self.send_error(HTTPStatus.NOT_FOUND)
            with file.open("rb") as media:
                self.stream_capture(media, CAPTURE_TYPES[file.suffix])

        def stream_capture(self, media, content_type):
            size = os.fstat(media.fileno()).st_size
            span = byte_range(self.headers.get("Range"), size)
            if span is False:
                self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                return self.end_headers()
            start, end = span or (0, size - 1)
            self.send_response(HTTPStatus.PARTIAL_CONTENT if span else HTTPStatus.OK)
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Accept-Ranges", "bytes")
            if span:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.send_header("Content-Length", str(end - start + 1))
            self.end_headers()
            try:
                media.seek(start)
                remaining = end - start + 1
                while remaining:
                    chunk = media.read(min(remaining, 128 * 1024))
                    if not chunk:
                        log.warning("Video ended before the requested range was complete")
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
            except ConnectionError:
                pass  # the browser stopped loading the video

        def do_POST(self):
            url = urlparse(self.path)
            parts = url.path.strip("/").split("/")
            if parts == ["api", "animation", "analyze"]:
                return self.analyze_media(parse_qs(url.query))
            if parts == ["api", "captures", "analyze"]:
                return self.analyze_saved(parse_qs(url.query))
            if parts == ["api", "diy-gif"]:
                return self.generate_gif()
            if parts == ["api", "diy-gif", "settings"]:
                return self.gif_settings(save=True)
            try:
                body = self.read_json()
                if parts == ["api", "groups"]:
                    group_id = hub.create_group(body)
                    return self.send_json({**hub.snapshot(), "created": group_id})
                if parts[:2] == ["api", "groups"] and (len(parts) == 3 or parts[-1] == "delete"):
                    if type(body.get("revision")) is not int:
                        raise RevisionConflict()
                if len(parts) == 3 and parts[:2] == ["api", "groups"]:
                    hub.update_group(parts[2], body)
                elif len(parts) == 4 and parts[:2] == ["api", "groups"] and parts[3] == "command":
                    show = hub.shows[parts[2]]
                    action = body.get("action")
                    if action not in COMMANDS:
                        raise ValueError("Unknown action")
                    cmd = {"action": action}
                    if action == "goto":
                        playlist = show.cfg["playlist"]
                        if "item_id" in body:
                            if not any(item["id"] == body["item_id"] for item in playlist):
                                raise RevisionConflict()
                            cmd["item_id"] = body["item_id"]
                        else:
                            index = int(body["index"])
                            if not 0 <= index < len(playlist):
                                raise ValueError("Scene index out of range")
                            cmd["item_id"] = playlist[index]["id"]
                    show.submit(cmd)
                elif len(parts) == 4 and parts[:2] == ["api", "groups"] and parts[3] == "delete":
                    hub.delete_group(parts[2], body["revision"])
                elif parts == ["api", "command"]:
                    if body.get("action") not in COMMANDS_FOR_ALL:
                        raise ValueError("Unknown action")
                    hub.command_all(body["action"])
                elif parts == ["api", "devices", "refresh"]:
                    hub.refresh_devices()
                    hub.update_details()
                elif parts == ["api", "account", "sign-in"]:
                    done = hub.sign_in(body.get("email"), body.get("password"), body.get("code", ""))
                    return self.send_json({**hub.snapshot(), "code_needed": not done})
                elif parts == ["api", "account", "sign-out"]:
                    hub.sign_out()
                elif parts == ["api", "lights", "test"]:
                    hub.light_test.show(body.get("device"), body.get("segments"), body.get("reversed"))
                elif parts == ["api", "lights", "save"]:
                    hub.save_light(body.get("device"), body.get("segments"), body.get("reversed"))
                elif parts == ["api", "lights", "done"]:
                    hub.light_test.finish()
                else:
                    return self.send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)
            except RevisionConflict as err:
                return self.send_json({"error": str(err)}, HTTPStatus.CONFLICT)
            except OSError as err:
                log.error("Failed to save configuration: %s", err)
                return self.send_json({"error": "Could not save the configuration."}, HTTPStatus.INTERNAL_SERVER_ERROR)
            except KeyError:
                return self.send_json({"error": "Group not found"}, HTTPStatus.NOT_FOUND)
            except (ValueError, TypeError) as err:
                return self.send_json({"error": str(err)}, HTTPStatus.BAD_REQUEST)
            except (GoveeError, AccountError) as err:
                return self.send_json({"error": str(err)}, HTTPStatus.BAD_GATEWAY)
            self.send_json(hub.snapshot())

        def gif_settings(self, save=False):
            host = self.headers.get("Host", "")
            try:
                address = urlparse(f"//{host}")
                local = (self.client_address[0] in diy_gif.LOOPBACK_HOSTS
                         and address.hostname in diy_gif.LOOPBACK_HOSTS and address.netloc == host
                         and address.username is None)
            except ValueError:
                local = False
            if not local or self.headers.get("Origin", f"http://{host}") != f"http://{host}":
                return self.send_json({"error": "Open Light Shows through localhost on the server to change provider settings."},
                                      HTTPStatus.FORBIDDEN)
            try:
                if save:
                    return self.send_json(diy_gif.save_provider_settings(self.read_json(max_bytes=16 * 1024)))
                return self.send_json(diy_gif.provider_settings().public())
            except ValueError as err:
                return self.send_json({"error": str(err)}, HTTPStatus.BAD_REQUEST)
            except diy_gif.GifUnavailable as err:
                return self.send_json({"error": str(err)}, HTTPStatus.SERVICE_UNAVAILABLE)
            except OSError:
                log.error("Could not save GIF provider settings")
                return self.send_json({"error": "Could not save provider settings on the server."},
                                      HTTPStatus.INTERNAL_SERVER_ERROR)

        def generate_gif(self):
            if not gif_slot.acquire(blocking=False):
                return self.send_json({"error": "A GIF is already being generated. Try again when it finishes."},
                                      HTTPStatus.SERVICE_UNAVAILABLE)
            try:
                self.connection.settimeout(15)
                body = self.read_json(max_bytes=diy_gif.MAX_REQUEST_BYTES)
                gif = diy_gif.generate(body.get("prompt"), body.get("seconds"), body.get("reference"))
            except TimeoutError:
                return self.send_json({"error": "The GIF upload timed out."}, HTTPStatus.REQUEST_TIMEOUT)
            except ValueError as err:
                return self.send_json({"error": str(err)}, HTTPStatus.BAD_REQUEST)
            except diy_gif.GifUnavailable as err:
                return self.send_json({"error": str(err)}, HTTPStatus.SERVICE_UNAVAILABLE)
            except diy_gif.GifProviderError as err:
                return self.send_json({"error": str(err)}, HTTPStatus.BAD_GATEWAY)
            finally:
                gif_slot.release()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "image/gif")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(gif)))
            self.end_headers()
            self.wfile.write(gif)

        def analyze_saved(self, query):
            key = captures.capture_name(query)
            item = next((p for p in hub.items() if p["id"] == key), None) if hub else None
            source = item_capture(item) if item else saved_capture(query)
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
                        captures.CAPTURES.mkdir(exist_ok=True)
                        try:
                            media.seek(0)
                            save_clip(media, target)
                        except Exception:  # the analysis already read the clip; keep it as recorded
                            log.warning("Could not rewrite the clip; saving it as recorded", exc_info=True)
                            media.seek(0)
                            with open(target, "wb") as out:
                                shutil.copyfileobj(media, out)
                        result.update(video=f"/captures/{target.name}", capture=target.name)
                    return self.send_json(result)
            except ConnectionError:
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

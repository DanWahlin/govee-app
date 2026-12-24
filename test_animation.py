import base64
import datetime
import io
import json
import os
from copy import deepcopy
from http.server import BaseHTTPRequestHandler
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import av
import account
from account import Account, AccountError
from app import Server
from backup import KEEP_BACKUPS, back_up_changes
from PIL import Image

from animation import _distinct, analyze, cue_at, save_clip, validate_timeline
from groups import Hub
from playback import GroupShow
from playlist import RevisionConflict
from govee import GoveeError, request_wait
from follower_lan import FollowerLan, _block_packet
from captures import item_capture
from seasons import all_items, show_day
from effects import effect_frame
from lights import LightDetails
from power import SleepInhibitor, inhibit_command

NET = "00:00:00:00:00:00:00:01"
ICICLES = "00:00:00:00:00:00:00:02"
PERMANENT = "00:00:00:00:00:00:00:03"


def gif_fixture():
    first = Image.new("RGB", (30, 12), "#FF0000")
    first.paste("#00FF00", (10, 0, 20, 12))
    first.paste("#0000FF", (20, 0, 30, 12))
    media = io.BytesIO()
    first.save(media, format="GIF", save_all=True, duration=[500, 40, 460],
               append_images=[Image.new("RGB", first.size, c) for c in ("#FF00FF", "#FFFFFF")])
    media.seek(0)
    return media


def segment_cap(count, instance="segmentedColorRgb"):
    return {"instance": instance, "parameters": {
        "fields": [{"fieldName": "segment", "elementRange": {"max": count - 1}}],
    }}


class TabletopCloud:
    calls_today = 0

    def __init__(self):
        self.calls = []
        self.power_state = {}

    def devices(self):
        def cap(name):
            return {"instance": name}

        return [
            {"device": NET, "sku": "H8811", "deviceName": "Demo net",
             "capabilities": [cap("powerSwitch"), cap("diyScene")]},
            {"device": ICICLES, "sku": "H80D1", "deviceName": "Demo icicles",
             "capabilities": [cap("powerSwitch"), cap("colorRgb"), segment_cap(10), cap("diyScene")]},
            {"device": PERMANENT, "sku": "H706A", "deviceName": "Demo permanent lights",
             "capabilities": [cap("powerSwitch"), cap("colorRgb"), segment_cap(15), cap("diyScene")]},
        ]

    def diy_scenes(self, dev):
        if dev["device"] == NET:
            return {"Color sweep": 1, "Winter glow": 2}
        return {"Meteor shower": 11, "Snow flake": 12}

    def state(self, dev):
        return {"online": True, "powerSwitch": self.power_state.get(dev["device"], 0)}

    def power(self, dev, on):
        self.power_state[dev["device"]] = int(on)
        self.calls.append(("power", dev["device"], on))

    def color(self, dev, rgb):
        self.calls.append(("color", dev["device"], rgb))

    def segments(self, dev, segments, rgb):
        self.calls.append(("segments", dev["device"], tuple(segments), rgb))

    def diy_scene(self, dev, value):
        self.calls.append(("scene", dev["device"], value))


class TabletopLan:
    def __init__(self, found=(ICICLES, PERMANENT)):
        self.found = set(found)
        self.calls = []
        self.modes = []
        self.frames = []
        self.blocks = []
        self.failures = set()

    def discover(self, wanted=(), cancel=None):
        return self.found, None

    def close(self):
        pass

    def paint(self, ids, color):
        self.calls.append((tuple(ids), color))
        return {device: "Lost connection" if device in self.failures else None for device in ids}

    def segment_mode(self, ids, on):
        self.modes.append((tuple(sorted(ids)), on))
        return {device: None for device in ids}

    def paint_segments(self, device, colors):
        self.frames.append((device, list(colors)))
        return "Lost connection" if device in self.failures else None

    def paint_blocks(self, device, rgb, blocks):
        self.blocks.append((device, rgb, tuple(blocks)))
        return "No route to host" if device in self.failures else None


def sample_playlist():
    return [
        {"kind": "diy", "name": name, "value": index, "colors": colors, "enabled": True}
        for index, (name, colors) in enumerate(
            [("Color sweep", ["#FF0000", "#00FF00", "#0000FF"]), ("Winter glow", ["#70A8FF", "#FFF0E0"])], 1)
    ]


class TabletopHub(Hub):
    def snapshot(self, version=None):
        return {**super().snapshot(version), "simulated": True}


def tabletop_hub(path):
    with patch("groups.FollowerLan", TabletopLan):
        hub = TabletopHub(path, TabletopCloud())
    hub.cfg["prevent_sleep_while_active"] = False
    if not hub.cfg["groups"]:
        group_id = hub.create_group({"name": "Ramada Preview", "leader": NET,
                                    "followers": [ICICLES, PERMANENT]})
        hub.update_group(group_id, {"follow_schedule": False, "playlist": sample_playlist()})
    return hub


def tabletop_hub_without_threads(path):
    with patch.object(Hub, "_start_show", lambda hub, group: hub.shows.update({group["id"]: GroupShow(hub, group["id"])})):
        return tabletop_hub(path)


class AnalyzeTests(unittest.TestCase):
    def test_gif_zones_and_brief_accent(self):
        timeline = analyze(gif_fixture())
        self.assertEqual(timeline["duration_ms"], 1_000)
        self.assertEqual(cue_at(timeline, 150)["colors"][1:], ["#FF0000", "#00FF00", "#0000FF"])
        self.assertEqual(cue_at(timeline, 550)["colors"], ["#FFFFFF"] * 4)
        self.assertIn("#FF00FF", timeline["palette"])
        self.assertEqual(cue_at(timeline, 1_150), cue_at(timeline, 150))

    def test_video_uses_frame_times(self):
        self.check_red_then_blue("mp4", "mpeg4")

    def test_browser_webm_recording(self):
        self.check_red_then_blue("webm", "libvpx")

    def test_video_of_lights_uses_only_the_leds(self):
        frame = Image.new("RGB", (160, 96), (170, 120, 85))
        for x in range(20, 140, 16):
            for y, glow in ((28, (235, 15, 25)), (64, None)):
                if glow:
                    frame.paste(glow, (x - 5, y - 5, x + 6, y + 6))
                frame.paste((255, 250, 250), (x - 1, y - 1, x + 2, y + 2))
        media = io.BytesIO()
        with av.open(media, mode="w", format="mp4") as clip:
            stream = clip.add_stream("mpeg4", rate=8)
            stream.codec_context.qmin = stream.codec_context.qmax = 1
            stream.codec_context.width, stream.codec_context.height = frame.size
            stream.codec_context.pix_fmt = "yuv420p"
            for _ in range(8):
                clip.mux(stream.encode(av.VideoFrame.from_image(frame)))
            clip.mux(stream.encode())
        for camera in (True, False):
            with self.subTest(camera=camera):
                media.seek(0)
                palette = analyze(media, camera)["palette"]
                self.assertEqual(sorted(self.hue(c) for c in palette), ["red", "white"])

    def test_palette_joins_similar_colors_and_drops_traces(self):
        blues = [(.3, "#2D85FF"), (.2, "#2470FF"), (.1, "#3C9BFF")]
        self.assertEqual(_distinct([(.38, "#FF0020"), *blues, (.02, "#D9A548")]), ["#2D85FF", "#FF0020"])

    def test_hdr_video_keeps_its_colors(self):
        media = io.BytesIO()
        with av.open(media, mode="w", format="mp4") as clip:
            stream = clip.add_stream("libx264", rate=8)
            stream.codec_context.width = stream.codec_context.height = 32
            stream.codec_context.pix_fmt = "yuv420p"
            stream.codec_context.color_trc = 18
            # Pure red at normal white level, in HLG with BT.2020 colors.
            frame = av.VideoFrame.from_image(Image.new("RGB", (32, 32), (164, 60, 29)))
            for _ in range(8):
                clip.mux(stream.encode(frame))
            clip.mux(stream.encode())
        media.seek(0)
        self.assertEqual([self.hue(c) for c in analyze(media)["palette"]], ["red"])

    @staticmethod
    def hue(color):
        r, g, b = (int(color[k:k + 2], 16) for k in (1, 3, 5))
        if min(r, g, b) > 200:
            return "white"
        return "red" if r > 200 and g < 90 and b < 90 else color

    def check_red_then_blue(self, container, codec):
        media = io.BytesIO()
        with av.open(media, mode="w", format=container) as clip:
            stream = clip.add_stream(codec, rate=8)
            stream.codec_context.width = stream.codec_context.height = 32
            stream.codec_context.pix_fmt = "yuv420p"
            for color in ["red"] * 4 + ["blue"] * 4:
                clip.mux(stream.encode(av.VideoFrame.from_image(Image.new("RGB", (32, 32), color))))
            clip.mux(stream.encode())
        media.seek(0)
        timeline = analyze(media)
        red = int(cue_at(timeline, 100)["colors"][0][1:], 16)
        blue = int(cue_at(timeline, 700)["colors"][0][1:], 16)
        self.assertEqual(timeline["duration_ms"], 1_000)
        self.assertGreater(red >> 16, 230)
        self.assertGreater(blue & 255, 230)
        self.assertLess(red & 255, 25)
        self.assertLess(blue >> 16, 25)

    def test_saved_browser_recording_is_one_piece(self):
        # Chrome records MP4 in pieces ("moof" boxes); players then see only the first piece's length.
        media = io.BytesIO()
        with av.open(media, mode="w", format="mp4",
                     options={"movflags": "frag_keyframe+empty_moov+default_base_moof"}) as clip:
            stream = clip.add_stream("mpeg4", rate=8)
            stream.codec_context.width = stream.codec_context.height = 32
            stream.codec_context.pix_fmt = "yuv420p"
            stream.codec_context.gop_size = 2
            for color in ["red"] * 4 + ["blue"] * 4:
                clip.mux(stream.encode(av.VideoFrame.from_image(Image.new("RGB", (32, 32), color))))
            clip.mux(stream.encode())
        self.assertIn(b"moof", media.getvalue())
        media.seek(0)
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "clip.mp4"
            save_clip(media, target)
            self.assertNotIn(b"moof", target.read_bytes())
            with open(target, "rb") as saved:
                self.assertEqual(analyze(saved)["duration_ms"], 1_000)

    def test_rejects_bad_media_and_invalid_cue_times(self):
        with self.assertRaisesRegex(ValueError, "Choose an animated"):
            analyze(io.BytesIO(b"not media"))
        timeline = analyze(gif_fixture())
        timeline["cues"][1]["at_ms"] = 0
        with self.assertRaisesRegex(ValueError, "Invalid color cue time"):
            validate_timeline(timeline)


class CaptureFileTests(unittest.TestCase):
    def test_old_captures_remain_readable_and_new_duplicates_do_not_share_a_file(self):
        with tempfile.TemporaryDirectory() as folder, patch("captures.CAPTURES", Path(folder)):
            legacy = Path(folder) / "winter-glow.mp4"
            legacy.touch()
            first = dict(id="aa11", name="Winter glow", legacy_capture=True)
            second = dict(id="bb22", name="Winter glow")
            self.assertEqual(item_capture(first), legacy)
            self.assertIsNone(item_capture(second))
            new = Path(folder) / "bb22.webm"
            new.touch()
            self.assertEqual(item_capture(second), new)
            self.assertEqual(item_capture(first), legacy)

    def test_named_capture_is_saved_and_served(self):
        from urllib.request import Request, urlopen
        from urllib.error import HTTPError
        import app
        with tempfile.TemporaryDirectory() as folder, \
                patch("captures.CAPTURES", Path(folder) / "captures"), patch("server.analyze", lambda media, camera: {"palette": []}), \
                patch("server.save_clip", lambda media, target: target.write_bytes(media.read())):
            server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.make_handler(None))
            threading.Thread(target=server.serve_forever, daemon=True).start()
            base = f"http://127.0.0.1:{server.server_port}"
            try:
                upload = Request(base + "/api/animation/analyze?save=Christmas%20PacMan%2FGhost&ext=webm",
                                 b"clip-bytes", {"Content-Type": "application/octet-stream"})
                result = json.load(urlopen(upload))
                self.assertRegex(result["capture"], r"^christmas-pacman-ghost-[0-9a-f]{8}\.webm$")
                self.assertEqual(result["video"], f"/captures/{result['capture']}")
                self.assertNotEqual(json.load(urlopen(upload))["capture"], result["capture"])
                with urlopen(base + result["video"]) as video:
                    self.assertEqual((video.headers["Content-Type"], video.read()), ("video/webm", b"clip-bytes"))
                with patch.object(Path, "read_bytes", side_effect=AssertionError("Read entire capture")), \
                        urlopen(Request(base + result["video"], headers={"Range": "bytes=2-5"})) as part:
                    self.assertEqual((part.status, part.headers["Content-Range"], part.read()),
                                     (206, "bytes 2-5/10", b"ip-b"))
                with self.assertRaises(HTTPError) as outside:
                    urlopen(Request(base + result["video"], headers={"Range": "bytes=10-"}))
                self.assertEqual(outside.exception.code, 416)
                with self.assertRaises(HTTPError):
                    urlopen(base + "/captures/..%2Fconfig.json")
                (Path(folder) / "captures" / "winter-glow.webm").write_bytes(b"old")
                again = json.load(urlopen(Request(base + "/api/captures/analyze?save=Winter%20Glow", method="POST")))
                self.assertEqual(again["video"], "/captures/winter-glow.webm")
                with self.assertRaises(HTTPError) as missing:
                    urlopen(Request(base + "/api/captures/analyze?save=Candy%20Canes", method="POST"))
                self.assertEqual(missing.exception.code, 404)
            finally:
                server.shutdown()
                server.server_close()


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.captures = self.folder / "captures"
        self.captures.mkdir()
        self.enterContext(patch("captures.CAPTURES", self.captures))
        self.hub = tabletop_hub(self.folder / "config.json")
        self.show = next(iter(self.hub.shows.values()))
        self.addCleanup(self.show.close)
        self.item = self.show.cfg["playlist"][0]

    def record(self, name, days_old=0):
        video = self.captures / name
        video.write_bytes(name.encode())
        os.utime(video, (time.time() - days_old * 86400,) * 2)
        return video

    def save_capture(self, name):
        self.hub.update_group(self.show.id, {"playlist_edit": {
            "op": "update", "items": [{"id": self.item["id"], "capture": name}]}})
        return self.show.cfg["playlist"][0]

    def test_new_recording_replaces_the_old_video_only_after_save(self):
        old = self.record(f"{self.item['id']}.webm")
        new = self.record(f"{self.item['id']}-0123abcd.mp4")
        self.assertEqual(item_capture(self.show.cfg["playlist"][0]), old)
        self.assertEqual(item_capture(self.save_capture(new.name)), new)
        self.hub.update_group(self.show.id, {"playlist_edit": {
            "op": "update", "items": [{"id": self.item["id"], "colors": ["#123456"]}]}})
        self.assertEqual(item_capture(self.show.cfg["playlist"][0]), new)
        self.record("other-0123abcd.mp4")
        for bad in ("other-0123abcd.mp4", f"{self.item['id']}-ffffffff.mp4", "../config.json", 5):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "Record it again"):
                self.save_capture(bad)

    def back_up(self, hour):
        back_up_changes(self.hub, datetime.datetime(2026, 12, 23) + datetime.timedelta(hours=hour))
        return sorted(f.name for f in (self.folder / "backups").iterdir())

    def rename_group(self, name):
        self.hub.update_group(self.show.id, {"name": name})

    def test_backup_is_made_only_after_a_change(self):
        self.assertEqual(self.back_up(9), ["2026-12-23_0900"])
        self.assertEqual(self.back_up(10), ["2026-12-23_0900"])
        self.rename_group("Changed")
        self.assertEqual(self.back_up(11), ["2026-12-23_0900", "2026-12-23_1100"])
        self.assertEqual(self.back_up(48), ["2026-12-23_0900", "2026-12-23_1100"])
        names = [json.loads((self.folder / "backups" / f"2026-12-23_{t}" / "config.json").read_text())["groups"][0]["name"]
                 for t in ("0900", "1100")]
        self.assertNotEqual(names[0], "Changed")
        self.assertEqual(names[1], "Changed")

    def test_backup_from_the_first_version_is_used(self):
        self.back_up(9)
        folder = self.folder / "backups"
        (folder / "2026-12-23_0900").rename(folder / "2026-12-23")
        self.assertEqual(self.back_up(10), ["2026-12-23"])
        self.rename_group("Changed")
        self.assertEqual(self.back_up(11), ["2026-12-23", "2026-12-23_1100"])
        self.assertEqual(self.back_up(12), ["2026-12-23", "2026-12-23_1100"])

    def test_backup_keeps_deleted_videos_and_cleanup_removes_only_unused_ones(self):
        self.item["legacy_capture"] = True
        legacy = self.record("color-sweep.mp4", days_old=90)
        waiting = self.record(f"{self.item['id']}-0123abcd.mp4")
        unused = self.record("deleted-scene.webm", days_old=2)
        self.back_up(9)
        saved = self.folder / "backups" / "2026-12-23_0900" / "captures"
        self.assertEqual({f.name for f in self.captures.iterdir()}, {legacy.name, waiting.name})
        self.assertEqual({f.name for f in saved.iterdir()}, {legacy.name, waiting.name, unused.name})
        self.assertEqual((saved / unused.name).read_bytes(), unused.name.encode())
        os.utime(waiting, (time.time() - 2 * 86400,) * 2)
        self.assertEqual(self.back_up(10), ["2026-12-23_0900"])
        self.assertEqual({f.name for f in self.captures.iterdir()}, {legacy.name})

    def test_failed_backup_removes_no_videos(self):
        unused = self.record("deleted-scene.webm", days_old=2)
        with patch("backup.os.link", side_effect=OSError), patch("backup.shutil.copy2", side_effect=OSError("Disk full")), \
                self.assertRaises(OSError):
            self.back_up(9)
        self.assertTrue(unused.exists())
        self.assertEqual([f.name for f in (self.folder / "backups").iterdir()], ["partial"])
        self.assertEqual(self.back_up(10), ["2026-12-23_1000"])

    def test_old_backups_are_removed(self):
        mine = self.folder / "backups" / "my copy"
        mine.mkdir(parents=True)
        for hour in range(KEEP_BACKUPS + 2):
            self.rename_group(f"Change {hour}")
            names = self.back_up(hour)
        self.assertEqual(len(names), KEEP_BACKUPS + 1)
        self.assertEqual((names[0], names[-1]), ("2026-12-23_0200", mine.name))


class SeasonTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        captures = patch("captures.CAPTURES", self.folder)
        captures.start()
        self.addCleanup(captures.stop)
        self.day = datetime.date(2026, 6, 1)
        today = patch("seasons.show_day", lambda: self.day)
        today.start()
        self.addCleanup(today.stop)
        self.hub = tabletop_hub_without_threads(self.folder / "config.json")
        self.show = next(iter(self.hub.shows.values()))

    def edit(self, **edit):
        self.hub.update_group(self.show.id, {"playlists_edit": edit})
        return self.show.cfg["playlists"][-1]["id"]

    def add(self, name, start=None, end=None):
        return self.edit(op="add", name=name, start=start, end=end, copy=self.show.cfg["playlists"][0]["id"])

    def used_on(self, month, day, year=2026):
        self.day = datetime.date(year, month, day)
        self.hub.follow_dates(self.show.id)
        cfg = self.show.cfg
        return next(p["name"] for p in cfg["playlists"] if p["id"] == cfg["playlist_id"])

    def test_dates_select_the_playlist_each_year(self):
        self.add("Halloween", "10-01", "10-31")
        self.add("Christmas", "11-25", "01-05")
        used = [self.used_on(*day) for day in ((9, 30), (10, 1), (10, 31), (11, 1), (11, 25), (12, 31), (1, 5, 2027),
                                               (1, 6, 2027), (10, 1, 2027))]
        self.assertEqual(used, ["Main", "Halloween", "Halloween", "Main", "Christmas", "Christmas", "Christmas",
                                "Main", "Halloween"])

    def test_show_after_midnight_keeps_its_day(self):
        days = [show_day(datetime.datetime(2026, 11, 1, *time)).day for time in ((3, 59), (4, 0))]
        self.assertEqual(days, [31, 1])

    def test_config_with_one_playlist_is_migrated(self):
        path = self.folder / "config.json"
        saved = json.loads(path.read_text())
        items = saved["groups"][0]["playlist"]
        for key in ("playlists", "playlist_id"):
            del saved["groups"][0][key]
        path.write_text(json.dumps(saved))
        group = tabletop_hub_without_threads(path).cfg["groups"][0]
        self.assertEqual((group["playlist"], group["playlists"]), (items, [{"id": group["playlist_id"], "name": "Main"}]))
        self.assertEqual(json.loads(path.read_text())["groups"][0]["playlists"], group["playlists"])

    def test_choice_by_hand_stays_until_the_dates_select_a_different_playlist(self):
        self.add("Halloween", "10-01", "10-31")
        christmas = self.add("Christmas", "12-01", "12-31")
        self.used_on(10, 1)
        self.edit(op="use", id=christmas)
        self.assertEqual(self.used_on(10, 2), "Christmas")
        self.assertEqual(self.used_on(11, 1), "Main")
        self.edit(op="use", id=christmas)
        self.assertEqual(self.used_on(11, 2), "Christmas")

    def test_playlist_without_scenes_is_not_used(self):
        empty = self.edit(op="add", name="Empty", start="10-01", end="10-31")
        self.assertEqual(self.used_on(10, 1), "Main")
        with self.assertRaisesRegex(ValueError, "turn on a scene in Empty"):
            self.edit(op="use", id=empty)
        self.hub.update_group(self.show.id, {"playlist_id": empty, "playlist_edit": {
            "op": "add", "item": sample_playlist()[0]}})
        self.assertEqual(self.used_on(10, 2), "Empty")

    def test_invalid_playlist_edits_are_rejected(self):
        christmas = self.add("Christmas", "11-25", "01-05")
        saved = deepcopy(self.hub.cfg)
        for message, edit in (
                ("overlap", {"op": "add", "name": "New Year", "start": "01-01", "end": "01-02"}),
                ("overlap", {"op": "add", "name": "Winter", "start": "11-01", "end": "03-01"}),
                ("start date and an end date", {"op": "add", "name": "Half", "start": "02-01"}),
                ("in the calendar", {"op": "update", "id": christmas, "name": "Bad", "start": "02-30", "end": "03-01"}),
                ("a name", {"op": "add", "name": " "}),
                ("in use", {"op": "remove", "id": self.show.cfg["playlist_id"]}),
                ("Unknown playlist", {"op": "use", "id": "missing"}),
                ("Unknown playlist", {"op": "add", "name": "Copy", "copy": "missing"}),
                ("Invalid playlist operation", {"op": "other"}), ("Invalid playlist edit", None)):
            with self.subTest(edit=edit), self.assertRaisesRegex(ValueError, message):
                self.hub.update_group(self.show.id, {"playlists_edit": edit})
        self.assertEqual(self.hub.cfg, saved)

    def test_edit_of_another_playlist_does_not_change_the_lights(self):
        other = self.add("Christmas")
        self.show.play(0, True)
        active = self.show.cfg["playlist"]
        item = self.show.cfg["playlists"][-1]["playlist"][0]
        self.hub.update_group(self.show.id, {"playlist_id": other, "playlist_edit": {
            "op": "update", "items": [{"id": item["id"], "colors": ["#123456"]}]}})
        self.assertEqual(self.show.cfg["playlists"][-1]["playlist"][0]["colors"], ["#123456"])
        self.assertEqual(self.show.cfg["playlist"], active)
        self.assertTrue(self.show.commands.empty())
        self.edit(op="remove", id=other)
        self.assertEqual(len(self.show.cfg["playlists"]), 1)

    def test_new_playlist_starts_from_its_first_scene_and_a_pause_stays(self):
        christmas = self.add("Christmas")
        self.show.play(1, True)
        self.show.handle({"action": "pause"})
        self.edit(op="use", id=christmas)
        self.show.handle(self.show.commands.get_nowait())
        self.assertEqual((self.show.status, self.show.index), ("paused", 0))
        self.assertIn(self.show.snapshot()["current"]["id"], {i["id"] for i in self.show.cfg["playlist"]})

    def test_playlist_change_while_the_show_starts_does_not_cancel_the_start(self):
        christmas = self.add("Christmas")
        with patch.object(self.show, "start_scene", side_effect=lambda *_: self.edit(op="use", id=christmas)):
            self.show.play(0, True)
        self.assertEqual(self.show.status, "idle")
        self.show.handle(self.show.commands.get_nowait())
        self.assertEqual(self.show.status, "playing")

    def test_videos_of_all_playlists_are_kept(self):
        item = self.show.cfg["playlist"][0]
        video = self.folder / f"{item['id']}.mp4"
        video.write_bytes(b"video")
        os.utime(video, (time.time() - 2 * 86400,) * 2)
        self.add("Christmas")
        copied = self.show.cfg["playlists"][-1]["playlist"][0]
        self.assertNotEqual(copied["id"], item["id"])
        self.hub.update_group(self.show.id, {"playlist_edit": {"op": "remove", "id": item["id"]}})
        back_up_changes(self.hub, datetime.datetime(2026, 12, 23))
        self.assertEqual(item_capture(copied), video)

    def test_removed_follower_and_lead_scenes_leave_every_playlist(self):
        self.hub.update_group(self.show.id, {"playlist_edit": {"op": "update", "items": [
            {"id": self.show.cfg["playlist"][0]["id"], "follower_effects": {ICICLES: "blocks-right"}}]}})
        self.add("Christmas")
        self.assertEqual(sum("follower_effects" in item for item in all_items(self.show.cfg)), 2)
        self.hub.update_group(self.show.id, {"followers": [PERMANENT]})
        self.assertFalse(any("follower_effects" in item for item in all_items(self.show.cfg)))
        with patch.object(self.hub, "find_scene", return_value=None):
            self.hub.update_group(self.show.id, {"leader": ICICLES})
        self.assertEqual(all_items(self.show.cfg), [])


class PlaybackTests(unittest.TestCase):
    def setUp(self):
        lan_option = patch("config.LAN_ANIMATION_ENABLED", True)
        lan_option.start()
        self.addCleanup(lan_option.stop)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.cloud = TabletopCloud()
        with patch("groups.FollowerLan", return_value=TabletopLan(found=[ICICLES])):
            self.hub = Hub(Path(folder.name) / "config.json", self.cloud)
        self.hub.cfg["prevent_sleep_while_active"] = False
        with patch.object(Hub, "_start_show"):
            self.group_id = self.hub.create_group({"name": "Demo", "leader": NET,
                                                  "followers": [ICICLES, PERMANENT]})
        self.show = GroupShow(self.hub, self.group_id)
        self.hub.shows[self.group_id] = self.show
        self.hub.update_group(self.group_id, {"playlist": sample_playlist()})

    def test_duplicate_scenes_keep_their_settings_and_current_position(self):
        playlist = deepcopy(self.show.cfg["playlist"])
        playlist.append({**sample_playlist()[0], "colors": ["#123456"], "length_seconds": 120})
        self.hub.update_group(self.group_id, {"playlist": playlist})
        self.show.play(2, True)
        saved = self.show.cfg["playlist"]
        self.assertNotEqual(saved[0]["id"], saved[2]["id"])
        self.hub.update_group(self.group_id, {"playlist": [saved[0], saved[2], saved[1]]})
        self.assertEqual(self.show.index, 1)
        self.assertEqual(self.show.snapshot()["current"]["colors"], ["#123456"])
        self.assertTrue(self.show.commands.empty())

    def test_upgrade_preserves_duplicate_rows_and_restores_ids_on_restart(self):
        path = self.hub.cfg_path
        old = deepcopy(self.hub.cfg)
        group = old["groups"][0]
        del group["revision"]
        group["playlist"] = sample_playlist()
        group["playlist"][0]["timeline"] = analyze(gif_fixture())
        group["playlist"].append(dict(group["playlist"][0], colors=["#123456"], length_seconds=90))
        path.write_text(json.dumps(old))
        with patch("groups.FollowerLan", TabletopLan), patch.object(Hub, "_start_show"):
            first = Hub(path, self.cloud).group_cfg(self.group_id)
            second = Hub(path, self.cloud).group_cfg(self.group_id)
        self.assertEqual(json.loads(path.with_suffix(".json.bak").read_text()), old)
        self.assertEqual(first, second)
        self.assertEqual(len({item["id"] for item in second["playlist"]}), 3)
        for item, original in zip(second["playlist"], group["playlist"]):
            self.assertEqual({k: item[k] for k in original}, original)

    def test_slow_validation_does_not_block_reads_or_overwrite_a_concurrent_edit(self):
        entered, resume = threading.Event(), threading.Event()
        errors = []
        lookup = self.hub.find_scene

        def slow(*args):
            entered.set()
            if not resume.wait(2):
                raise AssertionError("State reads blocked by scene validation")
            return lookup(*args)

        def save():
            try:
                self.hub.update_group(self.group_id, {"playlist": sample_playlist()})
            except Exception as error:
                errors.append(error)

        with patch.object(self.hub, "find_scene", slow):
            worker = threading.Thread(target=save)
            worker.start()
            try:
                self.assertTrue(entered.wait(2))
                revision = self.hub.snapshot()["groups"][0]["revision"]
                self.hub.update_group(self.group_id, {"revision": revision, "step_seconds": 180})
            finally:
                resume.set()
                worker.join(3)
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], RevisionConflict)
        self.assertEqual(self.show.cfg["step_seconds"], 180)

    def test_stop_interrupts_a_cloud_wait(self):
        entered, stopped = threading.Event(), threading.Event()
        power = self.cloud.power

        def delayed_scene(*args):
            entered.set()
            request_wait.get()(60)

        def observe_power(dev, on):
            power(dev, on)
            if dev["device"] == PERMANENT and not on:
                stopped.set()

        with patch.object(self.cloud, "diy_scene", delayed_scene), patch.object(self.cloud, "power", observe_power):
            self.show.start()
            try:
                self.show.submit({"action": "start"})
                self.assertTrue(entered.wait(2))
                self.show.submit({"action": "stop"})
                self.assertTrue(stopped.wait(2))
                self.assertEqual(self.show.status, "idle")
                self.assertIsNone(self.show.waiting_until)
            finally:
                self.show.close()

    def test_deleting_group_exits_segment_mode(self):
        self.hub.lan.found.add(PERMANENT)
        self.save_effect()
        self.show.play(0, True)
        self.hub.delete_group(self.group_id)
        self.assertEqual(self.hub.lan.modes, [((PERMANENT,), True), ((PERMANENT,), False)])
        self.assertIsNone(self.show.effects)

    def test_invalid_conflicting_and_failed_updates_are_atomic(self):
        original = deepcopy(self.show.cfg)
        with self.assertRaises(ValueError):
            self.hub.update_group(self.group_id, {"name": "Invalid", "leader": "missing"})
        with patch.object(self.hub, "save", side_effect=OSError("Full disk")), self.assertRaises(OSError):
            self.hub.update_group(self.group_id, {"name": "Not saved", "follower_effects": {ICICLES: "blocks-mix"}})
        self.assertEqual(self.show.cfg, original)
        self.assertTrue(self.show.commands.empty())
        self.hub.update_group(self.group_id, {"revision": original["revision"], "step_seconds": 120})
        with self.assertRaises(RevisionConflict):
            self.hub.update_group(self.group_id, {"revision": original["revision"], "step_seconds": 300})
        self.assertEqual(json.loads(self.hub.cfg_path.read_text())["groups"][0], self.show.cfg)
        self.assertEqual(self.show.cfg["step_seconds"], 120)
        self.assertEqual(self.show.cfg["name"], original["name"])

    def test_stop_attempts_all_lights_when_one_is_offline(self):
        self.show.play(0, True)
        power = self.cloud.power

        def offline(dev, on):
            if dev["device"] == ICICLES:
                raise GoveeError("Offline")
            power(dev, on)

        with patch.object(self.cloud, "power", offline):
            self.show.handle({"action": "stop"})
        self.assertEqual(self.show.status, "idle")
        self.assertIsNone(self.show.next_change)
        self.assertEqual(self.cloud.power_state[PERMANENT], 0)
        self.assertIn("Demo icicles", self.show.error)

    def read_lead(self, power):
        self.show.apply_leader_state({"online": True, "powerSwitch": power})
        return self.show.status

    def test_stop_holds_until_the_lead_light_reads_off(self):
        power = self.cloud.power

        def lead_offline(dev, on):
            if dev["device"] == NET:
                raise GoveeError("Offline")
            power(dev, on)

        self.read_lead(1)
        for lead_fails in (False, True):
            with self.subTest(lead_fails=lead_fails):
                self.assertEqual(self.show.status, "playing")
                with patch.object(self.cloud, "power", lead_offline if lead_fails else power):
                    self.show.handle({"action": "stop"})
                self.assertEqual([self.read_lead(p) for p in (1, None, 1, 0)], ["idle"] * 4)
                self.assertEqual(self.read_lead(1), "playing")

    def test_scene_change_does_not_turn_on_lights_that_the_schedule_turned_off(self):
        self.hub.update_group(self.group_id, {"follow_schedule": True})
        self.read_lead(1)
        self.cloud.power_state[NET] = 0
        self.cloud.calls.clear()
        self.show.last_poll = self.show.next_change = time.time()
        self.show.start()
        try:
            deadline = time.time() + 2
            while self.show.status != "idle" and time.time() < deadline:
                time.sleep(0.02)
            time.sleep(0.1)
        finally:
            self.show.close()
        self.assertEqual(self.cloud.calls, [("power", d, False) for d in (NET, ICICLES, PERMANENT)])

    def test_old_on_reading_after_a_scheduled_stop_does_not_restart_the_show(self):
        self.assertEqual([self.read_lead(p) for p in (1, 0, 1, 0, 1)],
                         ["playing", "idle", "idle", "idle", "playing"])

    def test_scene_change_continues_when_the_lead_light_is_on(self):
        self.hub.update_group(self.group_id, {"follow_schedule": True})
        self.show.play(0, True)
        self.show.advance()
        self.assertEqual((self.show.status, self.show.index), ("playing", 1))

    def test_start_ignores_one_old_off_reading(self):
        self.show.handle({"action": "stop"})
        self.show.handle({"action": "start"})
        self.assertEqual([self.read_lead(0), self.read_lead(0)], ["playing", "idle"])
        self.show.handle({"action": "start"})
        self.assertEqual([self.read_lead(1), self.read_lead(0)], ["playing", "idle"])

    def test_failed_scene_change_waits_longer_and_keeps_follower_effects(self):
        self.hub.lan.found = {ICICLES, PERMANENT}
        playlist = sample_playlist()
        playlist[0]["follower_effects"] = {PERMANENT: "mix", ICICLES: "blocks-mix"}
        self.hub.update_group(self.group_id, {"playlist": playlist})
        self.show.play(0, True)
        effects, tried = self.show.effects, threading.Event()
        attempts = []

        def unavailable(dev, value):
            attempts.append(value)
            tried.set()
            raise GoveeError("Unavailable")

        self.show.last_poll = self.show.next_change = time.time()
        with patch.object(self.cloud, "diy_scene", unavailable):
            self.show.start()
            try:
                self.assertTrue(tried.wait(2))
                self.hub.lan.frames.clear()
                time.sleep(0.4)
                self.assertEqual(attempts, [2])
                self.assertTrue(self.hub.lan.frames)
                self.assertIs(self.show.effects, effects)
                self.assertEqual(self.hub.lan.modes, [((PERMANENT,), m) for m in (True, False, True)])
                self.assertEqual(self.show.snapshot()["current"]["name"], "Color sweep")
                self.assertAlmostEqual(self.show.next_change - time.time(), 10, delta=1)
            finally:
                self.show.close()

    def test_retry_delay_grows_and_resets_after_a_scene_starts(self):
        self.show.play(0, True)
        due = self.show.next_change
        self.show.scene_failed(GoveeError("Not due"))
        self.assertEqual(self.show.next_change, due)
        delays = []
        for change in (None, 0, 0, 0, 0, 0):
            self.show.next_change = change
            self.show.scene_failed(GoveeError("Unavailable"))
            delays.append(round(self.show.next_change - time.time()))
        self.assertEqual(delays, [10, 30, 60, 120, 300, 300])
        self.show.play(1, False)
        self.assertIsNone(self.show.error)
        self.show.next_change = 0
        self.show.scene_failed(GoveeError("Unavailable"))
        self.assertAlmostEqual(self.show.next_change - time.time(), 10, delta=1)

    def test_removing_follower_releases_segment_mode_and_stops_frames(self):
        self.hub.lan.found.add(PERMANENT)
        self.save_effect("mix")
        self.show.play(0, True)
        self.hub.update_group(self.group_id, {"followers": [ICICLES]})
        self.show.paint_effects()
        self.assertEqual(self.hub.lan.modes[-1], ((PERMANENT,), False))
        self.assertEqual(self.hub.lan.frames, [])

    def test_empty_rotation_ends_playback(self):
        self.show.play(0, True)
        self.hub.update_group(self.group_id, {"playlist": [dict(p, enabled=False) for p in self.show.cfg["playlist"]]})
        self.assertEqual(self.show.status, "idle")
        self.assertIsNone(self.show.next_change)

    def test_removing_current_scene_continues_with_next_enabled_item(self):
        self.show.play(0, True)
        first, second = self.show.cfg["playlist"]
        self.hub.update_group(self.group_id, {"playlist_edit": {"op": "remove", "id": first["id"]}})
        self.show.handle(self.show.commands.get_nowait())
        self.assertEqual(self.show.snapshot()["current"]["id"], second["id"])
        self.assertEqual(self.show.status, "playing")
        self.assertIsNotNone(self.show.next_change)

    def edit_followers(self, effect):
        self.hub.update_group(self.group_id, {"playlist_edit": {"op": "update", "items": [
            {"id": self.show.cfg["playlist"][0]["id"], "follower_effects": {PERMANENT: effect}}]}})
        self.show.handle(self.show.commands.get_nowait())

    def test_follower_edit_does_not_restart_the_lead_scene(self):
        self.hub.lan.found.add(PERMANENT)
        self.save_effect("mix")
        self.show.play(0, True)
        self.show.step_started -= 7
        started, due = self.show.step_started, self.show.next_change
        self.cloud.calls.clear()
        self.edit_followers("fade")
        self.assertFalse([c for c in self.cloud.calls if c[1] == NET])
        self.assertEqual((self.show.status, self.show.step_started, self.show.next_change), ("playing", started, due))
        effects = self.show.snapshot()["effects"]
        self.assertEqual(effects["targets"], {PERMANENT: "fade"})
        self.assertAlmostEqual(effects["elapsed"], 7, delta=1)
        self.show.handle({"action": "pause"})
        remaining = self.show.paused_remaining
        self.edit_followers("mix")
        self.assertEqual((self.show.status, self.show.paused_remaining, self.show.next_change),
                         ("paused", remaining, None))
        self.assertFalse([c for c in self.cloud.calls if c[1] == NET])

    def test_quick_scene_changes_start_only_the_last_scene(self):
        self.hub.update_group(self.group_id, {"playlist_edit": {"op": "add", "item": sample_playlist()[0]}})
        self.show.play(0, True)
        self.cloud.calls.clear()
        ids = [item["id"] for item in self.show.cfg["playlist"]]
        for cmd in ({"action": "goto", "item_id": ids[2]}, {"action": "goto", "item_id": "removed"},
                    {"action": "prev"}, {"action": "pause"}, {"action": "next"}):
            self.show.commands.put(cmd)
        self.show.handle({"action": "next"})
        self.assertEqual(self.show.index, 1)
        self.assertEqual([c for c in self.cloud.calls if c[1] == NET], [("scene", NET, 2)])
        self.assertEqual([c["action"] for c in self.show.commands.queue], ["pause", "next"])

    def test_shuffle_plays_every_scene_once_before_a_repeat(self):
        scenes = [{**scene, "colors": [f"#00000{n}"]} for n in range(3) for scene in sample_playlist()]
        self.hub.update_group(self.group_id, {"shuffle": True, "playlist": scenes})
        self.hub.update_group(self.group_id, {"playlist_edit": {"op": "update", "items": [
            {"id": self.show.cfg["playlist"][3]["id"], "enabled": False}]}})
        self.show.handle({"action": "start"})
        played = [self.show.index]
        for _ in range(40):
            upcoming = self.show.snapshot(compact=True)["next"]
            self.show.advance()
            self.assertEqual(self.show.index, upcoming)
            played.append(self.show.index)
        self.assertEqual(set(played[:5]), {0, 1, 2, 4, 5})
        self.assertTrue(all(a != b and a != c for a, b, c in zip(played, played[1:], played[2:])))
        self.assertGreater(len({tuple(played[i:i + 5]) for i in range(0, 40, 5)}), 1)
        self.show.handle({"action": "prev"})
        self.assertEqual(self.show.index, played[-2])
        with self.assertRaisesRegex(ValueError, "Invalid shuffle"):
            self.hub.update_group(self.group_id, {"shuffle": "yes"})

    def test_command_for_all_groups(self):
        second = GroupShow(self.hub, self.group_id)
        third = GroupShow(self.hub, self.group_id)
        self.hub.shows.update(second=second, third=third)
        self.show.status, second.status, third.status = "playing", "paused", "idle"
        shows = (self.show, second, third)
        for action, expected in (("start", [None, "resume", "start"]), ("pause", ["pause", None, None]),
                                 ("stop", ["stop"] * 3)):
            with self.subTest(action=action):
                self.hub.command_all(action)
                self.assertEqual([None if s.commands.empty() else s.commands.get_nowait()["action"] for s in shows],
                                 expected)

    def save_timeline(self, enabled):
        playlist = sample_playlist()
        playlist[0].update(timeline=analyze(gif_fixture()), lan_playback=enabled)
        self.hub.update_group(self.group_id, {"playlist": playlist})

    def test_import_only_changes_the_app_config(self):
        self.show.play(0, power_on=True)
        original_calls = self.cloud.calls[:]
        self.save_timeline(enabled=True)
        self.assertEqual(self.cloud.calls, original_calls)
        self.assertEqual(self.hub.lan.calls, [])
        self.assertTrue(self.show.commands.empty())
        self.assertIsNone(self.show.animation)
        self.assertIn("timeline", self.hub.cfg_path.read_text())

    def test_timeline_loops_locally_and_missing_light_keeps_fixed_palette(self):
        self.save_timeline(enabled=True)
        with patch("playback.time.monotonic", side_effect=[10, 10, 10.1, 10.55, 11.06, 11.7]):
            self.show.handle({"action": "goto", "item_id": self.show.cfg["playlist"][0]["id"]})
            self.show.paint_animation()
            self.show.paint_animation()
            self.show.handle({"action": "pause"})
            self.show.paint_animation()
            self.show.paint_animation()
            self.show.stop()
            self.show.paint_animation()
        self.assertEqual(self.hub.lan.calls, [((ICICLES,), c) for c in ("#FF0000", "#FFFFFF", "#FF0000")])
        self.assertIn(("segments", PERMANENT, (0, 3, 6, 9, 12), 0xFF0000), self.cloud.calls)
        self.assertFalse(any(c[0] in ("color", "segments") and c[1] == ICICLES for c in self.cloud.calls))
        self.assertEqual([c for c in self.cloud.calls if c[0] == "scene"], [("scene", NET, 1)])

    def test_lan_failure_is_reported_without_repeating_the_send(self):
        self.save_timeline(enabled=True)
        self.hub.lan.failures.add(ICICLES)
        with patch("playback.time.monotonic", side_effect=[10, 10, 11]):
            self.show.play(0, power_on=True)
            self.show.paint_animation()
            self.show.paint_animation()
        snapshot = self.show.snapshot()
        self.assertEqual(len(self.hub.lan.calls), 1)
        self.assertEqual(snapshot["animation"]["failed"], [ICICLES])
        self.assertIn("Lost connection", snapshot["events"][0]["text"])

    def test_follower_scene_starts_with_leader_and_replaces_fixed_colors(self):
        playlist = sample_playlist()
        playlist[0]["follower_scenes"] = {ICICLES: {"kind": "diy", "value": 11}}
        self.hub.update_group(self.group_id, {"playlist": playlist})
        self.assertEqual(self.hub.group_cfg(self.group_id)["playlist"][0]["follower_scenes"],
                         {ICICLES: {"kind": "diy", "name": "Meteor shower", "value": 11}})
        self.show.play(0, power_on=False)
        scenes = [c for c in self.cloud.calls if c[0] == "scene"]
        self.assertEqual(scenes, [("scene", NET, 1), ("scene", ICICLES, 11)])
        self.assertFalse(any(c[0] in ("color", "segments") and c[1] == ICICLES for c in self.cloud.calls))
        self.assertTrue(any(c[0] == "segments" and c[1] == PERMANENT for c in self.cloud.calls))

    def test_follower_scene_is_checked_and_dropped_with_the_light(self):
        playlist = sample_playlist()
        playlist[0]["follower_scenes"] = {ICICLES: {"kind": "diy", "value": 99}}
        with self.assertRaisesRegex(ValueError, "doesn't have the scene"):
            self.hub.update_group(self.group_id, {"playlist": playlist})
        playlist[0]["follower_scenes"] = {ICICLES: {"kind": "diy", "value": 11}}
        self.hub.update_group(self.group_id, {"playlist": playlist})
        self.hub.update_group(self.group_id, {"followers": [PERMANENT]})
        self.assertNotIn("follower_scenes", self.hub.group_cfg(self.group_id)["playlist"][0])

    def test_group_follower_default_applies_unless_item_overrides_it(self):
        playlist = sample_playlist()
        playlist[1]["follower_fixed"] = [ICICLES]
        self.hub.update_group(self.group_id, {"playlist": playlist,
                                              "follower_scenes": {ICICLES: {"kind": "diy", "value": 11}}})
        self.show.play(0, power_on=False)
        self.assertIn(("scene", ICICLES, 11), self.cloud.calls)
        self.cloud.calls.clear()
        self.show.play(1, power_on=False)
        self.assertNotIn("scene", [c[0] for c in self.cloud.calls if c[1] == ICICLES])
        self.assertTrue(any(c[0] in ("color", "segments") and c[1] == ICICLES for c in self.cloud.calls))
        with self.assertRaisesRegex(ValueError, "one choice"):
            playlist[0].update(follower_fixed=[PERMANENT], follower_effects={PERMANENT: "fade"})
            self.hub.update_group(self.group_id, {"playlist": playlist})
        self.hub.update_group(self.group_id, {"followers": [PERMANENT]})
        group = self.hub.group_cfg(self.group_id)
        self.assertNotIn("follower_scenes", group)
        self.assertNotIn("follower_fixed", group["playlist"][1])

    def test_lan_option_hidden_ignores_saved_timeline(self):
        self.save_timeline(enabled=True)
        with patch("config.LAN_ANIMATION_ENABLED", False):
            self.show.play(0, power_on=False)
            self.assertFalse(self.hub.snapshot()["animation_prototype"])
        self.assertIsNone(self.show.animation)
        self.assertTrue(any(c[0] == "segments" and c[1] == ICICLES for c in self.cloud.calls))

    def save_effect(self, effect="sweep-down"):
        playlist = sample_playlist()
        playlist[0]["follower_effects"] = {PERMANENT: effect}
        self.hub.update_group(self.group_id, {"playlist": playlist})

    def test_effect_draws_segments_and_turns_mode_off_when_scene_changes(self):
        self.hub.lan.found = {ICICLES, PERMANENT}
        self.save_effect()
        with patch("playback.time.monotonic", side_effect=[10, 10, 10.05, 10.12, 10.15, 20]):
            self.show.play(0, power_on=False)
            self.show.paint_effects()
            self.show.paint_effects()
            self.show.paint_effects()
            self.show.play(1, power_on=False)
        self.assertEqual(self.hub.lan.modes, [((PERMANENT,), True), ((PERMANENT,), False)])
        self.assertEqual(len(self.hub.lan.frames), 2)
        self.assertTrue(all(device == PERMANENT and len(frame) == 15 for device, frame in self.hub.lan.frames))
        self.assertFalse(any(c[0] in ("color", "segments") and c[1] == PERMANENT
                             for c in self.cloud.calls[:self.cloud.calls.index(("scene", NET, 2))]))
        self.assertIsNone(self.show.snapshot()["effects"])

    def test_effect_light_missing_from_lan_uses_fixed_colors(self):
        self.hub.lan.found = set()
        self.save_effect()
        self.show.play(0, power_on=False)
        self.assertIsNone(self.show.effects)
        self.assertEqual(self.hub.lan.modes, [])
        self.assertTrue(any(c[0] == "segments" and c[1] == PERMANENT for c in self.cloud.calls))
        self.assertIn("Fixed palette for Demo permanent lights", self.show.snapshot()["events"][1]["text"])

    def play_blocks(self, times):
        playlist = sample_playlist()
        playlist[0]["follower_effects"] = {ICICLES: "blocks-right"}
        self.hub.update_group(self.group_id, {"playlist": playlist})
        clock = [10.0]
        with patch("playback.time.monotonic", lambda: clock[0]):
            self.show.play(0, power_on=False)
            for t in times:
                clock[0] = t
                self.show.paint_effects()

    def test_block_effect_sends_changed_blocks_one_command_per_gap(self):
        red, green, blue = (255, 0, 0), (0, 255, 0), (0, 0, 255)
        self.play_blocks([10.1, 10.25, 10.45, 12.1, 12.45])
        self.assertEqual(self.hub.lan.blocks, [
            (ICICLES, red, (0, 1)), (ICICLES, green, tuple(range(2, 10))),
            (ICICLES, green, (0,)), (ICICLES, red, (2,))])
        self.assertEqual(self.hub.lan.modes, [])
        self.assertNotIn(blue, [rgb for _, rgb, _ in self.hub.lan.blocks])
        self.assertEqual(self.show.snapshot()["effects"]["targets"], {ICICLES: "blocks-right"})

    def test_front_icicle_models_get_block_effects_on_their_real_segments(self):
        """Govee lists 15 color segments but 10 brightness segments for H70D1 and H70D2."""
        for sku, name in (("H70D1", "Upper"), ("H70D2", "Down"), ("H9999", "Icicle Lights New")):
            with self.subTest(sku=sku):
                dev = self.hub.devices[ICICLES]
                dev.update(sku=sku, deviceName=name, capabilities=[
                    segment_cap(15), segment_cap(10, "segmentedBrightness")])
                follower = next(f for f in self.show.snapshot()["followers"] if f["id"] == ICICLES)
                self.assertEqual((follower["segments"], follower["icicles"]), (10, True))
                self.assertEqual(follower["effects"], ["blocks-right", "blocks-left", "blocks-mix"])
        self.play_blocks([10.1, 10.45])
        self.assertEqual({b for _, _, blocks in self.hub.lan.blocks for b in blocks}, set(range(10)))
        self.show.set_follower(self.hub.devices[ICICLES], ["#FF0000"], False, False)
        self.assertEqual(self.cloud.calls[-1], ("segments", ICICLES, tuple(range(10)), "#FF0000"))

    def test_block_command_can_address_more_than_16_segments(self):
        packet = json.loads(_block_packet((1, 2, 3), 1 << 0 | 1 << 9 | 1 << 19))
        data = base64.b64decode(packet["msg"]["data"]["command"][0])
        self.assertEqual(len(data), 20)
        self.assertEqual(data[4:7], bytes((1, 2, 3)))
        self.assertEqual(data[12:19], bytes((0x01, 0x02, 0x08, 0, 0, 0, 0)))

    def test_block_effect_resends_blocks_that_failed(self):
        self.hub.lan.failures = {ICICLES}
        self.play_blocks([10.1, 10.45])
        self.hub.lan.failures = set()
        with patch("playback.time.monotonic", lambda: 12.1):
            self.show.paint_effects()
        # Step 1 puts the band on blocks 1 and 2; nothing showed yet, so every other block is sent too.
        self.assertEqual(self.hub.lan.blocks[-1], (ICICLES, (0, 255, 0), (0, 3, 4, 5, 6, 7, 8, 9)))

    def test_offline_follower_is_skipped(self):
        def offline(dev, *args):
            if dev["device"] == ICICLES:
                raise GoveeError("Govee code 400: Device is offline.")
            self.cloud.calls.append(("segments", dev["device"], *args))

        with patch.object(self.cloud, "segments", offline):
            self.show.play(0, power_on=False)
        self.assertEqual(self.show.status, "playing")
        self.assertIn(("scene", NET, 1), self.cloud.calls)
        self.assertTrue(any(c[0] == "segments" and c[1] == PERMANENT for c in self.cloud.calls))
        self.assertTrue(any(e["text"].startswith("Skipped Demo icicles") for e in self.show.snapshot()["events"]))

    def test_item_length_overrides_group_length(self):
        playlist = sample_playlist()
        playlist[0]["length_seconds"] = 600
        self.hub.update_group(self.group_id, {"playlist": playlist, "step_seconds": 120})
        self.show.play(0, power_on=False)
        self.assertAlmostEqual(self.show.next_change - self.show.step_started, 600)
        self.assertEqual(self.show.snapshot()["length"], 600)
        playlist[0]["length_seconds"] = 2700
        self.hub.update_group(self.group_id, {"playlist": playlist})
        self.assertAlmostEqual(self.show.next_change - self.show.step_started, 2700)
        self.show.play(1, power_on=False)
        self.assertAlmostEqual(self.show.next_change - self.show.step_started, 120)

    def test_scene_length_is_validated(self):
        playlist = sample_playlist()
        for bad in (10, 7200, 90.5, "600", True):
            playlist[0]["length_seconds"] = bad
            with self.assertRaisesRegex(ValueError, "Scene length"):
                self.hub.update_group(self.group_id, {"playlist": playlist})
        with self.assertRaisesRegex(ValueError, "Scene length"):
            self.hub.update_group(self.group_id, {"step_seconds": 5})

    def test_item_accepts_any_number_of_colors(self):
        playlist = sample_playlist()
        playlist[0]["colors"] = [f"#{k:02X}0000" for k in range(1, 13)]
        self.hub.update_group(self.group_id, {"playlist": playlist})
        self.assertEqual(len(self.hub.cfg["groups"][0]["playlist"][0]["colors"]), 12)
        playlist[0]["colors"] = []
        with self.assertRaisesRegex(ValueError, "at least 1 color"):
            self.hub.update_group(self.group_id, {"playlist": playlist})

    def test_effect_choice_is_validated(self):
        playlist = sample_playlist()
        for device, effect in ((PERMANENT, "sparkle"), (ICICLES, "fade"), (PERMANENT, "blocks-right")):
            playlist[0]["follower_effects"] = {device: effect}
            with self.assertRaisesRegex(ValueError, "can't play that LAN effect"):
                self.hub.update_group(self.group_id, {"playlist": playlist})
        playlist[0]["follower_effects"] = {PERMANENT: "fade"}
        playlist[0]["follower_scenes"] = {PERMANENT: {"kind": "diy", "value": 11}}
        with self.assertRaisesRegex(ValueError, "one choice"):
            self.hub.update_group(self.group_id, {"playlist": playlist})

    def test_sleep_lock_is_held_only_while_a_show_plays(self):
        self.hub.cfg["prevent_sleep_while_active"] = True
        with patch.object(self.hub.sleep_lock, "hold") as hold:
            self.show.status = "playing"
            self.hub.update_awake()
            self.show.status = "idle"
            self.hub.update_awake()
        self.assertEqual([c.args for c in hold.call_args_list], [(True,), (False,)])


class SleepLockTests(unittest.TestCase):
    def test_each_platform_uses_its_own_sleep_lock(self):
        found = lambda name: f"/usr/bin/{name}"
        self.assertEqual(inhibit_command("darwin", found), ["caffeinate", "-i"])
        self.assertEqual(inhibit_command("linux", found)[:3],
                         ["systemd-inhibit", "--what=sleep:idle", "--mode=block"])
        self.assertIsNone(inhibit_command("linux", lambda name: None))
        self.assertEqual(inhibit_command("win32", lambda name: None)[:2], [sys.executable, "-c"])

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_windows_lock_stays_active_until_release(self):
        lock = SleepInhibitor()
        lock.hold(True)
        self.addCleanup(lock.hold, False)
        with self.assertRaises(subprocess.TimeoutExpired):
            lock.process.wait(2)

    def test_release_ends_the_lock_process(self):
        lock = SleepInhibitor(lambda: [sys.executable, "-c", "import sys; sys.stdin.read()"])
        lock.hold(True)
        process = lock.process
        lock.hold(True)
        self.assertIs(lock.process, process)
        self.assertIsNone(process.poll())
        lock.hold(False)
        self.assertIsNone(lock.process)
        self.assertIsNotNone(process.returncode)

    def test_missing_or_failed_lock_is_logged_once_and_does_not_stop_the_show(self):
        lock = SleepInhibitor(lambda: ["/nonexistent/sleep-lock"])
        with self.assertLogs("shows", "WARNING") as logs:
            lock.hold(True)
            lock.hold(True)
        self.assertEqual(len(logs.output), 1)
        self.assertIsNone(lock.process)

        lock = SleepInhibitor(lambda: [sys.executable, "-c", "raise SystemExit(3)"])
        lock.hold(True)
        lock.process.wait()
        with self.assertLogs("shows", "WARNING") as logs:
            lock.hold(True)
            lock.hold(True)
        self.assertIn("exit code 3", logs.output[0])
        self.assertEqual(len(logs.output), 1)
        self.assertIsNone(lock.process)


class DiscoveryTests(unittest.TestCase):
    def test_device_that_stops_responding_is_not_returned_from_cache(self):
        with patch("follower_lan.socket.socket"):
            lan = FollowerLan()
        with patch.object(lan, "_scan", side_effect=[{ICICLES: "mock-address"}, {}]):
            self.assertEqual(lan.discover([ICICLES]), ({ICICLES}, None))
            self.assertEqual(lan.discover([ICICLES]), (set(), None))
        self.assertNotIn(ICICLES, lan.addresses)

    def test_light_missing_from_the_last_scan_gets_a_short_wait(self):
        clock, online = [100.0], [ICICLES]
        with patch("follower_lan.socket.socket") as factory, \
                patch("follower_lan.time.monotonic", lambda: clock[0]):
            lan = FollowerLan()
            replies = factory.return_value.__enter__.return_value

            def receive(size):
                clock[0] += 0.2
                online.append(online.pop(0))
                return json.dumps({"msg": {"data": {"device": online[0]}}}).encode(), ("mock", 4001)

            def scan():
                start = clock[0]
                found, _ = lan.discover([ICICLES, PERMANENT])
                return found, round(clock[0] - start, 1)

            replies.recvfrom = receive
            self.assertAlmostEqual(scan()[1], 6, delta=0.21)
            self.assertAlmostEqual(scan()[1], 1.5, delta=0.21)
            online.append(PERMANENT)
            self.assertEqual(scan()[0], {ICICLES, PERMANENT})
            online.remove(PERMANENT)
            self.assertAlmostEqual(scan()[1], 6, delta=0.21)


    def test_scan_uses_each_adapter_and_leaves_from_the_reply_port(self):
        with patch("follower_lan.socket.socket") as factory, \
                patch("follower_lan._scan_adapters", return_value=["10.0.0.1", "10.0.0.2"]):
            lan = FollowerLan()
            replies = factory.return_value.__enter__.return_value
            replies.recvfrom.return_value = (
                json.dumps({"msg": {"data": {"device": ICICLES}}}).encode(), ("mock", 4001))
            replies.sendto.side_effect = [OSError("no route"), None]
            self.assertEqual(lan.discover([ICICLES]), ({ICICLES}, None))
            self.assertEqual(replies.sendto.call_count, 2)
            lan.sender.sendto.assert_not_called()
            replies.sendto.side_effect = OSError("no route")
            self.assertEqual(lan.discover([ICICLES]), (set(), "LAN discovery failed: no route"))


class ServerTests(unittest.TestCase):
    def test_second_copy_cannot_use_the_same_port(self):
        with Server(("127.0.0.1", 0), BaseHTTPRequestHandler) as first:
            with self.assertRaises(OSError):
                Server(first.server_address, BaseHTTPRequestHandler)


class GoveeAccount:
    """A simulated Govee account server. Use it in place of http.client.HTTPSConnection."""

    def __init__(self):
        self.token = "token-1"
        self.needs_code = False
        self.requests = []
        self.devices = []

    def __call__(self, host, timeout):
        return self

    def request(self, method, path, body, headers):
        self.requests.append((path, json.loads(body) if body else None, headers))

    def getresponse(self):
        path, body, headers = self.requests[-1]
        self.status = 200
        if path == account.DEVICES_PATH:
            if headers["Authorization"] != f"Bearer {self.token}":
                self.status = 401
            self.answer = {"status": 200, "data": {"devices": self.devices}}
        elif path == account.CODE_PATH:
            self.answer = {"status": 200}
        elif self.needs_code and body.get("code") != "1234":
            self.answer = {"status": 454}
        else:
            self.answer = {"status": 200, "client": {"token": self.token}}
        return self

    def read(self):
        return json.dumps(self.answer).encode()

    def close(self):
        pass


class LightDetailTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.server = GoveeAccount()
        self.enterContext(patch("http.client.HTTPSConnection", self.server))
        self.account = Account(self.folder / "private" / "login.json")

    def hub(self):
        hub = tabletop_hub(self.folder / "config.json")
        self.addCleanup(hub.close)
        hub.details.account = self.account
        return hub, next(iter(hub.shows.values()))

    def sign_in(self, count):
        self.account._save("dan@example.com", "secret-password", self.server.token)
        # Govee sends the nested objects as JSON text or as objects.
        self.server.devices = [
            {"device": PERMANENT, "deviceExt": json.dumps({"deviceSettings": json.dumps({"segmentCount": count})})},
            {"device": ICICLES, "deviceExt": {"deviceSettings": {"segmentCount": 0}}},
            {"device": NET, "deviceExt": "not JSON"}, "not a device"]

    def test_account_count_replaces_the_public_count_and_survives_an_outage(self):
        self.sign_in(12)
        hub, _ = self.hub()
        hub.update_details()
        counts = {d["id"]: d["segments"] for d in hub.snapshot()["devices"]}
        self.assertEqual(counts, {NET: 0, PERMANENT: 12, ICICLES: 10})
        self.server.token, self.server.needs_code = "token-2", True  # the token expired
        hub.update_details()
        state = hub.snapshot()
        self.assertIn("Sign in again", state["light_details"]["error"])
        self.assertNotIn("secret-password", json.dumps(state))
        self.assertEqual(hub.device(PERMANENT)["segments"], 12)
        self.assertNotIn(account.CODE_PATH, [path for path, *_ in self.server.requests])
        self.assertEqual(LightDetails(hub.details.path).counts, {PERMANENT: 12})

    def test_expired_token_signs_in_again(self):
        self.sign_in(12)
        self.server.token = "token-2"
        self.assertEqual(self.account.segment_values()[PERMANENT], 12)
        self.account.segment_values()
        paths = [path for path, *_ in self.server.requests]
        self.assertEqual(paths.count(account.LOGIN_PATH), 1)

    def test_sign_in_uses_the_email_code_and_a_private_file(self):
        self.server.needs_code = True
        self.server.devices = [{"device": PERMANENT, "deviceExt": {"deviceSettings": {"segmentCount": "18"}}}]
        hub, _ = self.hub()
        login = ("dan@example.com", "secret-password")
        self.assertFalse(hub.sign_in(*login, ""))
        with self.assertRaisesRegex(AccountError, "did not accept the code"):
            hub.sign_in(*login, "9999")
        self.assertFalse(self.account.signed_in)
        self.assertTrue(hub.sign_in(*login, "1234"))
        self.assertEqual(hub.device(PERMANENT)["segments"], 18)
        if os.name != "nt":  # Windows uses access lists, not mode bits
            self.assertEqual(self.account.path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(self.account.path.parent.stat().st_mode & 0o777, 0o700)
        clients = {headers["clientId"] for _, body, headers in self.server.requests if body}
        self.assertEqual(len(clients), 1)
        hub.sign_out()
        self.assertFalse(self.account.path.exists())
        self.assertEqual(hub.device(PERMANENT)["segments"], 18)

    def test_sign_in_reports_a_folder_that_it_cannot_use(self):
        hub, _ = self.hub()
        self.account.path.parent.touch()  # a file in place of the folder fails on every system
        with self.assertRaisesRegex(AccountError, "can't save the sign-in"):
            hub.sign_in("dan@example.com", "secret-password", "")
        self.assertFalse(self.account.signed_in)

    def test_password_file_is_outside_the_repository(self):
        self.assertNotIn(Path(account.__file__).resolve().parent, account.LOGIN_FILE.resolve().parents)

    def test_fixed_colors_reach_segments_above_the_public_count(self):
        self.sign_in(18)
        hub, show = self.hub()
        hub.update_details()
        hub.api.calls.clear()
        show.set_follower(hub.device(PERMANENT), ["#FF0000", "#00FF00"], False, False)
        self.assertEqual(hub.api.calls[0], ("color", PERMANENT, "#FF0000"))
        self.assertEqual(sorted(i for call in hub.api.calls[1:] for i in call[2]), list(range(15)))

    def test_correction_and_direction_apply_to_effects(self):
        hub, show = self.hub()
        hub.save_light(PERMANENT, 9, True)
        self.assertEqual(json.loads(hub.cfg_path.read_text())["lights"], {PERMANENT: {"segments": 9, "reversed": True}})
        self.assertEqual(show._in_direction(PERMANENT, [1, 2, 3]), [3, 2, 1])
        hub.refresh_devices()
        self.assertEqual((hub.device(PERMANENT)["segments"], hub.device(PERMANENT)["reversed"]), (9, True))
        hub.save_light(PERMANENT, 15, False)
        self.assertEqual(hub.cfg["lights"], {})

    def test_light_test_marks_the_ends_and_turns_the_light_off(self):
        hub, show = self.hub()
        with patch("lights.COMMAND_GAP_SECONDS", 0), patch("lights.REPAINT_SECONDS", .01):
            hub.light_test.show(PERMANENT, 12, True)
            pattern = hub.light_test.pattern
            hub.light_test.show(PERMANENT, 11, False)
            self.assertIs(hub.light_test.pattern, pattern)
            time.sleep(.1)
            hub.light_test.finish()
        ends = [call for call in hub.lan.blocks if len(call[2]) == 1]
        self.assertEqual(ends[:2], [(PERMANENT, (0, 0, 255), (11,)), (PERMANENT, (255, 0, 0), (0,))])
        self.assertEqual(ends[-2:], [(PERMANENT, (0, 0, 255), (0,)), (PERMANENT, (255, 0, 0), (10,))])
        self.assertEqual(hub.api.power_state[PERMANENT], 0)

    def test_show_takes_the_light_from_a_test(self):
        hub, show = self.hub()
        hub.light_test.show(PERMANENT, 12, False)
        show.play(0, True)
        self.assertIsNone(hub.light_test.pattern)
        self.assertEqual(hub.api.power_state[PERMANENT], 1)
        with self.assertRaisesRegex(ValueError, "Stop the show"):
            hub.light_test.show(PERMANENT, 12, False)
        for device, segments in ((NET, 5), (PERMANENT, 1), (PERMANENT, 57), (PERMANENT, True)):
            with self.subTest(segments=segments), self.assertRaises(ValueError):
                hub.save_light(device, segments, False)


class EffectFrameTests(unittest.TestCase):
    COLORS = ["#FF0000", "#00FF00"]

    def test_sweeps_move_in_opposite_directions(self):
        down = effect_frame("sweep-down", self.COLORS, 10, 0.5)
        up = effect_frame("sweep-up", self.COLORS, 10, 0.5)
        self.assertEqual(up, down[::-1])
        lit = [i for i, rgb in enumerate(down) if rgb != (0, 0, 0)]
        self.assertEqual(lit, [1, 2, 3])
        self.assertTrue(all(down[i] == (255, 0, 0) for i in lit))
        self.assertEqual(effect_frame("sweep-down", self.COLORS, 10, 2.5)[1], (0, 255, 0))

    def test_fade_and_mix(self):
        self.assertEqual(effect_frame("fade", self.COLORS, 4, 0), [(0, 0, 0)] * 4)
        self.assertEqual(effect_frame("fade", self.COLORS, 2, 1.0), [(255, 0, 0), (0, 255, 0)])
        self.assertEqual(effect_frame("mix", self.COLORS, 3, 0), [(255, 0, 0), (0, 255, 0), (255, 0, 0)])
        self.assertEqual(effect_frame("mix", self.COLORS, 3, 2.1)[0], (0, 255, 0))


if __name__ == "__main__":
    unittest.main()

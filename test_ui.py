"""Browser regression tests. Use a temporary playlist and simulated lights only."""
import datetime
from importlib.util import find_spec
from io import BytesIO
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import app
import diy_gif
from account import Account
from test_animation import ICICLES, PERMANENT, GoveeAccount, sample_playlist, tabletop_hub


@unittest.skipUnless(find_spec("playwright"), "Install Playwright to run the browser tests")
class DashboardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright

        playwright = cls.enterClassContext(sync_playwright())
        cls.browser = playwright.chromium.launch(channel=os.getenv("PLAYWRIGHT_CHANNEL", "chrome"))
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch("captures.CAPTURES", folder / "captures"))
        self.enterContext(patch("diy_gif.SETTINGS_PATH", folder / "gif-provider.json"))
        self.hub = tabletop_hub(folder / "config.json")
        self.show = next(iter(self.hub.shows.values()))
        self.addCleanup(self.show.close)
        server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.make_handler(self.hub))
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        self.page = self.browser.new_page(viewport={"width": 390, "height": 844})
        self.addCleanup(self.page.close)
        self.base = f"http://127.0.0.1:{server.server_port}"
        self.page.goto(self.base)
        self.page.locator(".row").first.wait_for()

    def test_gif_builder_previews_and_downloads_the_same_gif(self):
        from PIL import Image
        from playwright.sync_api import expect

        design = {"palette": ["#FF0000"], "layers": [
            {"x": 4, "y": 2, "motion": "left", "rows": ["11"]},
        ]}
        self.page.get_by_role("button", name="GIF builder").click()
        self.page.get_by_label("Animation prompt").fill("Red train moves left")
        self.page.get_by_label("Loop length").select_option("7")
        with patch.dict(os.environ, OPENAI_API_KEY="test-key"), \
                patch("diy_gif._request_design", return_value=design) as request:
            with self.page.expect_response("**/api/diy-gif") as pending:
                self.page.get_by_role("button", name="Generate GIF").click()
            generated = pending.value.body()
            request.assert_called_once_with("Red train moves left", diy_gif.provider_settings(), (), ())
        expect(self.page.locator("#diy-gif-status")).to_have_text("GIF ready.")
        preview = self.page.locator("#diy-gif-preview")
        self.assertEqual(preview.evaluate("async image => { await image.decode(); return image.naturalWidth; }"), 40)
        link = self.page.get_by_role("link", name="Download GIF")
        self.assertEqual(preview.get_attribute("src"), link.get_attribute("href"))
        with self.page.expect_download() as downloaded:
            link.click()
        file = downloaded.value.path()
        self.assertEqual(file.read_bytes(), generated)
        with Image.open(file) as gif:
            self.assertEqual((gif.size, gif.n_frames), ((40, 12), 35))
        with patch.dict(os.environ, OPENAI_API_KEY=""):
            self.page.get_by_role("button", name="Generate GIF").click()
            expect(self.page.locator("#diy-gif-status")).to_contain_text("Provider settings")
        expect(link).to_be_visible()
        self.assertEqual(preview.get_attribute("src"), link.get_attribute("href"))

    def test_gif_builder_uploads_and_removes_reference(self):
        from PIL import Image
        from playwright.sync_api import expect

        source = BytesIO()
        Image.new("RGB", (4, 2), "red").save(source, format="GIF")
        design = {"palette": ["#FF0000"], "layers": [
            {"x": 4, "y": 2, "motion": "left", "rows": ["11"]},
        ]}
        self.page.get_by_role("button", name="GIF builder").click()
        self.page.get_by_label("Animation prompt").fill("Change the reference colors")
        file_input = self.page.get_by_label("Reference GIF (optional)")
        file_input.set_input_files({"name": "reference.gif", "mimeType": "image/gif", "buffer": source.getvalue()})
        remove = self.page.get_by_role("button", name="Remove reference")
        expect(remove).to_be_visible()
        with patch.dict(os.environ, OPENAI_API_KEY="test-key"), \
                patch("diy_gif._request_design", return_value=design) as request:
            self.page.get_by_role("button", name="Generate GIF").click()
            expect(self.page.locator("#diy-gif-status")).to_have_text("GIF ready.")
            samples, palette = request.call_args.args[2:]
            self.assertEqual(palette, ["#FF0000"])
            self.assertEqual([sample.rows for sample in samples], [("1111", "1111")])
            with Image.open(BytesIO(samples[0].png)) as sample:
                self.assertEqual(sample.size, (32, 16))
                self.assertEqual(sample.getpixel((0, 0)), (255, 0, 0))
        remove.click()
        expect(file_input).to_have_value("")
        expect(remove).to_be_hidden()

    def test_gif_provider_settings_persist_without_returning_the_key(self):
        from playwright.sync_api import expect

        self.page.get_by_role("button", name="GIF builder").click()
        self.page.get_by_role("button", name="Provider settings").click()
        dialog = self.page.get_by_role("dialog", name="GIF provider settings")
        endpoint = dialog.get_by_label("Endpoint URL")
        expect(endpoint).not_to_have_value("")
        endpoint.fill("https://provider.example/v1")
        dialog.get_by_label("Model or deployment name").fill("my-deployment")
        dialog.get_by_label("Key header").select_option("api-key")
        key = dialog.get_by_label("API key")
        key.fill("unit-test-secret")
        dialog.get_by_role("button", name="Save settings").click()
        expect(dialog.get_by_role("status")).to_have_text("Provider settings saved.")
        expect(dialog.get_by_text("API key saved", exact=True)).to_be_visible()
        expect(key).to_be_hidden()
        expect(key).to_have_value("")
        self.assertEqual(diy_gif.provider_settings().key, "unit-test-secret")
        settings_url = self.base + "/api/diy-gif/settings"
        response = self.page.request.get(settings_url)
        self.assertEqual(response.json(), {"endpoint": "https://provider.example/v1", "model": "my-deployment",
                                           "auth_header": "api-key", "has_key": True})
        denied = self.page.request.post(settings_url, headers={"Origin": "https://other.example"}, data={})
        self.assertEqual(denied.status, 403)
        self.page.reload()
        self.page.get_by_role("button", name="GIF builder").click()
        self.page.get_by_role("button", name="Provider settings").click()
        expect(endpoint).to_have_value("https://provider.example/v1")
        expect(dialog.get_by_text("API key saved", exact=True)).to_be_visible()
        expect(key).to_have_value("")
        expect(key).not_to_have_attribute("required", "")
        dialog.get_by_role("button", name="Replace key").click()
        expect(key).to_be_visible()
        expect(key).to_have_value("")
        key.fill("not-saved")
        dialog.get_by_role("button", name="Keep current key").click()
        expect(key).to_be_hidden()
        expect(key).to_have_value("")
        endpoint.fill("https://different.example/v1")
        expect(key).to_be_visible()
        expect(key).to_have_attribute("required", "")
        endpoint.fill("https://provider.example/v1")
        expect(key).to_be_hidden()
        dialog.get_by_label("Model or deployment name").fill("new-deployment")
        dialog.get_by_role("button", name="Save settings").click()
        expect(dialog.get_by_role("status")).to_have_text("Provider settings saved.")
        self.assertEqual(diy_gif.provider_settings().model, "new-deployment")
        self.assertEqual(diy_gif.provider_settings().key, "unit-test-secret")
        expect(key).to_have_value("")

    def test_stale_browser_cannot_replace_a_newer_save(self):
        from playwright.sync_api import expect

        other = self.browser.new_page()
        self.addCleanup(other.close)
        other.goto(self.base)
        other.locator(".act-edit").first.click()
        other.locator(".item-length select").select_option("120")
        revision = self.show.cfg["revision"]
        self.page.locator(".act-edit").first.click()
        self.page.locator(".item-length select").select_option("300")
        self.page.locator(".act-save").click()
        expect(other.locator(".act-save")).to_be_disabled()
        expect(other.locator("#item-info")).to_contain_text("playlist changed")
        response = other.request.post(f"{self.base}/api/groups/{self.show.id}",
                                      data={"revision": revision, "playlist": []})
        self.assertEqual(response.status, 409)
        self.assertEqual(self.show.cfg["playlist"][0]["length_seconds"], 300)

    def test_large_playlist_polls_and_edits_do_not_resend_timelines(self):
        from playwright.sync_api import expect

        timeline = {"duration_ms": 60000, "palette": ["#FF0000", "#0000FF"],
                    "cues": [{"at_ms": i * 250, "colors": ["#FF0000" if i % 2 else "#0000FF"] * 4}
                             for i in range(240)]}
        items = [dict(sample_playlist()[0], timeline=timeline) for _ in range(13)]
        body = {"playlist": items, "revision": self.show.cfg["revision"]}
        self.assertGreater(len(json.dumps(body, separators=(",", ":"))), 200000)
        response = self.page.request.post(f"{self.base}/api/groups/{self.show.id}", data=body)
        self.assertTrue(response.ok)
        version = response.json()["version"]
        compact = self.page.request.get(self.base + "/api/state", headers={"X-Show-Version": version})
        self.assertNotIn("playlist", compact.json()["groups"][0])
        self.assertLess(len(compact.body()), len(response.body()) // 10)
        self.page.reload()
        expect(self.page.locator(".row")).to_have_count(13)
        with self.page.expect_request(lambda req: req.method == "POST") as request:
            self.page.locator(".act-enabled").last.click()
        self.assertLess(len(request.value.post_data), 500)
        expect(self.page.locator(".row.disabled")).to_have_count(1)
        self.assertEqual(self.show.cfg["playlist"][-1]["timeline"], timeline)
        self.assertTrue(self.show.cfg["playlist"][0]["enabled"])

    def test_cancel_camera_stops_late_stream_and_does_not_request_it_twice(self):
        from playwright.sync_api import expect

        self.page.evaluate("""() => {
          window.requests = 0;
          window.stopped = 0;
          navigator.mediaDevices.getUserMedia = () => {
            window.requests++;
            return new Promise(resolve => {
              window.finish = () => resolve({getTracks: () => [{stop: () => window.stopped++}]});
            });
          };
        }""")
        self.page.locator("#btn-capture-all").click()
        expect(self.page.locator("#camera-dialog")).to_be_visible()
        self.assertEqual(self.page.evaluate("window.requests"), 1)
        self.page.keyboard.press("Escape")
        expect(self.page.locator("#camera-dialog")).to_be_hidden()
        self.page.evaluate("window.finish()")
        self.assertEqual(self.page.evaluate("window.stopped"), 1)

    def test_saved_video_review_changes_only_the_selected_duplicate(self):
        from playwright.sync_api import expect

        self.hub.update_group(self.show.id, {"playlist_edit": {"op": "add", "item": sample_playlist()[0]}})
        first, _, last = self.show.cfg["playlist"]
        self.page.route("**/api/captures", lambda route: route.fulfill(json={"saved": [last["id"]]}))
        timeline = {"duration_ms": 250, "palette": ["#123456"],
                    "cues": [{"at_ms": 0, "colors": ["#123456"] * 4}]}
        self.page.route(f"**/api/captures/analyze?save={last['id']}", lambda route: route.fulfill(json=timeline))
        self.page.reload()
        self.page.locator("#btn-capture-all").click()
        expect(self.page.locator("#camera-items .tag-saved")).to_have_count(1)
        picks = self.page.locator("#camera-items input")
        picks.nth(0).uncheck()
        picks.nth(1).uncheck()
        self.page.locator("#camera-start").click()
        expect(self.page.locator("#camera-start")).to_have_text("Save selected")
        self.page.locator("#camera-start").click()
        expect(self.page.locator("#camera-dialog")).to_be_hidden()
        self.assertEqual(self.show.cfg["playlist"][0], first)
        self.assertEqual(self.show.cfg["playlist"][-1]["colors"], ["#123456"])

    def test_uploaded_clip_offers_its_colors_without_replacing_the_scene_colors(self):
        from playwright.sync_api import expect

        timeline = {"duration_ms": 250, "palette": ["#FF0000", "#0000FF"],
                    "cues": [{"at_ms": 0, "colors": ["#FF0000"] * 4}]}
        self.page.route("**/api/animation/analyze", lambda route: route.fulfill(json=timeline))
        before = list(self.show.cfg["playlist"][0]["colors"])
        self.page.locator(".act-edit").first.click()
        editor = self.page.get_by_role("dialog", name="Color sweep")
        editor.locator(".motion-summary").click()
        editor.locator(".motion-input").set_input_files(
            {"name": "clip.mp4", "mimeType": "video/mp4", "buffer": b"clip"})
        expect(editor.locator(".motion-found .swatch")).to_have_count(2)
        expect(editor.locator(".editor-colors input")).to_have_count(len(before))
        editor.locator(".act-use-colors").click()
        expect(editor.locator(".motion-found")).to_be_hidden()
        editor.locator(".act-save").click()
        expect(editor).to_be_hidden()
        self.assertEqual(self.show.cfg["playlist"][0]["colors"], timeline["palette"])

    def test_scene_offers_its_colors_and_timeline_from_another_playlist(self):
        from playwright.sync_api import expect

        self.enterContext(patch.object(self.hub.api, "diy_scenes", return_value={"Color sweep": 1, "Winter glow": 2}))
        self.hub.scene_cache.clear()
        self.hub.update_group(self.show.id, {"followers": [PERMANENT], "playlist": []})
        other = self.hub.create_group({"name": "Front <b>", "leader": ICICLES, "followers": []})
        self.addCleanup(self.hub.shows[other].close)
        timeline = {"duration_ms": 20000, "palette": ["#FF0000", "#0000FF"],
                    "cues": [{"at_ms": 0, "colors": ["#FF0000"] * 4}]}
        self.hub.update_group(other, {"playlist": [dict(sample_playlist()[0], timeline=timeline, lan_playback=True)]})
        source = json.dumps(self.hub.shows[other].cfg["playlist"])
        self.page.reload()
        self.page.locator("#btn-add-scene").click()
        self.page.locator("#btn-add").click()
        editor = self.page.get_by_role("dialog", name="Color sweep")
        offer = editor.locator(".saved-colors .color-offer")
        expect(offer).to_have_count(1)
        expect(offer).to_contain_text("Colors in Front <b>")
        offer.get_by_role("button").click()
        expect(offer).to_have_count(0)
        expect(editor.locator(".editor-colors input").first).to_be_focused()
        editor.locator(".act-add-color").click()
        expect(offer).to_have_count(1)
        editor.locator(".editor-colors button").last.click()
        expect(editor.locator(".motion-state")).to_have_text("· Available from another playlist item")
        editor.locator(".motion-summary").click()
        saved = editor.locator(".saved-timelines .color-offer")
        expect(saved).to_contain_text("Timeline in Front <b> · 20 s")
        saved.get_by_role("button").click()
        expect(saved).to_have_count(0)
        expect(editor.locator(".motion-content")).to_be_visible()
        editor.get_by_label("Whole light").fill("#00ff00")
        editor.locator(".act-save").click()
        expect(editor).to_be_hidden()
        item, = self.show.cfg["playlist"]
        self.assertEqual(item["colors"], sample_playlist()[0]["colors"])
        self.assertEqual(item["timeline"]["cues"][0]["colors"], ["#00FF00"] + ["#FF0000"] * 3)
        self.assertFalse(item["lan_playback"])
        self.assertEqual(json.dumps(self.hub.shows[other].cfg["playlist"]), source)

        # A scene that nothing else uses has no offer.
        self.page.locator("#btn-add-scene").click()
        self.page.locator("#add-scene").select_option(label="Winter glow")
        self.page.locator("#btn-add").click()
        expect(self.page.locator("#editor-dialog .editor-colors input")).to_have_count(2)
        expect(self.page.locator(".color-offer:visible")).to_have_count(0)
        expect(self.page.locator(".motion-state")).to_have_text("· None")

    def test_colors_can_be_copied_from_any_playlist_item(self):
        from playwright.sync_api import expect

        self.enterContext(patch.object(self.hub.api, "diy_scenes",
                                       return_value={"Color sweep": 1, "Winter glow": 2, "Trees <i>": 99}))
        self.hub.scene_cache.clear()
        self.hub.update_group(self.show.id, {"followers": [PERMANENT]})
        other = self.hub.create_group({"name": "Front <b>", "leader": ICICLES, "followers": []})
        self.addCleanup(self.hub.shows[other].close)
        self.hub.update_group(other, {"playlist": [dict(sample_playlist()[1], value=99,
                                                        colors=["#123456", "#ABCDEF"])]})
        source = json.dumps(self.hub.shows[other].cfg["playlist"])
        self.page.reload()
        self.page.locator(".act-edit").first.click()
        editor = self.page.get_by_role("dialog", name="Color sweep")
        copy = editor.get_by_role("button", name="Copy from…")
        panel = editor.locator("#color-sources")
        expect(panel).to_be_hidden()
        copy.click()
        expect(panel.locator("h4")).to_have_text([self.show.cfg["name"], "Front <b>"])
        expect(panel.get_by_role("button")).to_have_text(["Winter glow", "Trees <i>"])
        copy.click()
        expect(panel).to_be_hidden()

        editor.locator(".photo-input").set_input_files(
            {"name": "lights.svg", "mimeType": "image/svg+xml",
             "buffer": b'<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64"><path fill="red" d="M0 0h64v64H0z"/></svg>'})
        expect(editor.locator(".photo-preview")).to_be_visible()
        copy.click()
        panel.get_by_role("button", name="Copy colors from Trees <i> in Front <b>").click()
        expect(panel).to_be_hidden()
        expect(editor.locator(".photo-preview")).to_be_hidden()
        expect(editor.locator(".editor-colors input").first).to_be_focused()
        editor.locator(".editor-colors input").first.fill("#ffffff")
        editor.locator(".act-save").click()
        expect(editor).to_be_hidden()
        self.assertEqual(self.show.cfg["playlist"][0]["colors"], ["#FFFFFF", "#ABCDEF"])
        self.assertEqual(json.dumps(self.hub.shows[other].cfg["playlist"]), source)

        self.hub.update_group(other, {"playlist": []})
        self.hub.update_group(self.show.id, {"playlist": [sample_playlist()[0]]})
        self.page.reload()
        self.page.locator(".act-edit").click()
        expect(editor).to_be_visible()
        expect(copy).to_be_hidden()

    def test_cancel_in_picker_or_new_scene_dialog_does_not_write_playlist(self):
        from playwright.sync_api import expect

        writes = []
        self.page.on("request", lambda req: writes.append(req.url) if req.method == "POST" else None)
        add = self.page.locator("#btn-add-scene")
        add.click()
        self.page.locator("#btn-cancel-add").click()
        expect(self.page.locator("#add-panel")).to_be_hidden()
        expect(add).to_be_focused()
        add.click()
        self.page.once("dialog", lambda dialog: dialog.accept())
        self.page.locator("#btn-add").click()
        editor = self.page.get_by_role("dialog", name="Color sweep")
        expect(editor).to_be_visible()
        expect(editor.locator(".act-remove")).to_be_hidden()
        editor.locator(".act-cancel").click()
        expect(add).to_be_focused()
        expect(self.page.locator(".row")).to_have_count(2)
        self.assertEqual(writes, [])

    def test_duplicate_confirmation_is_on_next_and_not_repeated_on_save(self):
        from playwright.sync_api import expect

        self.page.locator("#btn-add-scene").click()
        picker = self.page.locator("#add-scene")
        picker.select_option(label="Winter glow (Already in playlist)")
        prompts = []

        def confirm_duplicate(dialog):
            prompts.append(dialog.message)
            if len(prompts) == 2:
                dialog.accept()
            else:
                dialog.dismiss()

        self.page.on("dialog", confirm_duplicate)
        self.page.locator("#btn-add").click()
        expect(picker).to_be_focused()
        expect(self.page.locator("#editor-dialog")).to_be_hidden()
        self.assertEqual(len(prompts), 1)
        self.page.locator("#btn-add").click()
        editor = self.page.get_by_role("dialog", name="Winter glow")
        expect(editor).to_be_visible()
        self.assertEqual(len(self.show.cfg["playlist"]), 2)
        editor.locator(".act-save").click()
        expect(editor).to_be_hidden()
        self.assertEqual(len(prompts), 2)
        expect(self.page.locator(".title-text")).to_have_text(["Color sweep", "Winter glow", "Winter glow"])

    def test_new_scene_saves_once_with_its_edits(self):
        from playwright.sync_api import expect

        self.hub.update_group(self.show.id, {"playlist": []})
        self.page.reload()
        self.page.locator("#btn-add-scene").click()
        self.page.locator("#add-scene").select_option("1")
        self.page.locator("#btn-add").click()
        editor = self.page.get_by_role("dialog", name="Winter glow")
        editor.locator(".item-length select").select_option("120")
        self.page.once("dialog", lambda dialog: dialog.dismiss())
        self.page.keyboard.press("Escape")
        expect(editor).to_be_visible()
        self.assertEqual(self.show.cfg["playlist"], [])
        editor.locator(".act-save").click()
        expect(editor).to_be_hidden()
        expect(self.page.locator(".act-edit")).to_be_focused()
        item, = self.show.cfg["playlist"]
        self.assertEqual((item["name"], item["length_seconds"]), ("Winter glow", 120))
        self.page.locator("#btn-add-scene").click()
        expect(self.page.locator("#add-scene option")).to_have_text(["Color sweep", "Winter glow (Already in playlist)"])
        expect(self.page.locator("#add-scene")).to_have_value("1")

    def test_scene_dialog_protects_unsaved_colors_and_restores_focus(self):
        from playwright.sync_api import expect

        edits = self.page.locator(".act-edit")
        edits.first.press("Enter")
        editor = self.page.get_by_role("dialog", name="Color sweep")
        expect(editor.locator("#editor-title")).to_be_focused()
        self.assertTrue(editor.evaluate("el => el.matches(':modal')"))
        editor.locator(".act-add-color").click()
        self.page.once("dialog", lambda dialog: dialog.dismiss())
        self.page.keyboard.press("Escape")
        expect(editor.locator(".editor-colors input")).to_have_count(4)
        editor.locator(".act-save").click()
        expect(editor).to_be_hidden()
        expect(edits.first).to_be_focused()
        self.assertEqual(self.show.cfg["playlist"][0]["colors"][-1], "#FFFFFF")

    def test_dialog_scroll_keeps_the_scene_and_actions_in_view(self):
        from playwright.sync_api import expect

        self.page.set_viewport_size({"width": 320, "height": 560})
        self.page.locator(".act-edit").first.click()
        editor = self.page.get_by_role("dialog", name="Color sweep")
        editor.locator(".act-add-color").click()
        editor.locator(".motion-summary").click()
        editor.locator(".act-remove").scroll_into_view_if_needed()
        expect(editor.locator(".editor-colors input")).to_have_count(4)
        expect(editor.locator("#editor-title")).to_be_in_viewport(ratio=1)
        expect(editor.locator(".act-save")).to_be_in_viewport(ratio=1)
        expect(editor.locator(".act-cancel")).to_be_in_viewport(ratio=1)
        self.page.once("dialog", lambda dialog: dialog.accept())
        editor.locator(".editor-close").click()
        expect(self.page.locator(".act-edit").first).to_be_focused()
        self.assertEqual(len(self.show.cfg["playlist"][0]["colors"]), 3)

    def test_drag_saves_order_and_keyboard_can_move_the_scene_back(self):
        from playwright.sync_api import expect

        handles = self.page.locator(".act-reorder")
        names = self.page.locator(".title-text")
        original = self.show.cfg["playlist"].copy()
        self.page.locator("#playlist").scroll_into_view_if_needed()
        handles.first.drag_to(handles.last)
        expect(names).to_have_text(["Winter glow", "Color sweep"])
        self.assertEqual(self.show.cfg["playlist"], original[::-1])
        self.page.reload()
        expect(names).to_have_text(["Winter glow", "Color sweep"])
        handles.last.press("ArrowUp")
        expect(names).to_have_text(["Color sweep", "Winter glow"])
        expect(handles.first).to_be_focused()
        self.assertEqual(self.show.cfg["playlist"], original)

    def test_cancelled_and_failed_drags_leave_the_order_unchanged(self):
        from playwright.sync_api import expect

        self.page.locator("#playlist").scroll_into_view_if_needed()
        handles = self.page.locator(".act-reorder")
        handles.first.hover()
        target = handles.last.bounding_box()
        self.page.mouse.down()
        self.page.mouse.move(target["x"] + target["width"] / 2, target["y"] + target["height"] / 2)
        expect(self.page.locator(".dragging")).to_be_visible()
        self.page.keyboard.press("Escape")
        self.page.mouse.up()
        expect(self.page.locator(".dragging")).to_have_count(0)
        self.page.route("**/api/groups/*", lambda route: route.fulfill(
            status=502, json={"error": "Order not saved"}), times=1)
        handles.last.drag_to(handles.first)
        expect(self.page.locator("#feedback")).to_have_text("Order not saved")
        expect(self.page.locator(".title-text")).to_have_text(["Color sweep", "Winter glow"])
        self.assertEqual(self.show.cfg["playlist"][0]["name"], "Color sweep")

    def test_reconnect_keeps_draft_and_does_not_enable_unavailable_commands(self):
        from playwright.sync_api import expect

        self.page.locator(".act-edit").last.click()
        self.page.locator(".editor:visible .act-add-color").click()
        self.page.route("**/api/state", lambda route: route.abort())
        expect(self.page.locator("#connection")).to_be_visible()
        expect(self.page.locator("#editor-dialog .offline-message")).to_be_visible()
        expect(self.page.locator(".act-save")).to_be_disabled()
        expect(self.page.locator("#btn-main")).to_be_disabled()
        self.page.unroute("**/api/state")
        expect(self.page.locator("#connection")).to_be_hidden()
        expect(self.page.locator("#btn-main")).to_be_enabled()
        expect(self.page.locator(".act-save")).to_be_enabled()
        expect(self.page.locator("#btn-stop")).to_be_disabled()
        expect(self.page.locator(".editor:visible .editor-colors input")).to_have_count(3)

    def test_failed_save_keeps_edits_until_retry(self):
        from playwright.sync_api import expect

        self.page.locator(".act-edit").last.click()
        editor = self.page.locator(".editor:visible")
        editor.locator(".item-length select").select_option("120")
        self.page.route("**/api/groups/*", lambda route: route.fulfill(
            status=502, json={"error": "Cannot save playlist"}), times=1)
        editor.locator(".act-save").click()
        expect(editor.locator("#editor-feedback")).to_have_text("Cannot save playlist")
        expect(editor.locator(".item-length select")).to_have_value("120")
        editor.locator(".act-save").click()
        expect(editor).to_be_hidden()
        self.assertEqual(self.show.cfg["playlist"][1]["length_seconds"], 120)

    def test_light_details_test_and_save_a_correction(self):
        from playwright.sync_api import expect

        self.page.locator("#btn-lights").click()
        rows = self.page.locator(".light-row")
        expect(rows).to_have_count(2)
        icicles, permanent = rows.nth(0), rows.nth(1)
        icicles.locator(".light-segments").fill("9")
        permanent.locator(".light-test").click()
        expect(self.page.locator("#lights-message")).to_contain_text("Blue")
        show = self.hub.light_test.show
        self.hub.light_test.show = lambda *choice: (time.sleep(0.4), show(*choice))
        permanent.locator(".light-segments").fill("12")
        permanent.locator(".switch").check()
        permanent.locator(".light-save").click()
        expect(permanent).to_contain_text("Your value. Govee gives 15.")
        expect(icicles.locator(".light-segments")).to_have_value("9")
        self.assertIsNone(self.hub.light_test.pattern)
        light = self.hub.device(PERMANENT)
        self.assertEqual((light["segments"], light["reversed"]), (12, True))
        permanent.locator(".light-test").click()
        expect(self.page.locator("#lights-message")).to_contain_text("Blue")
        self.page.keyboard.press("Escape")
        expect(self.page.locator(".seg")).to_have_count(12)
        self.page.wait_for_function("fetch('/api/state').then(() => true)")
        self.page.wait_for_timeout(500)
        self.assertIsNone(self.hub.light_test.pattern)

    def test_sign_in_to_govee_with_an_email_code(self):
        from playwright.sync_api import expect

        server = GoveeAccount()
        server.needs_code = True
        server.devices = [{"device": PERMANENT, "deviceExt": {"deviceSettings": {"segmentCount": 9}}}]
        self.enterContext(patch("http.client.HTTPSConnection", server))
        self.hub.details.account = Account(self.hub.cfg_path.with_name("login.json"))
        self.page.locator("#btn-lights").click()
        dialog = self.page.get_by_role("dialog", name="Light details")
        dialog.get_by_role("button", name="Sign in to Govee").click()
        dialog.get_by_label("Email", exact=True).fill("dan@example.com")
        dialog.get_by_label("Password").fill("secret-password")
        dialog.get_by_role("button", name="Sign in", exact=True).click()
        dialog.get_by_label("Code from the Govee email").fill("1234")
        dialog.get_by_role("button", name="Sign in", exact=True).click()
        expect(dialog.locator("#lights-message")).to_have_text("Signed in to Govee.")
        expect(dialog.locator(".light-segments").nth(1)).to_have_value("9")
        self.assertEqual(self.page.locator("#govee-password").input_value(), "")
        dialog.get_by_role("button", name="Sign out of Govee").click()
        expect(dialog.get_by_role("button", name="Sign in to Govee")).to_be_visible()
        self.assertFalse(self.hub.details.account.signed_in)

    def test_tile_plays_a_scene_and_marks_its_row(self):
        from playwright.sync_api import expect

        self.page.request.post(f"{self.base}/api/groups/{self.show.id}", data={
            "revision": self.show.cfg["revision"], "playlist": [sample_playlist()[0] for _ in range(2)]})
        rows = self.page.locator(".row")
        expect(rows).to_have_count(2)
        notes = self.page.locator(".row-note")
        length = notes.first.inner_text()
        rows.nth(0).locator(".act-play").click()
        expect(notes.nth(0)).to_have_text("Playing now")
        rows.nth(1).locator(".act-play").click()
        expect(notes.nth(1)).to_have_text("Playing now")
        expect(notes.nth(0)).to_have_text(length)
        expect(self.page.locator(".row[aria-current]")).to_have_count(1)
        self.page.locator("#btn-main").click()
        expect(self.page.locator("#status")).to_have_text("Paused")
        expect(notes.nth(1)).to_have_text("Paused")

    def test_light_not_found_on_the_lan_is_not_blamed_on_the_scene(self):
        from playwright.sync_api import expect

        self.hub.lan.found.discard(PERMANENT)
        self.page.request.post(f"{self.base}/api/groups/{self.show.id}", data={
            "revision": self.show.cfg["revision"], "follower_effects": {PERMANENT: "mix"}})
        self.page.locator(".act-play").first.click()
        note = self.page.locator("#followers .follower").nth(1).locator(".live")
        expect(note).to_have_text("Not found on the LAN. Uses fixed colors.")

    def test_group_defaults_apply_without_saving_item_overrides(self):
        from playwright.sync_api import expect

        icicles = self.page.locator("#followers .follower").first
        choice = icicles.get_by_label("Default for Demo icicles")
        expect(choice).to_be_enabled()
        choice.focus()
        choice.select_option("effect:blocks-mix")
        expect(self.page.locator("#feedback")).to_have_text("Group settings saved.")
        expect(choice).to_be_focused()
        self.assertEqual(self.show.cfg["follower_effects"], {ICICLES: "blocks-mix"})
        self.page.locator(".act-edit").first.click()
        editor = self.page.get_by_role("dialog", name="Color sweep")
        expect(editor.locator(".follower-help").first).to_contain_text("4.5 seconds")
        editor.locator(".follower-choice select").first.select_option("fixed")
        self.assertNotIn("follower_fixed", self.show.cfg["playlist"][0])
        editor.locator(".act-save").click()
        expect(editor).to_be_hidden()
        self.assertEqual(self.show.cfg["playlist"][0]["follower_fixed"], [self.show.cfg["followers"][0]])

    def test_season_playlist_can_be_made_edited_and_used(self):
        from playwright.sync_api import expect

        self.enterContext(patch("seasons.show_day", lambda: datetime.date(2026, 6, 1)))
        page = self.page
        main = self.show.cfg["playlist"]
        page.locator("#playlist-options summary").click()
        page.get_by_role("button", name="New playlist").click()
        dialog = page.get_by_role("dialog", name="New playlist")
        dialog.get_by_label("Name").fill("Christmas")
        dialog.locator("#playlist-copy").select_option(label="Copy the scenes from Main")
        dialog.get_by_label("Use by date").check()
        dialog.locator("#start-month").select_option("11")
        dialog.locator("#start-day").select_option("30")
        dialog.locator("#start-month").select_option("02")
        expect(dialog.locator("#start-day")).to_have_value("29")
        dialog.locator("#start-month").select_option("11")
        dialog.locator("#end-month").select_option("01")
        dialog.locator("#end-day").select_option("06")
        dialog.get_by_role("button", name="Create playlist").click()
        expect(dialog).to_be_hidden()
        picker = page.locator("#playlist-select")
        expect(picker.locator("option:checked")).to_have_text("Christmas")
        expect(page.locator("#playlist-info")).to_contain_text("Not in use · Nov 29 to Jan 6 each year")
        christmas = self.show.cfg["playlists"][1]
        self.assertEqual((christmas["start"], christmas["end"]), ("11-29", "01-06"))

        expect(page.locator(".act-play").first).to_be_disabled()
        page.locator(".act-edit").first.click()
        page.locator(".item-length select").select_option("300")
        page.locator(".act-save").click()
        expect(page.locator("#editor-dialog")).to_be_hidden()
        self.assertEqual(self.show.cfg["playlists"][1]["playlist"][0]["length_seconds"], 300)
        self.assertEqual(self.show.cfg["playlist"], main)

        page.get_by_role("button", name="Use this playlist").click()
        expect(picker.locator("option:checked")).to_have_text("Christmas (in use)")
        expect(page.locator(".act-play").first).to_be_enabled()
        self.assertEqual(self.show.cfg["playlist_id"], christmas["id"])

        picker.select_option(label="Main")
        page.locator("#playlist-options summary").click()
        page.get_by_role("button", name="Name and dates").click()
        page.once("dialog", lambda confirm: confirm.accept())
        page.get_by_role("button", name="Delete playlist").click()
        expect(picker).to_be_hidden()
        self.assertEqual([p["name"] for p in self.show.cfg["playlists"]], ["Christmas"])

    def test_shuffle_and_controls_for_all_groups(self):
        from playwright.sync_api import expect

        page = self.page
        page.get_by_label("Shuffle").check()
        expect(page.locator("#feedback")).to_have_text("Group settings saved.")
        self.assertTrue(self.show.cfg["shuffle"])
        expect(page.locator("#all-groups")).to_be_hidden()

        self.hub.update_group(self.show.id, {"followers": [ICICLES]})
        second = self.hub.shows[self.hub.create_group({"name": "Front", "leader": PERMANENT, "followers": []})]
        self.addCleanup(second.close)
        self.hub.update_group(second.id, {"follow_schedule": False, "playlist": [
            {**sample_playlist()[0], "name": "Meteor shower", "value": 11}]})
        shows = (self.show, second)
        for button, disabled, status in (("Start all", "Start all", "playing"), ("Pause all", "Pause all", "paused"),
                                         ("All off", "Pause all", "idle")):
            page.get_by_role("button", name=button).click()
            expect(page.get_by_role("button", name=disabled)).to_be_disabled()
            self.wait_for(lambda: all(show.status == status for show in shows))

    def wait_for(self, condition):
        deadline = time.monotonic() + 5
        while not condition():
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.05)

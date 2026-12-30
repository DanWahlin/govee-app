from base64 import b64decode, b64encode
from importlib.util import find_spec
from io import BytesIO
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import diy_gif


class GifProviderTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = folder / "private" / "gif-provider.json"
        self.enterContext(patch("diy_gif.SETTINGS_PATH", self.path))

    def test_request_uses_configured_chat_endpoint_model_and_key_header(self):
        examples = (
            ({}, "https://api.openai.com/v1/chat/completions", "gpt-4.1-mini", "Authorization", "Bearer test-key"),
            ({"OPENAI_BASE_URL": "https://example.openai.azure.com/openai/v1/",
              "OPENAI_MODEL": "gif-deployment", "OPENAI_API_KEY_HEADER": "api-key"},
             "https://example.openai.azure.com/openai/v1/chat/completions", "gif-deployment", "Api-key", "test-key"),
            ({"OPENAI_BASE_URL": "http://127.0.0.1:8000/v1/chat/completions?version=1", "OPENAI_MODEL": "local-model"},
             "http://127.0.0.1:8000/v1/chat/completions?version=1", "local-model", "Authorization", "Bearer test-key"),
        )
        for env, url, model, header, value in examples:
            with self.subTest(url=url), patch.dict(os.environ, env, clear=True), \
                    patch("diy_gif.build_opener") as build:
                body = {"choices": [{"message": {"content": '```json\n{"layers": []}\n```'}, "finish_reason": "stop"}]}
                open_call = build.return_value.open
                open_call.return_value = BytesIO(json.dumps(body).encode())
                settings = diy_gif.ProviderSettings.parse({**diy_gif._environment_settings(), "key": "test-key"})
                self.assertEqual(diy_gif._request_design("Draw a star", settings), {"layers": []})
                request = open_call.call_args.args[0]
                self.assertEqual(request.full_url, url)
                self.assertEqual(request.get_header(header), value)
                self.assertEqual(json.loads(request.data)["model"], model)
                self.assertNotIn("test-key", request.data.decode())

    def test_invalid_configuration_does_not_send_credentials(self):
        for env in ({"OPENAI_BASE_URL": ""}, {"OPENAI_BASE_URL": "http://example.com/v1"},
                    {"OPENAI_BASE_URL": "https://name:password@example.com/v1"},
                    {"OPENAI_MODEL": ""}, {"OPENAI_API_KEY_HEADER": "x-misspelled"}):
            with self.subTest(env=env), patch.dict(os.environ, env, clear=True), \
                    patch("diy_gif.build_opener") as build:
                with self.assertRaises(diy_gif.GifUnavailable):
                    diy_gif.provider_settings()
                build.assert_not_called()

    def test_file_takes_precedence_without_returning_the_key(self):
        body = {"endpoint": "https://provider.example/v1", "model": "deployment",
                "auth_header": "api-key", "key": "local-secret"}
        with patch.dict(os.environ, OPENAI_API_KEY="env-secret"):
            self.assertEqual(diy_gif.provider_settings().key, "env-secret")
            public = diy_gif.save_provider_settings(body)
            self.assertNotIn("key", public)
            self.assertTrue(public["has_key"])
            self.assertEqual(diy_gif.provider_settings().key, "local-secret")
            updated = diy_gif.save_provider_settings({**body, "model": "new-model", "key": ""})
            self.assertEqual(updated["model"], "new-model")
            self.assertNotIn("key", updated)
            self.assertEqual(diy_gif.provider_settings().key, "local-secret")
            for change in ({"endpoint": "https://other.example/v1"}, {"auth_header": "authorization"}):
                with self.assertRaisesRegex(ValueError, "Enter an API key"):
                    diy_gif.save_provider_settings({**body, **change, "key": ""})
            self.assertEqual(diy_gif.provider_settings().public(), updated)
        if os.name == "posix":
            self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)


@unittest.skipUnless(find_spec("PIL"), "Install Pillow to run the GIF tests")
class DiyGifTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch("diy_gif.SETTINGS_PATH", folder / "gif-provider.json"))

    def test_export_matches_both_working_timings_even_with_repeated_frames(self):
        from PIL import Image, ImageSequence

        design = {"palette": ["#FF0000"], "layers": [
            {"x": 17, "y": 2, "motion": "blink", "rows": [".1", "11"]},
        ]}
        for seconds, count in ((6, 30), (7, 35)):
            with self.subTest(seconds=seconds), patch.dict(os.environ, OPENAI_API_KEY="test-key"), \
                    patch("diy_gif._request_design", return_value=design) as request:
                gif = diy_gif.generate("  Blinking red star  ", seconds)
                request.assert_called_once_with("Blinking red star", diy_gif.provider_settings(), (), ())
                with Image.open(BytesIO(gif)) as image:
                    self.assertEqual(image.size, (40, 12))
                    self.assertEqual(image.n_frames, count)
                    self.assertEqual(image.info["loop"], 0)
                    frames = [(f.info["duration"], f.convert("RGB").getpixel((18, 2)))
                              for f in ImageSequence.Iterator(image)]
                self.assertEqual(frames, [(200, (255, 0, 0))] * ((count + 1) // 2)
                                 + [(200, (0, 0, 0))] * (count // 2))

    def test_invalid_or_invisible_design_is_not_exported(self):
        layer = {"x": 0, "y": 0, "motion": "blink"}
        for rows, color in ((["2"], "#FF0000"), (["1"], "#000000")):
            design = {"palette": [color], "layers": [{**layer, "rows": rows}]}
            with self.subTest(rows=rows, color=color), patch.dict(os.environ, OPENAI_API_KEY="test-key"), \
                    patch("diy_gif._request_design", return_value=design):
                with self.assertRaises(diy_gif.GifProviderError):
                    diy_gif.generate("Blink", 6)

    def test_dot_stays_gone_after_wrapped_sprite_passes(self):
        from PIL import Image

        design = {"palette": ["#FFFFFF", "#FF0000"], "layers": [
            {"x": 0, "y": 5, "motion": "still", "rows": ["1.......1", "1"], "erase_on_contact": 2},
            {"x": 36, "y": 5, "motion": "right", "rows": ["22"]},
        ]}
        with patch.dict(os.environ, OPENAI_API_KEY="test-key"), \
                patch("diy_gif._request_design", return_value=design):
            output = diy_gif.generate("Red sprite consumes dots in its path", 6)
        white, black = (255, 255, 255), (0, 0, 0)
        with Image.open(BytesIO(output)) as gif:
            for index, expected in ((0, [white, white, white]),
                                    (5, [black, white, white]),
                                    (15, [black, black, white]),
                                    (0, [white, white, white])):
                gif.seek(index)
                frame = gif.convert("RGB")
                self.assertEqual([frame.getpixel(point) for point in ((0, 5), (8, 5), (0, 6))], expected)

    def test_invalid_contact_identifies_the_layer_and_problem(self):
        design = {"palette": ["#FFFFFF"], "layers": [
            {"x": 0, "y": 0, "motion": "still", "rows": ["1"], "erase_on_contact": 2},
            {"x": 2, "y": 0, "motion": "blink", "rows": ["1"]},
        ]}
        with patch.dict(os.environ, OPENAI_API_KEY="test-key"), \
                patch("diy_gif._request_design", return_value=design):
            with self.assertRaisesRegex(diy_gif.GifProviderError, r"layer \(1\).*layer that moves"):
                diy_gif.generate("Clear a dot on contact", 6)

    def test_sprite_switches_poses_while_following_the_same_path(self):
        from PIL import Image

        design = {"palette": ["#FF0000"], "layers": [{
            "x": 2, "y": 4, "motion": "right", "rows": [".1", "11"],
            "alternate_rows": ["..", "11", "1."],
        }]}
        with patch.dict(os.environ, OPENAI_API_KEY="test-key"), \
                patch("diy_gif._request_design", return_value=design):
            output = diy_gif.generate("A flying sprite changes its wing pose", 6)
        red, black = (255, 0, 0), (0, 0, 0)
        with Image.open(BytesIO(output)) as gif:
            for index, anchor, high, low in ((0, 2, red, black), (3, 6, black, red), (5, 8, red, black)):
                gif.seek(index)
                frame = gif.convert("RGB")
                self.assertEqual(frame.getpixel((anchor, 5)), red)
                self.assertEqual(frame.getpixel((anchor + 1, 4)), high)
                self.assertEqual(frame.getpixel((anchor, 6)), low)

    def test_reference_sends_sample_images_in_playback_order(self):
        from PIL import Image

        source = BytesIO()
        red, green, blue = (Image.new("RGB", (240, 120), color) for color in ("red", "lime", "blue"))
        red.save(source, format="GIF", save_all=True, append_images=[green, blue], duration=[100, 400, 300])
        encoded = b64encode(source.getvalue()).decode("ascii")
        design = {"palette": ["#FF0000"], "layers": [{"x": 0, "y": 0, "motion": "blink", "rows": ["1"]}]}
        reply = {"choices": [{"message": {"content": json.dumps(design)}, "finish_reason": "stop"}]}
        with patch.dict(os.environ, OPENAI_API_KEY="test-key"), patch("diy_gif.build_opener") as build:
            open_call = build.return_value.open
            open_call.return_value = BytesIO(json.dumps(reply).encode())
            output = diy_gif.generate("Keep the colors", 6, encoded)
            content = json.loads(open_call.call_args.args[0].data)["messages"][-1]["content"]
        self.assertIn("Keep the colors", content[0]["text"])
        self.assertIn("1=#FF0000, 2=#00FF00, 3=#0000FF", content[0]["text"])
        self.assertIn("Reference frame 2 at 100 ms:\n" + "2" * 24, content[0]["text"])
        self.assertNotIn(encoded, json.dumps(content))
        samples = []
        for part in content[1:]:
            prefix, image = part["image_url"]["url"].split(",", 1)
            self.assertEqual(prefix, "data:image/png;base64")
            with Image.open(BytesIO(b64decode(image))) as frame:
                self.assertEqual(frame.size, (160, 80))
                samples.append(frame.getpixel((0, 0)))
        self.assertEqual(samples, [(255, 0, 0), (0, 255, 0), (0, 0, 255)])
        with Image.open(BytesIO(output)) as gif:
            self.assertEqual((gif.size, gif.n_frames), ((40, 12), 30))

    def test_invalid_reference_never_reaches_provider(self):
        with patch.dict(os.environ, OPENAI_API_KEY="test-key"), patch("diy_gif._request_design") as request:
            with self.assertRaisesRegex(ValueError, "readable GIF"):
                diy_gif.generate("Use this reference", 6, b64encode(b"not a GIF").decode("ascii"))
            request.assert_not_called()

    def test_invalid_request_and_missing_key_do_not_call_provider(self):
        with patch.dict(os.environ, OPENAI_API_KEY=""), patch("diy_gif._request_design") as request:
            with self.assertRaises(ValueError):
                diy_gif.generate(" ", 6)
            with self.assertRaises(ValueError):
                diy_gif.generate("Blink", 5)
            with self.assertRaisesRegex(diy_gif.GifUnavailable, "Provider settings"):
                diy_gif.generate("Blink", 6)
            request.assert_not_called()

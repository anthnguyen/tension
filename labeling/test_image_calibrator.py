#!/usr/bin/env python3
"""Integration tests for the TB2 image calibrator."""

from __future__ import annotations

import io
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from PIL import Image

import run_image_calibrator as cal
import run_labeling_app as labeler


class ImageCalibratorIntegrationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        cls.original_custom = cal.CUSTOM_IMAGE_DIR
        cls.original_cal_dir = cal.CALIBRATION_DIR
        cls.original_hq = cal.HQ_THUMB_DIR
        cls.original_labeler_hq = labeler.HQ_THUMB_DIR
        cal.CUSTOM_IMAGE_DIR = root / "custom_images"
        cal.CALIBRATION_DIR = root / "calibrations"
        cal.HQ_THUMB_DIR = root / "thumbnails_hq"
        labeler.HQ_THUMB_DIR = cal.HQ_THUMB_DIR
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), cal.Handler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.port}"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.thread.join(timeout=3)
        cal.CUSTOM_IMAGE_DIR = cls.original_custom
        cal.CALIBRATION_DIR = cls.original_cal_dir
        cal.HQ_THUMB_DIR = cls.original_hq
        labeler.HQ_THUMB_DIR = cls.original_labeler_hq
        cls.tmp.cleanup()

    def get_json(self, path: str):
        with urllib.request.urlopen(self.base + path, timeout=5) as response:
            return json.loads(response.read().decode("utf-8"))

    def post_json(self, path: str, body: dict):
        req = urllib.request.Request(
            self.base + path,
            data=json.dumps(body).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=5) as response:
            return json.loads(response.read().decode("utf-8"))

    def upload_png(self, filename: str = "hires.png") -> dict:
        image = Image.new("RGBA", (2160, 2288), (24, 30, 28, 255))
        buf = io.BytesIO()
        image.save(buf, format="PNG")
        boundary = "----tb2calibratortest"
        body = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="image"; filename="{filename}"\r\n'
            "Content-Type: image/png\r\n\r\n"
        ).encode("utf-8") + buf.getvalue() + f"\r\n--{boundary}--\r\n".encode("utf-8")
        req = urllib.request.Request(
            self.base + "/api/upload",
            data=body,
            method="POST",
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        )
        with urllib.request.urlopen(req, timeout=5) as response:
            return json.loads(response.read().decode("utf-8"))

    def test_page_and_layer_load(self) -> None:
        with urllib.request.urlopen(self.base + "/", timeout=5) as response:
            html = response.read().decode("utf-8")
        self.assertIn("TB2 Image Calibrator", html)
        self.assertIn("zoomInput", html)
        self.assertIn("refTopInput", html)
        self.assertIn("refOpacityInput", html)
        self.assertIn("autoFitBtn", html)
        self.assertIn("referenceStatus", html)
        self.assertIn("overlayStatus", html)
        self.assertIn('/reference/product_sizes_layouts_sets/21-2.png', html)

        options = self.get_json("/api/options")
        self.assertEqual(len([o for o in options if o["layout_id"] in (10, 11)]), 4)

        layer = self.get_json("/api/layer?layout=10&set=12")
        self.assertEqual(layer["layout"], "Mirror")
        self.assertEqual(layer["set"], "Wood")
        self.assertEqual(len(layer["points"]), 242)
        self.assertIn("px", layer["points"][0])

        with urllib.request.urlopen(self.base + layer["reference_url"], timeout=5) as response:
            content_type = response.headers.get("Content-Type", "")
            payload = response.read()
        self.assertIn("image/png", content_type)
        self.assertTrue(payload.startswith(b"\x89PNG\r\n\x1a\n"))

    def test_upload_save_and_generate_hq_thumbnails(self) -> None:
        upload = self.upload_png()
        self.assertEqual(upload["filename"], "hires.png")
        self.assertEqual(upload["width"], 2160)
        self.assertEqual(upload["height"], 2288)
        with urllib.request.urlopen(self.base + upload["url"], timeout=5) as response:
            content_type = response.headers.get("Content-Type", "")
            payload = response.read()
        self.assertIn("image/png", content_type)
        self.assertTrue(payload.startswith(b"\x89PNG\r\n\x1a\n"))

        saved = self.post_json(
            "/api/calibration",
            {
                "layout_id": 10,
                "set_id": 12,
                "custom_image": "hires.png",
                "tx": 0,
                "ty": 0,
                "scale_x": 0.5,
                "scale_y": 0.5,
                "opacity": 0.7,
                "crop_size": 120,
            },
        )
        self.assertEqual(saved["custom_image"], "hires.png")
        self.assertEqual(saved["scale_x"], 0.5)

        result = self.post_json(
            "/api/generate-thumbnails", {"layout_id": 10, "set_id": 12}
        )
        self.assertEqual(result["generated"], 242)
        thumbs = list((cal.HQ_THUMB_DIR / "mirror" / "wood").glob("*.png"))
        self.assertEqual(len(thumbs), 242)

    def test_generate_requires_calibration(self) -> None:
        req = urllib.request.Request(
            self.base + "/api/generate-thumbnails",
            data=json.dumps({"layout_id": 11, "set_id": 13}).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(req, timeout=5)
        self.assertEqual(ctx.exception.code, 400)


if __name__ == "__main__":
    unittest.main(verbosity=2)

#!/usr/bin/env python3
"""Integration tests for the TB2 image calibrator."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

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

    def get_bytes(self, path: str):
        with urllib.request.urlopen(self.base + path, timeout=5) as response:
            return response.headers, response.read()

    def post_json(self, path: str, body: dict):
        req = urllib.request.Request(
            self.base + path,
            data=json.dumps(body).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=5) as response:
            return json.loads(response.read().decode("utf-8"))

    def upload_image(
        self,
        filename: str = "hires.png",
        *,
        size: tuple[int, int] = (2160, 2288),
        fmt: str = "PNG",
        color: tuple[int, int, int, int] = (24, 30, 28, 255),
    ) -> dict:
        image = Image.new("RGBA", size, color)
        buf = io.BytesIO()
        image.save(buf, format=fmt)
        return self.upload_bytes(filename, buf.getvalue(), f"image/{fmt.lower()}")

    def upload_bytes(
        self, filename: str, payload: bytes, content_type: str = "application/octet-stream"
    ) -> dict:
        boundary = "----tb2calibratortest"
        body = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="image"; filename="{filename}"\r\n'
            f"Content-Type: {content_type}\r\n\r\n"
        ).encode("utf-8") + payload + f"\r\n--{boundary}--\r\n".encode("utf-8")
        req = urllib.request.Request(
            self.base + "/api/upload",
            data=body,
            method="POST",
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        )
        with urllib.request.urlopen(req, timeout=5) as response:
            return json.loads(response.read().decode("utf-8"))

    def assert_http_error(self, path_or_request, code: int) -> str:
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            if isinstance(path_or_request, str):
                urllib.request.urlopen(self.base + path_or_request, timeout=5)
            else:
                urllib.request.urlopen(path_or_request, timeout=5)
        self.assertEqual(ctx.exception.code, code)
        return ctx.exception.read().decode("utf-8", errors="replace")

    def test_page_and_layer_load(self) -> None:
        headers, body = self.get_bytes("/")
        html = body.decode("utf-8")
        self.assertIn("no-store", headers.get("Cache-Control", ""))
        self.assertIn("TB2 Image Calibrator", html)
        self.assertIn("zoomInput", html)
        self.assertIn("refTopInput", html)
        self.assertIn("refOpacityInput", html)
        self.assertIn("txSlider", html)
        self.assertIn("tySlider", html)
        self.assertIn('min="-2000"', html)
        self.assertIn('max="2000"', html)
        self.assertIn("uniformScaleInput", html)
        self.assertIn("lockScaleInput", html)
        self.assertIn("Preserve X/Y scale ratio", html)
        self.assertIn("scale-grid", html)
        self.assertIn('data-scale="0.999"', html)
        self.assertIn('data-scale="1.001"', html)
        self.assertIn("autoFitBtn", html)
        self.assertIn("Save Current Layer Calibration", html)
        self.assertIn("Generate Current Layer HQ Thumbnails", html)
        self.assertIn("referenceStatus", html)
        self.assertIn("overlayStatus", html)
        self.assertIn("activeLayerStatus", html)
        self.assertIn("savedCalibrationSelect", html)
        self.assertIn("loadCalibrationBtn", html)
        self.assertIn("applyMaterialsBtn", html)
        self.assertIn("applyWoodInput", html)
        self.assertIn("applyPlasticInput", html)
        self.assertIn("showDotsInput", html)
        self.assertIn("checkerInput", html)
        self.assertIn("stageSizer", html)
        self.assertIn('/reference/product_sizes_layouts_sets/21-2.png', html)
        self.assertIn("scaleRatioStatus", html)
        self.assertIn("Auto Fit No Stretch", html)
        self.assertIn("stretchFitBtn", html)
        self.assertIn("Stretch Fit to Reference", html)
        self.assertIn("/static/calibrator.js?v=20260503i", html)

        options = self.get_json("/api/options")
        self.assertEqual(len([o for o in options if o["layout_id"] in (10, 11)]), 4)
        self.assertTrue(all(o["image_exists"] for o in options))

        layer = self.get_json("/api/layer?layout=10&set=12")
        self.assertEqual(layer["layout"], "Mirror")
        self.assertEqual(layer["set"], "Wood")
        self.assertEqual(len(layer["points"]), 242)
        self.assertEqual(layer["reference_size"], {"width": 1080, "height": 1144})
        self.assertIn("px", layer["points"][0])
        self.assertTrue(all(0 <= p["px"] <= 1080 for p in layer["points"]))
        self.assertTrue(all(0 <= p["py"] <= 1144 for p in layer["points"]))

        headers, payload = self.get_bytes(layer["reference_url"])
        self.assertIn("image/png", headers.get("Content-Type", ""))
        self.assertIn("no-store", headers.get("Cache-Control", ""))
        self.assertTrue(payload.startswith(b"\x89PNG\r\n\x1a\n"))

    def test_all_layout_material_layers_have_distinct_references_and_points(self) -> None:
        layers = {}
        for layout_id in (10, 11):
            for set_id in (12, 13):
                layer = self.get_json(f"/api/layer?layout={layout_id}&set={set_id}")
                key = (layout_id, set_id)
                layers[key] = layer
                self.assertEqual(layer["reference_size"], {"width": 1080, "height": 1144})
                expected_count = 242 if set_id == 12 else 256
                self.assertEqual(len(layer["points"]), expected_count)
                headers, payload = self.get_bytes(layer["reference_url"])
                self.assertIn("image/png", headers.get("Content-Type", ""))
                self.assertTrue(payload.startswith(b"\x89PNG\r\n\x1a\n"))

        self.assertEqual(
            {layer["reference_url"] for layer in layers.values()},
            {
                "/reference/product_sizes_layouts_sets/21-2.png",
                "/reference/product_sizes_layouts_sets/22-2.png",
                "/reference/product_sizes_layouts_sets/12x12-tb2-wood.png",
                "/reference/product_sizes_layouts_sets/12x12-tb2-plastic.png",
            },
        )
        first_ids = {key: value["points"][0]["placement_id"] for key, value in layers.items()}
        self.assertEqual(len(set(first_ids.values())), 4)

    def test_frontend_handles_saved_calibrations_and_crop_warnings(self) -> None:
        headers, body = self.get_bytes("/static/calibrator.js?v=test")
        source = body.decode("utf-8")
        self.assertIn("no-store", headers.get("Cache-Control", ""))
        self.assertIn("if (pendingAutoFit)", source)
        self.assertIn("out_of_bounds", source)
        self.assertIn("Upload failed", source)
        self.assertIn("Save failed", source)
        self.assertIn("Thumbnail generation failed", source)
        self.assertIn("layerRequestId", source)
        self.assertIn("cacheBust(layer.reference_url)", source)
        self.assertIn("addEventListener(\"input\", loadLayer)", source)
        self.assertIn("Active layer:", source)
        self.assertIn("--stage-zoom", source)
        self.assertNotIn("style.zoom", source)
        self.assertIn("setUniformScale", source)
        self.assertIn("changeScaleBy", source)
        self.assertIn("lockScaleInput", source)
        self.assertIn("setOffset", source)
        self.assertIn("txSlider", source)
        self.assertIn("tySlider", source)
        self.assertIn("keepSliderRangeIncludes", source)
        self.assertIn("handleArrowNudge", source)
        self.assertIn("document.addEventListener(\"keydown\", handleArrowNudge)", source)
        self.assertIn("ArrowLeft", source)
        self.assertIn("ArrowRight", source)
        self.assertIn("ArrowUp", source)
        self.assertIn("ArrowDown", source)
        self.assertIn("event.shiftKey", source)
        self.assertIn("event.altKey", source)
        self.assertIn("lockedScaleRatio", source)
        self.assertIn("updateLockedScaleRatioFromXY", source)
        self.assertIn("setLockedScaleFromAxis", source)
        self.assertIn("scale * lockedScaleRatio", source)
        self.assertIn("updateScaleRatioStatus", source)
        self.assertIn("scale-warning", source)
        self.assertIn("stretch = false", source)
        self.assertIn("stretchFitBtn", source)
        self.assertIn("No-stretch auto-fit", source)
        self.assertIn("Stretch-fit applied", source)
        self.assertIn("refreshCalibrations", source)
        self.assertIn("loadSavedCalibration", source)
        self.assertIn("applyCurrentCalibrationToMaterials", source)
        self.assertIn("updateActionLabels", source)
        self.assertIn("This applies to ${saved.set} holds only", source)
        self.assertIn("Generated ${result.generated} HQ thumbnails for", source)
        self.assertIn("/api/calibrations", source)
        self.assertIn("/api/calibration/apply-to-materials", source)

    def test_upload_save_and_generate_hq_thumbnails(self) -> None:
        upload = self.upload_image("hires.png")
        self.assertTrue(upload["filename"].startswith("hires"))
        self.assertEqual(upload["width"], 2160)
        self.assertEqual(upload["height"], 2288)
        headers, payload = self.get_bytes(upload["url"])
        self.assertIn("image/png", headers.get("Content-Type", ""))
        self.assertTrue(payload.startswith(b"\x89PNG\r\n\x1a\n"))

        saved = self.post_json(
            "/api/calibration",
            {
                "layout_id": 10,
                "set_id": 12,
                "custom_image": upload["filename"],
                "tx": 0,
                "ty": 0,
                "scale_x": 0.5,
                "scale_y": 0.5,
                "opacity": 0.7,
                "crop_size": 120,
            },
        )
        self.assertEqual(saved["custom_image"], upload["filename"])
        self.assertEqual(saved["scale_x"], 0.5)
        self.assertEqual(saved["filename"], "10_12.json")
        self.assertTrue(saved["path"].endswith("calibrations/10_12.json"))

        result = self.post_json(
            "/api/generate-thumbnails", {"layout_id": 10, "set_id": 12}
        )
        self.assertEqual(result["generated"], 242)
        self.assertEqual(result["out_of_bounds"], 0)
        self.assertEqual(result["layout"], "Mirror")
        self.assertEqual(result["set"], "Wood")
        self.assertEqual(result["hold_scope"], "all Mirror / Wood placements")
        self.assertTrue(result["calibration_file"].endswith("calibrations/10_12.json"))
        thumbs = list((cal.HQ_THUMB_DIR / "mirror" / "wood").glob("*.png"))
        self.assertEqual(len(thumbs), 242)
        with Image.open(thumbs[0]) as thumb:
            self.assertEqual(thumb.size, (120, 120))

    def test_list_and_apply_calibration_to_multiple_materials(self) -> None:
        upload = self.upload_image("both-materials.png")
        saved = self.post_json(
            "/api/calibration/apply-to-materials",
            {
                "layout_id": 10,
                "set_id": 12,
                "target_set_ids": [12, 13],
                "custom_image": upload["filename"],
                "tx": 12,
                "ty": -7,
                "scale_x": 0.25,
                "scale_y": 0.25,
                "opacity": 0.6,
                "crop_size": 140,
            },
        )
        self.assertEqual([row["set"] for row in saved["saved"]], ["Wood", "Plastic"])
        self.assertTrue(saved["saved"][0]["path"].endswith("calibrations/10_12.json"))
        self.assertTrue(saved["saved"][1]["path"].endswith("calibrations/10_13.json"))
        calibrations = self.get_json("/api/calibrations")
        keys = {row["key"] for row in calibrations}
        self.assertIn("10_12", keys)
        self.assertIn("10_13", keys)

        mirror_plastic = self.get_json("/api/layer?layout=10&set=13")
        self.assertEqual(mirror_plastic["calibration"]["custom_image"], upload["filename"])
        self.assertEqual(mirror_plastic["calibration"]["tx"], 12)
        self.assertEqual(mirror_plastic["calibration"]["ty"], -7)

    def test_upload_rejects_non_image_and_sanitizes_names(self) -> None:
        body = b"this is not an image"
        boundary = "----tb2calibratortest"
        multipart = (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="image"; filename="../../bad.txt"\r\n'
            "Content-Type: text/plain\r\n\r\n"
        ).encode("utf-8") + body + f"\r\n--{boundary}--\r\n".encode("utf-8")
        req = urllib.request.Request(
            self.base + "/api/upload",
            data=multipart,
            method="POST",
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        )
        message = self.assert_http_error(req, 400)
        self.assertIn("error", message)
        self.assertFalse((cal.CUSTOM_IMAGE_DIR / "bad.txt").exists())

        upload = self.upload_image("../../safe name.webp", fmt="WEBP")
        self.assertEqual(upload["filename"], "safe_name.webp")
        self.assertEqual(upload["width"], 2160)
        self.assertEqual(upload["height"], 2288)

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

    def test_rejects_path_traversal_for_served_assets(self) -> None:
        message = self.assert_http_error("/reference/../../data/tb2.db", 400)
        self.assertIn("Invalid path", message)
        message = self.assert_http_error("/custom/../../data/tb2.db", 400)
        self.assertIn("Invalid path", message)
        message = self.assert_http_error("/static/../../data/tb2.db", 400)
        self.assertIn("Invalid path", message)

    def test_calibration_validation(self) -> None:
        upload = self.upload_image("validation.png")
        invalid_cases = [
            {"scale_x": 0, "scale_y": 1, "opacity": 0.5, "crop_size": 120},
            {"scale_x": 1, "scale_y": -1, "opacity": 0.5, "crop_size": 120},
            {"scale_x": 1, "scale_y": 1, "opacity": 1.5, "crop_size": 120},
            {"scale_x": 1, "scale_y": 1, "opacity": 0.5, "crop_size": 10},
            {"scale_x": 1, "scale_y": 1, "opacity": 0.5, "crop_size": 5000},
        ]
        for case in invalid_cases:
            payload = {
                "layout_id": 10,
                "set_id": 13,
                "custom_image": upload["filename"],
                "tx": 0,
                "ty": 0,
                **case,
            }
            req = urllib.request.Request(
                self.base + "/api/calibration",
                data=json.dumps(payload).encode("utf-8"),
                method="POST",
                headers={"Content-Type": "application/json"},
            )
            self.assert_http_error(req, 400)

    def test_out_of_bounds_crops_are_reported(self) -> None:
        upload = self.upload_image("small.png", size=(120, 120))
        self.post_json(
            "/api/calibration",
            {
                "layout_id": 11,
                "set_id": 12,
                "custom_image": upload["filename"],
                "tx": 0,
                "ty": 0,
                "scale_x": 1,
                "scale_y": 1,
                "opacity": 0.5,
                "crop_size": 120,
            },
        )
        result = self.post_json(
            "/api/generate-thumbnails", {"layout_id": 11, "set_id": 12}
        )
        self.assertEqual(result["generated"], 242)
        self.assertGreater(result["out_of_bounds"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)

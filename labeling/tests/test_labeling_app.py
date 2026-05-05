#!/usr/bin/env python3
"""Integration tests for the TB2 labeling app.

Run:
    python3 labeling/tests/test_labeling_app.py
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

import run_labeling_app as app


class LabelingAppIntegrationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        cls.original_label_db = app.LABEL_DB
        cls.original_thumb_dir = app.THUMB_DIR
        cls.original_hq_thumb_dir = app.HQ_THUMB_DIR
        app.LABEL_DB = root / "tb2_labels_test.db"
        app.THUMB_DIR = root / "thumbnails"
        app.HQ_THUMB_DIR = root / "thumbnails_hq"
        app.init_label_db()
        app.crop_thumbnails(force=True, size=96)
        hq_dir = app.HQ_THUMB_DIR / "mirror" / "wood"
        hq_dir.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(
            app.THUMB_DIR / "mirror" / "wood" / "401.png",
            hq_dir / "401.png",
        )
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.port}"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.thread.join(timeout=3)
        app.LABEL_DB = cls.original_label_db
        app.THUMB_DIR = cls.original_thumb_dir
        app.HQ_THUMB_DIR = cls.original_hq_thumb_dir
        cls.tmp.cleanup()

    def request(self, path: str, method: str = "GET", body: dict | None = None):
        data = None if body is None else json.dumps(body).encode("utf-8")
        req = urllib.request.Request(
            self.base + path,
            data=data,
            method=method,
            headers={"Content-Type": "application/json"},
        )
        for _ in range(20):
            try:
                with urllib.request.urlopen(req, timeout=5) as response:
                    return json.loads(response.read().decode("utf-8"))
            except urllib.error.URLError:
                time.sleep(0.1)
        self.fail(f"request failed: {method} {path}")

    def test_meta_and_placement_list(self) -> None:
        meta = self.request("/api/meta")
        self.assertEqual(meta["counts"]["placements"], 996)
        self.assertGreaterEqual(meta["counts"]["thumbnails"], 900)
        self.assertEqual(meta["counts"]["hq_thumbnails"], 1)

        placements = self.request("/api/placements?layout=10&set=12&limit=5")
        self.assertEqual(len(placements), 5)
        self.assertEqual(placements[0]["layout"], "Mirror")
        self.assertEqual(placements[0]["set"], "Wood")
        self.assertIn("thumbnail", placements[0])
        self.assertEqual(placements[0]["thumbnail_source"], "hq")
        self.assertTrue(placements[0]["thumbnail"].startswith("/thumbnails_hq/"))
        self.assertTrue(placements[0]["thumbnail_path"].endswith("thumbnails_hq/mirror/wood/401.png"))

        plastic = self.request("/api/placements?layout=10&set=13&limit=1")[0]
        self.assertEqual(plastic["thumbnail_source"], "boardlib")
        self.assertTrue(plastic["thumbnail"].startswith("/thumbnails/"))

    def test_save_label_and_generate_resolved(self) -> None:
        placement = self.request("/api/placements?layout=10&set=12&limit=1")[0]
        placement_id = placement["placement_id"]
        payload = {
            "hold_type": "crimp",
            "difficulty": "intermediate",
            "notes": "integration test placement",
            "pull_vectors": [
                {"angle": 270, "magnitude": 1.0, "cone_half_width": 30}
            ],
        }
        saved = self.request(
            f"/api/placements/{placement_id}/label", method="POST", body=payload
        )
        self.assertEqual(saved["label"]["hold_type"], "crimp")
        self.assertEqual(saved["label"]["difficulty"], "intermediate")

        fetched = self.request(f"/api/placements/{placement_id}")
        vectors = json.loads(fetched["label"]["pull_vectors"])
        self.assertEqual(vectors[0]["angle"], 270)

        result = self.request("/api/generate-resolved", method="POST", body={})
        self.assertGreaterEqual(result["resolved"], 1)

        with app.labels_db() as con:
            row = con.execute(
                "SELECT pull_vectors FROM placement_resolved WHERE placement_id = ?",
                (placement_id,),
            ).fetchone()
        self.assertIsNotNone(row)
        world = json.loads(row["pull_vectors"])
        self.assertEqual(world[0]["angle"], 270)

    def test_rejects_bad_vector_payload(self) -> None:
        placement = self.request("/api/placements?layout=11&set=13&limit=1")[0]
        payload = {
            "hold_type": "sloper",
            "difficulty": "hard",
            "pull_vectors": [
                {"angle": 0, "magnitude": 2.0, "cone_half_width": 30}
            ],
        }
        req = urllib.request.Request(
            self.base + f"/api/placements/{placement['placement_id']}/label",
            data=json.dumps(payload).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(req, timeout=5)
        self.assertEqual(ctx.exception.code, 400)

    def test_mirror_fill(self) -> None:
        # Label a left-half placement then mirror-fill its twin
        placements = self.request("/api/placements?layout=10&set=12&side=left&limit=5")
        placement = next(p for p in placements if p["x"] < 0)
        pid = placement["placement_id"]
        self.request(f"/api/placements/{pid}/label", method="POST", body={
            "hold_type": "pinch",
            "difficulty": "advanced",
            "notes": "",
            "pull_vectors": [{"angle": 225, "magnitude": 1.0, "cone_half_width": 30}],
        })
        result = self.request("/api/mirror-fill", method="POST", body={})
        self.assertGreaterEqual(result["filled"], 1)

    def test_static_page_loads(self) -> None:
        with urllib.request.urlopen(self.base + "/", timeout=5) as response:
            html = response.read().decode("utf-8")
        self.assertIn("TB2 Hold Labeler", html)
        self.assertIn("refreshImagesBtn", html)
        self.assertIn("vectorOverlay", html)
        self.assertIn("holdCenterDot", html)
        self.assertIn("vectorArrows", html)
        self.assertIn("vectorOverlayStatus", html)
        self.assertIn("shortcutPanel", html)
        self.assertIn("nextUnlabeledBtn", html)
        self.assertIn("copyPreviousBtn", html)
        self.assertIn("holdTypeInput", html)
        self.assertIn("difficultyInput", html)
        self.assertIn("/static/app.js?v=20260503d", html)

        with urllib.request.urlopen(self.base + "/static/app.js?v=20260503d", timeout=5) as response:
            js = response.read().decode("utf-8")
        self.assertIn("function angleFromPoint", js)
        self.assertIn("function setFirstVectorAngle", js)
        self.assertIn("pointerdown", js)
        self.assertIn("function handleShortcut", js)
        self.assertIn("function selectNextUnlabeled", js)
        self.assertIn("function copyPreviousLabel", js)
        self.assertIn("function addOppositeVector", js)
        self.assertIn("HOLD_TYPE_KEYS", js)

    def test_vector_angle_math_matches_labeling_convention(self) -> None:
        script = """
          const fs = require("fs");
          global.window = { addEventListener() {} };
          global.document = {
            getElementById() { return null; },
            querySelectorAll() { return []; },
            querySelector() { return null; },
          };
          eval(fs.readFileSync("labeling/app/static/app.js", "utf8"));
          const checks = [
            ["right", Math.round(angleFromPoint(84, 50)), 0],
            ["up", Math.round(angleFromPoint(50, 16)), 90],
            ["left", Math.round(angleFromPoint(16, 50)), 180],
            ["down", Math.round(angleFromPoint(50, 84)), 270],
          ];
          const bad = checks.filter(([, actual, expected]) => actual !== expected);
          if (bad.length) {
            throw new Error(JSON.stringify(bad));
          }
          const down = pointFromAngle(270);
          if (!(down.y > 50 && Math.abs(down.x - 50) < 0.001)) {
            throw new Error(`down point was ${JSON.stringify(down)}`);
          }
        """
        subprocess.run(["node", "-e", script], cwd=Path(__file__).resolve().parents[2], check=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)

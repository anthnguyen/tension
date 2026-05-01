#!/usr/bin/env python3
"""Integration tests for the TB2 labeling app.

Run:
    python3 labeling/test_labeling_app.py
"""

from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import run_labeling_app as app


class LabelingAppIntegrationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        cls.original_label_db = app.LABEL_DB
        cls.original_thumb_dir = app.THUMB_DIR
        app.LABEL_DB = root / "tb2_labels_test.db"
        app.THUMB_DIR = root / "thumbnails"
        app.init_label_db()
        app.crop_thumbnails(force=True, size=96)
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

        placements = self.request("/api/placements?layout=10&set=12&limit=5")
        self.assertEqual(len(placements), 5)
        self.assertEqual(placements[0]["layout"], "Mirror")
        self.assertEqual(placements[0]["set"], "Wood")
        self.assertIn("thumbnail", placements[0])

    def test_save_label_and_generate_resolved(self) -> None:
        placement = self.request("/api/placements?layout=10&set=12&limit=1")[0]
        placement_id = placement["placement_id"]
        payload = {
            "sku": "TEST76S",
            "shape": "crimp",
            "material": "wood",
            "difficulty_band": "intermediate",
            "orientation_degrees": 90,
            "notes": "integration test placement",
            "sku_notes": "integration test sku",
            "pull_vectors_local": [
                {
                    "angle": 270,
                    "magnitude": 1.0,
                    "cone_half_width": 30,
                    "difficulty": 2.0,
                }
            ],
        }
        saved = self.request(
            f"/api/placements/{placement_id}/label", method="POST", body=payload
        )
        self.assertEqual(saved["label"]["sku"], "TEST76S")
        self.assertEqual(saved["sku"]["shape"], "crimp")

        fetched = self.request(f"/api/placements/{placement_id}")
        self.assertEqual(fetched["label"]["orientation_degrees"], 90)

        result = self.request("/api/generate-resolved", method="POST", body={})
        self.assertGreaterEqual(result["resolved"], 1)

        with app.labels_db() as con:
            row = con.execute(
                "SELECT pull_vectors_world FROM placement_resolved WHERE placement_id = ?",
                (placement_id,),
            ).fetchone()
        self.assertIsNotNone(row)
        world = json.loads(row["pull_vectors_world"])
        self.assertEqual(world[0]["angle"], 0)

    def test_rejects_bad_vector_payload(self) -> None:
        placement = self.request("/api/placements?layout=11&set=13&limit=1")[0]
        payload = {
            "sku": "BADSKU",
            "shape": "sloper",
            "material": "plastic",
            "difficulty_band": "hard",
            "orientation_degrees": 0,
            "pull_vectors_local": [
                {
                    "angle": 0,
                    "magnitude": 2.0,
                    "cone_half_width": 30,
                    "difficulty": 3,
                }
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

    def test_static_page_loads(self) -> None:
        with urllib.request.urlopen(self.base + "/", timeout=5) as response:
            html = response.read().decode("utf-8")
        self.assertIn("TB2 Hold Labeler", html)


if __name__ == "__main__":
    unittest.main(verbosity=2)

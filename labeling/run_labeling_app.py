#!/usr/bin/env python3
"""Local TB2 hold-labeling web app.

Run from the repo root:
    python3 labeling/run_labeling_app.py

The app creates/updates data/tb2_labels.db and serves a small browser UI for
labeling TB2 placements with SKU, shape, orientation, pull vectors, and
difficulty metadata.
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import sqlite3
import sys
import threading
import time
import webbrowser
from contextlib import contextmanager
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

try:
    from PIL import Image
except ImportError:  # pragma: no cover - handled at runtime for the user
    Image = None


ROOT = Path(__file__).resolve().parents[1]
AURORA_DB = ROOT / "data" / "tb2.db"
LABEL_DB = ROOT / "data" / "tb2_labels.db"
STATIC_DIR = ROOT / "labeling" / "static"
IMAGE_DIR = ROOT / "labeling" / "images"
THUMB_DIR = ROOT / "labeling" / "thumbnails"
HQ_THUMB_DIR = ROOT / "labeling" / "thumbnails_hq"

TB2_PRODUCT_ID = 5
SIZE_12X12 = 6
LAYOUTS = {10: "Mirror", 11: "Spray"}
SETS = {12: "Wood", 13: "Plastic"}
SHAPES = ["", "crimp", "sloper", "pinch", "jug", "pocket"]
DIFFICULTY_BANDS = ["", "easy", "intermediate", "advanced", "hard"]


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def aurora_conn() -> sqlite3.Connection:
    if not AURORA_DB.exists():
        raise FileNotFoundError(f"Missing Aurora DB: {AURORA_DB}")
    con = sqlite3.connect(AURORA_DB)
    con.row_factory = sqlite3.Row
    return con


def display_path(path: Path) -> str:
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


def label_conn() -> sqlite3.Connection:
    LABEL_DB.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(LABEL_DB)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


@contextmanager
def aurora_db():
    con = aurora_conn()
    try:
        yield con
    finally:
        con.close()


@contextmanager
def labels_db():
    con = label_conn()
    try:
        yield con
        con.commit()
    finally:
        con.close()


def init_label_db() -> None:
    with labels_db() as con:
        con.executescript(
            """
            CREATE TABLE IF NOT EXISTS sku_catalog (
                sku TEXT PRIMARY KEY,
                shape TEXT,
                material TEXT,
                difficulty_band TEXT,
                pull_vectors_local TEXT NOT NULL DEFAULT '[]',
                notes TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS placement_orientation (
                placement_id INTEGER PRIMARY KEY,
                sku TEXT,
                orientation_degrees REAL,
                notes TEXT NOT NULL DEFAULT '',
                is_mirror_filled INTEGER NOT NULL DEFAULT 0,
                labeled_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (sku) REFERENCES sku_catalog(sku)
                    ON UPDATE CASCADE ON DELETE SET NULL
            );

            CREATE TABLE IF NOT EXISTS placement_resolved (
                placement_id INTEGER PRIMARY KEY,
                layout_id INTEGER NOT NULL,
                set_id INTEGER NOT NULL,
                hole_id INTEGER NOT NULL,
                x INTEGER NOT NULL,
                y INTEGER NOT NULL,
                sku TEXT,
                shape TEXT,
                material TEXT,
                difficulty_band TEXT,
                orientation_degrees REAL,
                pull_vectors_world TEXT NOT NULL DEFAULT '[]',
                source_updated_at TEXT NOT NULL
            );
            """
        )


def validate_vectors(raw: str | list[dict[str, Any]] | None) -> str:
    if raw in (None, ""):
        return "[]"
    value = json.loads(raw) if isinstance(raw, str) else raw
    if not isinstance(value, list):
        raise ValueError("pull_vectors_local must be a JSON list")
    cleaned = []
    for idx, item in enumerate(value):
        if not isinstance(item, dict):
            raise ValueError(f"vector {idx + 1} must be an object")
        vector = {
            "angle": float(item.get("angle", 0)) % 360,
            "magnitude": float(item.get("magnitude", 1)),
            "cone_half_width": float(item.get("cone_half_width", 30)),
            "difficulty": float(item.get("difficulty", 2)),
        }
        if not 0 <= vector["magnitude"] <= 1:
            raise ValueError("magnitude must be in [0, 1]")
        if not 0 <= vector["cone_half_width"] <= 180:
            raise ValueError("cone_half_width must be in [0, 180]")
        if not 1 <= vector["difficulty"] <= 4:
            raise ValueError("difficulty must be in [1, 4]")
        cleaned.append(vector)
    return json.dumps(cleaned, separators=(",", ":"))


def rotate_vectors(raw: str, orientation: float | None) -> str:
    vectors = json.loads(raw or "[]")
    if orientation is None:
        return json.dumps(vectors, separators=(",", ":"))
    out = []
    for vector in vectors:
        new_vector = dict(vector)
        new_vector["angle"] = (float(vector.get("angle", 0)) + orientation) % 360
        out.append(new_vector)
    return json.dumps(out, separators=(",", ":"))


def get_image_path(image_filename: str) -> Path:
    stem = image_filename[:-4] if image_filename.endswith(".png") else image_filename
    return IMAGE_DIR / f"{stem}.png"


def placement_rows() -> list[sqlite3.Row]:
    con = aurora_conn()
    try:
        return list(
            con.execute(
                """
                SELECT p.id AS placement_id, p.layout_id, l.name AS layout_name,
                       p.set_id, s.name AS set_name, p.default_placement_role_id,
                       pr.name AS default_role, h.id AS hole_id, h.x, h.y,
                       h.name AS hole_name, h.mirrored_hole_id,
                       psls.image_filename, ps.edge_left, ps.edge_right,
                       ps.edge_bottom, ps.edge_top
                FROM placements p
                JOIN layouts l ON l.id = p.layout_id
                JOIN sets s ON s.id = p.set_id
                JOIN holes h ON h.id = p.hole_id
                JOIN product_sizes_layouts_sets psls
                  ON psls.product_size_id = ?
                 AND psls.layout_id = p.layout_id
                 AND psls.set_id = p.set_id
                JOIN product_sizes ps ON ps.id = psls.product_size_id
                LEFT JOIN placement_roles pr
                  ON pr.id = p.default_placement_role_id
                WHERE p.layout_id IN (10, 11)
                  AND p.set_id IN (12, 13)
                ORDER BY p.layout_id, p.set_id, h.y DESC, h.x
                """,
                (SIZE_12X12,),
            )
        )
    finally:
        con.close()


def crop_thumbnails(force: bool = False, size: int = 124) -> dict[str, Any]:
    if Image is None:
        raise RuntimeError("Pillow is required for thumbnail cropping")
    THUMB_DIR.mkdir(parents=True, exist_ok=True)
    made = 0
    skipped = 0
    missing_images: set[str] = set()
    image_cache: dict[Path, tuple[Image.Image, tuple[int, int, int, int]]] = {}

    for row in placement_rows():
        layout_name = LAYOUTS[row["layout_id"]].lower()
        set_name = SETS[row["set_id"]].lower()
        out_dir = THUMB_DIR / layout_name / set_name
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / f"{row['placement_id']}.png"
        if out_path.exists() and not force:
            skipped += 1
            continue

        img_path = get_image_path(row["image_filename"])
        if not img_path.exists():
            missing_images.add(str(img_path.relative_to(ROOT)))
            continue
        if img_path not in image_cache:
            image = Image.open(img_path).convert("RGBA")
            bbox = image.getbbox() or (0, 0, image.width, image.height)
            image_cache[img_path] = (image, bbox)
        image, bbox = image_cache[img_path]
        left, top, right, bottom = bbox
        px = left + (row["x"] - row["edge_left"]) / (
            row["edge_right"] - row["edge_left"]
        ) * (right - left)
        py = bottom - (row["y"] - row["edge_bottom"]) / (
            row["edge_top"] - row["edge_bottom"]
        ) * (bottom - top)
        half = size / 2
        crop = image.crop(
            (
                int(round(px - half)),
                int(round(py - half)),
                int(round(px + half)),
                int(round(py + half)),
            )
        )
        crop.save(out_path)
        made += 1

    return {
        "created": made,
        "skipped": skipped,
        "missing_images": sorted(missing_images),
        "thumbnail_dir": display_path(THUMB_DIR),
    }


def get_counts() -> dict[str, Any]:
    with aurora_db() as a, labels_db() as l:
        total = a.execute(
            """
            SELECT COUNT(*) FROM placements
            WHERE layout_id IN (10,11) AND set_id IN (12,13)
            """
        ).fetchone()[0]
        labeled = l.execute("SELECT COUNT(*) FROM placement_orientation").fetchone()[0]
        skus = l.execute("SELECT COUNT(*) FROM sku_catalog").fetchone()[0]
        resolved = l.execute("SELECT COUNT(*) FROM placement_resolved").fetchone()[0]
    thumbs = len(list(THUMB_DIR.rglob("*.png"))) if THUMB_DIR.exists() else 0
    hq_thumbs = len(list(HQ_THUMB_DIR.rglob("*.png"))) if HQ_THUMB_DIR.exists() else 0
    return {
        "placements": total,
        "labeled": labeled,
        "unlabeled": total - labeled,
        "skus": skus,
        "resolved": resolved,
        "thumbnails": thumbs,
        "hq_thumbnails": hq_thumbs,
    }


def thumbnail_url(layout_id: int, set_id: int, placement_id: int) -> str:
    layout_name = LAYOUTS[layout_id].lower()
    set_name = SETS[set_id].lower()
    hq = HQ_THUMB_DIR / layout_name / set_name / f"{placement_id}.png"
    if hq.exists():
        return f"/thumbnails_hq/{layout_name}/{set_name}/{placement_id}.png"
    return f"/thumbnails/{layout_name}/{set_name}/{placement_id}.png"


def list_placements(params: dict[str, list[str]]) -> list[dict[str, Any]]:
    layout = int(params.get("layout", ["10"])[0] or 10)
    set_id = int(params.get("set", ["12"])[0] or 12)
    status = params.get("status", ["all"])[0]
    side = params.get("side", ["all"])[0]
    q = (params.get("q", [""])[0] or "").strip().lower()
    limit = min(int(params.get("limit", ["120"])[0] or 120), 500)
    offset = int(params.get("offset", ["0"])[0] or 0)

    with aurora_db() as a, labels_db() as l:
        rows = a.execute(
            """
            SELECT p.id AS placement_id, p.layout_id, p.set_id, h.x, h.y,
                   h.id AS hole_id, h.name AS hole_name, h.mirrored_hole_id,
                   pr.name AS default_role
            FROM placements p
            JOIN holes h ON h.id = p.hole_id
            LEFT JOIN placement_roles pr ON pr.id = p.default_placement_role_id
            WHERE p.layout_id = ? AND p.set_id = ?
            ORDER BY h.y DESC, h.x
            """,
            (layout, set_id),
        ).fetchall()
        label_map = {
            r["placement_id"]: dict(r)
            for r in l.execute("SELECT * FROM placement_orientation").fetchall()
        }
        sku_map = {
            r["sku"]: dict(r) for r in l.execute("SELECT * FROM sku_catalog").fetchall()
        }

    out = []
    for row in rows:
        label = label_map.get(row["placement_id"])
        sku = sku_map.get(label["sku"]) if label and label.get("sku") else None
        if status == "labeled" and not label:
            continue
        if status == "unlabeled" and label:
            continue
        if side == "right" and row["x"] < 0:
            continue
        if side == "left" and row["x"] > 0:
            continue
        if side == "center" and row["x"] != 0:
            continue
        blob = " ".join(
            str(x)
            for x in [
                row["placement_id"],
                row["hole_name"],
                row["default_role"],
                label.get("sku") if label else "",
                sku.get("shape") if sku else "",
            ]
        ).lower()
        if q and q not in blob:
            continue
        out.append(
            {
                "placement_id": row["placement_id"],
                "layout_id": row["layout_id"],
                "layout": LAYOUTS[row["layout_id"]],
                "set_id": row["set_id"],
                "set": SETS[row["set_id"]],
                "x": row["x"],
                "y": row["y"],
                "hole_id": row["hole_id"],
                "hole_name": row["hole_name"],
                "mirrored_hole_id": row["mirrored_hole_id"],
                "default_role": row["default_role"],
                "labeled": bool(label),
                "sku": label.get("sku") if label else None,
                "shape": sku.get("shape") if sku else None,
                "orientation_degrees": label.get("orientation_degrees") if label else None,
                "thumbnail": thumbnail_url(
                    row["layout_id"], row["set_id"], row["placement_id"]
                ),
            }
        )
    return out[offset : offset + limit]


def get_placement(placement_id: int) -> dict[str, Any] | None:
    with aurora_db() as a, labels_db() as l:
        row = a.execute(
            """
            SELECT p.id AS placement_id, p.layout_id, l.name AS layout_name,
                   p.set_id, s.name AS set_name, p.default_placement_role_id,
                   pr.name AS default_role, h.id AS hole_id, h.x, h.y,
                   h.name AS hole_name, h.mirrored_hole_id
            FROM placements p
            JOIN layouts l ON l.id = p.layout_id
            JOIN sets s ON s.id = p.set_id
            JOIN holes h ON h.id = p.hole_id
            LEFT JOIN placement_roles pr ON pr.id = p.default_placement_role_id
            WHERE p.id = ? AND p.layout_id IN (10,11) AND p.set_id IN (12,13)
            """,
            (placement_id,),
        ).fetchone()
        if row is None:
            return None
        label = l.execute(
            "SELECT * FROM placement_orientation WHERE placement_id = ?",
            (placement_id,),
        ).fetchone()
        sku = None
        if label and label["sku"]:
            sku = l.execute(
                "SELECT * FROM sku_catalog WHERE sku = ?", (label["sku"],)
            ).fetchone()

    result = dict(row)
    result["layout"] = LAYOUTS[row["layout_id"]]
    result["set"] = SETS[row["set_id"]]
    result["material_from_db"] = SETS[row["set_id"]].lower()
    result["thumbnail"] = thumbnail_url(row["layout_id"], row["set_id"], placement_id)
    result["label"] = dict(label) if label else None
    result["sku"] = dict(sku) if sku else None
    return result


def save_label(placement_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    sku = (payload.get("sku") or "").strip().upper()
    shape = (payload.get("shape") or "").strip()
    material = (payload.get("material") or "").strip()
    difficulty_band = (payload.get("difficulty_band") or "").strip()
    notes = (payload.get("notes") or "").strip()
    sku_notes = (payload.get("sku_notes") or "").strip()
    orientation = payload.get("orientation_degrees")
    orientation_value = None if orientation in (None, "") else float(orientation)
    vectors = validate_vectors(payload.get("pull_vectors_local", "[]"))
    timestamp = now_iso()

    if shape not in SHAPES:
        raise ValueError(f"invalid shape: {shape}")
    if difficulty_band not in DIFFICULTY_BANDS:
        raise ValueError(f"invalid difficulty_band: {difficulty_band}")
    if material and material not in ("wood", "plastic"):
        raise ValueError("material must be wood or plastic")

    with labels_db() as con:
        if sku:
            con.execute(
                """
                INSERT INTO sku_catalog
                    (sku, shape, material, difficulty_band,
                     pull_vectors_local, notes, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(sku) DO UPDATE SET
                    shape = excluded.shape,
                    material = excluded.material,
                    difficulty_band = excluded.difficulty_band,
                    pull_vectors_local = excluded.pull_vectors_local,
                    notes = excluded.notes,
                    updated_at = excluded.updated_at
                """,
                (
                    sku,
                    shape,
                    material,
                    difficulty_band,
                    vectors,
                    sku_notes,
                    timestamp,
                    timestamp,
                ),
            )
        con.execute(
            """
            INSERT INTO placement_orientation
                (placement_id, sku, orientation_degrees, notes,
                 is_mirror_filled, labeled_at, updated_at)
            VALUES (?, ?, ?, ?, 0, ?, ?)
            ON CONFLICT(placement_id) DO UPDATE SET
                sku = excluded.sku,
                orientation_degrees = excluded.orientation_degrees,
                notes = excluded.notes,
                is_mirror_filled = 0,
                updated_at = excluded.updated_at
            """,
            (placement_id, sku or None, orientation_value, notes, timestamp, timestamp),
        )
    return get_placement(placement_id) or {}


def delete_label(placement_id: int) -> None:
    with labels_db() as con:
        con.execute(
            "DELETE FROM placement_orientation WHERE placement_id = ?", (placement_id,)
        )


def list_skus() -> list[dict[str, Any]]:
    with labels_db() as con:
        return [
            dict(row)
            for row in con.execute(
                "SELECT * FROM sku_catalog ORDER BY sku COLLATE NOCASE"
            ).fetchall()
        ]


def generate_resolved() -> dict[str, Any]:
    with labels_db() as labels, aurora_db() as aurora:
        label_rows = labels.execute(
            """
            SELECT po.*, sc.shape, sc.material, sc.difficulty_band,
                   sc.pull_vectors_local
            FROM placement_orientation po
            LEFT JOIN sku_catalog sc ON sc.sku = po.sku
            """
        ).fetchall()
        labels.execute("DELETE FROM placement_resolved")
        count = 0
        for label in label_rows:
            placement = aurora.execute(
                """
                SELECT p.id AS placement_id, p.layout_id, p.set_id,
                       h.id AS hole_id, h.x, h.y
                FROM placements p JOIN holes h ON h.id = p.hole_id
                WHERE p.id = ?
                """,
                (label["placement_id"],),
            ).fetchone()
            if placement is None:
                continue
            pull_vectors_world = rotate_vectors(
                label["pull_vectors_local"] or "[]", label["orientation_degrees"]
            )
            labels.execute(
                """
                INSERT INTO placement_resolved
                    (placement_id, layout_id, set_id, hole_id, x, y, sku,
                     shape, material, difficulty_band, orientation_degrees,
                     pull_vectors_world, source_updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    placement["placement_id"],
                    placement["layout_id"],
                    placement["set_id"],
                    placement["hole_id"],
                    placement["x"],
                    placement["y"],
                    label["sku"],
                    label["shape"],
                    label["material"],
                    label["difficulty_band"],
                    label["orientation_degrees"],
                    pull_vectors_world,
                    now_iso(),
                ),
            )
            count += 1
    return {"resolved": count}


def mirror_fill(layout_id: int = 10) -> dict[str, Any]:
    """Auto-fill unlabeled Mirror placements from labeled twins.

    This only operates on layout 10 by default. It copies SKU/notes and reflects
    orientation with (180 - orientation) mod 360.
    """
    filled = 0
    timestamp = now_iso()
    with aurora_db() as a, labels_db() as l:
        labeled = l.execute(
            """
            SELECT po.* FROM placement_orientation po
            JOIN sku_catalog sc ON sc.sku = po.sku
            WHERE po.is_mirror_filled = 0
            """
        ).fetchall()
        existing = {
            r["placement_id"]
            for r in l.execute("SELECT placement_id FROM placement_orientation")
        }
        for row in labeled:
            source = a.execute(
                """
                SELECT p.layout_id, p.set_id, h.mirrored_hole_id
                FROM placements p JOIN holes h ON h.id = p.hole_id
                WHERE p.id = ?
                """,
                (row["placement_id"],),
            ).fetchone()
            if not source or source["layout_id"] != layout_id:
                continue
            twin = a.execute(
                """
                SELECT id FROM placements
                WHERE layout_id = ? AND set_id = ? AND hole_id = ?
                """,
                (layout_id, source["set_id"], source["mirrored_hole_id"]),
            ).fetchone()
            if not twin or twin["id"] in existing:
                continue
            orientation = row["orientation_degrees"]
            reflected = None if orientation is None else (180 - orientation) % 360
            l.execute(
                """
                INSERT INTO placement_orientation
                    (placement_id, sku, orientation_degrees, notes,
                     is_mirror_filled, labeled_at, updated_at)
                VALUES (?, ?, ?, ?, 1, ?, ?)
                """,
                (
                    twin["id"],
                    row["sku"],
                    reflected,
                    f"mirror-filled from placement {row['placement_id']}",
                    timestamp,
                    timestamp,
                ),
            )
            existing.add(twin["id"])
            filled += 1
    return {"filled": filled}


class Handler(BaseHTTPRequestHandler):
    server_version = "TB2Labeler/0.1"

    def log_message(self, fmt: str, *args: Any) -> None:
        print(f"{self.address_string()} - {fmt % args}")

    def read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length).decode("utf-8")
        return json.loads(raw or "{}")

    def send_json(self, value: Any, status: HTTPStatus = HTTPStatus.OK) -> None:
        data = json.dumps(value, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store, max-age=0")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def send_file(self, path: Path) -> None:
        if not path.exists() or not path.is_file():
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        data = path.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store, max-age=0")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        params = parse_qs(parsed.query)
        try:
            if path == "/":
                return self.send_file(STATIC_DIR / "index.html")
            if path.startswith("/static/"):
                return self.send_file(STATIC_DIR / path.removeprefix("/static/"))
            if path.startswith("/thumbnails/"):
                return self.send_file(THUMB_DIR / path.removeprefix("/thumbnails/"))
            if path.startswith("/thumbnails_hq/"):
                return self.send_file(
                    HQ_THUMB_DIR / path.removeprefix("/thumbnails_hq/")
                )
            if path == "/api/meta":
                return self.send_json(
                    {
                        "counts": get_counts(),
                        "layouts": LAYOUTS,
                        "sets": SETS,
                        "shapes": SHAPES,
                        "difficulty_bands": DIFFICULTY_BANDS,
                    }
                )
            if path == "/api/placements":
                return self.send_json(list_placements(params))
            if path.startswith("/api/placements/"):
                placement_id = int(path.rsplit("/", 1)[-1])
                placement = get_placement(placement_id)
                if placement is None:
                    return self.send_json({"error": "not found"}, HTTPStatus.NOT_FOUND)
                return self.send_json(placement)
            if path == "/api/skus":
                return self.send_json(list_skus())
            self.send_error(HTTPStatus.NOT_FOUND)
        except Exception as exc:
            self.send_json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        try:
            if path.startswith("/api/placements/") and path.endswith("/label"):
                placement_id = int(path.split("/")[-2])
                return self.send_json(save_label(placement_id, self.read_json()))
            if path == "/api/crop-thumbnails":
                payload = self.read_json()
                return self.send_json(crop_thumbnails(force=bool(payload.get("force"))))
            if path == "/api/generate-resolved":
                return self.send_json(generate_resolved())
            if path == "/api/mirror-fill":
                return self.send_json(mirror_fill())
            self.send_error(HTTPStatus.NOT_FOUND)
        except Exception as exc:
            self.send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)

    def do_DELETE(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        try:
            if path.startswith("/api/placements/") and path.endswith("/label"):
                placement_id = int(path.split("/")[-2])
                delete_label(placement_id)
                return self.send_json({"deleted": placement_id})
            self.send_error(HTTPStatus.NOT_FOUND)
        except Exception as exc:
            self.send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)


def maybe_open(url: str, enabled: bool) -> None:
    if not enabled:
        return

    def opener() -> None:
        time.sleep(0.7)
        webbrowser.open(url)

    threading.Thread(target=opener, daemon=True).start()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--recrop", action="store_true", help="force thumbnail recrop")
    args = parser.parse_args()

    init_label_db()
    if args.recrop or not THUMB_DIR.exists() or not list(THUMB_DIR.rglob("*.png")):
        try:
            result = crop_thumbnails(force=args.recrop)
            print(f"Thumbnail crop: {result}")
        except Exception as exc:
            print(f"Thumbnail crop skipped: {exc}", file=sys.stderr)
    url = f"http://{args.host}:{args.port}"
    maybe_open(url, not args.no_browser)
    print(f"TB2 labeling app running at {url}")
    print(f"Labels DB: {LABEL_DB}")
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

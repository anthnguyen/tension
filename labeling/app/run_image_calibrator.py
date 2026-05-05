#!/usr/bin/env python3
"""Align higher-quality TB2 board images to BoardLib coordinates.

Run from the repo root:
    python3 labeling/run_image_calibrator.py

This app lets you overlay a high-resolution layout image on the BoardLib
reference layer, save a simple affine transform, and generate higher-quality
placement thumbnails into labeling/thumbnails_hq/.
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import re
import threading
import time
import webbrowser
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

import run_labeling_app as labeler

try:
    from PIL import Image
except ImportError:  # pragma: no cover
    Image = None


ROOT = labeler.ROOT
STATIC_DIR = labeler.STATIC_DIR
CUSTOM_IMAGE_DIR = ROOT / "labeling" / "custom_images"
CALIBRATION_DIR = ROOT / "labeling" / "calibrations"
HQ_THUMB_DIR = labeler.HQ_THUMB_DIR
MAX_UPLOAD_BYTES = 75 * 1024 * 1024
MIN_CROP_SIZE = 20
MAX_CROP_SIZE = 1200


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def safe_filename(name: str) -> str:
    name = Path(name).name
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._")
    return name or f"upload_{int(time.time())}.png"


def safe_child(base: Path, relative: str) -> Path:
    candidate = (base / relative).resolve()
    base_resolved = base.resolve()
    try:
        candidate.relative_to(base_resolved)
    except ValueError as exc:
        raise ValueError("Invalid path") from exc
    return candidate


def unique_upload_path(filename: str) -> Path:
    CUSTOM_IMAGE_DIR.mkdir(parents=True, exist_ok=True)
    path = CUSTOM_IMAGE_DIR / filename
    if not path.exists():
        return path
    stem = path.stem
    suffix = path.suffix
    for idx in range(1, 1000):
        candidate = CUSTOM_IMAGE_DIR / f"{stem}_{idx}{suffix}"
        if not candidate.exists():
            return candidate
    raise FileExistsError(f"Too many uploads named like {filename}")


def layer_key(layout_id: int, set_id: int) -> str:
    return f"{layout_id}_{set_id}"


def calibration_path(layout_id: int, set_id: int) -> Path:
    return CALIBRATION_DIR / f"{layer_key(layout_id, set_id)}.json"


def display_path(path: Path) -> str:
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


def reference_options() -> list[dict[str, Any]]:
    rows = {}
    for row in labeler.placement_rows():
        key = (row["layout_id"], row["set_id"])
        if key not in rows:
            image_path = labeler.get_image_path(row["image_filename"])
            rows[key] = {
                "layout_id": row["layout_id"],
                "layout": labeler.LAYOUTS[row["layout_id"]],
                "set_id": row["set_id"],
                "set": labeler.SETS[row["set_id"]],
                "image_filename": row["image_filename"],
                "reference_url": f"/reference/{row['image_filename']}",
                "image_exists": image_path.exists(),
            }
    return list(rows.values())


def board_pixel(row: dict[str, Any], bbox: tuple[int, int, int, int]) -> tuple[float, float]:
    left, top, right, bottom = bbox
    px = left + (row["x"] - row["edge_left"]) / (
        row["edge_right"] - row["edge_left"]
    ) * (right - left)
    py = bottom - (row["y"] - row["edge_bottom"]) / (
        row["edge_top"] - row["edge_bottom"]
    ) * (bottom - top)
    return px, py


def layer_data(layout_id: int, set_id: int) -> dict[str, Any]:
    if Image is None:
        raise RuntimeError("Pillow is required")
    candidates = [
        row
        for row in labeler.placement_rows()
        if row["layout_id"] == layout_id and row["set_id"] == set_id
    ]
    if not candidates:
        raise ValueError("No placements for that layout/set")
    image_path = labeler.get_image_path(candidates[0]["image_filename"])
    if not image_path.exists():
        raise FileNotFoundError(f"Missing reference image: {image_path}")
    with Image.open(image_path) as opened:
        image = opened.convert("RGBA")
        bbox = image.getbbox() or (0, 0, image.width, image.height)
    points = []
    for row in candidates:
        px, py = board_pixel(dict(row), bbox)
        points.append(
            {
                "placement_id": row["placement_id"],
                "x": row["x"],
                "y": row["y"],
                "px": px,
                "py": py,
                "default_role": row["default_role"],
            }
        )
    calibration = None
    path = calibration_path(layout_id, set_id)
    if path.exists():
        calibration = json.loads(path.read_text())
    return {
        "layout_id": layout_id,
        "layout": labeler.LAYOUTS[layout_id],
        "set_id": set_id,
        "set": labeler.SETS[set_id],
        "reference_url": f"/reference/{candidates[0]['image_filename']}",
        "reference_size": {"width": image.width, "height": image.height},
        "reference_bbox": bbox,
        "points": points,
        "calibration": calibration,
    }


def parse_multipart_upload(body: bytes, content_type: str) -> tuple[str, bytes]:
    if len(body) > MAX_UPLOAD_BYTES:
        raise ValueError(f"Upload is too large; max is {MAX_UPLOAD_BYTES // 1024 // 1024} MB")
    match = re.search(r"boundary=(.+)", content_type)
    if not match:
        raise ValueError("Missing multipart boundary")
    boundary = ("--" + match.group(1).strip('"')).encode()
    for part in body.split(boundary):
        if b"Content-Disposition:" not in part:
            continue
        header, _, content = part.partition(b"\r\n\r\n")
        disposition = header.decode("utf-8", errors="ignore")
        filename_match = re.search(r'filename="([^"]*)"', disposition)
        if not filename_match:
            continue
        filename = safe_filename(filename_match.group(1))
        content = content.removesuffix(b"\r\n")
        content = content.removesuffix(b"--")
        return filename, content
    raise ValueError("No uploaded file found")


def validate_image_file(path: Path) -> tuple[int, int]:
    if Image is None:
        raise RuntimeError("Pillow is required")
    with Image.open(path) as image:
        image.verify()
    with Image.open(path) as image:
        width, height = image.size
    if width <= 0 or height <= 0:
        raise ValueError("Uploaded image has invalid dimensions")
    return width, height


def save_calibration(payload: dict[str, Any]) -> dict[str, Any]:
    CALIBRATION_DIR.mkdir(parents=True, exist_ok=True)
    layout_id = int(payload["layout_id"])
    set_id = int(payload["set_id"])
    custom_image = safe_filename(payload["custom_image"])
    if not (CUSTOM_IMAGE_DIR / custom_image).exists():
        raise FileNotFoundError(f"Missing custom image: {custom_image}")
    calibration = {
        "layout_id": layout_id,
        "layout": labeler.LAYOUTS[layout_id],
        "set_id": set_id,
        "set": labeler.SETS[set_id],
        "custom_image": custom_image,
        "tx": float(payload.get("tx", 0)),
        "ty": float(payload.get("ty", 0)),
        "scale_x": float(payload.get("scale_x", 1)),
        "scale_y": float(payload.get("scale_y", 1)),
        "opacity": float(payload.get("opacity", 0.65)),
        "crop_size": int(payload.get("crop_size", 180)),
        "updated_at": now_iso(),
    }
    if calibration["scale_x"] <= 0 or calibration["scale_y"] <= 0:
        raise ValueError("scale_x and scale_y must be positive")
    if not 0 <= calibration["opacity"] <= 1:
        raise ValueError("opacity must be in [0, 1]")
    if not MIN_CROP_SIZE <= calibration["crop_size"] <= MAX_CROP_SIZE:
        raise ValueError(f"crop_size must be between {MIN_CROP_SIZE} and {MAX_CROP_SIZE}")
    path = calibration_path(layout_id, set_id)
    path.write_text(json.dumps(calibration, indent=2))
    return {
        **calibration,
        "key": layer_key(layout_id, set_id),
        "path": display_path(path),
        "filename": path.name,
    }


def list_calibrations() -> list[dict[str, Any]]:
    out = []
    if not CALIBRATION_DIR.exists():
        return out
    for path in sorted(CALIBRATION_DIR.glob("*.json")):
        try:
            calibration = json.loads(path.read_text())
            layout_id = int(calibration["layout_id"])
            set_id = int(calibration["set_id"])
        except Exception:
            continue
        out.append(
            {
                **calibration,
                "key": layer_key(layout_id, set_id),
                "path": display_path(path),
                "custom_image_exists": (CUSTOM_IMAGE_DIR / safe_filename(calibration.get("custom_image", ""))).exists(),
            }
        )
    return sorted(out, key=lambda item: (item["layout_id"], item["set_id"]))


def apply_calibration_to_materials(payload: dict[str, Any]) -> dict[str, Any]:
    target_set_ids = [int(value) for value in payload.get("target_set_ids", [])]
    if not target_set_ids:
        raise ValueError("Choose at least one target material")
    saved = []
    for target_set_id in target_set_ids:
        target_payload = dict(payload)
        target_payload["set_id"] = target_set_id
        target_payload.pop("target_set_ids", None)
        saved.append(save_calibration(target_payload))
    return {"saved": saved, "calibrations": list_calibrations()}


def generate_hq_thumbnails(layout_id: int, set_id: int) -> dict[str, Any]:
    if Image is None:
        raise RuntimeError("Pillow is required")
    calibration_file = calibration_path(layout_id, set_id)
    if not calibration_file.exists():
        raise FileNotFoundError("Save calibration before generating thumbnails")
    calibration = json.loads(calibration_file.read_text())
    source_path = CUSTOM_IMAGE_DIR / calibration["custom_image"]
    source = Image.open(source_path).convert("RGBA")
    data = layer_data(layout_id, set_id)
    out_dir = (
        HQ_THUMB_DIR
        / labeler.LAYOUTS[layout_id].lower()
        / labeler.SETS[set_id].lower()
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    half = calibration["crop_size"] / 2
    count = 0
    out_of_bounds = 0
    for point in data["points"]:
        cx = (point["px"] - calibration["tx"]) / calibration["scale_x"]
        cy = (point["py"] - calibration["ty"]) / calibration["scale_y"]
        box = (
            int(round(cx - half)),
            int(round(cy - half)),
            int(round(cx + half)),
            int(round(cy + half)),
        )
        if box[0] < 0 or box[1] < 0 or box[2] > source.width or box[3] > source.height:
            out_of_bounds += 1
        crop = source.crop(
            box
        )
        crop.save(out_dir / f"{point['placement_id']}.png")
        count += 1
    return {
        "generated": count,
        "out_of_bounds": out_of_bounds,
        "output_dir": display_path(out_dir),
        "layout_id": layout_id,
        "layout": labeler.LAYOUTS[layout_id],
        "set_id": set_id,
        "set": labeler.SETS[set_id],
        "hold_scope": f"all {labeler.LAYOUTS[layout_id]} / {labeler.SETS[set_id]} placements",
        "calibration_file": display_path(calibration_file),
        "calibration": calibration,
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "TB2ImageCalibrator/0.1"

    def log_message(self, fmt: str, *args: Any) -> None:
        print(f"{self.address_string()} - {fmt % args}")

    def send_json(self, value: Any, status: HTTPStatus = HTTPStatus.OK) -> None:
        data = json.dumps(value, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store, max-age=0")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        return json.loads(self.rfile.read(length).decode("utf-8") or "{}")

    def send_file(self, path: Path) -> None:
        if not path.exists() or not path.is_file():
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        data = path.read_bytes()
        ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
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
                return self.send_file(STATIC_DIR / "calibrator.html")
            if path.startswith("/static/"):
                return self.send_file(safe_child(STATIC_DIR, path.removeprefix("/static/")))
            if path.startswith("/reference/"):
                return self.send_file(
                    safe_child(labeler.IMAGE_DIR, path.removeprefix("/reference/"))
                )
            if path.startswith("/custom/"):
                return self.send_file(safe_child(CUSTOM_IMAGE_DIR, path.removeprefix("/custom/")))
            if path == "/api/options":
                return self.send_json(reference_options())
            if path == "/api/calibrations":
                return self.send_json(list_calibrations())
            if path == "/api/layer":
                return self.send_json(
                    layer_data(int(params["layout"][0]), int(params["set"][0]))
                )
            self.send_error(HTTPStatus.NOT_FOUND)
        except Exception as exc:
            self.send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        try:
            if path == "/api/upload":
                length = int(self.headers.get("Content-Length", "0"))
                filename, content = parse_multipart_upload(
                    self.rfile.read(length), self.headers.get("Content-Type", "")
                )
                if not content:
                    raise ValueError("Uploaded file is empty")
                out = unique_upload_path(filename)
                out.write_bytes(content)
                try:
                    width, height = validate_image_file(out)
                except Exception:
                    out.unlink(missing_ok=True)
                    raise
                return self.send_json(
                    {
                        "filename": out.name,
                        "url": f"/custom/{out.name}",
                        "width": width,
                        "height": height,
                    }
                )
            if path == "/api/calibration":
                return self.send_json(save_calibration(self.read_json()))
            if path == "/api/calibration/apply-to-materials":
                return self.send_json(apply_calibration_to_materials(self.read_json()))
            if path == "/api/generate-thumbnails":
                payload = self.read_json()
                return self.send_json(
                    generate_hq_thumbnails(int(payload["layout_id"]), int(payload["set_id"]))
                )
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
    parser.add_argument("--port", type=int, default=8767)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    url = f"http://{args.host}:{args.port}"
    maybe_open(url, not args.no_browser)
    print(f"TB2 image calibrator running at {url}")
    print(f"Custom images: {CUSTOM_IMAGE_DIR}")
    print(f"Calibrations: {CALIBRATION_DIR}")
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

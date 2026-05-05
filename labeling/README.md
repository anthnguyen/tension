# TB2 Hold Labeling App

Local web app for manually labeling Tension Board 2 holds with physical metadata
that does not exist in `data/tb2.db`: SKU, shape, orientation, pull vectors,
and official/effective difficulty.

## Run

From `/Users/an/tension`:

```bash
python3 labeling/app/run_labeling_app.py
```

The script starts a local server and opens:

```text
http://127.0.0.1:8765
```

No Flask dependency is required. It uses Python's standard library web server,
SQLite, and Pillow for thumbnail cropping.

## What It Creates

- `data/tb2_labels.db` — SQLite sidecar label DB.
- `labeling/thumbnails/{mirror,spray}/{wood,plastic}/{placement_id}.png` —
  cropped hold thumbnails from the BoardLib full-board images.

The Aurora DB is never modified.

## One-Time Image Setup

The app will use existing BoardLib layout images if present. To redownload them:

```bash
mkdir -p labeling/images
boardlib images tension data/tb2.db labeling/images
python3 labeling/app/run_labeling_app.py --recrop
```

The app can also crop from the images through the `Crop Thumbnails` button.

## Labeling Model

Each placement label joins three concepts:

- `sku_catalog`: one row per install-guide SKU such as `76S`, `20D`, `FB`,
  `BNP`.
- `placement_orientation`: one row per Aurora `placement_id`, linking that
  placement to a SKU and installed orientation.
- `placement_resolved`: generated table combining `tb2.db` coordinates/material
  with the labels and world-frame pull vectors.

Pull vector JSON:

```json
[
  {
    "angle": 270,
    "magnitude": 1.0,
    "cone_half_width": 30,
    "difficulty": 2.0
  }
]
```

Angle convention: climber-applied pull force direction in wall-plane math
coordinates. `0 = +x`, `90 = up`, `270 = down`.

Difficulty convention: float in `[1, 4]`, where `1=easy`,
`2=intermediate`, `3=advanced`, `4=hard`.

## Workflow

1. Choose layout: Mirror or Spray.
2. Choose material: Wood or Plastic.
3. Select a placement from the left pane.
4. Enter SKU, shape, headline difficulty if known, orientation, and pull
   vectors.
5. Save.
6. Use `Mirror Fill` after labeling one half of Mirror to auto-fill unlabeled
   mirrored twins.
7. Use `Generate Resolved` to rebuild the model-consumable joined table.

## Testing

Run:

```bash
python3 labeling/tests/test_labeling_app.py
python3 labeling/tests/test_image_calibrator.py
```

The test suite uses a temporary label DB and thumbnail directory, starts the
real server on a local port, exercises the API, and leaves your production
`data/tb2_labels.db` untouched.

## Higher-Quality Image Calibration

If you have a better board image than the BoardLib layer, run:

```bash
python3 labeling/app/run_image_calibrator.py
```

It opens:

```text
http://127.0.0.1:8767
```

Workflow:

1. Choose layout and material: Mirror/Spray, Wood/Plastic.
2. Upload your higher-quality full-board image for that same layer.
3. Use opacity, X/Y offset, and X/Y scale controls to line it up over the
   BoardLib reference.
4. Green dots show the DB hold centers, computed from `holes.x/y`.
5. Save calibration.
6. Generate HQ thumbnails.

The upload endpoint validates that the file is a real image, sanitizes the
filename, and auto-fits the image to the BoardLib reference dimensions. If
thumbnail generation reports out-of-bounds crops, the saved transform is not
aligned well enough yet; adjust scale/offset before using those thumbnails for
labeling.

Generated calibrated thumbnails go to:

```text
labeling/thumbnails_hq/{mirror,spray}/{wood,plastic}/{placement_id}.png
```

The main labeler automatically prefers `thumbnails_hq` when a replacement
exists, and falls back to the original BoardLib crop otherwise.

Calibration files are stored as JSON in:

```text
labeling/calibrations/{layout_id}_{set_id}.json
```

The transform is simple and inspectable:

```text
reference_pixel_x = tx + custom_image_pixel_x * scale_x
reference_pixel_y = ty + custom_image_pixel_y * scale_y
```

Thumbnail generation uses the inverse of that transform to crop the high-quality
image at each DB-derived hold center.

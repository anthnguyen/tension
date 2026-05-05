# Tension

This project is collecting and organizing Tension Board 2 hold information for
labeling, analysis, and model design work.

## Project Layout

- `data/` - local database files used by the project.
- `labeling/` - hold-labeling workspace, including the local app, saved
  calibrations, tests, and labeling notes.
- `labeling/app/` - app files for reviewing board holds and adding labels.
- `labeling/calibrations/` - saved image alignment settings.
- `labeling/custom_images/` - local board images used while calibrating or
  improving crops.
- `analysis/` - exploratory scripts, generated figures, and dataset notes.
- `docs/` - project writeups and model-design notes.

## Notes

Image-heavy folders are ignored by Git so local board images, thumbnails, and
generated figures do not get committed accidentally.

The project is still early, so this README is intentionally light on technical
setup details for now.

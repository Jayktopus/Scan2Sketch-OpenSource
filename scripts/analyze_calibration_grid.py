"""Isolated helper entry point for millimetre-grid calibration."""
from pathlib import Path
from datetime import datetime, timezone
import hashlib
import json
import sys
import argparse

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import cv2
import numpy as np
from scan2sketch.core.image_io import read_color, write_image
from scan2sketch.core.grid_calibration import (
    detect_millimetre_grid,
    distortion_map_from_grid,
)
from scan2sketch.core.calibration_profile import save_calibration_profile

parser = argparse.ArgumentParser()
parser.add_argument("image")
parser.add_argument("dpi", type=float)
parser.add_argument("--preview")
parser.add_argument("--profile-output")
arguments = parser.parse_args()
image_path = Path(arguments.image)
dpi = float(arguments.dpi)
image = read_color(cv2, image_path)
if image is None:
    raise ValueError(f"Image could not be loaded: {image_path}")
detection = detect_millimetre_grid(cv2, np, image, expected_dpi=dpi)
result = {
    "schema_version": 2,
    "created_utc": datetime.now(timezone.utc).isoformat(),
    "source_image_sha256": hashlib.sha256(image_path.read_bytes()).hexdigest(),
    "source_image_size_px": [int(image.shape[1]), int(image.shape[0])],
    "requested_dpi": dpi,
    "accepted": detection.accepted,
    "reason": detection.reason,
    "vertical_line_count": len(detection.vertical_lines_px),
    "horizontal_line_count": len(detection.horizontal_lines_px),
    "estimated_tilt_deg": detection.estimated_tilt_deg,
}
if detection.accepted:
    distortion, mm_per_pixel = distortion_map_from_grid(
        detection, image_size_px=(image.shape[1], image.shape[0])
    )
    result.update({
        "mm_per_pixel": mm_per_pixel,
        "effective_dpi": 25.4 / mm_per_pixel,
        "acquisition_scale_factor": (25.4 / mm_per_pixel) / dpi,
        "distortion_rms_mm": distortion.rms_residual_mm,
        "distortion_map": distortion.to_dict(),
        "quality": (
            "high" if distortion.rms_residual_mm <= 0.05
            else "medium" if distortion.rms_residual_mm <= 0.12
            else "review"
        ),
    })
if arguments.preview:
    maximum = 1600
    scale = min(1.0, maximum / max(image.shape[:2]))
    preview = (
        cv2.resize(
            image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA
        )
        if scale < 1.0 else image.copy()
    )
    for x_px in detection.vertical_lines_px:
        cv2.line(
            preview,
            (round(x_px * scale), 0),
            (round(x_px * scale), preview.shape[0] - 1),
            (40, 210, 70), 1,
        )
    for y_px in detection.horizontal_lines_px:
        cv2.line(
            preview,
            (0, round(y_px * scale)),
            (preview.shape[1] - 1, round(y_px * scale)),
            (255, 170, 20), 1,
        )
    write_image(cv2, arguments.preview, preview)
if arguments.profile_output and result.get("accepted"):
    profile_path = Path(arguments.profile_output)
    save_calibration_profile(result, profile_path)
summary = {
    key: value for key, value in result.items()
    if key != "distortion_map"
}
if arguments.profile_output and result.get("accepted"):
    summary["profile_path"] = str(Path(arguments.profile_output))
print(json.dumps(summary))

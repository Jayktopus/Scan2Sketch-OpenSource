"""Single compiled entry point for every protected-beta calibration mode."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import cv2
import numpy as np

from scan2sketch.core.image_io import read_color, write_image
from scan2sketch.core.calibration_profile import save_calibration_profile
from scan2sketch.core.grid_calibration import detect_millimetre_grid, distortion_map_from_grid
from scan2sketch.core.ruler_calibration import detect_metric_ruler


def _load(path):
    image = read_color(cv2, path)
    if image is None:
        raise ValueError(f"Image could not be loaded: {path}")
    return image


def _preview(argv):
    parser = argparse.ArgumentParser()
    parser.add_argument("--image", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--maximum", type=int, default=4096)
    args = parser.parse_args(argv)
    image = _load(args.image)
    scale = min(1.0, float(args.maximum) / max(image.shape[:2]))
    if scale < 1.0:
        image = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    if not write_image(cv2, args.output, image, [cv2.IMWRITE_JPEG_QUALITY, 94]):
        raise RuntimeError("Preview could not be written.")
    return 0


def _ruler(argv):
    parser = argparse.ArgumentParser()
    parser.add_argument("image")
    parser.add_argument("dpi", type=float)
    parser.add_argument("--preview")
    parser.add_argument("--profile-output")
    args = parser.parse_args(argv)
    image_path = Path(args.image)
    image = _load(image_path)
    detection = detect_metric_ruler(cv2, np, image, args.dpi)
    result = detection.to_dict()
    result.update({
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "source_image_sha256": hashlib.sha256(image_path.read_bytes()).hexdigest(),
        "source_image_size_px": [int(image.shape[1]), int(image.shape[0])],
    })
    if args.preview:
        limit = 1600
        scale = min(1.0, limit / max(image.shape[:2]))
        preview = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1.0 else image.copy()
        if detection.ruler_bbox_px:
            x, y, width, height = detection.ruler_bbox_px
            cv2.rectangle(preview, (round(x * scale), round(y * scale)),
                          (round((x + width) * scale), round((y + height) * scale)),
                          (30, 210, 70) if detection.accepted else (40, 40, 230), 3)
        write_image(cv2, args.preview, preview)
    if args.profile_output and detection.accepted:
        target = Path(args.profile_output)
        try:
            profile = json.loads(target.read_text(encoding="utf-8")) if target.is_file() else {}
        except Exception:
            profile = {}
        profile.update({"schema_version": 2, "accepted": True,
                        "acquisition_scale_factor": detection.scale_factor,
                        "ruler_scale_calibration": result})
        save_calibration_profile(profile, target)
        result["profile_path"] = str(target)
    print(json.dumps(result))
    return 0


def _grid(argv):
    parser = argparse.ArgumentParser()
    parser.add_argument("image")
    parser.add_argument("dpi", type=float)
    parser.add_argument("--preview")
    parser.add_argument("--profile-output")
    args = parser.parse_args(argv)
    image_path = Path(args.image)
    image = _load(image_path)
    detection = detect_millimetre_grid(cv2, np, image, expected_dpi=args.dpi)
    result = {
        "schema_version": 2,
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "source_image_sha256": hashlib.sha256(image_path.read_bytes()).hexdigest(),
        "source_image_size_px": [int(image.shape[1]), int(image.shape[0])],
        "requested_dpi": args.dpi,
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
            "acquisition_scale_factor": (25.4 / mm_per_pixel) / args.dpi,
            "distortion_rms_mm": distortion.rms_residual_mm,
            "distortion_map": distortion.to_dict(),
            "quality": "high" if distortion.rms_residual_mm <= 0.05 else "medium" if distortion.rms_residual_mm <= 0.12 else "review",
        })
    if args.preview:
        maximum = 1600
        scale = min(1.0, maximum / max(image.shape[:2]))
        preview = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1.0 else image.copy()
        for x_px in detection.vertical_lines_px:
            cv2.line(preview, (round(x_px * scale), 0), (round(x_px * scale), preview.shape[0] - 1), (40, 210, 70), 1)
        for y_px in detection.horizontal_lines_px:
            cv2.line(preview, (0, round(y_px * scale)), (preview.shape[1] - 1, round(y_px * scale)), (255, 170, 20), 1)
        write_image(cv2, args.preview, preview)
    if args.profile_output and result.get("accepted"):
        save_calibration_profile(result, args.profile_output)
    print(json.dumps({key: value for key, value in result.items() if key != "distortion_map"}))
    return 0


def main(argv=None):
    values = list(sys.argv[1:] if argv is None else argv)
    if not values:
        raise SystemExit("Expected mode: grid, ruler, or preview")
    mode = values.pop(0)
    return {"grid": _grid, "ruler": _ruler, "preview": _preview}[mode](values)


if __name__ == "__main__":
    raise SystemExit(main())

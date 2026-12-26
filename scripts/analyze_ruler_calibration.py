"""Isolated metric-ruler calibration helper (JSON on stdout)."""
from argparse import ArgumentParser
from datetime import datetime, timezone
from pathlib import Path
import hashlib
import json
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import cv2
import numpy as np

from scan2sketch.core.image_io import read_color, write_image
from scan2sketch.core.ruler_calibration import detect_metric_ruler
from scan2sketch.core.calibration_profile import save_calibration_profile

parser = ArgumentParser()
parser.add_argument("image")
parser.add_argument("dpi", type=float)
parser.add_argument("--preview")
parser.add_argument("--profile-output")
args = parser.parse_args()
image_path = Path(args.image)
image = read_color(cv2, image_path)
if image is None:
    raise ValueError(f"Image could not be loaded: {image_path}")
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
    preview = (cv2.resize(image, None, fx=scale, fy=scale,
                          interpolation=cv2.INTER_AREA)
               if scale < 1.0 else image.copy())
    if detection.ruler_bbox_px:
        x, y, w, h = detection.ruler_bbox_px
        cv2.rectangle(preview, (round(x * scale), round(y * scale)),
                      (round((x + w) * scale), round((y + h) * scale)),
                      (30, 210, 70) if detection.accepted else (40, 40, 230), 3)
    label = (f"{detection.effective_dpi:.3f} dpi  "
             f"factor {detection.scale_factor:.7f}  "
             f"{detection.tick_count} ticks") if detection.accepted else detection.reason
    cv2.putText(preview, label, (24, 50), cv2.FONT_HERSHEY_SIMPLEX,
                0.9, (20, 220, 80) if detection.accepted else (40, 40, 230), 2)
    write_image(cv2, args.preview, preview)
if args.profile_output and detection.accepted:
    target = Path(args.profile_output)
    try:
        profile = json.loads(target.read_text(encoding="utf-8")) if target.is_file() else {}
    except Exception:
        profile = {}
    profile.update({
        "schema_version": 2,
        "accepted": True,
        "acquisition_scale_factor": detection.scale_factor,
        "ruler_scale_calibration": result,
    })
    save_calibration_profile(profile, target)
    result["profile_path"] = str(target)
print(json.dumps(result))

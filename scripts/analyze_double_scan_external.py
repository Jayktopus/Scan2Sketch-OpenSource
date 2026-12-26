"""Analyze two 180-degree scans and create a color-coded review overlay."""
from pathlib import Path
import argparse
import json
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import cv2
import numpy as np
from scan2sketch.core.image_io import read_color, write_image
from scan2sketch.core.backends import AnalysisSettings
from scan2sketch.core.calibration import Calibration
from scan2sketch.core.double_scan import compare_rotated_scans
from scan2sketch.core.triple_hybrid_backend import TripleHybridBackend

parser = argparse.ArgumentParser()
parser.add_argument("--primary", required=True)
parser.add_argument("--secondary", required=True)
parser.add_argument("--mm-per-pixel", required=True, type=float)
parser.add_argument("--simplify-mm", required=True, type=float)
parser.add_argument("--output", required=True)
parser.add_argument("--overlay", required=True)
args = parser.parse_args()

backend = TripleHybridBackend(
    ROOT / "build" / "models" / "sam_vit_b_01ec64.pth",
    ROOT / "build" / "models" / "sam_hq_vit_tiny.pth",
)
calibration = Calibration(args.mm_per_pixel, "double-scan")
settings = AnalysisSettings(simplify_tolerance_mm=args.simplify_mm)
primary, primary_mask, _ = backend.analyze_with_mask(
    args.primary, calibration, settings
)
secondary, secondary_mask, _ = backend.analyze_with_mask(
    args.secondary, calibration, settings
)
comparison = compare_rotated_scans(
    cv2, np, primary_mask, secondary_mask, mm_per_pixel=args.mm_per_pixel
)
image = read_color(cv2, args.primary)
stable_edge = cv2.morphologyEx(
    comparison.stable_mask, cv2.MORPH_GRADIENT,
    cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3)),
) > 0
possible_edge = cv2.morphologyEx(
    comparison.possible_mask, cv2.MORPH_GRADIENT,
    cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3)),
) > 0
disagreement = (comparison.possible_mask > 0) ^ (comparison.stable_mask > 0)
overlay = image.copy()
overlay[stable_edge] = (40, 210, 70)
overlay[possible_edge & ~stable_edge] = (0, 210, 255)
overlay[disagreement] = (
    0.55 * overlay[disagreement] + 0.45 * np.asarray((30, 30, 230))
).astype("uint8")
write_image(cv2, args.overlay, overlay)
primary.geometry.metadata["double_scan"] = {
    "secondary_image_path": str(args.secondary),
    "accepted": comparison.accepted,
    "reason": comparison.reason,
    "translation_px": list(comparison.translation_px),
    "disagreement_fraction": comparison.disagreement_fraction,
    "boundary_p95_disagreement_mm": comparison.boundary_p95_disagreement_mm,
    "colors": {
        "stable": "green", "possible": "yellow", "disagreement": "red"
    },
}
Path(args.output).write_text(json.dumps({
    "geometry": json.loads(primary.geometry.to_json()),
    "diagnostics": {
        **primary.diagnostics,
        "double_scan": primary.geometry.metadata["double_scan"],
    },
}), encoding="utf-8")

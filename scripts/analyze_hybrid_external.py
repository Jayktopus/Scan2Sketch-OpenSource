"""JSON CLI boundary for the isolated OpenCV + SAM + Light HQ-SAM runtime."""

from pathlib import Path
import argparse
import json
import sys
import warnings

warnings.filterwarnings("ignore", category=FutureWarning)
warnings.filterwarnings(
    "ignore", category=UserWarning, message=r"Overwriting tiny_vit_.*"
)

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scan2sketch.core.image_io import read_color, write_image
from scan2sketch.core.backends import AnalysisSettings
from scan2sketch.core.calibration import Calibration
from scan2sketch.core.triple_hybrid_backend import TripleHybridBackend
from scan2sketch.core.roi_processing import (
    expand_roi,
    geometry_touches_roi_border,
    localize_inputs,
    locate_analysis_roi,
    translate_roi_result,
)


parser = argparse.ArgumentParser()
parser.add_argument("--image", required=True)
parser.add_argument("--mm-per-pixel", required=True, type=float)
parser.add_argument("--simplify-mm", required=True, type=float)
parser.add_argument("--output", required=True)
parser.add_argument("--mask-output")
parser.add_argument("--preview-output")
parser.add_argument("--mask-edits")
parser.add_argument("--selection-x", type=float)
parser.add_argument("--selection-y", type=float)
arguments = parser.parse_args()
mask_edits = (
    json.loads(Path(arguments.mask_edits).read_text(encoding="utf-8"))
    if arguments.mask_edits
    else []
)
backend = TripleHybridBackend(
    ROOT / "build" / "models" / "sam_vit_b_01ec64.pth",
    ROOT / "build" / "models" / "sam_hq_vit_tiny.pth",
)
calibration = Calibration(
    arguments.mm_per_pixel, "external-hybrid-workflow"
)
settings = AnalysisSettings(
    simplify_tolerance_mm=arguments.simplify_mm
)
cv2, np = backend.opencv.cv2, backend.opencv.np
full_image = read_color(cv2, arguments.image)
if full_image is None:
    raise ValueError(f"Image could not be loaded: {arguments.image}")
full_height, full_width = full_image.shape[:2]
if arguments.preview_output:
    preview_scale = min(1.0, 4096.0 / max(full_width, full_height))
    preview = (
        full_image
        if preview_scale >= 1.0
        else cv2.resize(
            full_image,
            (
                max(1, int(round(full_width * preview_scale))),
                max(1, int(round(full_height * preview_scale))),
            ),
            interpolation=cv2.INTER_AREA,
        )
    )
    Path(arguments.preview_output).parent.mkdir(
        parents=True, exist_ok=True
    )
    if not write_image(
        cv2,
        arguments.preview_output,
        preview,
        [cv2.IMWRITE_JPEG_QUALITY, 92],
    ):
        raise RuntimeError("Correction preview could not be written.")
    if preview is not full_image:
        del preview

global_selection = (
    (arguments.selection_x, arguments.selection_y)
    if arguments.selection_x is not None
    and arguments.selection_y is not None
    else None
)
roi, roi_detection = locate_analysis_roi(
    cv2,
    full_image,
    calibration,
    settings,
    backend.opencv._segment_saturated_object,
    selection_point_px=global_selection,
)
attempts = []
for attempt_index in range(2):
    left, top, right, bottom = roi
    roi_image = full_image[top:bottom, left:right]
    local_edits, local_selection = localize_inputs(
        mask_edits, global_selection, (left, top)
    )
    result, mask, _sources = backend.analyze_with_mask(
        arguments.image,
        calibration,
        settings,
        mask_edits=local_edits,
        selection_point_px=local_selection,
        image_bgr=roi_image,
    )
    touches_border = geometry_touches_roi_border(
        result.geometry,
        right - left,
        bottom - top,
        margin_px=max(3, int(round(1.0 / calibration.mm_per_pixel))),
    )
    attempts.append({
        "roi_px": [left, top, right - left, bottom - top],
        "touches_safety_border": touches_border,
    })
    if not touches_border or attempt_index == 1:
        break
    roi = expand_roi(roi, full_image.shape)

left, top, right, bottom = roi
result.geometry, result.diagnostics = translate_roi_result(
    result.geometry,
    result.diagnostics,
    origin_px=(left, top),
    full_image_height_px=full_height,
    roi_width_px=right - left,
    roi_height_px=bottom - top,
    full_image_size_px=(full_width, full_height),
)
result.geometry.metadata["analysis_roi"]["detection"] = roi_detection
result.geometry.metadata["analysis_roi"]["attempts"] = attempts
result.diagnostics["analysis_roi"] = result.geometry.metadata[
    "analysis_roi"
]
if arguments.mask_output:
    full_mask = np.zeros((full_height, full_width), dtype="uint8")
    full_mask[top:bottom, left:right] = mask
    write_image(cv2, arguments.mask_output, full_mask)
Path(arguments.output).write_text(
    json.dumps(
        {
            "geometry": json.loads(result.geometry.to_json()),
            "diagnostics": result.diagnostics,
        },
        indent=2,
    ),
    encoding="utf-8",
)

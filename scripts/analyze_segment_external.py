"""Reanalyse one contour segment directly from the original scan pixels."""

from pathlib import Path
import argparse
import json
import math
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import cv2
import numpy as np

from scan2sketch.core.image_io import read_color

parser = argparse.ArgumentParser()
parser.add_argument("--image", required=True)
parser.add_argument("--points", required=True)
parser.add_argument("--guide")
parser.add_argument("--mm-per-pixel", required=True, type=float)
parser.add_argument("--quality", choices=("fast", "precise", "maximum"), required=True)
parser.add_argument("--output", required=True)
args = parser.parse_args()

image = read_color(cv2, args.image)
if image is None:
    raise ValueError(f"Image could not be loaded: {args.image}")
gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY).astype("float32") / 255.0
points_mm = np.asarray(json.loads(Path(args.points).read_text(encoding="utf-8")), dtype="float64")
if len(points_mm) < 3:
    raise ValueError("Local image analysis needs at least three contour points.")
height = image.shape[0]
points_px = np.column_stack((
    points_mm[:, 0] / args.mm_per_pixel,
    height - 1 - points_mm[:, 1] / args.mm_per_pixel,
))
source_points_px = points_px.copy()


def resample_polyline(points, count):
    if len(points) < 2:
        return points
    lengths = np.linalg.norm(np.diff(points, axis=0), axis=1)
    cumulative = np.concatenate(([0.0], np.cumsum(lengths)))
    if cumulative[-1] <= 1e-9:
        return np.repeat(points[:1], count, axis=0)
    targets = np.linspace(0.0, cumulative[-1], count)
    return np.column_stack([
        np.interp(targets, cumulative, points[:, axis]) for axis in range(2)
    ])


guided_by_user = False
if args.guide:
    guide_mm = np.asarray(
        json.loads(Path(args.guide).read_text(encoding="utf-8")), dtype="float64"
    )
    if len(guide_mm) >= 2:
        guide_px = np.column_stack((
            guide_mm[:, 0] / args.mm_per_pixel,
            height - 1 - guide_mm[:, 1] / args.mm_per_pixel,
        ))
        direct = np.linalg.norm(guide_px[0] - points_px[0]) + np.linalg.norm(guide_px[-1] - points_px[-1])
        reverse = np.linalg.norm(guide_px[-1] - points_px[0]) + np.linalg.norm(guide_px[0] - points_px[-1])
        if reverse < direct:
            guide_px = guide_px[::-1]
        points_px = resample_polyline(guide_px, len(points_px))
        points_px[0] = source_points_px[0]
        points_px[-1] = source_points_px[-1]
        guided_by_user = True

settings = {
    "fast": (0.70, 0.50, (0.06,)),
    "precise": (1.10, 0.35, (0.025, 0.060, 0.140)),
    "maximum": (1.50, 0.25, (0.020, 0.045, 0.090, 0.180)),
}
search_mm, step_px, scales_mm = settings[args.quality]
if guided_by_user:
    # The stroke chooses the intended edge band; CV only refines locally and
    # cannot jump back to a parallel shadow several tenths away.
    search_mm = min(search_mm, 0.45)
offsets_px = np.arange(
    -search_mm / args.mm_per_pixel,
    search_mm / args.mm_per_pixel + step_px,
    step_px,
)

tangents = np.empty_like(points_px)
tangents[1:-1] = points_px[2:] - points_px[:-2]
tangents[0] = points_px[1] - points_px[0]
tangents[-1] = points_px[-1] - points_px[-2]
tangent_lengths = np.linalg.norm(tangents, axis=1)
tangents /= np.maximum(tangent_lengths[:, None], 1e-9)
normals = np.column_stack((-tangents[:, 1], tangents[:, 0]))

profiles = []
for point, normal in zip(points_px, normals):
    coordinates = point[None, :] + offsets_px[:, None] * normal[None, :]
    profile = cv2.remap(
        gray,
        coordinates[:, 0].astype("float32")[None, :],
        coordinates[:, 1].astype("float32")[None, :],
        cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_REFLECT101,
    )[0]
    profiles.append(profile)
profiles = np.asarray(profiles)

multi_scale = []
for scale_mm in scales_mm:
    sigma = max(0.55, scale_mm / args.mm_per_pixel)
    smoothed = cv2.GaussianBlur(profiles, (0, 0), sigmaX=sigma, sigmaY=0)
    multi_scale.append(np.abs(np.gradient(smoothed, offsets_px, axis=1)))
energy = np.mean(multi_scale, axis=0)
strongest = offsets_px[np.argmax(energy, axis=1)]
stable = strongest[1:-1] if len(strongest) > 2 else strongest
band_offsets = np.percentile(stable, (25, 50, 75))

candidates = []
used = []
for band_index, band_px in enumerate(band_offsets):
    if any(abs(band_px - previous) * args.mm_per_pixel < 0.035 for previous in used):
        continue
    used.append(float(band_px))
    local_radius_px = max(1.0, 0.14 / args.mm_per_pixel)
    selected_offsets = []
    strengths = []
    for row in energy:
        indices = np.flatnonzero(np.abs(offsets_px - band_px) <= local_radius_px)
        local_index = indices[int(np.argmax(row[indices]))]
        selected_offsets.append(float(offsets_px[local_index]))
        strengths.append(float(row[local_index]))
    selected_offsets = np.asarray(selected_offsets)
    # Robust one-dimensional regularization keeps a consistent physical edge
    # band while retaining genuine broad curvature from the source contour.
    window = 3 if args.quality == "fast" else 5 if args.quality == "precise" else 7
    smooth_offsets = cv2.GaussianBlur(
        selected_offsets[None, :].astype("float32"),
        (window, 1), 0,
    )[0].astype("float64")
    smooth_offsets[0] = 0.0
    smooth_offsets[-1] = 0.0
    shifted_px = points_px + normals * smooth_offsets[:, None]
    shifted_px[0] = source_points_px[0]
    shifted_px[-1] = source_points_px[-1]
    shifted_mm = np.column_stack((
        shifted_px[:, 0] * args.mm_per_pixel,
        (height - 1 - shifted_px[:, 1]) * args.mm_per_pixel,
    ))
    displacement_mm = np.linalg.norm(
        shifted_px - source_points_px, axis=1
    ) * args.mm_per_pixel
    spread_mm = float(np.std(selected_offsets - smooth_offsets) * args.mm_per_pixel)
    candidates.append({
        "id_suffix": f"image-edge-{args.quality}-{band_index}",
        "kind": "image_edge",
        "points_mm": shifted_mm.tolist(),
        "maximum_displacement_mm": float(np.max(displacement_mm)),
        "rms_residual_mm": spread_mm,
        "uncertainty_mm": max(args.mm_per_pixel * 0.35, spread_mm),
        "edge_strength": float(np.median(strengths)),
        "element_count": max(1, len(shifted_mm) - 1),
        "provenance": f"original-scan-multiscale-edge-{args.quality}",
        "guided_by_user": guided_by_user,
    })

Path(args.output).write_text(
    json.dumps({"quality": args.quality, "candidates": candidates}, indent=2),
    encoding="utf-8",
)

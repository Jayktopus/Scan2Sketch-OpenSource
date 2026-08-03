"""Persistent scanner calibration profiles and neutral-geometry correction."""

from __future__ import annotations

from copy import deepcopy
import json
import os
from pathlib import Path
import tempfile

from .distortion_calibration import DistortionMap
from ..platform_paths import user_data_root
from .models import (
    ArcSegmentMM,
    BSplineSegmentMM,
    CircleMM,
    LineSegmentMM,
    PointMM,
)


def default_profile_path():
    override = os.environ.get("SCAN2SKETCH_CALIBRATION_PROFILE")
    if override:
        return Path(override)
    try:
        import FreeCAD as App
        base = Path(App.getUserAppDataDir())
    except ImportError:
        base = user_data_root() / "FreeCAD"
    return base / "Scan2Sketch" / "scanner_calibration.json"


def load_calibration_profile(path=None):
    target = Path(path) if path else default_profile_path()
    if not target.is_file():
        return None
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError, TypeError, ValueError):
        # A power loss or interrupted update must relock calibration, never
        # prevent Scan2Sketch or its workbench from starting.
        return None
    if not isinstance(payload, dict):
        return None
    if not payload.get("accepted") or int(payload.get("schema_version", 0)) not in (1, 2):
        return None
    if "distortion_map" not in payload and "acquisition_scale_factor" not in payload:
        return None
    result = {**payload, "path": str(target)}
    if "distortion_map" in payload:
        result["map"] = DistortionMap.from_dict(payload["distortion_map"])
    return result


def save_calibration_profile(payload, path=None):
    """Atomically persist a validated calibration profile."""
    target = Path(path) if path else default_profile_path()
    if not isinstance(payload, dict):
        raise TypeError("Calibration profile must be a dictionary.")
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=target.name + ".", suffix=".tmp", dir=str(target.parent)
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(payload, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
    finally:
        if temporary.exists():
            temporary.unlink()
    return target


def profile_scale_factor(profile, nominal_dpi=None):
    """Return measured pixels-per-mm / nominal pixels-per-mm."""
    if not profile:
        return 1.0
    points = profile.get("dpi_scale_curve") or []
    valid = sorted(
        (float(item["nominal_dpi"]), float(item["scale_factor"]))
        for item in points
        if 0.90 <= float(item.get("scale_factor", 0.0)) <= 1.10
    )
    if valid and nominal_dpi is not None:
        dpi = float(nominal_dpi)
        if dpi <= valid[0][0]:
            return valid[0][1]
        if dpi >= valid[-1][0]:
            return valid[-1][1]
        for (left_dpi, left_factor), (right_dpi, right_factor) in zip(valid, valid[1:]):
            if left_dpi <= dpi <= right_dpi:
                fraction = (dpi - left_dpi) / (right_dpi - left_dpi)
                return left_factor + fraction * (right_factor - left_factor)
    value = float(profile.get("acquisition_scale_factor", 1.0))
    if value == 1.0 and profile.get("requested_dpi") and profile.get("effective_dpi"):
        value = float(profile["effective_dpi"]) / float(profile["requested_dpi"])
    return value if 0.90 <= value <= 1.10 else 1.0


def has_usable_calibration(profile=None):
    """A usable setup must contain a measured physical scale, not just DPI text."""
    value = profile if profile is not None else load_calibration_profile()
    if not value:
        return False
    if value.get("dpi_scale_curve"):
        return True
    if value.get("acquisition_scale_factor") is not None:
        return 0.90 <= float(value["acquisition_scale_factor"]) <= 1.10
    return bool(value.get("requested_dpi") and value.get("effective_dpi"))


def calibrated_image_point_mm(
    x_px, y_px, mm_per_pixel, image_height_px, *, profile=None
):
    """Map a top-origin image point into the calibrated geometry XY frame."""
    scale = float(mm_per_pixel)
    x_px, y_px = float(x_px), float(y_px)
    if profile is None or "map" not in profile:
        return PointMM(
            x_px * scale,
            (float(image_height_px) - 1.0 - y_px) * scale,
        )
    corrected_x, corrected_y_top = profile["map"].corrected_mm(
        x_px, y_px, scale
    )
    return PointMM(
        corrected_x,
        (float(image_height_px) - 1.0) * scale - corrected_y_top,
    )


def apply_profile_to_geometry(
    geometry,
    profile,
    *,
    image_height_px,
    image_origin_px=(0, 0),
):
    """Correct neutral geometry while retaining provenance and reversibility."""
    result = deepcopy(geometry)
    if "map" not in profile:
        return result
    distortion = profile["map"]
    scale = geometry.mm_per_pixel
    origin_x_px, origin_y_px = map(float, image_origin_px)
    nominal_bottom_global_mm = (
        origin_y_px + image_height_px - 1
    ) * scale

    def point(value):
        x_px = origin_x_px + value.x_mm / scale
        y_top_px = (
            origin_y_px + image_height_px - 1 - value.y_mm / scale
        )
        corrected_x, corrected_y_top = distortion.corrected_mm(
            x_px, y_top_px, scale
        )
        return PointMM(
            corrected_x - origin_x_px * scale,
            nominal_bottom_global_mm - corrected_y_top,
        )

    for loop in result.outer_loops + result.inner_loops:
        loop.points = [point(value) for value in loop.points]
    for loop in result.segment_loops:
        corrected_segments = []
        for segment in loop.segments:
            if isinstance(segment, LineSegmentMM):
                corrected_segments.append(
                    LineSegmentMM(point(segment.start), point(segment.end))
                )
            elif isinstance(segment, ArcSegmentMM):
                corrected_segments.append(
                    ArcSegmentMM(
                        point(segment.start),
                        point(segment.midpoint),
                        point(segment.end),
                    )
                )
            elif isinstance(segment, BSplineSegmentMM):
                def transformed_tangent(value, anchor):
                    if value is None:
                        return None
                    transformed_anchor = point(anchor)
                    transformed_tip = point(PointMM(
                        anchor.x_mm + value.x_mm,
                        anchor.y_mm + value.y_mm,
                    ))
                    return PointMM(
                        transformed_tip.x_mm - transformed_anchor.x_mm,
                        transformed_tip.y_mm - transformed_anchor.y_mm,
                    )
                corrected_segments.append(
                    BSplineSegmentMM(
                        tuple(point(value) for value in segment.interpolation_points),
                        segment.periodic,
                        transformed_tangent(
                            segment.initial_tangent,
                            segment.interpolation_points[0],
                        ),
                        transformed_tangent(
                            segment.final_tangent,
                            segment.interpolation_points[-1],
                        ),
                    )
                )
        loop.segments = corrected_segments
    corrected_circles = []
    maximum_anisotropy = 0.0
    for circle in result.circles:
        center = point(circle.center)
        x_radius_point = point(
            PointMM(circle.center.x_mm + circle.radius_mm, circle.center.y_mm)
        )
        y_radius_point = point(
            PointMM(circle.center.x_mm, circle.center.y_mm + circle.radius_mm)
        )
        radius_x = abs(x_radius_point.x_mm - center.x_mm)
        radius_y = abs(y_radius_point.y_mm - center.y_mm)
        maximum_anisotropy = max(maximum_anisotropy, abs(radius_x - radius_y))
        corrected_circles.append(
            CircleMM(
                center,
                0.5 * (radius_x + radius_y),
                circle.is_hole,
                circle.rms_residual_mm,
                circle.max_residual_mm,
            )
        )
    result.circles = corrected_circles

    def point_dict(value):
        corrected = point(PointMM(float(value["x_mm"]), float(value["y_mm"])))
        value["x_mm"], value["y_mm"] = corrected.x_mm, corrected.y_mm

    for proposal in result.metadata.get("primitive_proposals", []):
        if proposal.get("kind") == "outer_regular_polygon":
            polygon = proposal["polygon"]
            for vertex in polygon.get("vertices", []):
                point_dict(vertex)
            point_dict(polygon["center"])
            continue
        primitive = proposal.get("circle") or proposal.get("line")
        if not primitive:
            continue
        if proposal.get("circle") and primitive.get("radius_mm") is not None:
            original_center = PointMM(
                float(primitive["center"]["x_mm"]),
                float(primitive["center"]["y_mm"]),
            )
            original_radius = float(primitive["radius_mm"])
            corrected_center = point(original_center)
            corrected_radius_point = point(
                PointMM(
                    original_center.x_mm + original_radius,
                    original_center.y_mm,
                )
            )
            primitive["center"] = {
                "x_mm": corrected_center.x_mm,
                "y_mm": corrected_center.y_mm,
            }
            primitive["radius_mm"] = abs(
                corrected_radius_point.x_mm - corrected_center.x_mm
            )
            continue
        for key in ("center", "start", "end", "midpoint"):
            if key in primitive:
                point_dict(primitive[key])
    result.metadata["scanner_distortion_calibration"] = {
        "applied": True,
        "profile_path": profile.get("path"),
        "profile_effective_dpi": profile.get("effective_dpi"),
        "profile_rms_mm": profile.get("distortion_rms_mm"),
        "maximum_circle_anisotropy_mm": maximum_anisotropy,
    }
    return result

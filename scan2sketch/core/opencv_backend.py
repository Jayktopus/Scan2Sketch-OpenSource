"""Optional OpenCV prototype backend.

This module is importable without OpenCV; construction reports a clear error when
the isolated prototype dependency is missing.
"""

from __future__ import annotations

import math
import zlib
from pathlib import Path

from .image_io import read_color, write_image
from .backends import AnalysisResult, AnalysisSettings
from .calibration import Calibration
from .models import CircleMM, ContourLoop, PointMM, ScanGeometry
from .primitive_fitting import fit_regular_polygon, refine_circle
from .validation import signed_area, validate_scan_geometry
from .opencv_stability import analyze_stability
from .boundary_refinement import refine_stability_to_edges
from .circle_stability import analyze_circle_stability
from .correction_model import build_correction_sections


def _simplify_without_removing_foreground(cv2, np, contour, epsilon_px):
    """Simplify an outer contour while retaining every detected mask pixel.

    Ramer-Douglas-Peucker bounds line distance, but it does not distinguish
    between an outward shortcut and a chord that removes material.  Recheck
    each candidate as a filled region and reduce the tolerance until the
    candidate fully covers the measured silhouette.
    """
    x, y, width, height = cv2.boundingRect(contour)
    padding = max(3, int(math.ceil(epsilon_px)) + 2)
    shifted = contour.copy()
    shifted[:, 0, 0] -= x - padding
    shifted[:, 0, 1] -= y - padding
    shape = (height + 2 * padding, width + 2 * padding)
    source = np.zeros(shape, dtype="uint8")
    cv2.fillPoly(source, [shifted], 255)
    source_area = max(1, int(np.count_nonzero(source)))
    attempts = []
    tolerance = float(epsilon_px)
    selected = shifted
    for _attempt in range(12):
        candidate = cv2.approxPolyDP(shifted, tolerance, True)
        filled = np.zeros_like(source)
        cv2.fillPoly(filled, [candidate], 255)
        removed = (source > 0) & (filled == 0)
        removed_pixels = int(np.count_nonzero(removed))
        if removed_pixels:
            distance_to_candidate = cv2.distanceTransform(
                (filled == 0).astype("uint8"), cv2.DIST_L2, 5
            )
            maximum_inward_px = float(distance_to_candidate[removed].max())
        else:
            maximum_inward_px = 0.0
        removed_fraction = removed_pixels / source_area
        attempts.append(
            {
                "epsilon_px": tolerance,
                "point_count": int(len(candidate)),
                "removed_pixels": removed_pixels,
                "removed_fraction": removed_fraction,
                "maximum_inward_px": maximum_inward_px,
            }
        )
        selected = candidate
        # A one-raster-pixel ambiguity is the physical resolution limit of the
        # binary mask.  Requiring literal zero loss makes long organic parts
        # retain thousands of pixel steps and can invalidate CAD offsets.
        if maximum_inward_px <= 1.5 and removed_fraction <= 0.005:
            break
        tolerance *= 0.5
    selected = selected.copy()
    selected[:, 0, 0] += x - padding
    selected[:, 0, 1] += y - padding
    return selected, {
        "requested_epsilon_px": float(epsilon_px),
        "selected_epsilon_px": attempts[-1]["epsilon_px"],
        "removed_pixels": attempts[-1]["removed_pixels"],
        "maximum_inward_px": attempts[-1]["maximum_inward_px"],
        "attempts": attempts,
    }


class OpenCVBackend:
    name = "opencv-prototype"

    def __init__(self):
        try:
            import cv2
            import numpy as np
        except ImportError as exc:
            raise RuntimeError(
                "OpenCV ist nur in der isolierten Testumgebung verfügbar."
            ) from exc
        self.cv2 = cv2
        self.np = np
        self._hole_circle_cache = {}

    @staticmethod
    def _touches_border(stats, width: int, height: int, margin: int) -> bool:
        x, y, box_width, box_height, _area = [int(value) for value in stats]
        return (
            x <= margin
            or y <= margin
            or x + box_width >= width - margin
            or y + box_height >= height - margin
        )

    def _segment_saturated_object(
        self, image, settings, calibration, selection_point_px=None
    ):
        cv2 = self.cv2
        np = self.np
        minimum_area_px = settings.minimum_component_area_mm2 / (calibration.mm_per_pixel**2)
        hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
        lab = cv2.cvtColor(image, cv2.COLOR_BGR2LAB).astype("float32")
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY).astype("float32")
        border_lab = np.concatenate((lab[0], lab[-1], lab[:, 0], lab[:, -1]))
        border_gray = np.concatenate((gray[0], gray[-1], gray[:, 0], gray[:, -1]))
        background_lab = np.median(border_lab, axis=0)
        background_gray = float(np.median(border_gray))
        local_background = cv2.GaussianBlur(gray, (0, 0), 45.0)
        local_intensity_delta = np.abs(gray - local_background)
        strategies = [
            ("saturation", hsv[:, :, 1] > settings.saturation_threshold),
            ("color-distance", np.linalg.norm(lab - background_lab, axis=2) > 18.0),
            ("intensity-distance", np.abs(gray - background_gray) > 18.0),
            ("local-contrast", local_intensity_delta > 12.0),
        ]
        all_candidates = []
        selectable_with_masks = []
        for strategy, raw_mask in strategies:
            mask = raw_mask.astype("uint8") * 255
            # Flatbed scans commonly contain a dark lid/glass frame along one
            # image edge. A soft object shadow can connect the real part to
            # that frame, after which the complete (and usually largest)
            # component used to be rejected as border-touching. Border-
            # touching geometry is unsupported anyway, so remove a narrow
            # physical frame guard before connected-component extraction.
            height, width = mask.shape
            frame_guard = max(
                int(settings.border_margin_px) + 1,
                int(round(min(width, height) * 0.006)),
            )
            frame_guard = min(frame_guard, max(1, min(width, height) // 20))
            mask[:frame_guard, :] = 0
            mask[-frame_guard:, :] = 0
            mask[:, :frame_guard] = 0
            mask[:, -frame_guard:] = 0
            close_size = 21 if strategy == "local-contrast" else 11
            mask = cv2.morphologyEx(
                mask,
                cv2.MORPH_CLOSE,
                cv2.getStructuringElement(
                    cv2.MORPH_ELLIPSE, (close_size, close_size)
                ),
            )
            mask = cv2.morphologyEx(
                mask,
                cv2.MORPH_OPEN,
                cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3)),
            )
            # Morphology can regrow one pixel into the protected frame.
            mask[:frame_guard, :] = 0
            mask[-frame_guard:, :] = 0
            mask[:, :frame_guard] = 0
            mask[:, -frame_guard:] = 0
            count, labels, stats, centroids = cv2.connectedComponentsWithStats(mask)
            strategy_candidates = []
            for index in range(1, count):
                area = int(stats[index, cv2.CC_STAT_AREA])
                if area < minimum_area_px:
                    continue
                candidate = {
                    "label": index,
                    "strategy": strategy,
                    "area_px": area,
                    "bbox_px": [int(value) for value in stats[index, :4]],
                    "centroid_px": [float(value) for value in centroids[index]],
                    "touches_border": self._touches_border(
                        stats[index], width, height, settings.border_margin_px
                    ),
                }
                strategy_candidates.append(candidate)
                all_candidates.append(candidate)
                # A local-contrast mask can describe most of a gently shaded
                # scanner bed after the frame guard is removed. It is not a
                # selectable object and would swallow click selection as well.
                background_sized = area >= width * height * 0.48
                if not candidate["touches_border"] and not background_sized:
                    x, y, box_width, box_height = candidate["bbox_px"]
                    roi_labels = labels[
                        y : y + box_height, x : x + box_width
                    ]
                    selectable_with_masks.append(
                        (
                            candidate,
                            (roi_labels == index).astype("uint8") * 255,
                        )
                    )
        if not selectable_with_masks:
            raise ValueError("Keine geeignete, vom Bildrand getrennte Region erkannt.")
        # The first successful colour strategy may cover only a printed or shiny
        # subsection. Compare all strategies before choosing the full component.
        if selection_point_px is None:
            selected, component = max(
                selectable_with_masks, key=lambda item: item[0]["area_px"]
            )
        else:
            target_x = round(float(selection_point_px[0]))
            target_y = round(float(selection_point_px[1]))
            height, width = image.shape[:2]
            if not (0 <= target_x < width and 0 <= target_y < height):
                raise ValueError("Der Auswahlpunkt liegt außerhalb des Bildes.")
            hits = [
                item
                for item in selectable_with_masks
                if (
                    item[0]["bbox_px"][0] <= target_x
                    < item[0]["bbox_px"][0] + item[0]["bbox_px"][2]
                    and item[0]["bbox_px"][1] <= target_y
                    < item[0]["bbox_px"][1] + item[0]["bbox_px"][3]
                    and item[1][
                        target_y - item[0]["bbox_px"][1],
                        target_x - item[0]["bbox_px"][0],
                    ] != 0
                )
            ]
            if not hits:
                raise ValueError(
                    "Am angeklickten Punkt wurde keine geeignete Objektregion erkannt."
                )
            selected, component = max(hits, key=lambda item: item[0]["area_px"])
            selected = dict(selected)
            selected["selected_by_click"] = True
            selected["selection_point_px"] = [float(target_x), float(target_y)]
        full_component = np.zeros(image.shape[:2], dtype="uint8")
        x, y, box_width, box_height = selected["bbox_px"]
        full_component[y : y + box_height, x : x + box_width] = component
        component = full_component
        return component, selected, all_candidates

    def apply_mask_edits(self, mask, edits, calibration):
        """Apply explicit, auditable circular add/remove operations."""
        result = mask.astype("uint8").copy()
        for edit in edits or []:
            operation = edit.get("operation")
            if operation not in {"add", "remove"}:
                raise ValueError("Unbekannte Maskenkorrektur.")
            radius_mm = float(edit.get("radius_mm", 0.0))
            if radius_mm <= 0:
                raise ValueError("Der Werkzeugradius muss größer als 0 mm sein.")
            center = (
                round(float(edit["x_px"])),
                round(float(edit["y_px"])),
            )
            radius_px = max(
                1,
                round(
                    float(edit.get("radius_px", radius_mm / calibration.mm_per_pixel))
                ),
            )
            self.cv2.circle(
                result,
                center,
                radius_px,
                255 if operation == "add" else 0,
                -1,
            )
        return result

    def _fit_hole_circle(self, image, bbox, calibration, target_px=None):
        cv2 = self.cv2
        np = self.np
        x, y, width, height = bbox
        gray = cv2.cvtColor(image[y : y + height, x : x + width], cv2.COLOR_BGR2GRAY)
        cache_key = (
            zlib.crc32(gray.tobytes()),
            tuple(map(int, bbox)),
            image.shape[:2],
            round(float(calibration.mm_per_pixel), 12),
            None if target_px is None else tuple(round(float(v), 3) for v in target_px),
        )
        cached = self._hole_circle_cache.get(cache_key)
        if cached is not None:
            circle, diagnostics = cached
            return circle, {**diagnostics, "cache_hit": True}
        blurred = cv2.GaussianBlur(gray, (5, 5), 1.2)
        # Hough only proposes a coarse centre/radius. Running it at 1200 dpi is
        # cubic-ish expensive and adds no metrology because the selected circle
        # is refined again against original-resolution edge samples below.
        hough_scale = 1.0
        if hough_scale < 0.999:
            hough_gray = cv2.resize(
                blurred,
                None,
                fx=hough_scale,
                fy=hough_scale,
                interpolation=cv2.INTER_AREA,
            )
        else:
            hough_gray = blurred
        hough_height, hough_width = hough_gray.shape
        minimum_radius = max(3, round(min(hough_width, hough_height) * 0.06))
        # A hole must be materially smaller than the selected object's outer
        # silhouette. The former 0.36 limit admitted a round washer's complete
        # outer edge as a false "hole" candidate.
        maximum_radius = max(
            minimum_radius + 1,
            round(min(hough_width, hough_height) * 0.31),
        )
        circles = cv2.HoughCircles(
            hough_gray,
            cv2.HOUGH_GRADIENT,
            dp=1,
            minDist=max(8, min(hough_width, hough_height) // 6),
            param1=100,
            param2=25,
            minRadius=minimum_radius,
            maxRadius=maximum_radius,
        )
        if circles is None:
            return None, {"circle_candidates": 0}
        target = (
            np.array([
                float(target_px[0] - x) * hough_scale,
                float(target_px[1] - y) * hough_scale,
            ])
            if target_px is not None
            else np.array([hough_width / 2.0, hough_height / 2.0])
        )
        candidates = [tuple(float(value) for value in circle) for circle in circles[0]]
        # Prefer a circle close to the object centre; radius is only a secondary tie-breaker.
        local_x, local_y, radius = min(
            candidates,
            key=lambda circle: (
                float(np.linalg.norm(np.array(circle[:2]) - target)),
                -circle[2],
            ),
        )
        local_x /= hough_scale
        local_y /= hough_scale
        radius /= hough_scale
        edges = cv2.Canny(blurred, 60, 140)
        edge_y, edge_x = np.nonzero(edges)
        distances = np.sqrt((edge_x - local_x) ** 2 + (edge_y - local_y) ** 2)
        near = distances[np.abs(distances - radius) <= 2.5]
        if len(near) == 0:
            rms_mm = max_mm = None
        else:
            residuals_mm = (near - radius) * calibration.mm_per_pixel
            rms_mm = float(np.sqrt(np.mean(residuals_mm**2)))
            max_mm = float(np.max(np.abs(residuals_mm)))
        circle = CircleMM(
            center=PointMM(
                (x + local_x) * calibration.mm_per_pixel,
                (image.shape[0] - 1 - (y + local_y)) * calibration.mm_per_pixel,
            ),
            radius_mm=radius * calibration.mm_per_pixel,
            is_hole=True,
            rms_residual_mm=rms_mm,
            max_residual_mm=max_mm,
        )
        edge_points_mm = [
            PointMM(
                (x + float(edge_x)) * calibration.mm_per_pixel,
                (image.shape[0] - 1 - (y + float(edge_y))) * calibration.mm_per_pixel,
            )
            for edge_x, edge_y, keep in zip(edge_x, edge_y, abs(distances - radius) <= 2.5)
            if keep
        ]
        refined = refine_circle(edge_points_mm, circle) if len(edge_points_mm) >= 6 else circle
        diagnostics = {
            "circle_candidates": len(candidates),
            "circle_center_px": [x + local_x, y + local_y],
            "circle_radius_px": radius,
            "hough_scale": hough_scale,
            "hough_effective_dpi": (
                25.4 / calibration.mm_per_pixel * hough_scale
            ),
            "circle_edge_samples": int(len(near)),
            "circle_refined": len(edge_points_mm) >= 6,
            "circle_refined_center_mm": [refined.center.x_mm, refined.center.y_mm],
            "circle_refined_radius_mm": refined.radius_mm,
            "circle_refined_rms_residual_mm": refined.rms_residual_mm,
            "circle_refined_max_residual_mm": refined.max_residual_mm,
        }
        self._hole_circle_cache[cache_key] = (refined, diagnostics)
        if len(self._hole_circle_cache) > 8:
            self._hole_circle_cache.pop(next(iter(self._hole_circle_cache)))
        return refined, {**diagnostics, "cache_hit": False}

    def fit_stable_hole_circle(self, image, bbox, calibration, target_px=None):
        """Return a measured circle and stability evidence for hybrid backends."""
        circle, diagnostics = self._fit_hole_circle(
            image, bbox, calibration, target_px=target_px
        )
        if circle is None:
            return None, None, diagnostics
        try:
            stability = analyze_circle_stability(
                self.cv2, self.np, image, bbox, calibration, circle
            )
            return stability.circle, stability, diagnostics
        except ValueError as exc:
            diagnostics["circle_stability_error"] = str(exc)
            return circle, None, diagnostics

    def fit_center_anchored_hole_circle(
        self, image, bbox, calibration, center_px, initial_radius_mm
    ):
        """Fit a circular edge while keeping a trusted symmetry centre fixed."""
        cv2, np = self.cv2, self.np
        x, y, width, height = [int(value) for value in bbox]
        gray = cv2.cvtColor(image[y : y + height, x : x + width], cv2.COLOR_BGR2GRAY)
        edges = cv2.Canny(cv2.GaussianBlur(gray, (0, 0), 1.2), 45, 110)
        edge_y, edge_x = np.nonzero(edges)
        local_x = float(center_px[0]) - x
        local_y = float(center_px[1]) - y
        distances = np.hypot(edge_x - local_x, edge_y - local_y)
        angles = np.arctan2(edge_y - local_y, edge_x - local_x) % (2.0 * math.pi)
        initial_px = float(initial_radius_mm / calibration.mm_per_pixel)
        candidates = []
        for radius in np.arange(max(3.0, initial_px * 0.72), initial_px * 1.35, 0.5):
            keep = np.abs(distances - radius) <= 1.5
            if not np.any(keep):
                continue
            occupied = np.unique(
                np.floor(angles[keep] / (2.0 * math.pi) * 36).astype(int)
            )
            coverage = float(len(occupied) / 36.0)
            radial = distances[keep]
            rms_px = float(np.sqrt(np.mean((radial - radius) ** 2)))
            candidates.append((coverage - 0.03 * rms_px, coverage, radius, radial))
        if not candidates:
            return None, {"accepted": False, "reason": "no_edge_candidates"}
        _score, coverage, radius, radial = max(candidates, key=lambda item: item[0])
        if coverage < 0.70:
            return None, {"accepted": False, "coverage": coverage}
        radius = float(np.median(radial))
        residuals_mm = (radial - radius) * calibration.mm_per_pixel
        circle = CircleMM(
            PointMM(
                float(center_px[0]) * calibration.mm_per_pixel,
                float(image.shape[0] - 1 - center_px[1]) * calibration.mm_per_pixel,
            ),
            radius * calibration.mm_per_pixel,
            is_hole=True,
            rms_residual_mm=float(np.sqrt(np.mean(residuals_mm**2))),
            max_residual_mm=float(np.max(np.abs(residuals_mm))),
        )
        return circle, {
            "accepted": True,
            "coverage": coverage,
            "radius_px": radius,
            "center_px": [float(center_px[0]), float(center_px[1])],
        }

    def refine_circle_to_material_envelope(
        self,
        image,
        calibration,
        circle,
        *,
        maximum_search_mm=0.65,
    ):
        """Select the material-preserving edge from concentric image edges.

        A polished or chamfered part commonly produces two strong circular
        edges.  A generic strongest-edge fit can consequently cut into the
        material: it chooses the inner bevel for an outside boundary or the
        outer bevel for a hole.  Scan2Sketch's silhouette convention is the
        opposite and deterministic: use the outermost supported edge outside
        the part and the innermost supported edge around a hole.

        The centre remains fixed.  This prevents text, one-sided reflections
        and thread highlights from moving an otherwise symmetric circle.
        """
        cv2, np = self.cv2, self.np
        if circle is None or circle.radius_mm <= 0 or calibration.mm_per_pixel <= 0:
            return circle, {"accepted": False, "reason": "invalid_circle"}
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY).astype("float32")
        gray = cv2.GaussianBlur(gray, (0, 0), 1.0)
        gradient_x = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
        gradient_y = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
        center_x = circle.center.x_mm / calibration.mm_per_pixel
        center_y = image.shape[0] - 1 - circle.center.y_mm / calibration.mm_per_pixel
        initial_radius_px = circle.radius_mm / calibration.mm_per_pixel
        search_px = min(
            maximum_search_mm / calibration.mm_per_pixel,
            initial_radius_px * 0.18,
            96.0,
        )
        if search_px < 1.0:
            return circle, {"accepted": False, "reason": "search_too_small"}
        offsets = np.arange(-search_px, search_px + 0.001, 0.25)
        angles = np.linspace(0.0, 2.0 * math.pi, 720, endpoint=False).astype("float32")
        cosine, sine = np.cos(angles), np.sin(angles)
        raw_scores = []
        coverages = []
        for offset in offsets:
            radius = initial_radius_px + float(offset)
            map_x = (center_x + radius * cosine).reshape(1, -1).astype("float32")
            map_y = (center_y + radius * sine).reshape(1, -1).astype("float32")
            radial = (
                cv2.remap(gradient_x, map_x, map_y, cv2.INTER_LINEAR) * cosine
                + cv2.remap(gradient_y, map_x, map_y, cv2.INTER_LINEAR) * sine
            )
            magnitude = np.abs(radial).ravel()
            raw_scores.append(float(np.median(magnitude)))
            coverages.append(float(np.mean(magnitude >= 24.0)))
        scores = np.convolve(
            np.asarray(raw_scores, dtype="float64"),
            np.asarray([1.0, 2.0, 3.0, 2.0, 1.0]) / 9.0,
            mode="same",
        )
        peak_indices = [
            index
            for index in range(2, len(scores) - 2)
            if scores[index] >= scores[index - 1]
            and scores[index] >= scores[index + 1]
        ]
        strongest = float(np.max(scores))
        supported = [
            index
            for index in peak_indices
            if scores[index] >= max(24.0, strongest * 0.42)
            and coverages[index] >= 0.52
        ]
        supported_candidates = [
            {
                "radius_mm": circle.radius_mm + float(offsets[index]) * calibration.mm_per_pixel,
                "offset_mm": float(offsets[index]) * calibration.mm_per_pixel,
                "edge_score": float(scores[index]),
                "angular_coverage": float(coverages[index]),
            }
            for index in supported
        ]
        if not supported:
            return circle, {
                "accepted": False,
                "reason": "no_supported_material_edge",
                "strongest_score": strongest,
                "supported_candidates": supported_candidates,
            }
        selected = min(supported) if circle.is_hole else max(supported)
        movement_px = float(offsets[selected])
        movement_mm = movement_px * calibration.mm_per_pixel
        # The envelope rule must never remove material. A hole may only shrink
        # and an outside circle may only grow. Large hole changes are typically
        # a chamfer/thread ambiguity and require explicit visual confirmation.
        direction_is_safe = movement_mm <= 0.0 if circle.is_hole else movement_mm >= 0.0
        automatic_limit_mm = 0.25 if circle.is_hole else 0.50
        if not direction_is_safe or abs(movement_mm) > automatic_limit_mm:
            return circle, {
                "accepted": False,
                "reason": (
                    "opposite_to_material_envelope"
                    if not direction_is_safe
                    else "ambiguous_large_adjustment"
                ),
                "strategy": "innermost" if circle.is_hole else "outermost",
                "initial_radius_mm": circle.radius_mm,
                "candidate_radius_mm": circle.radius_mm + movement_mm,
                "candidate_movement_mm": movement_mm,
                "automatic_limit_mm": automatic_limit_mm,
                "supported_peak_count": len(supported),
                "supported_offsets_mm": [
                    float(offsets[index] * calibration.mm_per_pixel)
                    for index in supported
                ],
                "supported_candidates": supported_candidates,
            }
        # Do not modify a single-edge profile merely because sampling placed
        # its peak a fraction of a pixel away from the existing circle.
        if len(supported) == 1 and abs(movement_px) < 0.75:
            movement_px = 0.0
        refined = CircleMM(
            circle.center,
            circle.radius_mm + movement_px * calibration.mm_per_pixel,
            circle.is_hole,
            circle.rms_residual_mm,
            circle.max_residual_mm,
        )
        return refined, {
            "accepted": True,
            "strategy": "innermost" if circle.is_hole else "outermost",
            "initial_radius_mm": circle.radius_mm,
            "refined_radius_mm": refined.radius_mm,
            "movement_mm": movement_px * calibration.mm_per_pixel,
            "supported_peak_count": len(supported),
            "supported_offsets_mm": [
                float(offsets[index] * calibration.mm_per_pixel)
                for index in supported
            ],
            "supported_candidates": supported_candidates,
            "selected_score": float(scores[selected]),
            "selected_coverage": coverages[selected],
        }

    def extract_mask_loops(self, mask, calibration, settings=AnalysisSettings()):
        """Extract nested loops by contour depth; even=outer, odd=hole."""
        cv2 = self.cv2
        if mask.ndim != 2:
            raise ValueError("Die Konturmaske muss ein einkanaliges Bild sein.")
        contours, hierarchy = cv2.findContours(
            mask.astype("uint8"), cv2.RETR_TREE, cv2.CHAIN_APPROX_NONE
        )
        if hierarchy is None:
            return [], [], {"mask_contour_count": 0}
        image_height = mask.shape[0]
        epsilon_px = settings.simplify_tolerance_mm / calibration.mm_per_pixel
        minimum_contour_area_px = (
            settings.minimum_component_area_mm2 / calibration.mm_per_pixel**2
        )
        outer_loops = []
        inner_loops = []
        point_counts = []
        for index, contour in enumerate(contours):
            if abs(cv2.contourArea(contour)) < max(3, minimum_contour_area_px):
                continue
            depth = 0
            parent = int(hierarchy[0][index][3])
            while parent >= 0:
                depth += 1
                parent = int(hierarchy[0][parent][3])
            is_hole = depth % 2 == 1
            contour_for_simplification = contour
            hull_area = float(abs(cv2.contourArea(cv2.convexHull(contour))))
            contour_area = float(abs(cv2.contourArea(contour)))
            convexity_ratio = contour_area / hull_area if hull_area > 0 else 0.0
            # approxPolyDP may legally cut as much material as its tolerance.
            # For an almost-convex technical silhouette (nut, rectangular
            # plate, regular polygon), simplify the enclosing pixel hull
            # instead.  This preserves the measured outside envelope while
            # genuinely concave parts such as a wrench keep their recesses.
            used_enclosing_hull = bool(not is_hole and convexity_ratio >= 0.985)
            local_epsilon_px = epsilon_px
            # Round holes and almost-convex technical outlines benefit from
            # sub-pixel-scale support points before primitive fitting. Keep
            # the coarser tolerance for long organic/concave outlines so the
            # correction canvas and CAD offset remain tractable.
            if is_hole or used_enclosing_hull:
                local_epsilon_px = min(
                    epsilon_px,
                    settings.precision_simplify_tolerance_mm
                    / calibration.mm_per_pixel,
                )
            simplification_safety = None
            if used_enclosing_hull:
                contour_for_simplification = cv2.convexHull(contour)
                simplified = cv2.approxPolyDP(
                    contour_for_simplification, local_epsilon_px, True
                )
            elif not is_hole:
                simplified, simplification_safety = _simplify_without_removing_foreground(
                    cv2, self.np, contour_for_simplification, local_epsilon_px
                )
            else:
                simplified = cv2.approxPolyDP(
                    contour_for_simplification, local_epsilon_px, True
                )
            points = [
                PointMM(
                    float(point[0][0]) * calibration.mm_per_pixel,
                    float(image_height - 1 - point[0][1]) * calibration.mm_per_pixel,
                )
                for point in simplified
            ]
            # Normalize orientation in the millimetre coordinate system.
            area = signed_area(points)
            if (not is_hole and area < 0) or (is_hole and area > 0):
                points.reverse()
            loop = ContourLoop(points=points, is_hole=is_hole)
            (inner_loops if is_hole else outer_loops).append(loop)
            point_counts.append(
                {
                    "contour_index": index,
                    "depth": depth,
                    "is_hole": is_hole,
                    "raw_points": int(len(contour)),
                      "simplified_points": int(len(simplified)),
                      "convexity_ratio": convexity_ratio,
                      "used_enclosing_hull": used_enclosing_hull,
                      "outer_simplification_safety": simplification_safety,
                      "effective_simplify_tolerance_mm": (
                          local_epsilon_px * calibration.mm_per_pixel
                      ),
                }
            )
        return outer_loops, inner_loops, {
            "mask_contour_count": len(contours),
            "mask_loop_details": point_counts,
        }

    def analyze(
        self,
        image_path,
        calibration,
        settings=AnalysisSettings(),
        mask_edits=None,
        selection_point_px=None,
    ):
        cv2 = self.cv2
        path = str(Path(image_path))
        image = read_color(cv2, path)
        if image is None:
            raise ValueError(f"Bild konnte nicht geladen werden: {path}")
        bootstrap_component, selected, candidates = self._segment_saturated_object(
            image, settings, calibration, selection_point_px=selection_point_px
        )
        initial_stability = analyze_stability(
            cv2,
            self.np,
            image,
            selected["bbox_px"],
            selected["centroid_px"],
            selected["area_px"],
        )
        refined_stability, edge_refinement = refine_stability_to_edges(
            cv2,
            self.np,
            initial_stability,
            maximum_movement_px=4.0 / calibration.mm_per_pixel,
            mm_per_pixel=calibration.mm_per_pixel,
        )
        component = self.np.zeros(image.shape[:2], dtype="uint8")
        origin_x, origin_y = refined_stability.roi_origin_px
        roi_height, roi_width = refined_stability.consensus_mask.shape
        component[
            origin_y : origin_y + roi_height, origin_x : origin_x + roi_width
        ] = refined_stability.consensus_mask
        component = self.apply_mask_edits(component, mask_edits, calibration)
        contours, _hierarchy = cv2.findContours(component, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
        if not contours:
            raise ValueError("Die Maskenkorrektur hat die gesamte Kontur entfernt.")
        contour = max(contours, key=cv2.contourArea)
        hull = cv2.convexHull(contour)
        epsilon_px = settings.simplify_tolerance_mm / calibration.mm_per_pixel
        simplified = cv2.approxPolyDP(contour, epsilon_px, True)
        image_height = image.shape[0]
        outer_loops, inner_loops, hierarchy_diagnostics = self.extract_mask_loops(
            component, calibration, settings
        )
        raw_points_mm = [
            PointMM(
                float(point[0][0]) * calibration.mm_per_pixel,
                float(image_height - 1 - point[0][1]) * calibration.mm_per_pixel,
            )
            for point in contour
        ]
        hexagon_fit = fit_regular_polygon(raw_points_mm, sides=6)
        hexagon_plausible = (
            hexagon_fit.rms_residual_mm <= 0.15
            and hexagon_fit.p95_residual_mm <= 0.30
            and hexagon_fit.max_residual_mm <= 0.75
        )
        circle, hole_stability, circle_diagnostics = self.fit_stable_hole_circle(
            image, selected["bbox_px"], calibration
        )
        geometry = ScanGeometry(
            mm_per_pixel=calibration.mm_per_pixel,
            outer_loops=outer_loops,
            inner_loops=inner_loops,
            circles=[circle] if circle is not None else [],
            metadata={
                "backend": self.name,
                "image_path": path,
                "simplify_tolerance_mm": settings.simplify_tolerance_mm,
                "mask_edits": list(mask_edits or []),
                "selection_point_px": (
                    list(selection_point_px) if selection_point_px is not None else None
                ),
            },
        )
        validation = validate_scan_geometry(geometry)
        rejected_circle_reason = None
        if circle is not None and any(
            issue.code == "circle_hole_not_in_one_outer" for issue in validation.issues
        ):
            rejected_circle_reason = (
                "Kreiskandidat ist kein vollständig innerhalb der Außenkontur liegendes Loch."
            )
            circle = None
            hole_stability = None
            geometry = ScanGeometry(
                mm_per_pixel=calibration.mm_per_pixel,
                outer_loops=outer_loops,
                inner_loops=inner_loops,
                circles=[],
                metadata=dict(geometry.metadata),
            )
            validation = validate_scan_geometry(geometry)
        boundary_rms_mm = (
            refined_stability.boundary_rms_disagreement_px * calibration.mm_per_pixel
        )
        boundary_p95_mm = (
            refined_stability.boundary_p95_disagreement_px * calibration.mm_per_pixel
        )
        boundary_max_mm = (
            refined_stability.boundary_max_disagreement_px * calibration.mm_per_pixel
        )
        outer_stable = (
            boundary_rms_mm <= 0.15
            and boundary_p95_mm <= 0.25
            and boundary_max_mm <= 0.75
        )
        correction_sections, point_disagreement_mm = build_correction_sections(
            cv2,
            self.np,
            contour,
            refined_stability.candidates,
            refined_stability.roi_origin_px,
            image_height,
            calibration.mm_per_pixel,
        )
        review_queue = [
            section
            for section in correction_sections
            if section.length_mm >= 2.0 or section.max_disagreement_mm >= 0.75
        ]
        target_vertices = outer_loops[0].normalized_points() if outer_loops else []

        def target_vertex(point):
            if not target_vertices:
                return None
            return min(
                range(len(target_vertices)),
                key=lambda index: (
                    (target_vertices[index].x_mm - point[0]) ** 2
                    + (target_vertices[index].y_mm - point[1]) ** 2
                ),
            )

        def section_target(section):
            return {
                "loop_index": 0,
                "start_vertex": target_vertex(section.polyline_mm[0]),
                "end_vertex": target_vertex(section.polyline_mm[-1]),
                "crosses_storage_origin": section.start_index > section.end_index,
            }
        outer_sector_ranges = [
            float(self.np.max(chunk) * calibration.mm_per_pixel)
            for chunk in self.np.array_split(refined_stability.per_angle_ranges_px, 12)
        ]
        hole_required = circle is not None
        hole_fit_acceptable = (
            hole_stability is not None
            and hole_stability.circle.rms_residual_mm is not None
            and hole_stability.circle.max_residual_mm is not None
            and hole_stability.circle.rms_residual_mm <= 0.12
            and hole_stability.circle.max_residual_mm <= 0.30
        )
        hole_stable = (not hole_required) or (
            hole_stability is not None
            and hole_stability.stable_for_review
            and hole_fit_acceptable
        )
        ready_for_sketch = outer_stable and hole_stable and validation.valid
        diagnostics = {
            "selected_component": selected,
            "bootstrap_component_area_px": int(self.np.count_nonzero(bootstrap_component)),
            "preferred_segmentation": "threshold-consensus-edge-snapped",
            "edge_refinement": [
                {
                    "median_movement_mm": item.median_movement_px * calibration.mm_per_pixel,
                    "p95_movement_mm": item.p95_movement_px * calibration.mm_per_pixel,
                    "maximum_movement_mm": item.maximum_movement_px * calibration.mm_per_pixel,
                    "moved_fraction": item.moved_fraction,
                }
                for item in edge_refinement
            ],
            "segmentation_stability": {
                "candidate_count": len(refined_stability.candidates),
                "candidate_areas_px": [
                    candidate.area_px for candidate in refined_stability.candidates
                ],
                "radial_rms_range_mm": (
                    refined_stability.radial_rms_range_px * calibration.mm_per_pixel
                ),
                "radial_p95_range_mm": (
                    refined_stability.radial_p95_range_px * calibration.mm_per_pixel
                ),
                "radial_max_range_mm": (
                    refined_stability.radial_max_range_px * calibration.mm_per_pixel
                ),
                "boundary_rms_disagreement_mm": boundary_rms_mm,
                "boundary_p95_disagreement_mm": boundary_p95_mm,
                "boundary_max_disagreement_mm": boundary_max_mm,
                "sector_max_ranges_mm": outer_sector_ranges,
                "stable_for_review": outer_stable,
            },
            "candidate_count": len(candidates),
            "outer_raw_points": int(len(contour)),
            "outer_hull_points": int(len(hull)),
            "outer_simplified_points": int(len(simplified)),
            **hierarchy_diagnostics,
            "hexagon_candidate": {
                "vertices_mm": [
                    [point.x_mm, point.y_mm] for point in hexagon_fit.vertices
                ],
                "center_mm": [hexagon_fit.center.x_mm, hexagon_fit.center.y_mm],
                "circumradius_mm": hexagon_fit.circumradius_mm,
                "across_flats_mm": hexagon_fit.across_flats_mm,
                "rms_residual_mm": hexagon_fit.rms_residual_mm,
                "p95_residual_mm": hexagon_fit.p95_residual_mm,
                "max_residual_mm": hexagon_fit.max_residual_mm,
                "sample_count": hexagon_fit.sample_count,
                "plausible": hexagon_plausible,
                "accepted": False,
            },
            **circle_diagnostics,
            "rejected_circle_candidate": rejected_circle_reason,
            "hole_stability": (
                {
                    "candidate_count": len(hole_stability.candidates),
                    "center_range_mm": hole_stability.center_range_mm,
                    "radius_range_mm": hole_stability.radius_range_mm,
                    "boundary_rms_range_mm": hole_stability.boundary_rms_range_mm,
                    "boundary_p95_range_mm": hole_stability.boundary_p95_range_mm,
                    "boundary_max_range_mm": hole_stability.boundary_max_range_mm,
                    "minimum_angular_coverage": hole_stability.minimum_angular_coverage,
                    "representative_rms_residual_mm": hole_stability.circle.rms_residual_mm,
                    "representative_max_residual_mm": hole_stability.circle.max_residual_mm,
                    "fit_acceptable": hole_fit_acceptable,
                    "sector_max_ranges_mm": hole_stability.sector_max_ranges_mm,
                    "stable_for_review": hole_stable,
                }
                if hole_stability is not None
                else {
                    "candidate_count": 0,
                    "stable_for_review": False,
                    "error": circle_diagnostics.get("circle_stability_error", "Kein Loch erkannt."),
                }
            ),
            "analysis_gate": {
                "outer_stable": outer_stable,
                "hole_required": hole_required,
                "hole_stable": hole_stable,
                "topology_valid": validation.valid,
                "ready_for_sketch": ready_for_sketch,
                "ready_for_correction_review": validation.valid,
                "primitive_replacement_requires_confirmation": True,
            },
            "correction_review": {
                "required": not ready_for_sketch,
                "section_count": len(correction_sections),
                "blocking_section_count": len(review_queue),
                "review_queue": [
                    {
                        "start_index": section.start_index,
                        "end_index": section.end_index,
                        "length_mm": section.length_mm,
                        "max_disagreement_mm": section.max_disagreement_mm,
                        "bbox_mm": list(section.bbox_mm),
                        "recommended_action": section.recommended_action,
                        "target": section_target(section),
                    }
                    for section in review_queue
                ],
                "sections": [
                    {
                        "start_index": section.start_index,
                        "end_index": section.end_index,
                        "point_count": section.point_count,
                        "length_mm": section.length_mm,
                        "p95_disagreement_mm": section.p95_disagreement_mm,
                        "max_disagreement_mm": section.max_disagreement_mm,
                        "bbox_mm": list(section.bbox_mm),
                        "polyline_mm": [list(point) for point in section.polyline_mm],
                        "recommended_action": section.recommended_action,
                        "target": section_target(section),
                    }
                    for section in correction_sections
                ],
                "point_disagreement_mm": point_disagreement_mm,
            },
            "validation": {
                "valid": validation.valid,
                "outer_loop_count": validation.outer_loop_count,
                "inner_loop_count": validation.inner_loop_count,
                "issues": [
                    {
                        "severity": issue.severity,
                        "code": issue.code,
                        "message": issue.message,
                        "location_mm": (
                            [issue.location.x_mm, issue.location.y_mm]
                            if issue.location is not None
                            else None
                        ),
                        "loop_index": issue.loop_index,
                        "segment_index": issue.segment_index,
                    }
                    for issue in validation.issues
                ],
            },
        }
        return AnalysisResult(geometry=geometry, diagnostics=diagnostics)

    def render_overlay(self, image_path, result: AnalysisResult, output_path) -> None:
        cv2 = self.cv2
        image = read_color(cv2, image_path)
        height = image.shape[0]
        scale = result.geometry.mm_per_pixel
        for loop in result.geometry.outer_loops:
            pixels = self.np.array(
                [
                    [round(point.x_mm / scale), round(height - 1 - point.y_mm / scale)]
                    for point in loop.normalized_points()
                ],
                dtype="int32",
            ).reshape((-1, 1, 2))
            cv2.polylines(image, [pixels], True, (0, 255, 0), 4, cv2.LINE_AA)
            for point in pixels[:, 0, :]:
                cv2.circle(image, tuple(int(value) for value in point), 4, (0, 255, 255), -1)
        correction = result.diagnostics.get("correction_review", {})
        for section in correction.get("sections", []):
            pixels = self.np.array(
                [
                    [round(x_mm / scale), round(height - 1 - y_mm / scale)]
                    for x_mm, y_mm in section["polyline_mm"]
                ],
                dtype="int32",
            ).reshape((-1, 1, 2))
            if len(pixels) >= 2:
                cv2.polylines(image, [pixels], False, (0, 0, 255), 6, cv2.LINE_AA)
        for circle in result.geometry.circles:
            center = (
                round(circle.center.x_mm / scale),
                round(height - 1 - circle.center.y_mm / scale),
            )
            cv2.circle(image, center, round(circle.radius_mm / scale), (255, 0, 0), 3, cv2.LINE_AA)
            cv2.circle(image, center, 3, (0, 0, 255), -1)
        candidate = result.diagnostics.get("hexagon_candidate")
        if candidate and candidate.get("plausible", False):
            candidate_pixels = self.np.array(
                [
                    [round(x_mm / scale), round(height - 1 - y_mm / scale)]
                    for x_mm, y_mm in candidate["vertices_mm"]
                ],
                dtype="int32",
            ).reshape((-1, 1, 2))
            cv2.polylines(
                image, [candidate_pixels], True, (255, 255, 0), 3, cv2.LINE_AA
            )
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        if not write_image(cv2, output_path, image):
            raise OSError(f"Overlay konnte nicht geschrieben werden: {output_path}")

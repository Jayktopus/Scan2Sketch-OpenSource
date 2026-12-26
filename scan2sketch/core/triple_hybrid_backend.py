"""Experimental OpenCV + SAM ViT-B + Light HQ-SAM fusion backend."""

from __future__ import annotations

import math
import os
from concurrent.futures import ThreadPoolExecutor

from .image_io import read_color, write_image
from .backends import AnalysisResult
from .light_hq_sam_backend import LightHQSAMBackend
from .mask_fusion import (
    fill_spurious_holes,
    fuse_masks,
    restore_background_matched_holes,
    restore_enclosed_holes,
)
from .mask_regularization import regularize_mask_boundary
from .opencv_stability import analyze_stability
from .boundary_refinement import refine_stability_to_edges
from .models import CircleMM, PointMM, ScanGeometry
from .opencv_backend import OpenCVBackend
from .primitive_fitting import fit_circle_candidate, fit_regular_polygon
from .sam_backend import SAMBackend
from .validation import validate_scan_geometry
from .material_edge_optimizer import (
    rank_radial_edges_by_center_stability,
    refine_radial_material_edge,
    refine_rectangular_material_edge,
)
from .measurement_uncertainty import combine_measurement_uncertainty
from .candidate_ranking import annotate_candidate_groups
from .contour_vectorization import vectorize_contour_loop


class TripleHybridBackend:
    name = "experimental-opencv-sam-hq-fusion"

    def __init__(self, sam_checkpoint, hq_checkpoint):
        self.opencv = OpenCVBackend()
        self.sam = SAMBackend(sam_checkpoint)
        self.hq = LightHQSAMBackend(hq_checkpoint)

    @staticmethod
    def _loop_circularity(loop):
        points = loop.normalized_points()
        area = abs(sum(
            start.x_mm * end.y_mm - end.x_mm * start.y_mm
            for start, end in zip(points, points[1:] + points[:1])
        )) * 0.5
        perimeter = sum(
            math.hypot(end.x_mm - start.x_mm, end.y_mm - start.y_mm)
            for start, end in zip(points, points[1:] + points[:1])
        )
        return 4.0 * math.pi * area / (perimeter * perimeter) if perimeter > 0 else 0.0

    @classmethod
    def _circle_can_replace_inner_loop(cls, circle, loop):
        """Accept a bore circle without turning elongated openings into holes.

        The polygonal mask can be badly stretched by reflections inside a
        metallic bore.  In that case a high-quality radial circle fit is more
        trustworthy than the mask shape.  A clearly elongated opening remains
        polygonal regardless of a coincidental local circle response.
        """
        points = loop.normalized_points()
        width = max(point.x_mm for point in points) - min(
            point.x_mm for point in points
        )
        height = max(point.y_mm for point in points) - min(
            point.y_mm for point in points
        )
        aspect = max(width, height) / max(min(width, height), 1e-9)
        circularity = cls._loop_circularity(loop)
        diameter = 2.0 * circle.radius_mm
        rms = float(circle.rms_residual_mm or float("inf"))
        maximum = float(circle.max_residual_mm or float("inf"))
        stable_radial_fit = (
            rms <= max(0.10, diameter * 0.018)
            and maximum <= max(0.25, diameter * 0.045)
        )
        clearly_elongated = aspect >= 1.80
        mask_is_round = circularity >= 0.90 and aspect <= 1.18
        return not clearly_elongated and (mask_is_round or stable_radial_fit)

    @staticmethod
    def _circle_fully_inside_loop(circle, loop, tolerance_mm=0.02):
        points = loop.normalized_points()
        if len(points) < 3:
            return False
        x, y = circle.center.x_mm, circle.center.y_mm
        inside = False
        for start, end in zip(points, points[1:] + points[:1]):
            if (start.y_mm > y) != (end.y_mm > y):
                crossing_x = (
                    (end.x_mm - start.x_mm)
                    * (y - start.y_mm)
                    / (end.y_mm - start.y_mm)
                    + start.x_mm
                )
                if x < crossing_x:
                    inside = not inside
        if not inside:
            return False
        clearance = float("inf")
        for start, end in zip(points, points[1:] + points[:1]):
            dx, dy = end.x_mm - start.x_mm, end.y_mm - start.y_mm
            length_sq = dx * dx + dy * dy
            if length_sq <= 1e-18:
                distance = math.hypot(x - start.x_mm, y - start.y_mm)
            else:
                fraction = max(
                    0.0,
                    min(
                        1.0,
                        ((x - start.x_mm) * dx + (y - start.y_mm) * dy)
                        / length_sq,
                    ),
                )
                nearest_x = start.x_mm + fraction * dx
                nearest_y = start.y_mm + fraction * dy
                distance = math.hypot(x - nearest_x, y - nearest_y)
            clearance = min(clearance, distance)
        return clearance >= circle.radius_mm + tolerance_mm

    def analyze_with_mask(
        self, image_path, calibration, settings, mask_edits=None, selection_point_px=None,
        negative_points_px=None, preview_output_path=None, image_bgr=None,
    ):
        cv2, np = self.opencv.cv2, self.opencv.np
        image = (
            image_bgr
            if image_bgr is not None
            else read_color(cv2, image_path)
        )
        if image is None:
            raise ValueError(f"Image could not be loaded: {image_path}")
        if preview_output_path is not None:
            preview_scale = min(1.0, 4096.0 / max(image.shape[:2]))
            preview = (
                image
                if preview_scale >= 1.0
                else cv2.resize(
                    image,
                    (
                        max(1, int(round(image.shape[1] * preview_scale))),
                        max(1, int(round(image.shape[0] * preview_scale))),
                    ),
                    interpolation=cv2.INTER_AREA,
                )
            )
            output_path = os.fspath(preview_output_path)
            os.makedirs(os.path.dirname(output_path), exist_ok=True)
            if not write_image(
                cv2, output_path, preview, [cv2.IMWRITE_JPEG_QUALITY, 92]
            ):
                raise RuntimeError(
                    f"Preview image could not be written: {output_path}"
                )
        bootstrap, selected, candidates = self.opencv._segment_saturated_object(
            image, settings, calibration, selection_point_px=selection_point_px
        )
        # SAM selects the semantic object; the deterministic full-resolution
        # pass supplies the scanner's actual hard material edge.  This is
        # especially important at 1200 dpi because SAM's encoder resolution
        # itself does not grow with the source image.
        def compute_full_resolution_edges():
            initial = analyze_stability(
                cv2, np, image, selected["bbox_px"], selected["centroid_px"],
                selected["area_px"],
            )
            refined, diagnostics = refine_stability_to_edges(
                cv2, np, initial,
                maximum_movement_px=4.0 / calibration.mm_per_pixel,
                mm_per_pixel=calibration.mm_per_pixel,
            )
            full_mask = np.zeros(image.shape[:2], dtype="uint8")
            origin_x, origin_y = refined.roi_origin_px
            roi_height, roi_width = refined.consensus_mask.shape
            full_mask[
                origin_y : origin_y + roi_height, origin_x : origin_x + roi_width
            ] = refined.consensus_mask
            return full_mask, diagnostics

        # On CUDA machines deterministic full-resolution metrology can occupy
        # CPU cores while the neural encoder occupies the GPU. CPU-only systems
        # stay sequential to avoid oversubscribing the same processor.
        edge_executor = None
        edge_future = None
        if self.sam.device == "cuda":
            edge_executor = ThreadPoolExecutor(
                max_workers=1, thread_name_prefix="scan2sketch-metrology"
            )
            edge_future = edge_executor.submit(compute_full_resolution_edges)
        else:
            opencv_refined, edge_refinement = compute_full_resolution_edges()
        # The user's click selects a component, but may sit on a shadow or very
        # close to an edge. Prompt SAM at the deepest verified material pixel.
        prompt_mask = (bootstrap > 0).astype("uint8")
        if negative_points_px:
            exclusion_radius = max(3, int(round(0.8 / calibration.mm_per_pixel)))
            for point in negative_points_px:
                cv2.circle(prompt_mask, tuple(map(int, point)), exclusion_radius, 0, -1)
        nonzero = cv2.findNonZero(prompt_mask)
        if nonzero is not None:
            prompt_x, prompt_y, prompt_width, prompt_height = cv2.boundingRect(nonzero)
            prompt_padding = max(24, int(round(1.0 / calibration.mm_per_pixel)))
            prompt_left = max(0, prompt_x - prompt_padding)
            prompt_top = max(0, prompt_y - prompt_padding)
            prompt_right = min(image.shape[1], prompt_x + prompt_width + prompt_padding)
            prompt_bottom = min(image.shape[0], prompt_y + prompt_height + prompt_padding)
        else:
            prompt_left = prompt_top = 0
            prompt_right = prompt_bottom = 1
        prompt_roi = np.ascontiguousarray(
            prompt_mask[prompt_top:prompt_bottom, prompt_left:prompt_right]
        )
        image_roi = image[prompt_top:prompt_bottom, prompt_left:prompt_right]
        distance = cv2.distanceTransform(prompt_roi, cv2.DIST_L2, 5)
        lab = cv2.cvtColor(image_roi, cv2.COLOR_BGR2LAB).astype("float32")
        ring_kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (21, 21))
        outside_ring = (cv2.dilate(prompt_roi, ring_kernel) > 0) & (prompt_roi == 0)
        if np.any(outside_ring):
            background_lab = np.median(lab[outside_ring], axis=0)
            contrast = np.linalg.norm(lab - background_lab, axis=2)
            material_score = distance * np.maximum(contrast, 1.0)
        else:
            material_score = distance
        _minimum, maximum, _min_location, robust_point = cv2.minMaxLoc(material_score)
        positive = [(
            float(robust_point[0] + prompt_left),
            float(robust_point[1] + prompt_top),
        )] if maximum > 0 else []
        if not positive and selection_point_px is not None:
            positive = [selection_point_px]
        sam_result, sam_mask = self.sam.analyze_box(
            image_path, calibration, selected["bbox_px"], settings,
            positive_points_px=positive, negative_points_px=negative_points_px,
            mask_edits=mask_edits,
            fit_circles=False,
            image_bgr=image,
        )
        hq_result, hq_mask = self.hq.analyze_box(
            image_path, calibration, selected["bbox_px"], settings,
            positive_points_px=positive, negative_points_px=negative_points_px,
            mask_edits=mask_edits,
            fit_circles=False,
            image_bgr=image,
        )
        if edge_future is not None:
            try:
                opencv_refined, edge_refinement = edge_future.result()
            finally:
                edge_executor.shutdown(wait=True)
        fused, fusion = fuse_masks(
            cv2, np, image,
            {"opencv": opencv_refined, "sam-vit-b": sam_mask, "light-hq-sam": hq_mask},
            seed_px=selection_point_px, expected_area_px=selected["area_px"],
        )
        # Preserve the consensus outer boundary, but recover closed holes that
        # prompt-based SAM variants tend to fill. The minimum is expressed in
        # physical units so behaviour does not silently change with DPI.
        min_hole_area_mm2 = 0.20
        fused, restored_holes = restore_enclosed_holes(
            cv2, np, fused, bootstrap,
            min_area_px=min_hole_area_mm2 / (calibration.mm_per_pixel ** 2),
        )
        fusion["restored_holes"] = restored_holes
        fusion["min_restored_hole_area_mm2"] = min_hole_area_mm2
        if negative_points_px:
            # Explicit user-selected holes are authoritative; do not invent
            # additional openings from highlights or engraving.
            background_holes = []
        else:
            fused, background_holes = restore_background_matched_holes(
                cv2, np, image, fused,
                min_area_px=min_hole_area_mm2 / (calibration.mm_per_pixel ** 2),
                ring_radius_px=0.9 / calibration.mm_per_pixel,
                min_core_radius_px=0.30 / calibration.mm_per_pixel,
            )
        fusion["background_matched_holes"] = background_holes
        fused, filled_holes = fill_spurious_holes(
            cv2, np, fused,
            min_area_px=0.35 / (calibration.mm_per_pixel ** 2),
            min_core_radius_px=0.25 / calibration.mm_per_pixel,
        )
        fusion["filled_spurious_holes"] = filled_holes
        fused, regularization = regularize_mask_boundary(
            cv2, np, fused, mm_per_pixel=calibration.mm_per_pixel
        )
        material_edge = refine_rectangular_material_edge(
            cv2, np, image, fused, mm_per_pixel=calibration.mm_per_pixel
        )
        material_edge_report = {
            "accepted": material_edge.accepted,
            "reason": material_edge.reason,
            "confidence": material_edge.confidence,
            "selected_sides": [
                {
                    "offset_mm": item.offset_mm,
                    "score": item.score,
                    "contrast": item.contrast,
                    "scale_support": item.scale_support,
                    "uncertainty_mm": item.uncertainty_mm,
                }
                for item in material_edge.selected
            ],
            "alternative_offsets_mm": [
                [candidate.offset_mm for candidate in side]
                for side in material_edge.alternatives
            ],
        }
        apply_material_edge = (
            os.environ.get("SCAN2SKETCH_EXPERIMENTAL_MATERIAL_EDGE", "1") == "1"
            and material_edge.accepted
            and material_edge.confidence >= 0.20
        )
        material_edge_report["applied"] = apply_material_edge
        if apply_material_edge:
            fused = material_edge.mask
        fused = self.opencv.apply_mask_edits(fused, mask_edits, calibration)
        outer, inner, contour_diagnostics = self.opencv.extract_mask_loops(
            fused, calibration, settings
        )
        circles = []
        circle_reports = []
        radial_edge_reports = []
        primitive_proposals = []
        ambiguity_warnings = []
        stable_polygon_fit = None
        polygon_hole_seed_radius = None
        if outer and len(outer[0].normalized_points()) >= 6:
            polygon_fits = []
            for side_count in (3, 4, 6, 8):
                try:
                    polygon_fits.append(
                        fit_regular_polygon(
                            outer[0].normalized_points(), side_count
                        )
                    )
                except (ValueError, RuntimeError):
                    continue
            polygon_fits.sort(key=lambda item: item.rms_residual_mm)
            if polygon_fits:
                best_polygon = polygon_fits[0]
                runner_up_rms = (
                    polygon_fits[1].rms_residual_mm
                    if len(polygon_fits) > 1 else float("inf")
                )
                if (
                    best_polygon.rms_residual_mm <= 0.08
                    and best_polygon.p95_residual_mm <= 0.12
                    and best_polygon.max_residual_mm <= 0.18
                    and runner_up_rms
                    >= best_polygon.rms_residual_mm * 1.45
                ):
                    stable_polygon_fit = best_polygon
                    primitive_proposals.append({
                        "id": "outer-regular-polygon-0",
                        "kind": "outer_regular_polygon",
                        "status": "pending",
                        "target_loop_index": 0,
                        "polygon": {
                            "sides": len(best_polygon.vertices),
                            "vertices": [
                                {"x_mm": point.x_mm, "y_mm": point.y_mm}
                                for point in best_polygon.vertices
                            ],
                            "center": {
                                "x_mm": best_polygon.center.x_mm,
                                "y_mm": best_polygon.center.y_mm,
                            },
                            "across_flats_mm": best_polygon.across_flats_mm,
                            "rms_residual_mm": best_polygon.rms_residual_mm,
                            "p95_residual_mm": best_polygon.p95_residual_mm,
                            "max_residual_mm": best_polygon.max_residual_mm,
                        },
                    })
        circle_targets = list(negative_points_px or [])
        automatic_mask_circle = None
        if not circle_targets and len(inner) == 1 and len(inner[0].points) >= 6:
            automatic_mask_circle = fit_circle_candidate(
                inner[0].points, is_hole=True
            )
            mask_circle_accepted = bool(
                automatic_mask_circle.rms_residual_mm is not None
                and automatic_mask_circle.max_residual_mm is not None
                and automatic_mask_circle.rms_residual_mm <= 0.12
                and automatic_mask_circle.max_residual_mm <= 0.30
            )
            circle_reports.append({
                "strategy": "segmented-hole-boundary",
                "accepted": mask_circle_accepted,
                "rms_residual_mm": automatic_mask_circle.rms_residual_mm,
                "max_residual_mm": automatic_mask_circle.max_residual_mm,
            })
            if mask_circle_accepted:
                circles.append(automatic_mask_circle)
            else:
                circle_targets = [None]
        for target in circle_targets:
            circle, stability, fit = self.opencv.fit_stable_hole_circle(
                image, selected["bbox_px"], calibration, target_px=target,
            )
            accepted = bool(
                circle is not None
                and stability is not None
                and stability.stable_for_review
                and circle.rms_residual_mm is not None
                and circle.max_residual_mm is not None
                and circle.rms_residual_mm <= 0.12
                and circle.max_residual_mm <= 0.30
            )
            # On a nearly convex/symmetric part (notably a hex nut), reflections
            # can pull the Hough centre toward one side.  Re-anchor it to the
            # measured component centroid and refit only the radius.
            anchored = None
            anchor_report = None
            outer_detail = next(
                (item for item in contour_diagnostics.get("mask_loop_details", [])
                 if not item.get("is_hole")),
                {},
            )
            if (
                circle is not None
                and target is None
                and float(outer_detail.get("convexity_ratio", 0.0)) >= 0.985
            ):
                anchored, anchor_report = self.opencv.fit_center_anchored_hole_circle(
                    image,
                    selected["bbox_px"],
                    calibration,
                    selected["centroid_px"],
                    circle.radius_mm,
                )
                if anchored is not None:
                    circle = anchored
            circle_reports.append({
                "strategy": "image-edge" if anchored is None else "symmetry-anchored-edge",
                "target_px": list(target) if target is not None else None,
                "accepted": accepted,
                "fit": fit,
                "anchor_fit": anchor_report,
            })
            if accepted:
                circles.append(circle)
        if (
            not circles
            and stable_polygon_fit is not None
            and len(stable_polygon_fit.vertices) == 6
            and len(inner) == 1
            and len(inner[0].normalized_points()) >= 8
        ):
            center = stable_polygon_fit.center
            radii = np.asarray([
                math.hypot(
                    point.x_mm - center.x_mm,
                    point.y_mm - center.y_mm,
                )
                for point in inner[0].normalized_points()
            ], dtype="float64")
            # Shadows/reflections pull parts of the raw inner loop inward.
            # The upper stable radial envelope is a safer seed; the subsequent
            # multi-band edge optimizer still determines the actual circle.
            seed_radius = float(np.percentile(radii, 95))
            residuals = np.abs(radii - seed_radius)
            lower_support = float(np.percentile(radii, 70))
            if (
                0.5 <= seed_radius
                <= stable_polygon_fit.across_flats_mm * 0.45
                and lower_support >= seed_radius * 0.70
            ):
                polygon_hole_seed_radius = seed_radius
                circles.append(CircleMM(
                    center,
                    seed_radius,
                    is_hole=True,
                    rms_residual_mm=float(
                        np.sqrt(np.mean(residuals ** 2))
                    ),
                    max_residual_mm=float(np.max(residuals)),
                ))
                circle_reports.append({
                    "strategy": "regular-polygon-center-anchor",
                    "accepted": True,
                    "seed_radius_mm": seed_radius,
                    "p70_radius_mm": lower_support,
                })
        rejected_outside_circles = [
            circle
            for circle in circles
            if circle.is_hole
            and not any(
                self._circle_fully_inside_loop(circle, loop)
                for loop in outer
            )
        ]
        if rejected_outside_circles:
            circles = [
                circle for circle in circles
                if circle not in rejected_outside_circles
            ]
            ambiguity_warnings.append({
                "code": "circle_candidate_outside_material",
                "rejected_count": len(rejected_outside_circles),
            })
        # A measured circle is both simpler and more faithful than a jagged
        # raster loop. Only replace all hole loops when every requested target
        # produced a stable fit (or the automatic single-hole fit succeeded).
        if circles and negative_points_px and len(circles) == len(negative_points_px):
            inner = []
        elif circles and not negative_points_px and len(circles) == 1 and len(inner) == 1:
            hole_points = inner[0].normalized_points()
            width = max(point.x_mm for point in hole_points) - min(
                point.x_mm for point in hole_points
            )
            height = max(point.y_mm for point in hole_points) - min(
                point.y_mm for point in hole_points
            )
            aspect = max(width, height) / max(min(width, height), 1e-9)
            circularity = self._loop_circularity(inner[0])
            if self._circle_can_replace_inner_loop(circles[0], inner[0]):
                inner = []
            else:
                # A stable radial band can exist inside an elongated or
                # rounded-polygon opening. It must not replace that opening
                # with an unrelated circle merely because there is one hole.
                rejected_circle = circles[0]
                circles = []
                ambiguity_warnings.append({
                    "code": "non_circular_inner_contour_preserved",
                    "circularity": circularity,
                    "aspect_ratio": aspect,
                    "detected_circle_radius_mm": rejected_circle.radius_mm,
                    "detected_circle_rms_residual_mm": rejected_circle.rms_residual_mm,
                    "detected_circle_max_residual_mm": rejected_circle.max_residual_mm,
                })
        envelope_reports = []
        refined_circles = []
        for circle_index, circle in enumerate(circles):
            refined, envelope = self.opencv.refine_circle_to_material_envelope(
                image, calibration, circle, maximum_search_mm=2.0
            )
            refined_circles.append(refined)
            envelope_reports.append(envelope)
            center_px = (
                circle.center.x_mm / calibration.mm_per_pixel,
                image.shape[0] - 1 - circle.center.y_mm / calibration.mm_per_pixel,
            )
            radial = refine_radial_material_edge(
                cv2,
                np,
                image,
                center_px=center_px,
                radius_px=circle.radius_mm / calibration.mm_per_pixel,
                mm_per_pixel=calibration.mm_per_pixel,
                is_hole=circle.is_hole,
                search_outside_mm=2.50 if circle.is_hole else 0.80,
            )
            radial_report = {
                "circle_index": circle_index,
                "is_hole": circle.is_hole,
                "accepted": radial.accepted,
                "reason": radial.reason,
                "selected_radius_mm": (
                    radial.radius_px * calibration.mm_per_pixel
                    if radial.accepted else None
                ),
                "candidates": [
                    {
                        "radius_mm": (
                            circle.radius_mm
                            + (1.0 if circle.is_hole else -1.0) * item.offset_mm
                        ),
                        "offset_mm": item.offset_mm,
                        "edge_score": item.score,
                        "contrast": item.contrast,
                        "scale_support": item.scale_support,
                        "uncertainty_mm": item.uncertainty_mm,
                        "profile_width_mm": item.profile_width_mm,
                        "sustained_contrast": item.sustained_contrast,
                        "outside_uniformity": item.outside_uniformity,
                        "inside_uniformity": item.inside_uniformity,
                        "polarity_confidence": item.polarity_confidence,
                    }
                    for item in radial.alternatives
                ],
            }
            radial_edge_reports.append(radial_report)
            stable_radial = rank_radial_edges_by_center_stability(
                cv2,
                np,
                image,
                center_px=center_px,
                radius_px=circle.radius_mm / calibration.mm_per_pixel,
                mm_per_pixel=calibration.mm_per_pixel,
                is_hole=circle.is_hole,
                search_outside_mm=2.50 if circle.is_hole else 0.80,
            )
            radial_report["center_stability_candidates"] = stable_radial
            if stable_radial:
                candidates = [
                    {
                        "radius_mm": item["radius_mm"],
                        "offset_mm": item["radius_mm"] - circle.radius_mm,
                        "edge_score": item["median_score"] * 255.0,
                        "angular_coverage": item["detection_fraction"],
                        "uncertainty_mm": item["uncertainty_mm"],
                        "minimum_scale_support": item[
                            "minimum_scale_support"
                        ],
                        "center_stability_count": item["detection_count"],
                        "center_stability_spread_mm": item["spread_mm"],
                        "profile_width_mm": item["profile_width_mm"],
                        "sustained_contrast": item["sustained_contrast"],
                        "outside_uniformity": item["outside_uniformity"],
                        "inside_uniformity": item["inside_uniformity"],
                        "polarity_confidence": item["polarity_confidence"],
                        "source": "center-stable-multiscale-radial-profile",
                    }
                    for item in stable_radial
                ]
            else:
                candidates = list(envelope.get("supported_candidates", []))
            # Keep only materially distinct, strongly supported concentric
            # edges.  A chamfer/thread entrance often creates several of them.
            distinct = []
            for candidate in sorted(candidates, key=lambda item: item["radius_mm"]):
                if candidate["radius_mm"] <= 0:
                    continue
                if distinct and abs(candidate["radius_mm"] - distinct[-1]["radius_mm"]) < 0.08:
                    if candidate["edge_score"] > distinct[-1]["edge_score"]:
                        distinct[-1] = candidate
                    continue
                distinct.append(candidate)
            if (
                circle.is_hole
                and polygon_hole_seed_radius is not None
                and not any(
                    abs(
                        item["radius_mm"]
                        - polygon_hole_seed_radius
                    ) < 0.04
                    for item in distinct
                )
            ):
                distinct.append({
                    "radius_mm": polygon_hole_seed_radius,
                    "edge_score": 0.0,
                    "angular_coverage": 1.0,
                    "uncertainty_mm": max(
                        calibration.mm_per_pixel,
                        0.04,
                    ),
                    "source": "regular-polygon-center-upper-envelope",
                })
                distinct.sort(key=lambda item: item["radius_mm"])
            if len(distinct) > 5:
                strongest = max(range(len(distinct)), key=lambda index: distinct[index]["edge_score"])
                best_coverage = max(range(len(distinct)), key=lambda index: distinct[index]["angular_coverage"])
                nearest_current = min(
                    range(len(distinct)),
                    key=lambda index: abs(distinct[index]["radius_mm"] - refined.radius_mm),
                )
                radial_indices = {
                    index
                    for index, item in enumerate(distinct)
                    if item.get("source") == "multiscale-radial-profile"
                }
                selected_indices = {
                    0, len(distinct) - 1, strongest, best_coverage, nearest_current,
                    *radial_indices,
                }
                distinct = [distinct[index] for index in sorted(selected_indices)]
            if circle.is_hole and len(distinct) >= 2:
                ambiguity_warnings.append({
                    "code": "multiple_concentric_hole_edges",
                    "circle_index": circle_index,
                    "candidate_count": len(distinct),
                    "minimum_diameter_mm": 2.0 * distinct[0]["radius_mm"],
                    "maximum_diameter_mm": 2.0 * distinct[-1]["radius_mm"],
                })
                for candidate_index, candidate in enumerate(distinct):
                    primitive_proposals.append({
                        "id": f"hole-circle-{circle_index}-{candidate_index}",
                        "kind": "hole_circle",
                        "status": "pending",
                        "target_circle_index": circle_index,
                        "ambiguity_group": f"hole-circle-{circle_index}",
                        "circle": {
                            "center": {"x_mm": circle.center.x_mm, "y_mm": circle.center.y_mm},
                            "radius_mm": candidate["radius_mm"],
                            "is_hole": True,
                            "rms_residual_mm": circle.rms_residual_mm,
                            "max_residual_mm": circle.max_residual_mm,
                        },
                        "edge_score": candidate["edge_score"],
                        "angular_coverage": candidate["angular_coverage"],
                        "scale_support": candidate.get(
                            "minimum_scale_support",
                            candidate.get("scale_support", 0),
                        ),
                        "uncertainty_mm": candidate.get(
                            "uncertainty_mm", calibration.mm_per_pixel
                        ),
                        "profile_width_mm": candidate.get(
                            "profile_width_mm", 0.0
                        ),
                        "sustained_contrast": candidate.get(
                            "sustained_contrast", 0.0
                        ),
                        "outside_uniformity": candidate.get(
                            "outside_uniformity", 0.0
                        ),
                        "inside_uniformity": candidate.get(
                            "inside_uniformity", 0.0
                        ),
                        "polarity_confidence": candidate.get(
                            "polarity_confidence", 0.0
                        ),
                    })
        circles = refined_circles
        if outer:
            raw_external, _ = cv2.findContours(
                fused, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE
            )
            if raw_external:
                contour = max(raw_external, key=cv2.contourArea)
                height = image.shape[0]
                samples = [
                    PointMM(
                        float(point[0][0]) * calibration.mm_per_pixel,
                        float(height - 1 - point[0][1]) * calibration.mm_per_pixel,
                    )
                    for point in contour
                ]
                outer_circle = fit_circle_candidate(samples, is_hole=False)
                outer_circle, outer_envelope = (
                    self.opencv.refine_circle_to_material_envelope(
                        image, calibration, outer_circle
                    )
                )
                radial_outer = refine_radial_material_edge(
                    cv2,
                    np,
                    image,
                    center_px=(
                        outer_circle.center.x_mm / calibration.mm_per_pixel,
                        image.shape[0] - 1
                        - outer_circle.center.y_mm / calibration.mm_per_pixel,
                    ),
                    radius_px=outer_circle.radius_mm / calibration.mm_per_pixel,
                    mm_per_pixel=calibration.mm_per_pixel,
                    is_hole=False,
                )
                radial_edge_reports.append({
                    "circle_index": "outer-0",
                    "is_hole": False,
                    "accepted": radial_outer.accepted,
                    "reason": radial_outer.reason,
                    "selected_radius_mm": (
                        radial_outer.radius_px * calibration.mm_per_pixel
                        if radial_outer.accepted else None
                    ),
                    "candidate_radii_mm": [
                        outer_circle.radius_mm - item.offset_mm
                        for item in radial_outer.alternatives
                    ],
                })
                if (
                    radial_outer.accepted
                    and radial_outer.selected.scale_support >= 3
                    and abs(
                        radial_outer.radius_px * calibration.mm_per_pixel
                        - outer_circle.radius_mm
                    ) <= 0.80
                ):
                    outer_circle = CircleMM(
                        outer_circle.center,
                        radial_outer.radius_px * calibration.mm_per_pixel,
                        is_hole=False,
                        rms_residual_mm=outer_circle.rms_residual_mm,
                        max_residual_mm=outer_circle.max_residual_mm,
                    )
                if (
                    outer_circle.rms_residual_mm is not None
                    and outer_circle.max_residual_mm is not None
                    and outer_circle.rms_residual_mm <= 0.12
                    and outer_circle.max_residual_mm <= 0.35
                ):
                    primitive_proposals.append({
                        "id": "outer-circle-0", "kind": "outer_circle",
                        "status": "pending", "target_loop_index": 0,
                        "circle": {
                            "center": {"x_mm": outer_circle.center.x_mm,
                                       "y_mm": outer_circle.center.y_mm},
                            "radius_mm": outer_circle.radius_mm,
                            "is_hole": False,
                            "rms_residual_mm": outer_circle.rms_residual_mm,
                            "max_residual_mm": outer_circle.max_residual_mm,
                        },
                        "material_envelope": outer_envelope,
                    })
            # The safe outer-loop simplifier removes isolated shadow pixels.
            # A genuinely round washer can therefore become a better circle
            # candidate after that cleanup than in the raw mask.
            if (
                not any(
                    item.get("kind") == "outer_circle"
                    for item in primitive_proposals
                )
                and len(outer) == 1
                and len(outer[0].points) >= 6
                and self._loop_circularity(outer[0]) >= 0.94
            ):
                outer_circle = fit_circle_candidate(
                    outer[0].points, is_hole=False
                )
                outer_circle, outer_envelope = (
                    self.opencv.refine_circle_to_material_envelope(
                        image, calibration, outer_circle
                    )
                )
                if (
                    outer_circle.rms_residual_mm is not None
                    and outer_circle.max_residual_mm is not None
                    and outer_circle.rms_residual_mm <= 0.12
                    and outer_circle.max_residual_mm <= 0.35
                ):
                    primitive_proposals.append({
                        "id": "outer-circle-0", "kind": "outer_circle",
                        "status": "pending", "target_loop_index": 0,
                        "circle": {
                            "center": {"x_mm": outer_circle.center.x_mm,
                                       "y_mm": outer_circle.center.y_mm},
                            "radius_mm": outer_circle.radius_mm,
                            "is_hole": False,
                            "rms_residual_mm": outer_circle.rms_residual_mm,
                            "max_residual_mm": outer_circle.max_residual_mm,
                        },
                        "material_envelope": outer_envelope,
                    })
            # A shadow-distorted round part can fail the ordinary contour-fit
            # residual even though its complete radial profiles contain stable
            # concentric edge bands. Offer those bands for explicit review.
            if not any(
                item.get("kind") == "outer_circle"
                for item in primitive_proposals
            ) and raw_external:
                contour = max(raw_external, key=cv2.contourArea)
                perimeter = float(cv2.arcLength(contour, True))
                area = float(abs(cv2.contourArea(contour)))
                circularity = (
                    4.0 * math.pi * area / (perimeter * perimeter)
                    if perimeter > 0 else 0.0
                )
                coarse_vertices = len(
                    cv2.approxPolyDP(contour, 0.01 * perimeter, True)
                )
                moments = cv2.moments(contour)
                if (
                    circularity >= 0.86
                    and coarse_vertices >= 9
                    and abs(moments["m00"]) > 1e-9
                ):
                    if len(circles) == 1:
                        # A washer's inner and outer material bands are
                        # concentric. The clean bore is usually a much more
                        # reliable centre anchor than the shadowed silhouette.
                        center_px = np.asarray(
                            (
                                circles[0].center.x_mm
                                / calibration.mm_per_pixel,
                                image.shape[0] - 1
                                - circles[0].center.y_mm
                                / calibration.mm_per_pixel,
                            ),
                            dtype="float64",
                        )
                    else:
                        center_px = np.asarray(
                            (
                                moments["m10"] / moments["m00"],
                                moments["m01"] / moments["m00"],
                            ),
                            dtype="float64",
                        )
                    radii_px = np.linalg.norm(
                        contour[:, 0, :].astype("float64") - center_px,
                        axis=1,
                    )
                    initial_radius_px = float(np.median(radii_px))
                    radial_outer = refine_radial_material_edge(
                        cv2,
                        np,
                        image,
                        center_px=center_px,
                        radius_px=initial_radius_px,
                        mm_per_pixel=calibration.mm_per_pixel,
                        is_hole=False,
                        search_outside_mm=1.50,
                        search_inside_mm=1.50,
                    )
                    radial_edge_reports.append({
                        "circle_index": "outer-review",
                        "is_hole": False,
                        "accepted": radial_outer.accepted,
                        "reason": radial_outer.reason,
                        "circularity": circularity,
                        "coarse_vertices": coarse_vertices,
                        "candidate_radii_mm": [
                            initial_radius_px * calibration.mm_per_pixel
                            - item.offset_mm
                            for item in radial_outer.alternatives
                        ],
                    })
                    stable_outer = rank_radial_edges_by_center_stability(
                        cv2,
                        np,
                        image,
                        center_px=center_px,
                        radius_px=initial_radius_px,
                        mm_per_pixel=calibration.mm_per_pixel,
                        is_hole=False,
                        search_outside_mm=1.50,
                        search_inside_mm=1.50,
                    )
                    proposal_candidates = stable_outer or [
                        {
                            "radius_mm": (
                                initial_radius_px * calibration.mm_per_pixel
                                - candidate.offset_mm
                            ),
                            "median_score": candidate.score,
                            "minimum_scale_support": candidate.scale_support,
                            "uncertainty_mm": candidate.uncertainty_mm,
                            "profile_width_mm": candidate.profile_width_mm,
                            "sustained_contrast": (
                                candidate.sustained_contrast
                            ),
                            "outside_uniformity": (
                                candidate.outside_uniformity
                            ),
                            "inside_uniformity": (
                                candidate.inside_uniformity
                            ),
                            "polarity_confidence": (
                                candidate.polarity_confidence
                            ),
                        }
                        for candidate in radial_outer.alternatives
                    ]
                    for candidate_index, candidate in enumerate(
                        proposal_candidates
                    ):
                        radius_mm = float(candidate["radius_mm"])
                        primitive_proposals.append({
                            "id": f"outer-circle-radial-{candidate_index}",
                            "kind": "outer_circle",
                            "status": "pending",
                            "target_loop_index": 0,
                            "ambiguity_group": "outer-circle-radial",
                            "circle": {
                                "center": {
                                    "x_mm": float(center_px[0])
                                    * calibration.mm_per_pixel,
                                    "y_mm": float(
                                        image.shape[0] - 1 - center_px[1]
                                    ) * calibration.mm_per_pixel,
                                },
                                "radius_mm": radius_mm,
                                "is_hole": False,
                                "rms_residual_mm": candidate["uncertainty_mm"],
                                "max_residual_mm": candidate["uncertainty_mm"],
                            },
                            "edge_score": candidate["median_score"],
                            "scale_support": candidate[
                                "minimum_scale_support"
                            ],
                            "uncertainty_mm": candidate["uncertainty_mm"],
                            "profile_width_mm": candidate.get(
                                "profile_width_mm", 0.0
                            ),
                            "sustained_contrast": candidate.get(
                                "sustained_contrast", 0.0
                            ),
                            "outside_uniformity": candidate.get(
                                "outside_uniformity", 0.0
                            ),
                            "inside_uniformity": candidate.get(
                                "inside_uniformity", 0.0
                            ),
                            "polarity_confidence": candidate.get(
                                "polarity_confidence", 0.0
                            ),
                        })
        # Every polygonal inner contour is a first-class review item. This is
        # intentionally independent of automatic circle confidence: users
        # must always be able to keep it, convert it to a true Sketcher circle,
        # or remove a false dust/reflection hole.
        for loop_index, loop in enumerate(inner):
            points = loop.normalized_points()
            width = max(point.x_mm for point in points) - min(
                point.x_mm for point in points
            )
            height = max(point.y_mm for point in points) - min(
                point.y_mm for point in points
            )
            aspect = max(width, height) / max(min(width, height), 1e-9)
            circularity = self._loop_circularity(loop)
            try:
                _preview_loop, vector_details = vectorize_contour_loop(loop)
            except (ValueError, RuntimeError):
                vector_details = {}
            circle_data = None
            circle_plausible = False
            if len(points) >= 6:
                try:
                    fitted = fit_circle_candidate(points, is_hole=True)
                    circle_data = {
                        "center": {
                            "x_mm": fitted.center.x_mm,
                            "y_mm": fitted.center.y_mm,
                        },
                        "radius_mm": fitted.radius_mm,
                        "is_hole": True,
                        "rms_residual_mm": fitted.rms_residual_mm,
                        "max_residual_mm": fitted.max_residual_mm,
                    }
                    diameter = 2.0 * fitted.radius_mm
                    # Scanner shadows and chamfers often make an otherwise
                    # round through-hole a little rougher than a synthetic
                    # circle.  Keep the gate strict on topology/aspect, but
                    # allow enough edge residual for the user to receive an
                    # editable circle proposal instead of a wobbly polygon.
                    # This only proposes a circle; it is never accepted
                    # without the user's confirmation.
                    circle_plausible = bool(
                        circularity >= 0.90
                        and aspect <= 1.18
                        and float(fitted.rms_residual_mm or 0.0)
                        <= max(0.20, diameter * 0.025)
                        and float(fitted.max_residual_mm or 0.0)
                        <= max(0.55, diameter * 0.065)
                    )
                except (ValueError, RuntimeError):
                    circle_data = None
            shape_kind = (
                "circle" if circle_plausible
                else "rounded_polygon" if (
                    vector_details.get("line_segments", 0) >= 2
                    or vector_details.get("polygon_like")
                )
                else "freeform"
            )
            primitive_proposals.append({
                "id": f"inner-contour-{loop_index}",
                "kind": "inner_contour",
                "status": "pending",
                "target_inner_loop_index": loop_index,
                "circle": circle_data,
                "circle_plausible": circle_plausible,
                "shape_kind": shape_kind,
                "circularity": circularity,
                "aspect_ratio": aspect,
                "vectorization_preview": vector_details,
                "contour_points_mm": [
                    [point.x_mm, point.y_mm] for point in points
                ],
            })
        annotate_candidate_groups(primitive_proposals)
        if polygon_hole_seed_radius is not None:
            anchored_group = [
                proposal
                for proposal in primitive_proposals
                if proposal.get("kind") == "hole_circle"
                and proposal.get("ambiguity_group") == "hole-circle-0"
            ]
            if anchored_group:
                preferred = min(
                    anchored_group,
                    key=lambda proposal: abs(
                        float(proposal["circle"]["radius_mm"])
                        - polygon_hole_seed_radius
                    ),
                )
                ordered = [
                    preferred,
                    *[
                        item for item in sorted(
                            anchored_group,
                            key=lambda proposal: float(
                                proposal.get(
                                    "recommendation_score", 0.0
                                )
                            ),
                            reverse=True,
                        )
                        if item is not preferred
                    ],
                ]
                for rank, proposal in enumerate(ordered, 1):
                    proposal["candidate_rank"] = rank
                    proposal["recommended"] = proposal is preferred
                preferred["recommendation_reason"] = (
                    "regular-polygon-center-upper-envelope"
                )
        candidate_uncertainties = [
            float(proposal["uncertainty_mm"])
            for proposal in primitive_proposals
            if proposal.get("uncertainty_mm") is not None
        ]
        measurement_uncertainty = combine_measurement_uncertainty(
            mm_per_pixel=calibration.mm_per_pixel,
            calibration_source=calibration.source,
            localization_uncertainty_mm=(
                min(candidate_uncertainties)
                if candidate_uncertainties else calibration.mm_per_pixel
            ),
        )
        geometry = ScanGeometry(
            mm_per_pixel=calibration.mm_per_pixel,
            outer_loops=outer,
            inner_loops=inner,
            circles=circles,
            metadata={
                "backend": self.name, "image_path": str(image_path),
                "selection_point_px": list(selection_point_px) if selection_point_px else None,
                "primitive_proposals": primitive_proposals,
                "ambiguity_warnings": ambiguity_warnings,
                "measurement_uncertainty": measurement_uncertainty,
            },
        )
        validation = validate_scan_geometry(geometry)
        diagnostics = {
            "backend": self.name,
            "fusion": fusion,
            "sam_positive_point_px": list(positive[0]) if positive else None,
            "regularization": regularization,
            "material_edge_optimizer": material_edge_report,
            "full_resolution_edge_refinement": [
                {
                    "median_movement_mm": item.median_movement_px * calibration.mm_per_pixel,
                    "p95_movement_mm": item.p95_movement_px * calibration.mm_per_pixel,
                    "maximum_movement_mm": item.maximum_movement_px * calibration.mm_per_pixel,
                    "moved_fraction": item.moved_fraction,
                }
                for item in edge_refinement
            ],
            "selected_component": selected,
            "opencv_candidate_count": len(candidates),
            "source_diagnostics": {
                "sam-vit-b": sam_result.diagnostics,
                "light-hq-sam": hq_result.diagnostics,
            },
            "contours": contour_diagnostics,
            "hole_circle_fits": circle_reports,
            "material_envelope_fits": envelope_reports,
            "radial_material_edges": radial_edge_reports,
            "ambiguity_warnings": ambiguity_warnings,
            "measurement_uncertainty": measurement_uncertainty,
            "validation": {
                "valid": validation.valid,
                "issues": [
                    {"code": issue.code, "message": issue.message}
                    for issue in validation.issues
                ],
            },
        }
        return AnalysisResult(geometry, diagnostics), fused, {
            "opencv": opencv_refined, "sam-vit-b": sam_mask, "light-hq-sam": hq_mask,
        }

    def analyze(
        self, image_path, calibration, settings, mask_edits=None,
        selection_point_px=None, negative_points_px=None,
    ):
        result, _mask, _sources = self.analyze_with_mask(
            image_path, calibration, settings, mask_edits, selection_point_px,
            negative_points_px,
        )
        return result

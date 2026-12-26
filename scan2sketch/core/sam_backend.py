"""Optional Segment Anything spike backend; never imported by FreeCAD startup."""

from __future__ import annotations

from pathlib import Path
import time

from .image_io import read_color, write_image
from .backends import AnalysisResult, AnalysisSettings
from .models import PointMM, ScanGeometry
from .mask_regularization import regularize_mask_boundary
from .opencv_backend import OpenCVBackend
from .primitive_fitting import fit_circle_candidate
from .validation import validate_scan_geometry
from .compute_device import select_torch_device


class SAMBackend:
    name = "sam-vit-b-prototype"

    def __init__(self, checkpoint_path):
        try:
            import cv2
            import numpy as np
            import torch
            from segment_anything import SamPredictor, sam_model_registry
        except ImportError as exc:
            raise RuntimeError(
                "SAM ist nur in der isolierten .venv-sam-Testumgebung verfügbar."
            ) from exc
        checkpoint = Path(checkpoint_path)
        if not checkpoint.is_file():
            raise FileNotFoundError(checkpoint)
        started = time.perf_counter()
        self.device = select_torch_device(torch)
        model = sam_model_registry["vit_b"](checkpoint=str(checkpoint))
        model.to(device=self.device)
        model.eval()
        self.predictor = SamPredictor(model)
        self.cv2 = cv2
        self.np = np
        self.torch = torch
        self.model_load_seconds = time.perf_counter() - started
        self._loop_extractor = OpenCVBackend()
        self._embedding_key = None

    def analyze_box(
        self,
        image_path,
        calibration,
        bbox_px,
        settings=AnalysisSettings(),
        crop_margin_fraction=0.30,
        positive_points_px=None,
        negative_points_px=None,
        mask_edits=None,
        fit_circles=True,
        image_bgr=None,
    ):
        cv2 = self.cv2
        np = self.np
        image = (
            image_bgr
            if image_bgr is not None
            else read_color(cv2, image_path)
        )
        if image is None:
            raise ValueError(f"Bild konnte nicht geladen werden: {image_path}")
        x, y, width, height = [int(value) for value in bbox_px]
        margin = max(24, round(max(width, height) * crop_margin_fraction))
        left = max(0, x - margin)
        top = max(0, y - margin)
        right = min(image.shape[1], x + width + margin)
        bottom = min(image.shape[0], y + height + margin)
        crop_bgr = image[top:bottom, left:right]
        crop_rgb = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2RGB)
        prompt_box = np.array(
            [x - left, y - top, x + width - left, y + height - top], dtype=float
        )
        positive_points_px = positive_points_px or []
        negative_points_px = negative_points_px or []
        prompt_points = [
            [float(px - left), float(py - top)]
            for px, py in positive_points_px + negative_points_px
        ]
        prompt_labels = [1] * len(positive_points_px) + [0] * len(negative_points_px)
        embedding_key = (
            str(Path(image_path).resolve()),
            Path(image_path).stat().st_mtime_ns,
            left,
            top,
            right,
            bottom,
        )
        embedding_started = time.perf_counter()
        with self.torch.inference_mode():
            embedding_cache_hit = embedding_key == self._embedding_key
            if not embedding_cache_hit:
                self.predictor.set_image(crop_rgb)
                self._embedding_key = embedding_key
            embedding_seconds = time.perf_counter() - embedding_started
            prediction_started = time.perf_counter()
            masks, scores, logits = self.predictor.predict(
                point_coords=(np.asarray(prompt_points) if prompt_points else None),
                point_labels=(np.asarray(prompt_labels) if prompt_labels else None),
                box=prompt_box,
                multimask_output=True,
            )
        prediction_seconds = time.perf_counter() - prediction_started
        inference_seconds = embedding_seconds + prediction_seconds
        local_positive = [
            (round(px - left), round(py - top)) for px, py in positive_points_px
        ]
        local_negative = [
            (round(px - left), round(py - top)) for px, py in negative_points_px
        ]
        processed_candidates = []
        selection_details = []
        minimum_hole_area_px = (
            settings.minimum_component_area_mm2 / calibration.mm_per_pixel**2
        )
        for index, raw_mask in enumerate(masks):
            candidate = raw_mask.astype("uint8") * 255
            candidate = cv2.morphologyEx(
                candidate,
                cv2.MORPH_OPEN,
                cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3)),
            )
            count, labels, stats, _centroids = cv2.connectedComponentsWithStats(candidate)
            selected_label = None
            for px, py in local_positive:
                if 0 <= px < candidate.shape[1] and 0 <= py < candidate.shape[0]:
                    label = int(labels[py, px])
                    if label > 0:
                        selected_label = label
                        break
            if selected_label is None and count > 1:
                selected_label = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
            component = (
                (labels == selected_label).astype("uint8") * 255
                if selected_label is not None
                else np.zeros_like(candidate)
            )
            if local_negative:
                # A negative click means "keep this enclosed region as a hole".
                # Reflections can otherwise create many tiny false holes in a SAM
                # mask. Fill every enclosed background component that was not
                # explicitly selected by a negative prompt.
                background = (component == 0).astype("uint8")
                bg_count, bg_labels, _bg_stats, _bg_centroids = (
                    cv2.connectedComponentsWithStats(background)
                )
                border_labels = set(int(value) for value in bg_labels[0, :])
                border_labels.update(int(value) for value in bg_labels[-1, :])
                border_labels.update(int(value) for value in bg_labels[:, 0])
                border_labels.update(int(value) for value in bg_labels[:, -1])
                prompted_hole_labels = {
                    int(bg_labels[py, px])
                    for px, py in local_negative
                    if 0 <= px < component.shape[1]
                    and 0 <= py < component.shape[0]
                    and component[py, px] == 0
                }
                for background_label in range(1, bg_count):
                    if (
                        background_label not in border_labels
                        and background_label not in prompted_hole_labels
                    ):
                        component[bg_labels == background_label] = 255
            positive_ok = all(
                0 <= px < component.shape[1]
                and 0 <= py < component.shape[0]
                and component[py, px] > 0
                for px, py in local_positive
            )
            negative_ok = all(
                not (0 <= px < component.shape[1] and 0 <= py < component.shape[0])
                or component[py, px] == 0
                for px, py in local_negative
            )
            contours, hierarchy = cv2.findContours(
                component, cv2.RETR_TREE, cv2.CHAIN_APPROX_NONE
            )
            hole_count = 0
            if hierarchy is not None:
                for contour_index, contour in enumerate(contours):
                    if (
                        hierarchy[0][contour_index][3] >= 0
                        and abs(cv2.contourArea(contour)) >= minimum_hole_area_px
                    ):
                        hole_count += 1
            desired_hole_ok = not local_negative or hole_count > 0
            processed_candidates.append(component)
            selection_details.append(
                {
                    "index": index,
                    "score": float(scores[index]),
                    "positive_ok": positive_ok,
                    "negative_ok": negative_ok,
                    "hole_count": hole_count,
                    "area_px": int(np.count_nonzero(component)),
                    "selection_key": [
                        int(positive_ok and negative_ok),
                        int(desired_hole_ok),
                        float(scores[index]),
                    ],
                }
            )
        selected_index = max(
            range(len(processed_candidates)),
            key=lambda index: tuple(selection_details[index]["selection_key"]),
        )
        selected_crop = processed_candidates[selected_index]
        selected_crop, regularization_diagnostics = regularize_mask_boundary(
            cv2,
            np,
            selected_crop,
            mm_per_pixel=calibration.mm_per_pixel,
        )
        full_mask = np.zeros(image.shape[:2], dtype="uint8")
        full_mask[top:bottom, left:right] = selected_crop
        full_mask = self._loop_extractor.apply_mask_edits(
            full_mask, mask_edits, calibration
        )
        outer_loops, inner_loops, contour_diagnostics = (
            self._loop_extractor.extract_mask_loops(full_mask, calibration, settings)
        )
        circles = []
        primitive_proposals = []
        outer_circle_diagnostics = {"accepted": False}
        external_contours, _external_hierarchy = cv2.findContours(
            full_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE
        )
        if external_contours:
            raw_outer = max(external_contours, key=cv2.contourArea)
            raw_outer_points = [
                PointMM(
                    float(point[0][0]) * calibration.mm_per_pixel,
                    float(image.shape[0] - 1 - point[0][1]) * calibration.mm_per_pixel,
                )
                for point in raw_outer
            ]
            outer_circle = fit_circle_candidate(raw_outer_points, is_hole=False)
            outer_circle_acceptable = (
                outer_circle.rms_residual_mm is not None
                and outer_circle.max_residual_mm is not None
                and outer_circle.rms_residual_mm <= 0.12
                # This is only a visible, user-confirmed proposal.  A slightly
                # wider maximum bound keeps a genuinely round scanned washer
                # available despite one local highlight/shadow outlier.
                and outer_circle.max_residual_mm <= 0.35
            )
            outer_circle_diagnostics = {
                "accepted": outer_circle_acceptable,
                "rms_residual_mm": outer_circle.rms_residual_mm,
                "max_residual_mm": outer_circle.max_residual_mm,
                "radius_mm": outer_circle.radius_mm,
                "sample_count": len(raw_outer_points),
            }
            if outer_circle_acceptable:
                primitive_proposals.append(
                    {
                        "id": "outer-circle-0",
                        "kind": "outer_circle",
                        "status": "pending",
                        "target_loop_index": 0,
                        "circle": {
                            "center": {
                                "x_mm": outer_circle.center.x_mm,
                                "y_mm": outer_circle.center.y_mm,
                            },
                            "radius_mm": outer_circle.radius_mm,
                            "is_hole": False,
                            "rms_residual_mm": outer_circle.rms_residual_mm,
                            "max_residual_mm": outer_circle.max_residual_mm,
                        },
                    }
                )
        hybrid_circle_diagnostics = []
        if fit_circles and negative_points_px:
            for negative_point in negative_points_px:
                circle, stability, circle_diagnostics = (
                self._loop_extractor.fit_stable_hole_circle(
                    image,
                    [x, y, width, height],
                    calibration,
                    target_px=negative_point,
                )
            )
                circle_report = dict(circle_diagnostics)
                circle_report["prompt_px"] = list(negative_point)
                if circle is not None:
                    px, py = negative_point
                    clicked_circle = (
                        (px * calibration.mm_per_pixel - circle.center.x_mm) ** 2
                    + (
                        (image.shape[0] - 1 - py) * calibration.mm_per_pixel
                        - circle.center.y_mm
                    )
                    ** 2
                    <= circle.radius_mm**2
                    )
                    stable = (
                        stability is not None
                        and stability.stable_for_review
                        and circle.rms_residual_mm is not None
                        and circle.max_residual_mm is not None
                        and circle.rms_residual_mm <= 0.12
                        and circle.max_residual_mm <= 0.30
                    )
                    duplicate = any(
                        existing.is_hole
                        and (
                            (existing.center.x_mm - circle.center.x_mm) ** 2
                            + (existing.center.y_mm - circle.center.y_mm) ** 2
                        )
                        ** 0.5
                        <= 0.20
                        and abs(existing.radius_mm - circle.radius_mm) <= 0.20
                        for existing in circles
                    )
                    circle_report.update(
                        {
                            "negative_prompt_inside_circle": clicked_circle,
                            "stable_for_review": stable,
                            "duplicate": duplicate,
                            "stability": (
                                {
                                    "candidate_count": len(stability.candidates),
                                    "center_range_mm": stability.center_range_mm,
                                    "radius_range_mm": stability.radius_range_mm,
                                    "boundary_rms_range_mm": stability.boundary_rms_range_mm,
                                    "boundary_p95_range_mm": stability.boundary_p95_range_mm,
                                    "boundary_max_range_mm": stability.boundary_max_range_mm,
                                    "minimum_angular_coverage": stability.minimum_angular_coverage,
                                    "representative_rms_residual_mm": circle.rms_residual_mm,
                                    "representative_max_residual_mm": circle.max_residual_mm,
                                    "backend_gate": stability.stable_for_review,
                                }
                                if stability is not None
                                else None
                            ),
                        }
                    )
                    if clicked_circle and stable and not duplicate:
                        circles.append(circle)
                hybrid_circle_diagnostics.append(circle_report)
            if any(circle.is_hole for circle in circles):
                inner_loops = []
        geometry = ScanGeometry(
            calibration.mm_per_pixel,
            outer_loops,
            inner_loops,
            circles=circles,
            metadata={
                "backend": self.name,
                "image_path": str(image_path),
                "prompt_bbox_px": list(bbox_px),
                "primitive_proposals": primitive_proposals,
            },
        )
        validation = validate_scan_geometry(geometry)
        diagnostics = {
            "model_load_seconds": self.model_load_seconds,
            "inference_seconds": inference_seconds,
            "embedding_seconds": embedding_seconds,
            "prediction_seconds": prediction_seconds,
            "embedding_cache_hit": embedding_cache_hit,
            "crop_bbox_px": [left, top, right - left, bottom - top],
            "prompt_bbox_px": list(bbox_px),
            "positive_points_px": [list(point) for point in positive_points_px],
            "negative_points_px": [list(point) for point in negative_points_px],
            "mask_candidates": len(masks),
            "selected_mask_index": selected_index,
            "selected_predicted_iou": float(min(1.0, max(0.0, scores[selected_index]))),
            "all_predicted_ious": [float(min(1.0, max(0.0, value))) for value in scores],
            "mask_selection_details": selection_details,
            "mask_regularization": regularization_diagnostics,
            "mask_area_px": int(np.count_nonzero(full_mask)),
            "hybrid_circle": (
                hybrid_circle_diagnostics[0] if hybrid_circle_diagnostics else {}
            ),
            "hybrid_circles": hybrid_circle_diagnostics,
            "outer_circle": outer_circle_diagnostics,
            **contour_diagnostics,
            "validation": {
                "valid": validation.valid,
                "outer_loop_count": validation.outer_loop_count,
                "inner_loop_count": validation.inner_loop_count,
                "issues": [
                    {"code": issue.code, "message": issue.message}
                    for issue in validation.issues
                ],
            },
        }
        return AnalysisResult(geometry, diagnostics), full_mask

    def render_overlay(self, image_path, result, output_path):
        cv2 = self.cv2
        np = self.np
        image = read_color(cv2, image_path)
        height = image.shape[0]
        scale = result.geometry.mm_per_pixel
        for loop in result.geometry.outer_loops:
            pixels = np.array(
                [
                    [round(point.x_mm / scale), round(height - 1 - point.y_mm / scale)]
                    for point in loop.normalized_points()
                ],
                dtype="int32",
            ).reshape((-1, 1, 2))
            cv2.polylines(image, [pixels], True, (0, 255, 0), 4, cv2.LINE_AA)
        for loop in result.geometry.inner_loops:
            pixels = np.array(
                [
                    [round(point.x_mm / scale), round(height - 1 - point.y_mm / scale)]
                    for point in loop.normalized_points()
                ],
                dtype="int32",
            ).reshape((-1, 1, 2))
            cv2.polylines(image, [pixels], True, (255, 0, 0), 4, cv2.LINE_AA)
        for circle in result.geometry.circles:
            center = (
                round(circle.center.x_mm / scale),
                round(height - 1 - circle.center.y_mm / scale),
            )
            cv2.circle(
                image,
                center,
                round(circle.radius_mm / scale),
                (255, 0, 0) if circle.is_hole else (0, 255, 0),
                4,
                cv2.LINE_AA,
            )
        for proposal in result.geometry.metadata.get("primitive_proposals", []):
            if proposal.get("status") != "pending" or proposal.get("kind") != "outer_circle":
                continue
            circle = proposal["circle"]
            center = circle["center"]
            cv2.circle(
                image,
                (
                    round(float(center["x_mm"]) / scale),
                    round(height - 1 - float(center["y_mm"]) / scale),
                ),
                round(float(circle["radius_mm"]) / scale),
                (0, 210, 245),
                4,
                cv2.LINE_AA,
            )
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        if not write_image(cv2, output_path, image):
            raise OSError(output_path)

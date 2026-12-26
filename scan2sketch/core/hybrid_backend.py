"""Production-oriented OpenCV + Segment Anything analysis orchestration."""

from __future__ import annotations

from .image_io import read_color
from .opencv_backend import OpenCVBackend
from .sam_backend import SAMBackend
from .validation import validate_scan_geometry


class HybridSAMOpenCVBackend:
    """Use OpenCV for object prompting and CAD cleanup, SAM for the silhouette."""

    name = "hybrid-sam-vit-b-opencv"

    def __init__(self, checkpoint_path):
        self.opencv = OpenCVBackend()
        self.sam = SAMBackend(checkpoint_path)

    def analyze(
        self,
        image_path,
        calibration,
        settings,
        mask_edits=None,
        selection_point_px=None,
    ):
        image = read_color(self.opencv.cv2, image_path)
        if image is None:
            raise ValueError(f"Bild konnte nicht geladen werden: {image_path}")
        _bootstrap, selected, candidates = self.opencv._segment_saturated_object(
            image,
            settings,
            calibration,
            selection_point_px=selection_point_px,
        )
        positive_points = [selection_point_px] if selection_point_px is not None else []
        result, _mask = self.sam.analyze_box(
            image_path,
            calibration,
            selected["bbox_px"],
            settings,
            positive_points_px=positive_points,
            mask_edits=mask_edits,
        )
        # SAM is excellent at the outer silhouette, but a single positive
        # object prompt can fill a real opening.  Recover a genuinely circular
        # hole from the original pixels with the already measured multi-edge
        # OpenCV fitter.  The fit is accepted only after the neutral topology
        # validator confirms it lies inside exactly one outer loop.
        automatic_hole = None
        hole_stability = None
        hole_diagnostics = {}
        if not result.geometry.inner_loops:
            automatic_hole, hole_stability, hole_diagnostics = (
                self.opencv.fit_stable_hole_circle(
                    image,
                    selected["bbox_px"],
                    calibration,
                )
            )
        if automatic_hole is not None and hole_stability is not None:
            acceptable = (
                hole_stability.stable_for_review
                and automatic_hole.rms_residual_mm is not None
                and automatic_hole.max_residual_mm is not None
                and automatic_hole.rms_residual_mm <= 0.12
                and automatic_hole.max_residual_mm <= 0.30
            )
            if acceptable:
                original_inner_loops = result.geometry.inner_loops
                result.geometry.inner_loops = []
                result.geometry.circles.append(automatic_hole)
                if not validate_scan_geometry(result.geometry).valid:
                    result.geometry.circles.pop()
                    result.geometry.inner_loops = original_inner_loops
                    automatic_hole = None
        final_validation = validate_scan_geometry(result.geometry)
        result.geometry.metadata["backend"] = self.name
        result.geometry.metadata["selection_point_px"] = (
            list(selection_point_px) if selection_point_px is not None else None
        )
        result.diagnostics.update(
            {
                "backend": self.name,
                "opencv_prompt_component": selected,
                "selected_component": selected,
                "opencv_prompt_candidate_count": len(candidates),
                "hybrid_strategy": (
                    "OpenCV object selection -> SAM silhouette -> OpenCV contour/primitive cleanup"
                ),
                "correction_review": {"sections": [], "review_queue": []},
                "automatic_hole_circle": {
                    "accepted": automatic_hole is not None,
                    "fit": hole_diagnostics,
                },
            }
        )
        result.diagnostics["validation"] = {
            "valid": final_validation.valid,
            "outer_loop_count": final_validation.outer_loop_count,
            "inner_loop_count": final_validation.inner_loop_count,
            "issues": [
                {"code": issue.code, "message": issue.message}
                for issue in final_validation.issues
            ],
        }
        validation = result.diagnostics["validation"]
        result.diagnostics["analysis_gate"] = {
            "outer_stable": True,
            "hole_required": bool(
                result.geometry.inner_loops
                or any(circle.is_hole for circle in result.geometry.circles)
            ),
            "hole_stable": True,
            "topology_valid": bool(validation["valid"]),
            "ready_for_sketch": bool(validation["valid"]),
            "ready_for_correction_review": bool(validation["valid"]),
            "primitive_replacement_requires_confirmation": True,
        }
        return result

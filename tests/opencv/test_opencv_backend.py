import importlib.util
from pathlib import Path
import tempfile
import unittest

from PIL import Image, ImageDraw

from scan2sketch.core.backends import AnalysisSettings
from scan2sketch.core.calibration import Calibration


@unittest.skipUnless(importlib.util.find_spec("cv2"), "isolated OpenCV environment required")
class OpenCVBackendTests(unittest.TestCase):
    def test_boundary_refinement_snaps_soft_shadow_to_first_hard_edge(self):
        import cv2
        import numpy as np

        from scan2sketch.core.boundary_refinement import snap_mask_to_first_edge

        image = np.full((360, 360, 3), 238, dtype="uint8")
        shadow = np.zeros((360, 360), dtype="uint8")
        cv2.circle(shadow, (180, 180), 110, 8, -1)
        shadow = cv2.GaussianBlur(shadow, (31, 31), 0)
        image = np.clip(image.astype("int16") - shadow[:, :, None], 0, 255).astype("uint8")
        cv2.circle(image, (180, 180), 82, (55, 65, 75), -1)
        coarse = np.zeros((360, 360), dtype="uint8")
        cv2.circle(coarse, (180, 180), 110, 255, -1)

        refined, diagnostics = snap_mask_to_first_edge(
            cv2, np, image, coarse, maximum_movement_px=48
        )
        contour = max(
            cv2.findContours(refined, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0],
            key=cv2.contourArea,
        )
        (_center_x, _center_y), radius = cv2.minEnclosingCircle(contour)
        self.assertAlmostEqual(radius, 82, delta=3)
        self.assertGreater(diagnostics.median_movement_px, 10.0)

    def test_boundary_refinement_does_not_chase_texture_inside_exact_mask(self):
        import cv2
        import numpy as np

        from scan2sketch.core.boundary_refinement import snap_mask_to_first_edge

        image = np.full((320, 320, 3), 240, dtype="uint8")
        cv2.rectangle(image, (80, 90), (240, 230), (70, 70, 70), -1)
        cv2.putText(image, "TEST", (105, 170), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (230, 230, 230), 3)
        exact = np.zeros((320, 320), dtype="uint8")
        cv2.rectangle(exact, (80, 90), (240, 230), 255, -1)
        refined, diagnostics = snap_mask_to_first_edge(
            cv2, np, image, exact, maximum_movement_px=48
        )
        difference = np.count_nonzero((refined > 0) != (exact > 0))
        self.assertLess(difference, 1800)
        self.assertLessEqual(diagnostics.median_movement_px, 3.0)

    def test_click_selects_smaller_object_instead_of_largest(self):
        import cv2
        import numpy as np

        from scan2sketch.core.opencv_backend import OpenCVBackend

        image = np.full((420, 600, 3), 245, dtype="uint8")
        cv2.rectangle(image, (40, 80), (300, 340), (40, 80, 180), -1)
        cv2.rectangle(image, (410, 150), (530, 270), (40, 80, 180), -1)
        backend = OpenCVBackend()
        _largest_mask, largest, _ = backend._segment_saturated_object(
            image, AnalysisSettings(), Calibration(0.1, "synthetic")
        )
        selected_mask, selected, _ = backend._segment_saturated_object(
            image,
            AnalysisSettings(),
            Calibration(0.1, "synthetic"),
            selection_point_px=(470, 210),
        )
        self.assertLess(selected["area_px"], largest["area_px"])
        self.assertTrue(selected["selected_by_click"])
        self.assertEqual(selected["selection_point_px"], [470.0, 210.0])
        self.assertNotEqual(int(selected_mask[210, 470]), 0)

    def test_scanner_frame_shadow_does_not_hide_the_largest_part(self):
        import cv2
        import numpy as np

        from scan2sketch.core.opencv_backend import OpenCVBackend

        image = np.full((500, 700, 3), 245, dtype="uint8")
        # Scanner frame plus a soft/dark bridge into the actual part.
        cv2.rectangle(image, (0, 0), (12, 499), (65, 65, 65), -1)
        cv2.rectangle(image, (10, 235), (100, 240), (90, 90, 90), -1)
        cv2.rectangle(image, (95, 80), (260, 420), (90, 90, 90), -1)
        # A central speck that must not win merely because it is isolated.
        cv2.circle(image, (430, 250), 12, (70, 70, 70), -1)

        mask, selected, _ = OpenCVBackend()._segment_saturated_object(
            image, AnalysisSettings(), Calibration(0.1, "synthetic")
        )
        x, y, width, height = selected["bbox_px"]
        self.assertLess(x, 120)
        self.assertGreater(width, 140)
        self.assertGreater(height, 300)
        self.assertGreater(selected["area_px"], 50000)

    def test_mask_edits_add_and_remove_exact_pixel_regions(self):
        import cv2
        import numpy as np

        from scan2sketch.core.opencv_backend import OpenCVBackend

        mask = np.zeros((100, 100), dtype="uint8")
        cv2.rectangle(mask, (20, 20), (80, 80), 255, -1)
        edited = OpenCVBackend().apply_mask_edits(
            mask,
            [
                {
                    "operation": "remove",
                    "x_px": 50,
                    "y_px": 50,
                    "radius_mm": 1.0,
                    "radius_px": 10,
                },
                {
                    "operation": "add",
                    "x_px": 10,
                    "y_px": 10,
                    "radius_mm": 0.5,
                    "radius_px": 5,
                },
            ],
            Calibration(0.1, "synthetic"),
        )
        self.assertEqual(int(edited[50, 50]), 0)
        self.assertEqual(int(edited[10, 10]), 255)
        self.assertEqual(int(mask[50, 50]), 255, "input mask must remain unchanged")

    def test_mask_edit_rejects_unknown_operation(self):
        import numpy as np

        from scan2sketch.core.opencv_backend import OpenCVBackend

        with self.assertRaises(ValueError):
            OpenCVBackend().apply_mask_edits(
                np.zeros((20, 20), dtype="uint8"),
                [{"operation": "magic", "x_px": 2, "y_px": 2, "radius_mm": 1}],
                Calibration(0.1, "synthetic"),
            )

    def test_target_point_selects_nearest_of_two_circle_holes(self):
        import cv2
        import numpy as np

        from scan2sketch.core.opencv_backend import OpenCVBackend

        image = np.full((420, 420, 3), 235, dtype="uint8")
        cv2.rectangle(image, (30, 30), (390, 390), (70, 70, 70), -1)
        cv2.circle(image, (135, 210), 38, (235, 235, 235), -1)
        cv2.circle(image, (285, 210), 55, (235, 235, 235), -1)
        backend = OpenCVBackend()
        left, _stability, _details = backend.fit_stable_hole_circle(
            image, [30, 30, 360, 360], Calibration(0.05, "synthetic"), target_px=(135, 210)
        )
        right, _stability, _details = backend.fit_stable_hole_circle(
            image, [30, 30, 360, 360], Calibration(0.05, "synthetic"), target_px=(285, 210)
        )
        self.assertLess(left.center.x_mm, right.center.x_mm)
        self.assertAlmostEqual(left.radius_mm, 1.9, delta=0.18)
        self.assertAlmostEqual(right.radius_mm, 2.75, delta=0.18)

    def test_center_anchored_circle_does_not_drift_to_one_sided_reflection(self):
        import cv2
        import numpy as np

        from scan2sketch.core.opencv_backend import OpenCVBackend

        image = np.full((220, 220, 3), 235, dtype="uint8")
        cv2.circle(image, (110, 105), 34, (35, 35, 35), 3)
        cv2.ellipse(image, (110, 114), (28, 12), 0, 0, 180, (250, 250, 250), 4)
        circle, diagnostics = OpenCVBackend().fit_center_anchored_hole_circle(
            image,
            (40, 35, 140, 140),
            Calibration(0.05, "synthetic"),
            (110, 105),
            1.55,
        )
        self.assertTrue(diagnostics["accepted"])
        self.assertAlmostEqual(circle.center.x_mm, 5.5)
        self.assertAlmostEqual(circle.center.y_mm, (219 - 105) * 0.05)
        self.assertAlmostEqual(circle.radius_mm, 1.8, delta=0.08)

    def test_circle_material_envelope_preserves_outer_edge_and_hole(self):
        import cv2
        import numpy as np

        from scan2sketch.core.models import CircleMM, PointMM
        from scan2sketch.core.opencv_backend import OpenCVBackend

        image = np.full((320, 320, 3), 240, dtype="uint8")
        # Contact shadow, outside bevel, material, inside bevel, open hole.
        cv2.circle(image, (160, 160), 108, (205, 205, 205), -1)
        cv2.circle(image, (160, 160), 100, (115, 115, 115), -1)
        cv2.circle(image, (160, 160), 92, (55, 55, 55), -1)
        cv2.circle(image, (160, 160), 58, (125, 125, 125), -1)
        cv2.circle(image, (160, 160), 50, (240, 240, 240), -1)
        calibration = Calibration(0.05, "synthetic")
        center = PointMM(8.0, (319 - 160) * 0.05)
        backend = OpenCVBackend()
        outer, outer_report = backend.refine_circle_to_material_envelope(
            image, calibration, CircleMM(center, 4.80, is_hole=False)
        )
        hole, hole_report = backend.refine_circle_to_material_envelope(
            image, calibration, CircleMM(center, 2.70, is_hole=True)
        )
        self.assertTrue(outer_report["accepted"])
        self.assertTrue(hole_report["accepted"])
        self.assertAlmostEqual(outer.radius_mm, 5.0, delta=0.08)
        self.assertAlmostEqual(hole.radius_mm, 2.5, delta=0.08)
        self.assertGreater(outer.radius_mm, 4.80)
        self.assertLess(hole.radius_mm, 2.70)

    def test_circle_material_envelope_rejects_large_ambiguous_hole_jump(self):
        import cv2
        import numpy as np

        from scan2sketch.core.models import CircleMM, PointMM
        from scan2sketch.core.opencv_backend import OpenCVBackend

        image = np.full((320, 320, 3), 240, dtype="uint8")
        cv2.circle(image, (160, 160), 110, (50, 50, 50), -1)
        cv2.circle(image, (160, 160), 70, (130, 130, 130), -1)
        cv2.circle(image, (160, 160), 55, (240, 240, 240), -1)
        calibration = Calibration(0.05, "synthetic")
        initial = CircleMM(PointMM(8.0, (319 - 160) * 0.05), 3.125, is_hole=True)
        refined, report = OpenCVBackend().refine_circle_to_material_envelope(
            image, calibration, initial
        )
        self.assertFalse(report["accepted"])
        self.assertEqual(report["reason"], "ambiguous_large_adjustment")
        self.assertEqual(refined, initial)

    def test_disagreement_is_localized_as_correction_section(self):
        import cv2
        import numpy as np

        from scan2sketch.core.correction_model import build_correction_sections
        from scan2sketch.core.opencv_stability import MaskCandidate

        first = np.zeros((120, 120), dtype="uint8")
        second = np.zeros_like(first)
        cv2.rectangle(first, (20, 20), (90, 90), 255, -1)
        cv2.rectangle(second, (20, 20), (96, 90), 255, -1)
        contour, _ = cv2.findContours(first, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
        sections, disagreement = build_correction_sections(
            cv2,
            np,
            contour[0],
            [
                MaskCandidate("first", "test", first, int(np.count_nonzero(first))),
                MaskCandidate("second", "test", second, int(np.count_nonzero(second))),
            ],
            (0, 0),
            120,
            0.10,
            threshold_mm=0.25,
        )
        self.assertGreaterEqual(len(sections), 1)
        self.assertGreater(max(disagreement), 0.50)
        self.assertTrue(any(section.bbox_mm[2] >= 9.0 for section in sections))

    def test_solid_hexagon_does_not_require_a_hole(self):
        from scan2sketch.core.opencv_backend import OpenCVBackend

        with tempfile.TemporaryDirectory() as directory:
            image_path = Path(directory) / "solid_hex.png"
            image = Image.new("RGB", (500, 500), "white")
            ImageDraw.Draw(image).regular_polygon(
                (250, 250, 110), 6, rotation=30, fill=(185, 135, 35)
            )
            image.save(image_path)
            result = OpenCVBackend().analyze(
                image_path,
                Calibration(0.02, "synthetic"),
                AnalysisSettings(simplify_tolerance_mm=0.15),
            )
            self.assertEqual(result.geometry.circles, [])
            self.assertFalse(result.diagnostics["analysis_gate"]["hole_required"])
            self.assertTrue(result.diagnostics["analysis_gate"]["ready_for_sketch"])
            self.assertTrue(
                result.diagnostics["analysis_gate"]["ready_for_correction_review"]
            )

    def test_low_saturation_gray_part_uses_contrast_fallback(self):
        from scan2sketch.core.opencv_backend import OpenCVBackend

        with tempfile.TemporaryDirectory() as directory:
            image_path = Path(directory) / "gray_part.png"
            image = Image.new("RGB", (500, 500), (238, 238, 238))
            ImageDraw.Draw(image).rounded_rectangle(
                (140, 170, 360, 330), radius=25, fill=(195, 195, 195)
            )
            image.save(image_path)
            result = OpenCVBackend().analyze(
                image_path,
                Calibration(0.02, "synthetic"),
                AnalysisSettings(simplify_tolerance_mm=0.15),
            )
            self.assertIn(
                result.diagnostics["selected_component"]["strategy"],
                {"color-distance", "intensity-distance"},
            )
            self.assertEqual(len(result.geometry.outer_loops), 1)
            self.assertTrue(result.diagnostics["analysis_gate"]["outer_stable"])

    def test_coloured_hexagon_with_round_hole(self):
        import cv2
        import numpy as np

        from scan2sketch.core.opencv_backend import OpenCVBackend
        from scan2sketch.core.opencv_stability import (
            analyze_grabcut_stability,
            analyze_stability,
        )

        with tempfile.TemporaryDirectory() as directory:
            image_path = Path(directory) / "hex_ring.png"
            image = Image.new("RGB", (500, 500), "white")
            draw = ImageDraw.Draw(image)
            draw.regular_polygon((250, 250, 110), 6, rotation=30, fill=(185, 135, 35))
            draw.ellipse((210, 210, 290, 290), fill=(245, 245, 245))
            image.save(image_path)
            backend = OpenCVBackend()
            result = backend.analyze(
                image_path,
                Calibration(0.02, "synthetic"),
                AnalysisSettings(simplify_tolerance_mm=0.15),
            )
            self.assertEqual(len(result.geometry.outer_loops), 1)
            self.assertGreaterEqual(len(result.geometry.outer_loops[0].points), 6)
            self.assertLessEqual(len(result.geometry.outer_loops[0].points), 12)
            self.assertEqual(len(result.geometry.circles), 1)
            self.assertAlmostEqual(result.geometry.circles[0].radius_mm, 0.8, delta=0.12)
            self.assertFalse(result.diagnostics["selected_component"]["touches_border"])
            hexagon = result.diagnostics["hexagon_candidate"]
            self.assertEqual(len(hexagon["vertices_mm"]), 6)
            self.assertLess(hexagon["rms_residual_mm"], 0.10)
            self.assertFalse(hexagon["accepted"])
            self.assertTrue(result.diagnostics["validation"]["valid"])
            self.assertTrue(result.diagnostics["hole_stability"]["fit_acceptable"])
            self.assertTrue(result.diagnostics["analysis_gate"]["ready_for_sketch"])
            image_bgr = cv2.imdecode(
                np.frombuffer(image_path.read_bytes(), dtype=np.uint8), cv2.IMREAD_COLOR
            )
            _mask, selected, _candidates = backend._segment_saturated_object(
                image_bgr,
                AnalysisSettings(),
                Calibration(0.02, "synthetic"),
            )
            initial = analyze_stability(
                cv2,
                np,
                image_bgr,
                selected["bbox_px"],
                selected["centroid_px"],
                selected["area_px"],
            )
            refined = analyze_grabcut_stability(cv2, np, initial)
            self.assertGreaterEqual(len(refined.candidates), 3)
            self.assertLessEqual(refined.radial_max_range_px * 0.02, 0.10)

    def test_concavity_and_two_holes_survive_hierarchy_extraction(self):
        import cv2
        import numpy as np

        from scan2sketch.core.opencv_backend import OpenCVBackend
        from scan2sketch.core.validation import signed_area, validate_scan_geometry

        mask = np.zeros((320, 320), dtype="uint8")
        concave = np.array(
            [[20, 20], [300, 20], [300, 110], [210, 110], [210, 210], [300, 210], [300, 300], [20, 300]],
            dtype="int32",
        )
        cv2.fillPoly(mask, [concave], 255)
        cv2.circle(mask, (80, 90), 25, 0, -1)
        cv2.circle(mask, (90, 240), 18, 0, -1)
        backend = OpenCVBackend()
        outers, holes, diagnostics = backend.extract_mask_loops(
            mask,
            Calibration(0.05, "synthetic"),
            AnalysisSettings(simplify_tolerance_mm=0.08),
        )
        self.assertEqual(len(outers), 1)
        self.assertEqual(len(holes), 2)
        self.assertGreater(signed_area(outers[0].points), 0)
        self.assertTrue(all(signed_area(hole.points) < 0 for hole in holes))
        self.assertGreaterEqual(len(outers[0].points), 8)
        result = validate_scan_geometry(
            __import__("scan2sketch.core.models", fromlist=["ScanGeometry"]).ScanGeometry(
                0.05, outer_loops=outers, inner_loops=holes
            )
        )
        self.assertTrue(result.valid, result.issues)
        self.assertEqual(diagnostics["mask_contour_count"], 3)

    def test_almost_convex_outer_loop_uses_enclosing_hull(self):
        import cv2
        import numpy as np

        from scan2sketch.core.opencv_backend import OpenCVBackend

        mask = np.zeros((180, 180), dtype="uint8")
        polygon = np.array(
            [[40, 25], [140, 25], [160, 90], [140, 155], [40, 155], [20, 90]],
            dtype="int32",
        )
        cv2.fillPoly(mask, [polygon], 255)
        # A tiny raster notch must not make polygon simplification shave the
        # whole measured edge inward.
        cv2.rectangle(mask, (89, 25), (91, 27), 0, -1)
        backend = OpenCVBackend()
        outers, holes, diagnostics = backend.extract_mask_loops(
            mask,
            Calibration(0.05, "synthetic"),
            AnalysisSettings(simplify_tolerance_mm=0.20),
        )
        self.assertEqual(len(outers), 1)
        self.assertEqual(holes, [])
        detail = diagnostics["mask_loop_details"][0]
        self.assertTrue(detail["used_enclosing_hull"])
        xs = [point.x_mm for point in outers[0].points]
        self.assertAlmostEqual(min(xs), 1.0)
        self.assertAlmostEqual(max(xs), 8.0)

    def test_concave_outer_simplification_never_cuts_detected_material(self):
        import cv2
        import numpy as np

        from scan2sketch.core.opencv_backend import OpenCVBackend

        mask = np.zeros((220, 260), dtype="uint8")
        # Deliberately concave body plus a shallow outward tab that a generous
        # ordinary RDP tolerance would cut off.
        polygon = np.array(
            [
                [20, 30], [110, 30], [120, 24], [130, 30], [240, 30],
                [240, 190], [160, 190], [160, 105], [100, 105],
                [100, 190], [20, 190],
            ],
            dtype="int32",
        )
        cv2.fillPoly(mask, [polygon], 255)
        backend = OpenCVBackend()
        outers, _holes, diagnostics = backend.extract_mask_loops(
            mask,
            Calibration(0.05, "synthetic"),
            AnalysisSettings(simplify_tolerance_mm=0.50),
        )
        detail = diagnostics["mask_loop_details"][0]
        self.assertFalse(detail["used_enclosing_hull"])
        safety = detail["outer_simplification_safety"]
        self.assertLessEqual(safety["maximum_inward_px"], 1.5)
        self.assertLess(safety["selected_epsilon_px"], safety["requested_epsilon_px"])
        # The shallow tab's highest point survives in millimetre geometry.
        self.assertAlmostEqual(
            max(point.y_mm for point in outers[0].points), 9.75, places=2
        )

    def test_elongated_rounded_hole_survives_as_inner_contour(self):
        import cv2
        import numpy as np

        from scan2sketch.core.contour_vectorization import vectorize_contour_loop
        from scan2sketch.core.opencv_backend import OpenCVBackend

        mask = np.zeros((360, 480), dtype="uint8")
        cv2.rectangle(mask, (30, 30), (450, 330), 255, -1)
        cv2.ellipse(mask, (240, 180), (95, 42), 18, 0, 360, 0, -1)

        outers, holes, _diagnostics = OpenCVBackend().extract_mask_loops(
            mask,
            Calibration(0.025, "synthetic-1200dpi"),
            AnalysisSettings(simplify_tolerance_mm=0.08),
        )

        self.assertEqual(len(outers), 1)
        self.assertEqual(len(holes), 1)
        xs = [point.x_mm for point in holes[0].points]
        ys = [point.y_mm for point in holes[0].points]
        aspect = (max(xs) - min(xs)) / (max(ys) - min(ys))
        self.assertGreater(aspect, 1.8)
        segment_loop, details = vectorize_contour_loop(holes[0])
        self.assertTrue(segment_loop.closed)
        self.assertGreater(details["result_segments"], 0)

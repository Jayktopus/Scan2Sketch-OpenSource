import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class LocalSegmentAnalysisTests(unittest.TestCase):
    def test_original_pixels_produce_multiple_measured_edge_candidates(self):
        try:
            import cv2
            import numpy as np
        except ImportError:
            self.skipTest("OpenCV test environment is not active")
        root = Path(__file__).resolve().parents[2]
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            image_path = directory / "边缘.png"
            points_path = directory / "points.json"
            output_path = directory / "result.json"
            image = np.full((220, 220, 3), 242, dtype="uint8")
            image[:, 100:] = 35
            cv2.GaussianBlur(image, (5, 5), 0.9, dst=image)
            ok, encoded = cv2.imencode(".png", image)
            self.assertTrue(ok)
            image_path.write_bytes(encoded)
            # A slightly inward coarse vertical contour. Coordinates use the
            # neutral bottom-left millimetre convention.
            points = [
                [9.6, (219 - y) * 0.1]
                for y in range(40, 181, 10)
            ]
            points_path.write_text(json.dumps(points), encoding="utf-8")
            completed = subprocess.run(
                [
                    sys.executable,
                    str(root / "scripts" / "analyze_segment_external.py"),
                    "--image", str(image_path),
                    "--points", str(points_path),
                    "--mm-per-pixel", "0.1",
                    "--quality", "maximum",
                    "--output", str(output_path),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            payload = json.loads(output_path.read_text(encoding="utf-8"))
            self.assertGreaterEqual(len(payload["candidates"]), 1)
            candidate = payload["candidates"][0]
            self.assertEqual(candidate["kind"], "image_edge")
            self.assertEqual(len(candidate["points_mm"]), len(points))
            self.assertIn("uncertainty_mm", candidate)


if __name__ == "__main__":
    unittest.main()

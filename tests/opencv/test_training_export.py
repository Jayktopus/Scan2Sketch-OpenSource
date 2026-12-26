import tempfile
import unittest
from pathlib import Path

from scan2sketch.core.models import ContourLoop, PointMM, ScanGeometry


class TrainingExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import cv2
            import numpy as np
        except ImportError as exc:
            raise unittest.SkipTest(str(exc))
        cls.cv2, cls.np = cv2, np

    def test_export_requires_explicit_consent_and_writes_three_references(self):
        from scan2sketch.core.training_export import export_training_example

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            image = self.np.full((20, 20, 3), 240, dtype="uint8")
            image_path = root / "input.png"
            ok, encoded = self.cv2.imencode(".png", image)
            self.assertTrue(ok)
            image_path.write_bytes(encoded)
            mask = self.np.zeros((20, 20), dtype="uint8")
            geometry = ScanGeometry(
                0.1,
                [ContourLoop([PointMM(0, 0), PointMM(1, 0), PointMM(1, 1)])],
            )
            with self.assertRaises(PermissionError):
                export_training_example(
                    self.cv2, image_path=image_path, original_mask=mask,
                    corrected_mask=mask, geometry=geometry,
                    output_root=root / "导出", consent=False,
                )
            target = export_training_example(
                self.cv2, image_path=image_path, original_mask=mask,
                corrected_mask=mask, geometry=geometry,
                output_root=root / "导出", consent=True,
            )
            self.assertTrue((target / "original_mask.png").is_file())
            self.assertTrue((target / "corrected_mask.png").is_file())
            self.assertTrue((target / "metadata.json").is_file())


if __name__ == "__main__":
    unittest.main()

from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from scan2sketch.core.image_io import read_color, write_image


class ImageIOTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import cv2
            import numpy as np
        except ImportError as exc:
            raise unittest.SkipTest(str(exc))
        cls.cv2, cls.np = cv2, np

    @patch("scan2sketch.core.image_io.sys", platform="win32")
    def test_unicode_path_preserves_bgr_and_jpeg_settings(self, _platform):
        cv2, np = self.cv2, self.np
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp) / "扫描"
            folder.mkdir()
            source = folder / "支架.png"
            preview = folder / "预览.jpg"
            image = np.arange(12 * 20 * 3, dtype=np.uint8).reshape(12, 20, 3)
            ok, png = cv2.imencode(".png", image)
            self.assertTrue(ok)
            source.write_bytes(png)
            loaded = read_color(cv2, source)
            np.testing.assert_array_equal(loaded, image)

            params = [cv2.IMWRITE_JPEG_QUALITY, 94]
            self.assertTrue(write_image(cv2, str(preview), loaded, params))
            ok, jpg = cv2.imencode(".jpg", image, params)
            self.assertTrue(ok)
            self.assertEqual(preview.read_bytes(), jpg.tobytes())

    @patch("scan2sketch.core.image_io.sys", platform="win32")
    def test_unreadable_input_and_missing_output_directory(self, _platform):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "扫描.png"
            self.assertIsNone(read_color(self.cv2, path))
            path.touch()
            self.assertIsNone(read_color(self.cv2, path))
            image = self.np.zeros((8, 8), dtype=self.np.uint8)
            target = Path(temp) / "不存在" / "mask.png"
            self.assertFalse(write_image(self.cv2, target, image))
            self.assertFalse(target.exists())

    def test_measurement_previews_from_outside_the_checkout(self):
        from PIL import Image

        scripts = Path(__file__).resolve().parents[2] / "scripts"
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "支架.png"
            Image.new("RGB", (40, 24), (70, 130, 200)).save(source)
            for script, flags in (
                ("prepare_measurement_preview.py", []),
                ("calibration_external.py", ["preview"]),
            ):
                with self.subTest(script=script):
                    target = Path(temp) / f"预览-{script}.jpg"
                    subprocess.run(
                        [sys.executable, str(scripts / script), *flags,
                         "--image", str(source), "--output", str(target), "--maximum", "20"],
                        cwd=temp, check=True, timeout=30,
                    )
                    with Image.open(target) as result:
                        self.assertEqual(result.size, (20, 12))
                        self.assertEqual(result.format, "JPEG")


if __name__ == "__main__":
    unittest.main()

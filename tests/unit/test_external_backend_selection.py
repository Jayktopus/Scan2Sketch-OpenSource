import unittest
from pathlib import Path
import tempfile

from scan2sketch.core.external_backend import ExternalOpenCVBackend
from scan2sketch.platform_paths import venv_python


class ExternalBackendSelectionTests(unittest.TestCase):
    def _touch(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()

    def test_hybrid_runtime_is_preferred_when_complete(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for path in (
                venv_python(root / ".venv-sam"),
                root / "scripts/analyze_hybrid_external.py",
                root / "build/models/sam_vit_b_01ec64.pth",
                root / "build/models/sam_hq_vit_tiny.pth",
                root / "scripts/analyze_external.py",
            ):
                self._touch(path)
            backend = ExternalOpenCVBackend(root)
            self.assertTrue(backend.hybrid_enabled)
            self.assertTrue(backend.triple_hybrid_enabled)
            self.assertEqual(backend.python, venv_python(root / ".venv-sam"))
            self.assertEqual(backend.script, root / "scripts/analyze_hybrid_external.py")

    def test_incomplete_hybrid_runtime_uses_opencv_fallback(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for path in (
                venv_python(root / ".venv-opencv"),
                root / "scripts/analyze_external.py",
            ):
                self._touch(path)
            backend = ExternalOpenCVBackend(root)
            self.assertFalse(backend.hybrid_enabled)
            self.assertEqual(backend.python, venv_python(root / ".venv-opencv"))

    def test_mojibaked_unicode_filename_is_recovered(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            expected = root / "maulschlüssel.png"
            expected.touch()
            mojibaked = str(expected).encode("utf-8").decode("latin-1")
            repaired = ExternalOpenCVBackend._repair_existing_path(mojibaked)
            self.assertEqual(repaired, expected)


if __name__ == "__main__":
    unittest.main()

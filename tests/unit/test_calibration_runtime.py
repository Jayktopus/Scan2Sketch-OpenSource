import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scan2sketch.platform_paths import venv_python
from scan2sketch.ui.calibration_runtime import calibration_command


class CalibrationRuntimeTests(unittest.TestCase):
    def test_development_runtime_uses_isolated_python_and_script(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            python = venv_python(root / ".venv-opencv")
            script = root / "scripts" / "analyze_ruler_calibration.py"
            python.parent.mkdir(parents=True); script.parent.mkdir(parents=True)
            python.touch(); script.touch()
            command = calibration_command(root, "ruler", ["scan.png", "600"])
            self.assertEqual(command[:2], [str(python), str(script)])

    def test_installed_runtime_uses_compiled_dispatcher(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            runtime = root / "installed"
            executable = runtime / "cpu" / "calibration.dist" / "Scan2SketchCalibration.exe"
            executable.parent.mkdir(parents=True); executable.touch()
            with patch.dict(os.environ, {"SCAN2SKETCH_RUNTIME_DIR": str(runtime)}):
                command = calibration_command(root, "grid", ["scan.png", "1200"])
            self.assertEqual(command, [str(executable), "grid", "scan.png", "1200"])


if __name__ == "__main__":
    unittest.main()

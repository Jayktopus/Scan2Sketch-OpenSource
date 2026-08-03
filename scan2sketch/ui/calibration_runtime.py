"""Locate calibration helpers in development and protected installations."""

from __future__ import annotations

import os
from pathlib import Path

from ..i18n import tr
from ..platform_paths import venv_python


_SCRIPT_BY_MODE = {
    "grid": "analyze_calibration_grid.py",
    "ruler": "analyze_ruler_calibration.py",
    "preview": "prepare_measurement_preview.py",
}


def _installed_runtime_roots(project_root):
    root = Path(project_root)
    configured = os.environ.get("SCAN2SKETCH_RUNTIME_DIR")
    if configured:
        yield Path(configured)
    yield root / "runtime"
    local = os.environ.get("LOCALAPPDATA")
    if local:
        yield Path(local) / "Programs" / "Scan2Sketch" / "runtime"


def calibration_command(project_root, mode, arguments=()):
    """Return one complete command without depending on global Python."""
    root = Path(project_root)
    if mode not in _SCRIPT_BY_MODE:
        raise ValueError(f"Unknown calibration mode: {mode}")
    for runtime_root in _installed_runtime_roots(root):
        executable = (
            runtime_root
            / "cpu"
            / "calibration.dist"
            / "Scan2SketchCalibration.exe"
        )
        if executable.is_file():
            return [str(executable), mode, *map(str, arguments)]
    script = root / "scripts" / _SCRIPT_BY_MODE[mode]
    for environment in (".venv-sam", ".venv-opencv"):
        python = venv_python(root / environment)
        if python.is_file() and script.is_file():
            return [str(python), str(script), *map(str, arguments)]
    raise RuntimeError(tr("grid.runtime_missing"))

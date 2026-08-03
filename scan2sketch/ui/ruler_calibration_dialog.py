"""Automatic metric-ruler scanner calibration dialog."""
from __future__ import annotations
import json
from pathlib import Path
import subprocess

from ..core.image_metadata import read_image_scale
from ..i18n import tr
from ..platform_paths import cache_root
from .background_analysis import run_with_progress
from .icons import set_button_icon
from .grid_calibration_dialog import _profile_path
from .calibration_runtime import calibration_command

try:
    from PySide import QtCore, QtGui, QtWidgets
except ImportError:
    try:
        from PySide6 import QtCore, QtGui, QtWidgets
    except ImportError:
        QtWidgets = None


if QtWidgets is not None:
    class RulerCalibrationDialog(QtWidgets.QDialog):
        def __init__(self, project_root, parent=None):
            super().__init__(parent)
            self.project_root = Path(project_root)
            self.setWindowTitle(tr("ruler.title"))
            self.resize(680, 520)
            layout = QtWidgets.QVBoxLayout(self)
            intro = QtWidgets.QLabel(tr("ruler.intro"))
            intro.setWordWrap(True)
            layout.addWidget(intro)
            row = QtWidgets.QHBoxLayout()
            self.path = QtWidgets.QLineEdit()
            browse = QtWidgets.QPushButton(tr("start.browse"))
            set_button_icon(browse, "folder")
            row.addWidget(self.path, 1); row.addWidget(browse)
            layout.addLayout(row)
            self.dpi = QtWidgets.QDoubleSpinBox()
            self.dpi.setRange(30, 9600); self.dpi.setValue(600); self.dpi.setSuffix(" dpi")
            form = QtWidgets.QFormLayout(); form.addRow(tr("start.dpi"), self.dpi)
            layout.addLayout(form)
            self.preview = QtWidgets.QLabel(); self.preview.setMinimumHeight(220)
            self.preview.setAlignment(QtCore.Qt.AlignCenter)
            layout.addWidget(self.preview, 1)
            self.summary = QtWidgets.QLabel(tr("ruler.not_analyzed")); self.summary.setWordWrap(True)
            layout.addWidget(self.summary)
            buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close)
            analyze = QtWidgets.QPushButton(tr("ruler.analyze")); analyze.setObjectName("primaryButton")
            set_button_icon(analyze, "ruler", 22)
            buttons.addButton(analyze, QtWidgets.QDialogButtonBox.ActionRole)
            layout.addWidget(buttons)
            browse.clicked.connect(self._browse); analyze.clicked.connect(self._analyze)
            buttons.rejected.connect(self.reject)

        def _browse(self):
            path, _filter = QtWidgets.QFileDialog.getOpenFileName(
                self, tr("ruler.choose"), "", "PNG/TIFF (*.png *.tif *.tiff)")
            if path:
                self.path.setText(path)
                metadata = read_image_scale(path)
                if metadata.suggested_dpi:
                    self.dpi.setValue(metadata.suggested_dpi)

        def _analyze(self):
            image_path = Path(self.path.text().strip())
            if not image_path.is_file():
                self.summary.setText(tr("start.file_missing")); return
            def operation():
                preview = cache_root(self.project_root / "build") / "Scan2Sketch" / "ruler_preview.png"
                preview.parent.mkdir(parents=True, exist_ok=True)
                completed = subprocess.run(calibration_command(self.project_root, "ruler", [
                    str(image_path), str(self.dpi.value()), "--preview", str(preview),
                    "--profile-output", str(_profile_path()),
                ]), check=True, capture_output=True, text=True,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                value = json.loads(completed.stdout.strip().splitlines()[-1])
                value["preview_path"] = str(preview)
                return value
            try:
                result = run_with_progress(self, operation)
            except Exception as exc:
                self.summary.setText(tr("ruler.failed", error=str(exc))); return
            pixmap = QtGui.QPixmap(result["preview_path"])
            if not pixmap.isNull():
                self.preview.setPixmap(pixmap.scaled(
                    self.preview.size(), QtCore.Qt.KeepAspectRatio,
                    QtCore.Qt.SmoothTransformation))
            if not result.get("accepted"):
                self.summary.setText(tr("ruler.rejected", reason=result.get("reason", ""))); return
            self.summary.setText(tr("ruler.success", ticks=result["tick_count"],
                                    length=result["covered_length_mm"],
                                    dpi=result["effective_dpi"],
                                    factor=result["scale_factor"],
                                    residual=result["rms_residual_mm"]))
else:
    class RulerCalibrationDialog:
        def __init__(self, *_args, **_kwargs):
            raise RuntimeError("Ruler calibration requires PySide.")

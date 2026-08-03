"""Guided scanner-grid calibration dialog."""
from __future__ import annotations
import json
from pathlib import Path
import subprocess

from ..i18n import tr
from ..platform_paths import cache_root, user_data_root
from .background_analysis import run_with_progress
from .icons import set_button_icon
from .calibration_runtime import calibration_command

try:
    from PySide import QtCore, QtGui, QtWidgets
except ImportError:
    try:
        from PySide6 import QtCore, QtGui, QtWidgets
    except ImportError:
        QtWidgets = None


def _profile_path():
    try:
        import FreeCAD as App
        base = Path(App.getUserAppDataDir())
    except ImportError:
        base = user_data_root() / "FreeCAD"
    target = base / "Scan2Sketch"
    target.mkdir(parents=True, exist_ok=True)
    return target / "scanner_calibration.json"


if QtWidgets is not None:
    class GridCalibrationDialog(QtWidgets.QDialog):
        def __init__(self, project_root, parent=None):
            super().__init__(parent)
            self.project_root = Path(project_root)
            self.result = None
            self.setWindowTitle(tr("grid.title"))
            self.resize(620, 360)
            layout = QtWidgets.QVBoxLayout(self)
            intro = QtWidgets.QLabel(tr("grid.intro"))
            intro.setWordWrap(True)
            layout.addWidget(intro)
            row = QtWidgets.QHBoxLayout()
            self.path = QtWidgets.QLineEdit()
            browse = QtWidgets.QPushButton(tr("start.browse"))
            set_button_icon(browse, "folder")
            row.addWidget(self.path, 1)
            row.addWidget(browse)
            layout.addLayout(row)
            form = QtWidgets.QFormLayout()
            self.dpi = QtWidgets.QDoubleSpinBox()
            self.dpi.setRange(300, 2400)
            self.dpi.setValue(1200)
            self.dpi.setSuffix(" dpi")
            form.addRow(tr("start.dpi"), self.dpi)
            layout.addLayout(form)
            self.summary = QtWidgets.QLabel(tr("grid.not_analyzed"))
            self.summary.setWordWrap(True)
            layout.addWidget(self.summary, 1)
            self.preview = QtWidgets.QLabel()
            self.preview.setMinimumHeight(120)
            self.preview.setScaledContents(False)
            self.preview.setAlignment(QtCore.Qt.AlignCenter)
            layout.addWidget(self.preview)
            buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close)
            self.analyze = QtWidgets.QPushButton(tr("grid.analyze"))
            set_button_icon(self.analyze, "calibrate", 22)
            self.analyze.setObjectName("primaryButton")
            buttons.addButton(self.analyze, QtWidgets.QDialogButtonBox.ActionRole)
            layout.addWidget(buttons)
            browse.clicked.connect(self._browse)
            self.analyze.clicked.connect(self._analyze)
            buttons.rejected.connect(self.reject)

        def _browse(self):
            path, _filter = QtWidgets.QFileDialog.getOpenFileName(
                self, tr("grid.choose"), "", "PNG/TIFF (*.png *.tif *.tiff)"
            )
            if path:
                self.path.setText(path)

        def _analyze(self):
            image_path = Path(self.path.text().strip())
            if not image_path.is_file():
                self.summary.setText(tr("start.file_missing"))
                return

            def operation():
                preview_path = (
                    cache_root(self.project_root / "build")
                    / "Scan2Sketch"
                    / "grid_preview.png"
                )
                preview_path.parent.mkdir(parents=True, exist_ok=True)
                completed = subprocess.run(
                    calibration_command(self.project_root, "grid", [
                        str(image_path),
                        str(self.dpi.value()),
                        "--preview",
                        str(preview_path),
                        "--profile-output",
                        str(_profile_path()),
                    ]),
                    check=True,
                    capture_output=True,
                    text=True,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                result = json.loads(completed.stdout.strip().splitlines()[-1])
                result["preview_path"] = str(preview_path)
                return result

            try:
                self.result = run_with_progress(self, operation)
            except RuntimeError as exc:
                self.summary.setText(tr("grid.failed", error=str(exc)))
                return
            if not self.result.get("accepted"):
                self.summary.setText(tr("grid.rejected"))
                return
            pixmap = QtGui.QPixmap(self.result["preview_path"])
            if not pixmap.isNull():
                self.preview.setPixmap(
                    pixmap.scaled(
                        self.preview.size(),
                        aspectMode=QtCore.Qt.KeepAspectRatio,
                        mode=QtCore.Qt.SmoothTransformation,
                    )
                )
            self.summary.setText(tr(
                "grid.success",
                x=self.result["vertical_line_count"],
                y=self.result["horizontal_line_count"],
                dpi=self.result["effective_dpi"],
                residual=self.result["distortion_rms_mm"],
                quality=tr("grid.quality_" + self.result["quality"]),
            ))
else:
    class GridCalibrationDialog:
        def __init__(self, *_args, **_kwargs):
            raise RuntimeError("Grid calibration requires PySide.")

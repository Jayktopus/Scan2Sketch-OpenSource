"""Guided multi-resolution graph-paper scale calibration."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import math
from pathlib import Path
import subprocess
from types import SimpleNamespace

from ..core.image_metadata import read_image_scale, read_image_size
from ..core.models import ScanGeometry
from ..core.calibration_profile import save_calibration_profile
from ..i18n import tr
from ..platform_paths import cache_root
from .background_analysis import run_with_progress
from .canvas import CorrectionCanvas
from .grid_calibration_dialog import _profile_path
from .calibration_runtime import calibration_command
from .icons import apply_named_icons, set_button_icon

try:
    from PySide import QtCore, QtGui, QtWidgets
except ImportError:
    try:
        from PySide6 import QtCore, QtGui, QtWidgets
    except ImportError:
        QtWidgets = None


DISTANCES_MM = (1.0, 5.0, 10.0, 20.0, 50.0, 100.0)


def fit_resolution_measurements(measurements, nominal_dpi):
    """Fit source pixel distance = pixels/mm * known distance."""
    usable = [(float(mm), float(px)) for mm, px in measurements if mm > 0 and px > 0]
    if len(usable) < 3 or max(mm for mm, _px in usable) < 20.0:
        raise ValueError("not-enough-measurements")
    denominator = sum(mm * mm for mm, _px in usable)
    pixels_per_mm = sum(mm * px for mm, px in usable) / denominator
    residuals_mm = [px / pixels_per_mm - mm for mm, px in usable]
    effective_dpi = pixels_per_mm * 25.4
    factor = effective_dpi / float(nominal_dpi)
    rms = math.sqrt(sum(value * value for value in residuals_mm) / len(residuals_mm))
    if not 0.90 <= factor <= 1.10 or rms > 0.35:
        raise ValueError("measurements-inconsistent")
    return {
        "nominal_dpi": float(nominal_dpi),
        "effective_dpi": effective_dpi,
        "scale_factor": factor,
        "rms_residual_mm": rms,
        "measurement_count": len(usable),
        "measurements": [{"distance_mm": mm, "pixel_distance": px}
                         for mm, px in usable],
    }


if QtWidgets is not None:
    class PaperCalibrationWizard(QtWidgets.QDialog):
        def __init__(self, project_root, parent=None):
            super().__init__(parent)
            self.project_root = Path(project_root)
            self.setWindowTitle(tr("paper.title"))
            self.resize(1180, 880)
            self.setMinimumSize(820, 620)
            self._scans = []
            self._scan_index = self._distance_index = 0
            self._points = []
            self._measurements = {}
            root = QtWidgets.QVBoxLayout(self)
            self.pages = QtWidgets.QStackedWidget(); root.addWidget(self.pages, 1)
            self.pages.addWidget(self._make_setup_page())
            self.pages.addWidget(self._make_measure_page())
            self.pages.addWidget(self._make_result_page())
            self.status = QtWidgets.QLabel(""); self.status.setWordWrap(True); root.addWidget(self.status)
            row = QtWidgets.QHBoxLayout()
            self.back = QtWidgets.QPushButton(tr("paper.back")); self.skip = QtWidgets.QPushButton(tr("paper.skip"))
            self.next = QtWidgets.QPushButton(tr("paper.start")); self.next.setObjectName("primaryButton")
            close = QtWidgets.QPushButton(tr("paper.close"))
            apply_named_icons(self, {"back": "undo", "skip": "redo", "next": "calibrate"})
            set_button_icon(close, "cancel")
            row.addWidget(self.back); row.addWidget(self.skip); row.addStretch(1); row.addWidget(close); row.addWidget(self.next)
            root.addLayout(row)
            self.back.clicked.connect(self._back); self.skip.clicked.connect(self._skip)
            self.next.clicked.connect(self._next); close.clicked.connect(self.reject)
            self._update_buttons()

        def _make_setup_page(self):
            page = QtWidgets.QWidget(); layout = QtWidgets.QVBoxLayout(page)
            heading = QtWidgets.QLabel(tr("paper.intro")); heading.setWordWrap(True); layout.addWidget(heading)
            self.file_edits = {}
            for dpi in (300, 600, 1200):
                group = QtWidgets.QGroupBox(tr("paper.scan_label", dpi=dpi) + (" " + tr("paper.optional") if dpi == 1200 else ""))
                row = QtWidgets.QHBoxLayout(group); edit = QtWidgets.QLineEdit(); browse = QtWidgets.QPushButton(tr("start.browse"))
                set_button_icon(browse, "folder")
                browse.clicked.connect(lambda _checked=False, d=dpi: self._browse(d))
                row.addWidget(edit, 1); row.addWidget(browse); layout.addWidget(group); self.file_edits[dpi] = edit
            note = QtWidgets.QLabel(tr("paper.setup_note")); note.setWordWrap(True); layout.addWidget(note); layout.addStretch(1)
            return page

        def _make_measure_page(self):
            page = QtWidgets.QWidget(); layout = QtWidgets.QVBoxLayout(page)
            self.step_title = QtWidgets.QLabel(); font = self.step_title.font(); font.setPointSize(font.pointSize() + 3); font.setBold(True); self.step_title.setFont(font)
            layout.addWidget(self.step_title)
            self.instruction = QtWidgets.QLabel(); self.instruction.setFixedHeight(125); self.instruction.setAlignment(QtCore.Qt.AlignCenter); layout.addWidget(self.instruction)
            self.step_text = QtWidgets.QLabel(); self.step_text.setWordWrap(True); layout.addWidget(self.step_text)
            self.canvas = CorrectionCanvas(); self.canvas.set_point_selection_enabled(True); self.canvas.imagePointPicked.connect(self._point_clicked); layout.addWidget(self.canvas, 1)
            return page

        def _make_result_page(self):
            page = QtWidgets.QWidget(); layout = QtWidgets.QVBoxLayout(page)
            title = QtWidgets.QLabel(tr("paper.result_title")); title.setWordWrap(True); layout.addWidget(title)
            self.result_text = QtWidgets.QLabel(); self.result_text.setWordWrap(True); layout.addWidget(self.result_text); layout.addStretch(1)
            return page

        def _browse(self, dpi):
            path, _filter = QtWidgets.QFileDialog.getOpenFileName(self, tr("paper.choose", dpi=dpi), "", "PNG/TIFF (*.png *.tif *.tiff)")
            if path:
                self.file_edits[dpi].setText(path)

        def _prepare(self):
            scans = []
            for dpi, edit in self.file_edits.items():
                text = edit.text().strip()
                if not text:
                    continue
                path = Path(text)
                if not path.is_file():
                    raise ValueError(tr("start.file_missing"))
                metadata = read_image_scale(path)
                if metadata.suggested_dpi and abs(metadata.suggested_dpi - dpi) / dpi > 0.02:
                    raise ValueError(tr("paper.wrong_dpi", expected=dpi, found=metadata.suggested_dpi))
                scans.append((dpi, path))
            if {dpi for dpi, _path in scans}.issuperset({300, 600}) is False:
                raise ValueError(tr("paper.need_two"))
            self._scans = scans; self._scan_index = self._distance_index = 0; self._measurements = {dpi: [] for dpi, _path in scans}
            self.pages.setCurrentIndex(1); self._load_current_scan()

        def _load_current_scan(self):
            dpi, source = self._scans[self._scan_index]
            original_size = read_image_size(source)
            if not original_size:
                raise ValueError(tr("paper.image_failed"))
            preview = cache_root(self.project_root / "build") / "Scan2Sketch" / f"paper_{dpi}_preview.jpg"
            preview.parent.mkdir(parents=True, exist_ok=True)
            def operation():
                subprocess.run(calibration_command(self.project_root, "preview", ["--image", str(source), "--output", str(preview), "--maximum", "4096"]), check=True, capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            run_with_progress(self, operation)
            empty = SimpleNamespace(geometry=ScanGeometry(25.4 / dpi, outer_loops=[], metadata={"display_original_size_px": list(original_size)}), diagnostics={})
            self.canvas.set_analysis(preview, empty); self._show_step()

        def _instruction_pixmap(self, distance):
            pixmap = QtGui.QPixmap(720, 120); pixmap.fill(QtGui.QColor(245, 247, 250))
            painter = QtGui.QPainter(pixmap); painter.setRenderHint(QtGui.QPainter.Antialiasing)
            for index in range(13):
                x = 55 + index * 50
                painter.setPen(QtGui.QPen(QtGui.QColor(130, 140, 155), 2 if index in (2, 10) else 1)); painter.drawLine(x, 18, x, 102)
            painter.setPen(QtGui.QPen(QtGui.QColor(0, 115, 230), 4)); painter.drawEllipse(QtCore.QPointF(155, 60), 8, 8); painter.drawEllipse(QtCore.QPointF(555, 60), 8, 8); painter.drawLine(165, 60, 545, 60)
            painter.setPen(QtGui.QColor(20, 25, 35)); painter.drawText(QtCore.QRectF(245, 35, 220, 40), QtCore.Qt.AlignCenter, tr("paper.diagram", distance=distance)); painter.end(); return pixmap

        def _show_step(self):
            dpi, _path = self._scans[self._scan_index]; distance = DISTANCES_MM[self._distance_index]
            self._points = []; self.canvas.set_measurement_points([])
            self.step_title.setText(tr("paper.step_title", dpi=dpi, distance=distance))
            self.step_text.setText(tr("paper.step_text", distance=distance))
            self.instruction.setPixmap(self._instruction_pixmap(distance))
            self.status.setText(tr("paper.first_point")); self._update_buttons()

        def _point_clicked(self, x, y):
            if len(self._points) >= 2:
                self._points = []
            self._points.append((float(x), float(y))); self.canvas.set_measurement_points(self._points)
            if len(self._points) == 1:
                self.status.setText(tr("paper.second_point")); return
            distance_px = math.dist(*self._points); distance_mm = DISTANCES_MM[self._distance_index]
            self.canvas.set_measurement_points(self._points, tr("paper.click_result", pixels=distance_px))
            self.status.setText(tr("paper.click_ready", distance=distance_mm)); self._update_buttons()

        def _advance(self, record=True):
            dpi, _path = self._scans[self._scan_index]
            if record:
                self._measurements[dpi].append((DISTANCES_MM[self._distance_index], math.dist(*self._points)))
            self._distance_index += 1
            if self._distance_index < len(DISTANCES_MM):
                self._show_step(); return
            self._distance_index = 0; self._scan_index += 1
            if self._scan_index < len(self._scans):
                self._load_current_scan(); return
            self._finish()

        def _finish(self):
            try:
                curve = [fit_resolution_measurements(self._measurements[dpi], dpi) for dpi, _path in self._scans]
            except ValueError as exc:
                self.status.setText(tr("paper.inconsistent", reason=str(exc))); return
            target = _profile_path()
            try:
                profile = json.loads(target.read_text(encoding="utf-8")) if target.is_file() else {}
            except Exception:
                profile = {}
            profile.update({"schema_version": 2, "accepted": True, "dpi_scale_curve": curve,
                            "paper_scale_calibration": {"created_utc": datetime.now(timezone.utc).isoformat(), "method": "guided-multi-distance", "resolutions": curve}})
            profile["acquisition_scale_factor"] = sum(item["scale_factor"] for item in curve) / len(curve)
            save_calibration_profile(profile, target)
            self.result_text.setText("\n\n".join(tr("paper.result_line", nominal=item["nominal_dpi"], effective=item["effective_dpi"], factor=item["scale_factor"], rms=item["rms_residual_mm"]) for item in curve) + "\n\n" + tr("paper.saved", path=str(target)))
            self.pages.setCurrentIndex(2); self.status.setText(""); self._update_buttons()

        def _next(self):
            try:
                if self.pages.currentIndex() == 0: self._prepare()
                elif self.pages.currentIndex() == 1 and len(self._points) == 2: self._advance(True)
                elif self.pages.currentIndex() == 2: self.accept()
            except Exception as exc:
                self.status.setText(str(exc))

        def _skip(self):
            if self.pages.currentIndex() == 1: self._advance(False)

        def _back(self):
            if self.pages.currentIndex() == 1:
                self.pages.setCurrentIndex(0); self._update_buttons()

        def _update_buttons(self):
            page = self.pages.currentIndex(); self.back.setVisible(page == 1); self.skip.setVisible(page == 1)
            self.next.setText(tr("paper.start") if page == 0 else tr("paper.next") if page == 1 else tr("paper.done"))
            self.next.setEnabled(page != 1 or len(self._points) == 2)
else:
    class PaperCalibrationWizard:
        def __init__(self, *_args, **_kwargs):
            raise RuntimeError("Paper calibration requires PySide.")

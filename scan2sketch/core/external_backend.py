"""Standard-library bridge to the repo-local isolated OpenCV environment."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import tempfile
import threading
import os
import time
import hashlib
import shutil
import warnings

from .backends import AnalysisResult
from .image_metadata import read_image_size
from .models import scan_geometry_from_dict
from ..platform_paths import cache_root, venv_python


def _hidden_process_options():
    """Keep helper consoles out of the foreground on Windows."""
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return {"creationflags": creation_flags} if creation_flags else {}


class ExternalOpenCVBackend:
    name = "external-triple-hybrid-opencv-sam-hq"

    def __init__(self, project_root):
        self.project_root = Path(project_root)
        sam_python = venv_python(self.project_root / ".venv-sam")
        sam_script = self.project_root / "scripts" / "analyze_hybrid_external.py"
        sam_model = self.project_root / "build" / "models" / "sam_vit_b_01ec64.pth"
        hq_model = self.project_root / "build" / "models" / "sam_hq_vit_tiny.pth"
        self.triple_hybrid_enabled = all(
            path.is_file() for path in (sam_python, sam_script, sam_model, hq_model)
        )
        # Backwards-compatible attribute for callers that only distinguish a
        # learned hybrid runtime from the deterministic OpenCV fallback.
        self.hybrid_enabled = self.triple_hybrid_enabled
        self.python = (
            sam_python
            if self.hybrid_enabled
            else venv_python(self.project_root / ".venv-opencv")
        )
        self.script = (
            sam_script
            if self.hybrid_enabled
            else self.project_root / "scripts" / "analyze_external.py"
        )
        if not self.python.is_file() or not self.script.is_file():
            raise RuntimeError(
                "Die lokale Scan2Sketch-Bildanalyse ist nicht vollständig installiert. "
                "FreeCAD selbst wurde nicht verändert."
            )
        self._process = None
        self._process_lock = threading.Lock()
        self._cancel_requested = threading.Event()
        self._runtime_report = None

    @staticmethod
    def _diagnostic_path():
        root = cache_root() / "Scan2Sketch"
        root.mkdir(parents=True, exist_ok=True)
        return root / "last_analysis_diagnostic.json"

    def _write_diagnostic(self, payload):
        payload = dict(payload)
        payload["analysis_mode"] = (
            "triple-hybrid-opencv-sam-hq"
            if self.triple_hybrid_enabled else "opencv-fallback"
        )
        self._diagnostic_path().write_text(
            json.dumps(payload, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    @staticmethod
    def _preview_path(image_path):
        source = Path(image_path)
        identity = (
            f"{source.resolve()}|{source.stat().st_mtime_ns}|"
            f"{source.stat().st_size}"
        )
        digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:16]
        root = cache_root() / "Scan2Sketch" / "previews"
        root.mkdir(parents=True, exist_ok=True)
        return root / f"{digest}.jpg"

    @staticmethod
    def _repair_existing_path(image_path):
        """Recover a UTF-8 path mojibaked by a legacy Windows Qt boundary."""
        candidate = Path(image_path)
        if candidate.is_file():
            return candidate
        text = str(image_path)
        for _attempt in range(2):
            try:
                text = text.encode("latin-1").decode("utf-8")
            except (UnicodeEncodeError, UnicodeDecodeError):
                break
            candidate = Path(text)
            if candidate.is_file():
                return candidate
        return Path(image_path)

    def validate_runtime(self):
        if self._runtime_report is not None:
            return dict(self._runtime_report)
        probe = self.project_root / "scripts" / "probe_helper_environment.py"
        if not probe.is_file():
            raise RuntimeError("Die Scan2Sketch-Laufzeitprüfung fehlt.")
        completed = subprocess.run(
            [str(self.python), str(probe)],
            cwd=str(self.project_root),
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
            **_hidden_process_options(),
        )
        if completed.returncode != 0:
            details = (completed.stderr or completed.stdout).strip()
            raise RuntimeError("OpenCV-Hilfsumgebung ist nicht startbereit: " + details)
        try:
            report = json.loads(completed.stdout.strip())
        except json.JSONDecodeError as exc:
            raise RuntimeError("Laufzeitprüfung lieferte keine gültigen Diagnosedaten.") from exc
        if not report.get("ok") or not report.get("analysis_script_exists"):
            raise RuntimeError("OpenCV-Hilfsumgebung ist unvollständig.")
        if self.triple_hybrid_enabled and not (
            report.get("sam_available")
            and report.get("sam_model_exists")
            and report.get("light_hq_sam_available")
            and report.get("hq_model_exists")
            and report.get("hybrid_script_exists")
        ):
            raise RuntimeError("OpenCV/SAM/Light-HQ-SAM runtime is incomplete.")
        report["analysis_mode"] = (
            "triple-hybrid-opencv-sam-hq"
            if self.triple_hybrid_enabled else "opencv-fallback"
        )
        report["selected_analysis_script"] = str(self.script)
        self._runtime_report = report
        return dict(report)

    def cancel(self):
        """Terminate only the helper process owned by this backend instance."""
        self._cancel_requested.set()
        with self._process_lock:
            process = self._process
        if process is not None and process.poll() is None:
            process.terminate()

    def prepare_measurement_preview(self, image_path):
        """Decode a huge scan once, without importing SAM or segmenting it."""
        source = self._repair_existing_path(image_path)
        output = self._preview_path(source)
        if output.is_file():
            return output
        script = self.project_root / "scripts" / "prepare_measurement_preview.py"
        completed = subprocess.run(
            [str(self.python), str(script), "--image", str(source),
             "--output", str(output)],
            cwd=str(self.project_root), capture_output=True, text=True,
            timeout=45, check=False, **_hidden_process_options(),
        )
        if completed.returncode != 0 or not output.is_file():
            raise RuntimeError(
                "Messvorschau konnte nicht erzeugt werden: "
                + (completed.stderr or completed.stdout).strip()
            )
        return output

    def clear_cancel_request(self):
        """Clear a completed UI cancellation before this backend is reused."""
        self._cancel_requested.clear()

    def analyze(
        self,
        image_path,
        calibration,
        settings,
        mask_edits=None,
        selection_point_px=None,
    ):
        result, _mask_path = self._analyze_external(
            image_path,
            calibration,
            settings,
            mask_edits,
            selection_point_px,
            return_mask=False,
        )
        return result

    def analyze_with_mask(
        self,
        image_path,
        calibration,
        settings,
        mask_edits=None,
        selection_point_px=None,
    ):
        return self._analyze_external(
            image_path,
            calibration,
            settings,
            mask_edits,
            selection_point_px,
            return_mask=True,
        )

    def analyze_double_scan(
        self, primary_path, secondary_path, calibration, settings
    ):
        if not self.triple_hybrid_enabled:
            raise RuntimeError(
                "Der 180°-Doppelscan benötigt die vollständige Hybrid-Laufzeit."
            )
        script = self.project_root / "scripts" / "analyze_double_scan_external.py"
        cache = cache_root() / "Scan2Sketch"
        cache.mkdir(parents=True, exist_ok=True)
        overlay = cache / "double_scan_overlay.png"
        with tempfile.TemporaryDirectory(prefix="scan2sketch-double-") as directory:
            output = Path(directory) / "analysis.json"
            completed = subprocess.run(
                [
                    str(self.python), str(script),
                    "--primary", str(primary_path),
                    "--secondary", str(secondary_path),
                    "--mm-per-pixel", str(calibration.mm_per_pixel),
                    "--simplify-mm", str(settings.simplify_tolerance_mm),
                    "--output", str(output),
                    "--overlay", str(overlay),
                ],
                cwd=str(self.project_root),
                capture_output=True,
                text=True,
                check=False,
                **_hidden_process_options(),
            )
            if completed.returncode != 0:
                raise RuntimeError(
                    "Doppelscan-Analyse fehlgeschlagen: "
                    + (completed.stderr or completed.stdout).strip()
                )
            payload = json.loads(output.read_text(encoding="utf-8"))
        return (
            AnalysisResult(
                scan_geometry_from_dict(payload["geometry"]),
                payload["diagnostics"],
            ),
            overlay,
        )

    def analyze_local_segment(
        self, image_path, points_mm, mm_per_pixel, quality="precise",
        guide_points_mm=None,
    ):
        """Run local multi-scale edge analysis in the isolated helper runtime."""
        script = self.project_root / "scripts" / "analyze_segment_external.py"
        if not script.is_file():
            raise RuntimeError("Die lokale Segmentanalyse fehlt.")
        image_path = self._repair_existing_path(image_path)
        with tempfile.TemporaryDirectory(prefix="scan2sketch-segment-") as directory:
            directory = Path(directory)
            command_image_path = Path(image_path)
            if not str(command_image_path).isascii():
                ascii_image = directory / f"input-image{command_image_path.suffix.lower()}"
                try:
                    os.link(command_image_path, ascii_image)
                except OSError:
                    shutil.copy2(command_image_path, ascii_image)
                command_image_path = ascii_image
            points_path = directory / "points.json"
            guide_path = directory / "guide.json"
            output_path = directory / "result.json"
            points_path.write_text(json.dumps(points_mm), encoding="utf-8")
            command = [
                    str(self.python), str(script),
                    "--image", str(command_image_path),
                    "--points", str(points_path),
                    "--mm-per-pixel", str(mm_per_pixel),
                    "--quality", str(quality),
                    "--output", str(output_path),
                ]
            if guide_points_mm:
                guide_path.write_text(json.dumps(guide_points_mm), encoding="utf-8")
                command.extend(["--guide", str(guide_path)])
            completed = subprocess.run(
                command,
                cwd=str(self.project_root),
                capture_output=True,
                text=True,
                check=False,
                **_hidden_process_options(),
            )
            if completed.returncode != 0:
                raise RuntimeError(
                    "Lokale Segmentanalyse fehlgeschlagen: "
                    + (completed.stderr or completed.stdout).strip()
                )
            payload = json.loads(output_path.read_text(encoding="utf-8"))
        if quality == "maximum" and self.triple_hybrid_enabled:
            from .backends import AnalysisSettings
            from .calibration import Calibration
            # The learned backends operate only on a physical ROI around the
            # selected segment.  Previously a single segment caused a complete
            # 1200-dpi A4 scan to be analysed again (~64 s).
            learned_image = image_path
            offset_x_mm = offset_y_mm = 0.0
            roi_directory = tempfile.TemporaryDirectory(
                prefix="scan2sketch-segment-roi-"
            )
            try:
                from PIL import Image
                size = read_image_size(image_path)
                if size and points_mm:
                    width, height = size
                    # A generous physical margin gives SAM enough foreground
                    # and background context while remaining far smaller than
                    # the complete A4 scan.
                    margin_px = max(48, round(12.0 / mm_per_pixel))
                    xs = [float(point[0]) / mm_per_pixel for point in points_mm]
                    ys = [height - 1 - float(point[1]) / mm_per_pixel for point in points_mm]
                    left = max(0, int(min(xs)) - margin_px)
                    right = min(width, int(max(xs)) + margin_px + 1)
                    top = max(0, int(min(ys)) - margin_px)
                    bottom = min(height, int(max(ys)) + margin_px + 1)
                    if right - left >= 32 and bottom - top >= 32:
                        learned_image = Path(roi_directory.name) / "segment-roi.png"
                        with warnings.catch_warnings():
                            warnings.simplefilter(
                                "ignore", Image.DecompressionBombWarning
                            )
                            with Image.open(image_path) as source:
                                source.crop((left, top, right, bottom)).save(learned_image)
                        offset_x_mm = left * mm_per_pixel
                        offset_y_mm = (height - bottom) * mm_per_pixel
                try:
                    learned = self.analyze(
                        learned_image,
                        Calibration(mm_per_pixel, "local-segment-maximum-roi"),
                        AnalysisSettings(simplify_tolerance_mm=0.04),
                    )
                except (RuntimeError, ValueError) as exc:
                    learned = None
                    payload.setdefault("warnings", []).append(
                        "Learned ROI candidate unavailable: " + str(exc)
                    )
            finally:
                roi_directory.cleanup()
            outer_points = [
                type(point)(
                    point.x_mm + offset_x_mm,
                    point.y_mm + offset_y_mm,
                )
                for loop in (learned.geometry.outer_loops if learned else [])
                for point in loop.normalized_points()
            ]
            if outer_points and points_mm:
                matched = []
                distances = []
                for x_mm, y_mm in points_mm:
                    nearest = min(
                        outer_points,
                        key=lambda point: (
                            (point.x_mm - float(x_mm)) ** 2
                            + (point.y_mm - float(y_mm)) ** 2
                        ),
                    )
                    matched.append([nearest.x_mm, nearest.y_mm])
                    distances.append((
                        (nearest.x_mm - float(x_mm)) ** 2
                        + (nearest.y_mm - float(y_mm)) ** 2
                    ) ** 0.5)
                # Junctions stay anchored until the user explicitly moves a
                # boundary handle, preventing an invisible gap to neighbors.
                matched[0] = list(points_mm[0])
                matched[-1] = list(points_mm[-1])
                rms = (
                    sum(distance * distance for distance in distances)
                    / max(1, len(distances))
                ) ** 0.5
                learned_candidate = {
                    "id_suffix": "learned-hybrid-maximum",
                    "kind": "image_edge",
                    "points_mm": matched,
                    "maximum_displacement_mm": max(distances),
                    "rms_residual_mm": rms,
                    "uncertainty_mm": max(mm_per_pixel * 0.35, rms * 0.35),
                    "element_count": max(1, len(matched) - 1),
                    "edge_strength": 1.0,
                    "provenance": "roi-opencv-sam-hq-original-scan",
                    "backend_consensus": True,
                }
                # A learned ROI that locked onto a crop boundary, shadow or a
                # neighbouring edge is an alternative hypothesis, not a safe
                # CAD candidate. Never expose grossly displaced results.
                if learned_candidate["maximum_displacement_mm"] <= 1.0:
                    payload["candidates"].append(learned_candidate)
                else:
                    payload.setdefault("warnings", []).append(
                        "Learned ROI candidate rejected by 1.0 mm displacement guard."
                    )
        return payload

    def _analyze_external(
        self,
        image_path,
        calibration,
        settings,
        mask_edits,
        selection_point_px,
        *,
        return_mask,
    ):
        if self._cancel_requested.is_set():
            self._cancel_requested.clear()
            raise RuntimeError("Bildanalyse wurde abgebrochen.")
        image_path = self._repair_existing_path(image_path)
        started = time.perf_counter()
        preview_path = self._preview_path(image_path)
        with tempfile.TemporaryDirectory(prefix="scan2sketch-") as directory:
            source_image_path = Path(image_path)
            command_image_path = source_image_path
            # Some FreeCAD/Qt Windows combinations hand non-ASCII paths to a
            # child Python process through a legacy code page. Use a temporary
            # ASCII-only hard link (or copy) so filenames such as
            # "Maulschlüssel.png" remain loadable without renaming user data.
            if not str(source_image_path).isascii():
                command_image_path = (
                    Path(directory)
                    / f"input-image{source_image_path.suffix.lower()}"
                )
                try:
                    os.link(source_image_path, command_image_path)
                except OSError:
                    shutil.copy2(source_image_path, command_image_path)
            output = Path(directory) / "analysis.json"
            edits_path = Path(directory) / "mask-edits.json"
            mask_path = Path(directory) / "mask.png"
            edits_path.write_text(json.dumps(mask_edits or []), encoding="utf-8")
            command = [
                    str(self.python),
                    str(self.script),
                    "--image",
                    str(command_image_path),
                    "--mm-per-pixel",
                    str(calibration.mm_per_pixel),
                    "--simplify-mm",
                    str(settings.simplify_tolerance_mm),
                    "--output",
                    str(output),
                    "--mask-edits",
                    str(edits_path),
                ]
            if self.triple_hybrid_enabled:
                command.extend(
                    ["--preview-output", str(preview_path)]
                )
            if return_mask and self.triple_hybrid_enabled:
                command.extend(["--mask-output", str(mask_path)])
            if selection_point_px is not None:
                command.extend(
                    [
                        "--selection-x",
                        str(float(selection_point_px[0])),
                        "--selection-y",
                        str(float(selection_point_px[1])),
                    ]
                )
            process = subprocess.Popen(
                command,
                cwd=str(self.project_root),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                **_hidden_process_options(),
            )
            with self._process_lock:
                self._process = process
            if self._cancel_requested.is_set() and process.poll() is None:
                process.terminate()
            try:
                # No fixed limit for high-resolution scans. Cancellation still
                # terminates only this backend-owned helper process.
                stdout, stderr = process.communicate()
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()
                raise RuntimeError("Externe Bildanalyse hat das Zeitlimit überschritten.")
            finally:
                with self._process_lock:
                    self._process = None
                self._cancel_requested.clear()
            if process.returncode != 0:
                details = (stderr or stdout).strip()
                self._write_diagnostic({
                    "success": False,
                    "image_path": str(image_path),
                    "mm_per_pixel": calibration.mm_per_pixel,
                    "elapsed_seconds": time.perf_counter() - started,
                    "return_code": process.returncode,
                    "error": details or "Bildanalyse wurde abgebrochen.",
                })
                if not details:
                    raise RuntimeError("Bildanalyse wurde abgebrochen.")
                raise RuntimeError(
                    "Externe Bildanalyse fehlgeschlagen: "
                    + _concise_subprocess_error(details)
                )
            try:
                payload = json.loads(output.read_text(encoding="utf-8"))
            except Exception as exc:
                self._write_diagnostic({
                    "success": False,
                    "image_path": str(image_path),
                    "mm_per_pixel": calibration.mm_per_pixel,
                    "elapsed_seconds": time.perf_counter() - started,
                    "return_code": process.returncode,
                    "error": f"Analyseausgabe konnte nicht gelesen werden: {exc}",
                })
                raise
            mask_bytes = mask_path.read_bytes() if mask_path.is_file() else None
        self._write_diagnostic({
            "success": True,
            "image_path": str(image_path),
            "mm_per_pixel": calibration.mm_per_pixel,
            "elapsed_seconds": time.perf_counter() - started,
            "return_code": 0,
            "geometry_counts": {
                "outer_loops": len(payload["geometry"].get("outer_loops", [])),
                "inner_loops": len(payload["geometry"].get("inner_loops", [])),
                "circles": len(payload["geometry"].get("circles", [])),
            },
        })
        result = AnalysisResult(
            scan_geometry_from_dict(payload["geometry"]), payload["diagnostics"]
        )
        if preview_path.is_file():
            result.geometry.metadata["display_image_path"] = str(preview_path)
            source_size = read_image_size(image_path)
            if source_size is not None:
                result.geometry.metadata["display_original_size_px"] = [
                    int(source_size[0]), int(source_size[1])
                ]
        return result, mask_bytes
def _concise_subprocess_error(details: str) -> str:
    """Keep full diagnostics on disk while presenting a readable UI error."""
    text = str(details or "").strip()
    if not text:
        return "Bildanalyse wurde abgebrochen."
    if any(marker in text for marker in (
        "OutOfMemoryError", "Insufficient memory", "Failed to allocate",
    )):
        return (
            "Die Bildanalyse hatte nicht genügend Arbeitsspeicher. "
            "Der technische Bericht wurde gespeichert."
        )
    traceback = text.rfind("Traceback (most recent call last):")
    if traceback >= 0:
        text = text[traceback:]
    lines = [line for line in text.splitlines() if line.strip()]
    return "\n".join(lines[-18:])

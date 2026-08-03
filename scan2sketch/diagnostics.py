"""Local crash logging and privacy-conscious support report export."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import platform
import shutil
import sys
import tempfile
import zipfile

from .platform_paths import cache_root


_LOGGER = logging.getLogger("scan2sketch")
_CONFIGURED = False
_ORIGINAL_EXCEPTHOOK = sys.excepthook


def diagnostics_root():
    override = os.environ.get("SCAN2SKETCH_DIAGNOSTICS_DIR")
    candidates = [
        Path(override) if override else None,
        cache_root() / "Scan2Sketch",
        Path(tempfile.gettempdir()) / "Scan2Sketch",
    ]
    for root in candidates:
        if root is None:
            continue
        try:
            root.mkdir(parents=True, exist_ok=True)
            return root
        except OSError:
            continue
    raise OSError("No writable Scan2Sketch diagnostics directory is available.")


def log_path():
    return diagnostics_root() / "logs" / "scan2sketch.log"


def configure_logging():
    global _CONFIGURED
    if _CONFIGURED:
        return _LOGGER
    try:
        target = log_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(target, maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    except OSError:
        # Diagnostics must never prevent the FreeCAD workbench from loading.
        handler = logging.NullHandler()
    handler.setFormatter(logging.Formatter("%(asctime)sZ %(levelname)s %(name)s %(message)s"))
    _LOGGER.setLevel(logging.INFO)
    _LOGGER.addHandler(handler)
    _LOGGER.propagate = False

    def exception_hook(exception_type, value, trace):
        _LOGGER.critical("Unhandled exception", exc_info=(exception_type, value, trace))
        _ORIGINAL_EXCEPTHOOK(exception_type, value, trace)

    sys.excepthook = exception_hook
    _CONFIGURED = True
    _LOGGER.info("Scan2Sketch logging started")
    return _LOGGER


def log_exception(context, exception):
    configure_logging().error(
        "%s: %s", context, exception,
        exc_info=(type(exception), exception, exception.__traceback__),
    )


def shutdown_logging():
    """Close file handles during shutdown and isolated tests."""
    global _CONFIGURED
    for handler in list(_LOGGER.handlers):
        handler.close()
        _LOGGER.removeHandler(handler)
    sys.excepthook = _ORIGINAL_EXCEPTHOOK
    _CONFIGURED = False


def _environment_report():
    report = {
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "scan2sketch_version": "0.3.0-beta",
        "python": sys.version,
        "platform": platform.platform(),
        "machine": platform.machine(),
        "processor": platform.processor(),
    }
    try:
        App = sys.modules.get("FreeCAD")
        if App is None:
            raise RuntimeError("not running inside FreeCAD")
        report["freecad_version"] = ".".join(App.Version()[:3])
    except Exception as exc:
        report["freecad_version_error"] = str(exc)
    return report


def export_diagnostic_report(destination):
    """Export logs and metadata, deliberately excluding scans and CAD files."""
    configure_logging().info("Diagnostic report requested")
    destination = Path(destination)
    if destination.suffix.lower() != ".zip":
        destination = destination.with_suffix(".zip")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="scan2sketch-report-") as directory:
        staging = Path(directory)
        (staging / "environment.json").write_text(
            json.dumps(_environment_report(), indent=2, ensure_ascii=False), encoding="utf-8"
        )
        (staging / "PRIVACY.txt").write_text(
            "This report contains diagnostics and version information only. "
            "Scan images and FreeCAD documents are not included.\n", encoding="utf-8",
        )
        for source in [log_path(), diagnostics_root() / "last_analysis_diagnostic.json"]:
            if source.is_file():
                shutil.copy2(source, staging / source.name)
        with zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED) as archive:
            for source in staging.iterdir():
                archive.write(source, source.name)
    return destination

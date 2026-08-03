"""Platform-dependent filesystem locations shared by core and UI code."""

from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile


def venv_python(environment_root):
    """Return the interpreter inside one isolated helper environment."""
    root = Path(environment_root)
    if os.name == "nt":
        return root / "Scripts" / "python.exe"
    return root / "bin" / "python"


def cache_root(fallback=None):
    """Return the per-user base directory for caches and diagnostics."""
    if os.name == "nt":
        local = os.environ.get("LOCALAPPDATA")
        if local:
            return Path(local)
        if fallback is not None:
            return Path(fallback)
        return Path(tempfile.gettempdir())
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches"
    configured = os.environ.get("XDG_CACHE_HOME")
    return Path(configured) if configured else Path.home() / ".cache"


def user_data_root():
    """Return the base directory holding the user's FreeCAD data folder."""
    if os.name == "nt":
        return Path(os.environ.get("APPDATA", Path.home()))
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support"
    configured = os.environ.get("XDG_DATA_HOME")
    return Path(configured) if configured else Path.home() / ".local" / "share"

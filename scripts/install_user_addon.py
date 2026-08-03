"""Per-user Scan2Sketch installer for macOS and Linux.

Mirrors scripts/install_user_addon.ps1: installs the add-on into the user's
FreeCAD Mod directory and creates isolated helper runtimes from FreeCAD's
bundled Python. It never modifies the FreeCAD application itself and never
installs global packages. On Windows use install_user_addon.ps1 instead.
"""

from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import urllib.request

PROJECT_ROOT = Path(__file__).resolve().parents[1]

COPIED_FILES = [
    "Init.py", "InitGui.py", "package.xml", "LICENSE", "THIRD_PARTY_NOTICES.md",
    "README.md", "INSTALL.md", "INSTALL_DE.md", "UNINSTALL.md", "UNINSTALL_DE.md",
    "requirements-opencv-spike.txt", "requirements-sam-spike.txt",
]
COPIED_DIRECTORIES = ["scan2sketch", "scripts"]

MODEL_DOWNLOADS = [
    (
        "https://dl.fbaipublicfiles.com/segment_anything/sam_vit_b_01ec64.pth",
        "sam_vit_b_01ec64.pth",
        "ec2df62732614e57411cdcf32a23ffdf28910380d03139ee0f4fcbe91eb8c912",
    ),
    (
        "https://huggingface.co/lkeab/hq-sam/resolve/main/sam_hq_vit_tiny.pth",
        "sam_hq_vit_tiny.pth",
        "0f32c075ccdd870ae54db2f7630e7a0878ede5a2b06d05d6fe02c65a82fb7196",
    ),
]


def default_user_appdata_dir():
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "FreeCAD" / "v1-1"
    configured = os.environ.get("XDG_DATA_HOME")
    base = Path(configured) if configured else Path.home() / ".local" / "share"
    return base / "FreeCAD" / "v1-1"


def detect_user_appdata_dir(freecad_python):
    """Ask the installed FreeCAD for its user data directory.

    FreeCAD versions its per-user directory (v1-1, v1-2, ...), so asking
    freecadcmd keeps the installer correct across FreeCAD upgrades. Falls
    back to the FreeCAD 1.1 default when freecadcmd is unavailable.
    """
    candidates = []
    if freecad_python is not None:
        candidates.append(freecad_python.parent / "freecadcmd")
    located = shutil.which("freecadcmd")
    if located:
        candidates.append(Path(located))
    probe = "import FreeCAD as App\nprint('S2S_USERDATA=' + App.getUserAppDataDir())\n"
    for freecadcmd in candidates:
        if not freecadcmd.is_file():
            continue
        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as handle:
            handle.write(probe)
            script = handle.name
        try:
            completed = subprocess.run(
                [str(freecadcmd), script],
                capture_output=True, text=True, timeout=180,
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        finally:
            os.unlink(script)
        for line in completed.stdout.splitlines():
            if line.startswith("S2S_USERDATA="):
                return Path(line.split("=", 1)[1])
    print(
        "Warning: could not query freecadcmd for the FreeCAD user directory; "
        f"assuming {default_user_appdata_dir()}"
    )
    return default_user_appdata_dir()


def find_freecad_python(explicit):
    if explicit:
        path = Path(explicit)
        if not path.is_file():
            raise SystemExit(f"FreeCAD Python was not found: {path}")
        return path.resolve()

    candidates = []
    if sys.platform == "darwin":
        application_roots = [Path("/Applications"), Path.home() / "Applications"]
        for applications in application_roots:
            for bundle in sorted(applications.glob("FreeCAD*.app"), reverse=True):
                candidates.append(bundle / "Contents" / "Resources" / "bin" / "python")
    else:
        for name in ("freecad-python3", "python3"):
            located = shutil.which(name)
            if located:
                candidates.append(Path(located))

    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    raise SystemExit(
        "FreeCAD Python was not found. Install FreeCAD 1.1 or pass "
        "--freecad-python explicitly."
    )


def is_scan2sketch_folder(path):
    metadata = path / "package.xml"
    if not metadata.is_file():
        return False
    return "<name>Scan2Sketch</name>" in metadata.read_text(encoding="utf-8")


def run_checked(command, error):
    completed = subprocess.run(command)
    if completed.returncode != 0:
        raise SystemExit(error)


def create_helper_venv(base_python, runtime):
    helper_python = runtime / "bin" / "python"
    if not helper_python.is_file():
        print(f"Creating the isolated runtime: {runtime.name}")
        run_checked(
            [str(base_python), "-m", "venv", "--without-pip", str(runtime)],
            "Could not create the isolated helper runtime.",
        )
    return helper_python


def pip_install(base_python, helper_python, arguments, error):
    run_checked(
        [
            str(base_python), "-m", "pip", "--python", str(helper_python),
            "install", "--disable-pip-version-check", *arguments,
        ],
        error,
    )


def probe_runtime(helper_python, install_root):
    probe = install_root / "scripts" / "probe_helper_environment.py"
    completed = subprocess.run(
        [str(helper_python), str(probe)], capture_output=True, text=True
    )
    if completed.returncode != 0:
        raise SystemExit(
            "The isolated image-analysis runtime failed its validation:\n"
            + completed.stderr
        )


def install_helper_runtime(options, base_python, install_root):
    if options.skip_runtime:
        return
    runtime = install_root / ".venv-opencv"
    helper_python = create_helper_venv(base_python, runtime)
    print("Installing image-analysis packages locally (this can take a few minutes)...")
    pip_install(
        base_python, helper_python,
        ["-r", str(install_root / "requirements-opencv-spike.txt")],
        "Could not install the image-analysis packages.",
    )
    probe_runtime(helper_python, install_root)


def download_verified_model(uri, destination, sha256):
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.is_file():
        digest = hashlib.sha256(destination.read_bytes()).hexdigest()
        if digest == sha256:
            return
    print(f"Downloading verified model: {destination.name}")
    urllib.request.urlretrieve(uri, destination)
    digest = hashlib.sha256(destination.read_bytes()).hexdigest()
    if digest != sha256:
        destination.unlink()
        raise SystemExit(f"Model checksum mismatch for {destination.name}.")


def install_full_vision_runtime(options, base_python, install_root):
    if options.skip_runtime or not options.full_vision:
        return
    if options.vision_accelerator == "cuda" and sys.platform == "darwin":
        raise SystemExit(
            "CUDA is not available on macOS. Use --vision-accelerator cpu."
        )
    if sys.platform == "darwin" and platform.machine() == "x86_64":
        raise SystemExit(
            "PyTorch provides no Intel macOS builds for the pinned version, so "
            "--full-vision requires an Apple silicon Mac. Install without "
            "--full-vision to use the lightweight OpenCV mode."
        )
    runtime = install_root / ".venv-sam"
    helper_python = create_helper_venv(base_python, runtime)
    if options.vision_accelerator == "cuda":
        print("Installing optional NVIDIA CUDA vision packages locally (download is large)...")
        torch_packages = ["torch==2.5.1+cu121", "torchvision==0.20.1+cu121"]
        torch_index = "https://download.pytorch.org/whl/cu121"
    else:
        print("Installing portable CPU vision packages locally (download is large)...")
        if sys.platform == "darwin":
            torch_packages = ["torch==2.5.1", "torchvision==0.20.1"]
        else:
            torch_packages = ["torch==2.5.1+cpu", "torchvision==0.20.1+cpu"]
        torch_index = "https://download.pytorch.org/whl/cpu"
    pip_install(
        base_python, helper_python,
        [*torch_packages, "--index-url", torch_index],
        f"Could not install the {options.vision_accelerator} vision packages. "
        "The existing FreeCAD installation was not modified.",
    )
    pip_install(
        base_python, helper_python,
        ["-r", str(install_root / "requirements-sam-spike.txt")],
        "Could not install SAM/HQ-SAM.",
    )
    models = install_root / "build" / "models"
    for uri, name, sha256 in MODEL_DOWNLOADS:
        download_verified_model(uri, models / name, sha256)
    probe_runtime(helper_python, install_root)


def remove_existing_target(target, force):
    if not target.exists() and not target.is_symlink():
        return
    if not force:
        raise SystemExit(
            f"Scan2Sketch already exists at {target}. "
            "Run the installer again with --force to update it."
        )
    if target.is_symlink():
        target.unlink()
    elif is_scan2sketch_folder(target):
        shutil.rmtree(target)
    else:
        raise SystemExit(
            "Safety stop: the existing folder is not a verified "
            f"Scan2Sketch installation: {target}"
        )


def install_copy(options, target):
    remove_existing_target(target, options.force)
    target.mkdir(parents=True)
    for name in COPIED_FILES:
        shutil.copy2(PROJECT_ROOT / name, target / name)
    for name in COPIED_DIRECTORIES:
        shutil.copytree(PROJECT_ROOT / name, target / name)
    return target


def install_link(options, target):
    if target.is_symlink() and target.resolve() == PROJECT_ROOT:
        return PROJECT_ROOT
    remove_existing_target(target, options.force)
    target.symlink_to(PROJECT_ROOT, target_is_directory=True)
    return PROJECT_ROOT


def parse_arguments(argv):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--user-appdata-dir", default="",
        help="FreeCAD user application-data directory (contains Mod); "
             "auto-detected via freecadcmd when omitted",
    )
    parser.add_argument("--copy", action="store_true",
                        help="copy a release instead of linking this checkout")
    parser.add_argument("--force", action="store_true",
                        help="replace an existing Scan2Sketch installation")
    parser.add_argument("--skip-runtime", action="store_true",
                        help="skip creating the isolated helper runtimes")
    parser.add_argument("--full-vision", action="store_true",
                        help="also install SAM/HQ-SAM and download the models")
    parser.add_argument("--vision-accelerator", choices=("cpu", "cuda"),
                        default="cpu")
    parser.add_argument("--freecad-python", default="",
                        help="explicit path to FreeCAD's bundled Python")
    return parser.parse_args(argv)


def main(argv=None):
    if os.name == "nt":
        raise SystemExit("On Windows use scripts/install_user_addon.ps1.")
    options = parse_arguments(argv)
    if options.copy and options.skip_runtime:
        raise SystemExit(
            "Safety stop: --copy and --skip-runtime together would create an "
            "installation without image analysis. Use development-link mode "
            "for fast local updates."
        )
    base_python = None
    try:
        base_python = find_freecad_python(options.freecad_python)
    except SystemExit:
        if not options.skip_runtime:
            raise
    if options.user_appdata_dir:
        user_appdata = Path(options.user_appdata_dir).expanduser()
    else:
        user_appdata = detect_user_appdata_dir(base_python)
    mod_root = user_appdata / "Mod"
    mod_root.mkdir(parents=True, exist_ok=True)
    target = mod_root / "Scan2Sketch"

    if options.copy:
        install_root = install_copy(options, target)
    else:
        install_root = install_link(options, target)
    install_helper_runtime(options, base_python, install_root)
    install_full_vision_runtime(options, base_python, install_root)
    if options.copy:
        print(f"Scan2Sketch installed for the current user: {target}")
    else:
        print(f"Scan2Sketch development link installed: {target} -> {install_root}")
    print("Restart FreeCAD, then select the Scan2Sketch workbench.")


if __name__ == "__main__":
    main()

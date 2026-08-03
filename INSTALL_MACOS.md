# Install Scan2Sketch on macOS (beta)

macOS support is newer than the Windows release. The workbench and its
isolated helper runtimes are the same on both platforms; please report macOS
issues on GitHub with a diagnostic report.

> **Full-vision test status:** The OpenCV workflow, calibration, scan analysis
> and FreeCAD sketch creation have been tested on Apple silicon. The optional
> SAM / Light HQ-SAM `--full-vision` installation has not yet received the same
> end-to-end macOS testing. Treat that mode as experimental for now and report
> the Mac model, macOS version and diagnostic report if it fails.

## Requirements

- Apple silicon: macOS 13 or newer; Intel: macOS 14 or newer
- FreeCAD 1.1.1 installed in `/Applications` (the official `.app` bundle)
- internet access during setup
- several gigabytes of free space for the optional vision models

Intel Macs support the lightweight OpenCV mode only: PyTorch no longer
publishes Intel macOS builds, so the optional `--full-vision` runtime
requires an Apple silicon Mac.

Scan2Sketch does not modify the FreeCAD application bundle. The add-on and all
helper dependencies are installed for the current user only.

## Recommended source installation

1. On GitHub choose **Code → Download ZIP**, then fully extract the archive to
   a normal folder.
2. Quit FreeCAD completely.
3. Open Terminal in the extracted folder.
4. Run the full portable CPU installation (currently experimental on macOS):

   ```bash
   python3 scripts/install_user_addon.py --copy --force --full-vision
   ```

   (CUDA is not available on macOS; the CPU vision packages are used.)

5. Wait for setup to finish. Model files are downloaded from their official
   upstream sources and verified by SHA-256.
6. Start FreeCAD and select the **Scan2Sketch** workbench.
7. Complete scanner calibration on first use.

The installer is readable source code. It creates isolated environments inside
the installed add-on using FreeCAD's bundled Python and does not install
global packages.

If FreeCAD's Python is not found automatically, pass it explicitly:

```bash
python3 scripts/install_user_addon.py --copy --force --full-vision \
    --freecad-python /Applications/FreeCAD.app/Contents/Resources/bin/python
```

The installer asks FreeCAD (via `freecadcmd`) for the user directory that
your FreeCAD version actually reads, so upgrades that change the versioned
directory name are handled automatically. To override it, pass
`--user-appdata-dir` with the directory shown by `App.getUserAppDataDir()`
in FreeCAD's Python console.

## Lightweight OpenCV mode

To omit SAM/HQ-SAM and reduce installation size:

```bash
python3 scripts/install_user_addon.py --copy --force
```

## Recommended scan settings

- use Image Capture (built into macOS) or your scanner vendor's utility
- lossless PNG output, not JPEG
- 600 dpi for normal parts; 1200 dpi for small critical details
- disable automatic sharpening and enhancement where possible
- create a Scan2Sketch calibration profile for every DPI mode used

## Updating

Quit FreeCAD, extract the new source release and run the same command again
with `--copy --force`. Calibration profiles stored in the user profile remain.

## Uninstalling

```bash
python3 scripts/uninstall_user_addon.py
```

## Diagnostics

Use **Scan2Sketch → Export diagnostic report** in FreeCAD. The report excludes
scans and CAD documents. Attach it and exact reproduction steps to a GitHub
issue when reporting a problem.

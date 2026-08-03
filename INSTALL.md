# Install Scan2Sketch on Windows

macOS: [INSTALL_MACOS.md](INSTALL_MACOS.md)

## Requirements

- Windows 10 or 11
- FreeCAD 1.1.1
- internet access during setup
- several gigabytes of free space for the optional vision models

Scan2Sketch does not modify the FreeCAD program directory. The add-on and all
helper dependencies are installed for the current user only.

## Recommended source installation

1. On GitHub choose **Code → Download ZIP**, then fully extract the archive to
   a normal folder.
2. Close FreeCAD completely.
3. Open PowerShell in the extracted folder.
4. Run the full portable CPU installation:

   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\install_user_addon.ps1 -Copy -Force -FullVision -VisionAccelerator cpu
   ```

   For a compatible NVIDIA/CUDA system use:

   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\install_user_addon.ps1 -Copy -Force -FullVision -VisionAccelerator cuda
   ```

5. Wait for setup to finish. Model files are downloaded from their official
   upstream sources and verified by SHA-256.
6. Start FreeCAD and select the **Scan2Sketch** workbench.
7. Complete scanner calibration on first use.

The PowerShell helper is readable source code. It creates isolated environments
inside the installed add-on and does not install global packages.

## Lightweight OpenCV mode

To omit SAM/HQ-SAM and reduce installation size:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\install_user_addon.ps1 -Copy -Force
```

## Recommended scan settings

- NAPS2 with the scanner's WIA or TWAIN driver
- lossless PNG output, not JPEG
- 600 dpi for normal parts; 1200 dpi for small critical details
- disable automatic sharpening and enhancement where possible
- create a Scan2Sketch calibration profile for every DPI mode used

## Updating

Close FreeCAD, extract the new source release and run the same command again
with `-Copy -Force`. Calibration profiles stored in the user profile remain.

## Diagnostics

Use **Scan2Sketch → Export diagnostic report** in FreeCAD. The report excludes
scans and CAD documents. Attach it and exact reproduction steps to a GitHub
issue when reporting a problem.

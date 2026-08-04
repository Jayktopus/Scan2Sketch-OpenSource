# Scan2Sketch roadmap

This roadmap communicates direction, not a promise of dates. Priorities may
change as real scanner data and contributor feedback reveal better paths.

## Now

- Stabilise the public beta on FreeCAD 1.1.1 for Windows.
- Validate installation and diagnostics on clean user systems.
- Expand the scanner and real-part compatibility matrix.
- Measure contour accuracy on reproducible synthetic and real benchmarks.
- Improve documentation, examples and first-time contributor tasks.
- Complete the packaging review for a future FreeCAD Addon Manager submission.
- Validate the OpenCV workflow on macOS and clearly document the limits of the
  optional full-vision backends.

## Next

- Investigate a supported Linux installation path.
- Improve line, circle, arc and B-spline fitting on mixed technical contours.
- Add more licensed example scans with expected measurements and topology.
- Reduce manual correction effort for difficult shadows, chamfers and
  reflective surfaces.
- Expand translations and platform-specific troubleshooting.
- Automate more FreeCAD integration tests across supported platforms.

## Ideas

- Optional paired scans with the part rotated by 180 degrees to distinguish
  illumination artefacts from stable material edges.
- A specialised boundary model trained on opt-in, reviewed flatbed-scan data.
- Opt-in export of user-corrected masks for benchmark and training datasets.
- Additional vectorisation backends evaluated against the same CAD metrics.
- Carefully constrained multi-view reconstruction for simple parts, kept
  separate from the primary 2D workflow.

Please open or join a
[discussion](https://github.com/Jayktopus/Scan2Sketch-OpenSource/discussions)
before starting a large roadmap item.

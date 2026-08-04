# Known limitations

Scan2Sketch is a public beta. This document describes the current boundaries so
that results can be evaluated responsibly.

## Geometry and measurement

- A single flatbed scan contains a 2D silhouette, not complete 3D geometry.
- Hidden features, part height, thread dimensions and functional tolerances
  cannot be inferred reliably from one image.
- Scanner DPI metadata is only a nominal scale. Accurate work requires a saved
  Scan2Sketch calibration for every resolution in use.
- Shadows, chamfers, translucent materials, reflections and parts that do not
  sit flat can make the physical material edge ambiguous.
- Subpixel fitting can improve a visible edge location but cannot prove which
  of several visible edge bands is the intended functional boundary.
- Critical dimensions must be checked with suitable measuring equipment.

## Performance

- 1200 dpi scans require substantially more memory and processing time than
  300 or 600 dpi scans.
- The optional SAM and Light HQ-SAM modes require additional model weights and
  isolated dependencies. OpenCV remains the deterministic fallback.
- Very large full-bed scans should be cropped to the relevant region when
  practical.

## Platform support

- Windows with FreeCAD 1.1.1 is the primary tested configuration.
- macOS support is beta. The OpenCV workflow has been tested on Apple silicon;
  full-vision model backends are experimental.
- Linux is not yet an officially supported installation target.
- Scan2Sketch is not yet distributed through the FreeCAD Addon Manager.

## Input recommendations

For the most repeatable results, use lossless PNG, a flat opaque part, fixed
scanner settings, disabled automatic sharpening and a valid calibration for
the selected DPI. Avoid JPEG for measurement work.

When reporting a problem, attach the exported diagnostic report and, if its
licence and privacy allow it, the smallest scan that reproduces the issue.

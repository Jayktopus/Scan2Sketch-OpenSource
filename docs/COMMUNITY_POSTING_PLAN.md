# Community launch material

These drafts are starting points. Each community should receive a message
written for its audience rather than an identical cross-post.

## FreeCAD forum: Addon Development

**Title:** Scan2Sketch public beta: calibrated flatbed scans to validated Sketcher geometry

Scan2Sketch is a GPL-licensed FreeCAD add-on that converts calibrated flatbed
scans of flat parts into editable `Sketcher::SketchObject` geometry. The
workflow covers scanner calibration, local computer-vision analysis, visual
contour correction, topology validation and an optional Part Design pad.

Windows with FreeCAD 1.1.1 is the primary tested setup. macOS support is in
beta, and Linux installation still needs investigation. I am particularly
looking for feedback on FreeCAD integration, geometric fitting, installation
and reproducible tests with different scanners.

Repository: https://github.com/Jayktopus/Scan2Sketch-OpenSource

## FreeCAD Users Showcase

**Title:** Reconstructing a flat physical part from a scanner in FreeCAD

This demonstration shows the complete Scan2Sketch workflow: select a lossless
flatbed scan, review the detected material edge, create a real FreeCAD sketch
and optionally pad it into a solid. The goal is to shorten the repetitive
tracing step while keeping the result inspectable and editable.

Scan2Sketch remains a beta, so critical dimensions still need verification
against the physical part. Feedback and real-world test cases are welcome.

Repository: https://github.com/Jayktopus/Scan2Sketch-OpenSource

## Hacker News

**Title:** Show HN: Scan2Sketch – calibrated flatbed scans to editable FreeCAD sketches

I built an open-source FreeCAD add-on that reconstructs the 2D silhouette of a
flat physical part from a calibrated scanner image. It combines local computer
vision with CAD-aware line, circle, arc and B-spline fitting, exposes candidate
contours for correction, validates topology, and writes a real Sketcher object
rather than a pixel-sized polyline.

All scan processing is local. The project is GPL-3.0-or-later and currently a
public beta focused on Windows and FreeCAD 1.1.1. I would value feedback on the
measurement pipeline, packaging and cross-platform support.

Repository: https://github.com/Jayktopus/Scan2Sketch-OpenSource

## Reddit: r/FreeCAD and r/CAD

**Title:** Open-source FreeCAD add-on for turning calibrated flatbed scans into sketches

I have released Scan2Sketch as a public beta. It imports a scan of a flat part,
uses a scanner-specific calibration, lets the user review or correct detected
contours, and creates editable Sketcher geometry with optional padding.

The project is intended for measurable 2D silhouettes, not automatic 3D
reconstruction. I am looking for testers with different scanners and for
contributors interested in contour fitting, FreeCAD integration,
documentation and installation.

Repository and demo: https://github.com/Jayktopus/Scan2Sketch-OpenSource

## Posting checklist

- Use the demonstration that best matches the community.
- State that the software is beta and identify supported platforms.
- Link to one focused issue when asking for a specific kind of help.
- Answer questions and turn reproducible reports into issues.
- Thank testers and contributors in release notes.
- Publish meaningful updates rather than repeating the launch post.

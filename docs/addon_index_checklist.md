# FreeCAD Addon Index submission checklist

**Hold submission.** This is a source review of `0.3.0-beta.8` at `ab4a7d0`
for [#8](https://github.com/Jayktopus/Scan2Sketch-OpenSource/issues/8).
Recheck the release revision against the [Index requirements](https://www.freecad.org/dev/academy/topics/addons-index/)
and [publishing guide](https://www.freecad.org/dev/academy/guides/indexed/).
Only request inclusion after all blockers and the clean-install test pass.

## Source checks

- [x] Root [package.xml](../package.xml) has format 1, the FreeCAD namespace,
  name, description, version, date and repository URL on `main`. Its workbench
  class matches `Scan2SketchWorkbench` registered in [InitGui.py](../InitGui.py).
  [Init.py](../Init.py) and the `scan2sketch` package are at the repository root.
- [x] The manifest, [README](../README.md) and [third-party notices](../THIRD_PARTY_NOTICES.md)
  identify GPL-3.0-or-later. The manifest points to the [GPL v3 text](../LICENSE).
  Neither helper environment nor the two model checkpoints is tracked.
- [x] The public repository and reviewed code both predate the 30-day
  minimum as of December 2026.

## Blockers before requesting review

- [ ] Supply a maintainer-approved public `email` attribute on `<maintainer>`.
  It currently contains only a name. Check the [manifest specification](https://www.freecad.org/dev/academy/topics/manifest/),
  including the documented `./` spelling for a root workbench (currently `.`).
  Confirm the chosen release branch, version, date and actual workbench discovery.
- [ ] Resolve the **source-only install**. [Analysis](../scan2sketch/core/external_backend.py)
  expects a helper interpreter. [Calibration](../scan2sketch/ui/calibration_runtime.py)
  also looks for an installed runtime. A fresh checkout supplies neither.
  Agree on a supported installation path with the Addons team and document
  setup, missing-runtime recovery, updates and removal.
- [ ] Inventory each host import, including Shapely for concave offsets.
  Check each supported FreeCAD build. The manifest currently declares no
  Python dependencies. Follow the [dependency policy](https://www.freecad.org/dev/academy/topics/dependency/)
  and check the [allow-list for the host Python version](https://github.com/FreeCAD/Addons/tree/main/Data/Python)
  before declaring any. Keep package installation and downloads out of the
  workbench. Do not bundle wheels, environments or models.
- [ ] Review startup side effects. `InitGui.py` immediately calls
  [configure_logging](../scan2sketch/diagnostics.py), which opens a log and
  replaces `sys.excepthook` process-wide. Isolate logging to the workbench.
  Verify FreeCAD's Qt wrappers, command scope and local diagnostics with
  other workbenches active. Document storage, consent and redaction before
  sharing any logs or scans.
- [ ] Recheck licences and notices for the exact release, including optional
  code and each checkpoint separately. Record the SAM source revision
  (the [requirements](../requirements-sam-spike.txt) currently follow `main`).
  Confirm an active maintainer, [security reporting](../SECURITY.md), a
  response plan for affected releases and evidence from independent testers.

## Runtime boundaries

The [Windows](../INSTALL.md) and [macOS](../INSTALL_MACOS.md) source installers
create an isolated `.venv-opencv` for the lightweight path. Test that path
without SAM. Treat `-FullVision` / `--full-vision` as a separate user choice.
Document the download hosts, space, terms and target location before setup.
Check both installers' SHA-256 verification for `sam_vit_b_01ec64.pth` and
`sam_hq_vit_tiny.pth` under `build/models`. A failed download must leave the
lightweight path usable. Intel macOS is lightweight only. Full vision on
Apple silicon remains experimental.

## Clean-install acceptance test (project release gate)

1. Record commit, OS, architecture, FreeCAD build and Python version. Test
   the latest supported FreeCAD and the documented 1.1.1 baseline on each
   advertised platform. Start with a disposable user profile, no previous
   installations, runtime overrides, cached models or development checkout.
2. Stage just the release files in the [user Mod directory](https://www.freecad.org/dev/academy/guides/install/).
   Restart offline. Check discovery, switching workbenches and cancelling
   setup. Expect no automatic downloads, global changes or uncaught errors.
   Verify actionable guidance if the helper is absent.
3. Follow the proposed user setup from scratch. Check that FreeCAD's own
   Python and application files stay untouched. Restart offline. Calibrate
   with a known reference, preview a synthetic part and create, save and
   reopen a sketch. Record DPI, reference length, tolerance chosen in advance,
   measured millimetres and the result. Include a non-ASCII path on Windows.
4. Repeat the core workflow after updating. Check retained calibration,
   opt-in diagnostics and removal without losing user documents. Record
   optional model tests separately. Re-test the exact Addon Manager path
   when a review build is available.

| Revision / platform | Discovery | Setup | Measurement / sketch | Update / removal | Evidence |
| --- | --- | --- | --- | --- | --- |
| Pending | Untested | Untested | Untested | Untested | Attach redacted results |

## Non-blocking improvements

Add a catalogue icon, the `addon` repository topic and a stable release
branch. Keep [known limitations](../KNOWN_LIMITATIONS.md) visible. Once
the gates pass, the maintainer can request review in
[FreeCAD/Addons](https://github.com/FreeCAD/Addons) using **Addon - Addition**.

# Third-party components

Scan2Sketch is licensed under GPL-3.0-or-later. The following optional or
development dependencies are separate projects and retain their own licenses.
They are not vendored in this repository.

| Component | Purpose | License |
| --- | --- | --- |
| FreeCAD | Host CAD application and Python/Qt API | LGPL-2.0-or-later |
| OpenCV | Image segmentation and contour processing | Apache-2.0 |
| NumPy | Numerical array processing | BSD-3-Clause |
| SciPy | Ruler peak detection, fitting and prototype image analysis | BSD-3-Clause |
| Pillow | Image loading and metadata handling | HPND |
| Shapely / GEOS | Robust offset of strongly concave polygon contours | BSD-3-Clause / LGPL-2.1-or-later |
| Segment Anything (SAM) | Optional segmentation backend and model checkpoint | Apache-2.0 |
| HQ-SAM / Light HQ-SAM | Optional high-quality segmentation backend and model checkpoint | Apache-2.0 |
| PyTorch | Optional runtime used by SAM | BSD-style license |
| Torchvision | Vision utilities installed with the optional PyTorch runtime | BSD-3-Clause |
| timm | Optional Light HQ-SAM runtime | Apache-2.0 |

The optional SAM and HQ-SAM checkpoints are intentionally excluded from Git.
The optional full-vision installation downloads them from upstream links and
verifies their published-file hashes before use. Users should review the
upstream terms before downloading them. Scan2Sketch does
not claim ownership of third-party code, models or trademarks.

Upstream projects:

- https://www.freecad.org/
- https://github.com/opencv/opencv
- https://github.com/numpy/numpy
- [SciPy](https://github.com/scipy/scipy/blob/v1.16.3/LICENSE.txt)
- https://github.com/python-pillow/Pillow
- https://github.com/shapely/shapely
- https://github.com/facebookresearch/segment-anything
- https://github.com/SysCV/sam-hq
- https://github.com/pytorch/pytorch
- [Torchvision](https://github.com/pytorch/vision/blob/v0.20.1/LICENSE)
- [timm](https://github.com/huggingface/pytorch-image-models/blob/v1.0.28/LICENSE)

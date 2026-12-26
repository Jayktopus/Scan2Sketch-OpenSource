"""Create a bounded JPEG preview without segmentation or model loading."""

from pathlib import Path
import argparse
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import cv2

from scan2sketch.core.image_io import read_color, write_image

parser = argparse.ArgumentParser()
parser.add_argument("--image", required=True)
parser.add_argument("--output", required=True)
parser.add_argument("--maximum", type=int, default=4096)
args = parser.parse_args()

image = read_color(cv2, args.image)
if image is None:
    raise SystemExit("image could not be loaded")
scale = min(1.0, float(args.maximum) / max(image.shape[:2]))
if scale < 1.0:
    image = cv2.resize(
        image,
        (max(1, round(image.shape[1] * scale)), max(1, round(image.shape[0] * scale))),
        interpolation=cv2.INTER_AREA,
    )
if not write_image(cv2, args.output, image, [cv2.IMWRITE_JPEG_QUALITY, 94]):
    raise SystemExit("preview could not be written")

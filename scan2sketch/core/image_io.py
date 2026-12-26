"""Keep OpenCV's codecs but use Python's Unicode file API when needed."""

from pathlib import Path
import sys


def _needs_buffer(path):
    # Some Windows OpenCV wheels pass UTF-8 filenames to narrow file APIs.
    return sys.platform == "win32" and not str(path).isascii()


def read_color(cv2, path):
    """Read a BGR image, returning None for a missing or unreadable file."""
    if not _needs_buffer(path):
        return cv2.imread(str(path), cv2.IMREAD_COLOR)

    import numpy as np

    try:
        data = Path(path).read_bytes()
    except OSError:
        return None
    if not data:
        return None
    return cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)


def write_image(cv2, path, image, params=None):
    """Write with the requested codec settings and preserve imwrite's bool result."""
    if not _needs_buffer(path):
        if params is None:
            return cv2.imwrite(str(path), image)
        return cv2.imwrite(str(path), image, params)

    path = Path(path)
    ok, encoded = cv2.imencode(path.suffix, image, params or [])
    if not ok:
        return False
    try:
        path.write_bytes(encoded)
    except OSError:
        return False
    return True

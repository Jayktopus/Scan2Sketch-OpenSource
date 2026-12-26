"""Explicit opt-in export of corrected examples for future boundary training."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import uuid

from .image_io import write_image


def export_training_example(
    cv2,
    *,
    image_path,
    original_mask,
    corrected_mask,
    geometry,
    output_root,
    consent,
):
    if not consent:
        raise PermissionError("Trainingsdatenexport benötigt eine ausdrückliche Zustimmung.")
    if original_mask.shape != corrected_mask.shape:
        raise ValueError("Original- und Korrekturmaske müssen dieselbe Größe haben.")
    source = Path(image_path)
    if not source.is_file():
        raise FileNotFoundError(source)
    identifier = (
        datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        + "-"
        + uuid.uuid4().hex[:10]
    )
    target = Path(output_root) / identifier
    target.mkdir(parents=True, exist_ok=False)
    shutil.copy2(source, target / ("scan" + source.suffix.lower()))
    if not write_image(cv2, target / "original_mask.png", original_mask):
        raise RuntimeError("Originalmaske konnte nicht gespeichert werden.")
    if not write_image(cv2, target / "corrected_mask.png", corrected_mask):
        raise RuntimeError("Korrekturmaske konnte nicht gespeichert werden.")
    metadata = {
        "schema_version": 1,
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "local_only": True,
        "user_consented": True,
        "geometry": json.loads(geometry.to_json()),
    }
    (target / "metadata.json").write_text(
        json.dumps(metadata, indent=2), encoding="utf-8"
    )
    return target

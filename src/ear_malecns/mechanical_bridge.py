"""Validate and freeze mechanics inputs before exposing them to experiments."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory
import uuid

import numpy as np

from .fem_io import feature_input, read_fem_h5
from .mechanical_transfer import decode_transfer
from .provenance import manifest, verify_manifest, write_json

MAX_HDF5_BYTES = 20 * 1024 * 1024
MAX_CSV_BYTES = 8 * 1024 * 1024
MAX_SAMPLES = 100_000
ENVELOPE_MS = 5.
SNN_DT_S = .0001


def analysis_window(duration, explicit=None):
    if not np.isfinite(duration) or not .4 < duration <= 2:
        raise ValueError("Workbench requires duration >0.4 and <=2 s")
    if not np.isclose(round(duration / SNN_DT_S) * SNN_DT_S, duration, atol=1e-10, rtol=0):
        raise ValueError("Response duration must lie on the 0.1 ms simulation grid")
    if explicit is None:
        return .2, duration - .2
    onset, offset = map(float, explicit)
    if not 0 <= onset < offset <= duration or offset - onset < SNN_DT_S:
        raise ValueError("Provide a positive analysis window inside the response recording")
    return onset, offset


def validate_calibration(raw, *, unit, model_id=None, require_training=False):
    """Keep only validated fields. Legacy quantiles remain usable and visibly unverified."""
    if not isinstance(raw, dict):
        raise ValueError("Calibration must be a JSON object")
    values = []
    for key in ("q_low", "q_high", "envelope_tau_ms"):
        value = raw.get(key)
        if not isinstance(value, (float, int)) or isinstance(value, bool) or not np.isfinite(value):
            raise ValueError(f"Calibration needs numeric {key}")
        values.append(float(value))
    lo, hi, tau = values
    if not -1000 <= lo < hi <= 1000 or tau != ENVELOPE_MS:
        raise ValueError("Calibration requires ordered log quantiles and a 5 ms envelope")
    declared = raw.get("input_unit")
    if declared is not None and declared != unit:
        raise ValueError(f"Calibration unit must be {unit}")
    source_id = raw.get("model_id")
    if source_id is not None and (not isinstance(source_id, str) or len(source_id) > 1000 or (
            model_id is not None and source_id != model_id)):
        raise ValueError("Calibration model_id differs from the response model")
    training = raw.get("training_sources", raw.get("source_files", {}))
    if not isinstance(training, dict) or len(training) > 100 or any(
            not isinstance(k, str) or len(k) > 1000 or not isinstance(v, str) or
            not re.fullmatch("[0-9a-f]{64}", v) for k, v in training.items()):
        raise ValueError("Training sources must map labels to SHA-256 values")
    if require_training and (declared is None or not source_id or not training):
        raise ValueError("Transfer requires a calibration with input_unit, model_id and training file hashes")
    status = "training_declared" if declared and source_id and training else "legacy_quantiles_unverified"
    source = raw.get("source", "")
    if not isinstance(source, str) or len(source) > 1000:
        raise ValueError("Calibration source description is too long or invalid")
    return dict(q_low=lo, q_high=hi, envelope_tau_ms=tau, input_unit=unit, model_id=source_id,
                training_sources=training, source=source, evidence_status=status)


def _publish(parent: Path, identifier: str, files: dict[str, bytes], **metadata) -> Path:
    """Stage within the same drive and expose a complete, hash-checked import atomically."""
    parent.mkdir(parents=True, exist_ok=True)
    destination = parent / identifier
    with TemporaryDirectory(prefix=".import-", dir=parent) as temp:
        blob = Path(temp) / "bundle"
        blob.mkdir()
        for name, content in files.items():
            (blob / name).write_bytes(content)
        write_json(blob / "manifest.json", manifest(list(blob.iterdir()), **metadata))
        blob.rename(destination)
    return destination


def _json_bytes(data):
    return json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")


def import_time_series(parent: Path, binary: bytes, calibration: dict):
    if not 0 < len(binary) <= MAX_HDF5_BYTES:
        raise ValueError("Time-series HDF5 must be at most 20 MiB")
    parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".validate-", dir=parent) as temp:
        file = Path(temp) / "response.h5"
        file.write_bytes(binary)
        data = read_fem_h5(file, max_samples=MAX_SAMPLES)
    duration = len(data["time_s"]) / data["sample_rate_hz"]
    window = analysis_window(duration, data.get("window_s"))
    _, _, unit = feature_input(data)
    cal = validate_calibration(calibration, unit=unit, model_id=data["fem_version"])
    file_hash = hashlib.sha256(binary).hexdigest()
    if file_hash in cal["training_sources"].values():
        raise ValueError("This response is already listed among the calibration training sources")
    identifier = uuid.uuid4().hex
    _publish(parent, identifier, {"response.h5": binary, "calibration.json": _json_bytes(cal)},
             source="TIME_SERIES_IMPORT", evidence=data["evidence"], analysis_window_s=window)
    return dict(fem_id=identifier, version=data["fem_version"], evidence=data["evidence"],
                calibration_status=cal["evidence_status"], duration_s=duration, analysis_window_s=window)


def import_transfer(parent: Path, csv_text: str, source: dict, calibration: dict):
    if not isinstance(csv_text, str) or not 0 < len(csv_text.encode("utf-8")) <= MAX_CSV_BYTES:
        raise ValueError("Transfer CSV must be UTF-8 and at most 8 MiB")
    table = decode_transfer(csv_text, source)
    cal = validate_calibration(calibration, unit="m/s", model_id=table.source["model_id"], require_training=True)
    identifier = uuid.uuid4().hex
    _publish(parent, identifier,
             {"transfer.csv": csv_text.encode("utf-8"), "source.json": _json_bytes(table.source),
              "calibration.json": _json_bytes(cal)},
             source="FREQUENCY_TRANSFER_IMPORT", model_kind=table.source["kind"])
    return dict(fem_id=identifier, version=table.source["model_id"], kind=table.source["kind"],
                calibration_status=cal["evidence_status"],
                band_hz=[float(table.frequency_hz[0]), float(table.frequency_hz[-1])],
                frequency_points=len(table.frequency_hz))


def open_time_series(parent: Path, identifier: str):
    bundle = parent / identifier
    if (bundle / "manifest.json").exists():
        meta = verify_manifest(bundle)
        if meta["source"] != "TIME_SERIES_IMPORT":
            raise ValueError("Selected import is not a time-series response")
    # Prior releases stored these two files without a manifest. Keep those replays usable.
    response = read_fem_h5(bundle / "response.h5", max_samples=MAX_SAMPLES)
    cal = json.loads((bundle / "calibration.json").read_text(encoding="utf-8"))
    _, _, unit = feature_input(response)
    return response, validate_calibration(cal, unit=unit, model_id=response["fem_version"])


def open_transfer(parent: Path, identifier: str):
    bundle = parent / identifier
    meta = verify_manifest(bundle)
    if meta["source"] != "FREQUENCY_TRANSFER_IMPORT":
        raise ValueError("Selected import is not a frequency transfer curve")
    table = decode_transfer((bundle / "transfer.csv").read_text(encoding="utf-8"),
                            json.loads((bundle / "source.json").read_text(encoding="utf-8")))
    cal = validate_calibration(json.loads((bundle / "calibration.json").read_text(encoding="utf-8")),
                               unit="m/s", model_id=table.source["model_id"], require_training=True)
    return table, cal, meta["files"]["transfer.csv"]

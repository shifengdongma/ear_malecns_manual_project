"""Time-domain mechanics interchange, with explicit evidence and feature units."""
from __future__ import annotations

import json
from pathlib import Path

import h5py
import numpy as np

ARRAYS = {
    "time_s": "stimulus/time_s",
    "pressure_pa": "stimulus/pressure_Pa",
    "tm_displacement_m": "fem/tm_displacement_m",
    "stapes_velocity_m_s": "fem/stapes_velocity_m_s",
}
EVIDENCE_KINDS = {
    "demo_transfer", "direct_acoustic", "flat_reference", "external_time_series",
    "external_fem", "measured_transfer", "analytic_reference",
}
MAX_EVIDENCE_BYTES = 20_000


def mechanical_evidence(version, supplied=None):
    """A source declaration is recorded separately from its validation status."""
    known = "demo_transfer" if version.startswith("SYNTHETIC_") else (
        "direct_acoustic" if version.startswith("ACOUSTIC_DIRECT_") else "external_time_series")
    evidence = dict(supplied) if supplied is not None else {"kind": known, "model_id": version}
    kind = evidence.get("kind")
    if kind not in EVIDENCE_KINDS or evidence.get("model_id") != version:
        raise ValueError("Unknown mechanical evidence kind or mismatched model_id")
    status = {
        "demo_transfer": "software_demonstration", "direct_acoustic": "engineering_baseline",
        "flat_reference": "engineering_baseline", "analytic_reference": "analytic_reference",
    }.get(kind, "external_unverified")
    return {**evidence, "validation_status": status}


def feature_input(data):
    """Return an actual signal, its recorded quantity and its unit."""
    evidence = mechanical_evidence(data["fem_version"], data.get("evidence"))
    if evidence["kind"] == "direct_acoustic":
        return np.asarray(data["pressure_pa"]), "pressure", "Pa"
    if evidence["kind"] in {"flat_reference", "demo_transfer", "analytic_reference"}:
        return np.asarray(data["stapes_velocity_m_s"]), "velocity_proxy", "m/s"
    return np.asarray(data["stapes_velocity_m_s"]), "stapes_velocity", "m/s"


def validate_fem_data(data):
    fs = float(data["sample_rate_hz"])
    arrays = [np.asarray(data[k], dtype=float) for k in ARRAYS]
    if not np.isfinite(fs) or fs <= 0:
        raise ValueError("Sample rate must be finite and positive")
    if any(a.ndim != 1 or len(a) < 2 or not np.isfinite(a).all() or np.abs(a).max() > 1e100 for a in arrays):
        raise ValueError("FEM arrays must be finite 1-D vectors with at least two samples")
    if len({len(a) for a in arrays}) != 1:
        raise ValueError("FEM arrays must have matching lengths")
    if (not np.isclose(arrays[0][0], 0, atol=1e-12)
            or not np.allclose(np.diff(arrays[0]), 1 / fs, rtol=1e-6, atol=1e-12)):
        raise ValueError("FEM time must start at zero and be uniformly sampled at sample_rate_hz")
    version = data["fem_version"]
    if not isinstance(version, str) or not version.strip() or len(version) > 1000:
        raise ValueError("Nonempty fem_version is required")
    if data.get("evidence") is not None:
        if not isinstance(data["evidence"], dict):
            raise ValueError("Mechanical evidence must be a JSON object")
        encoded = json.dumps(mechanical_evidence(version, data["evidence"]), allow_nan=False, ensure_ascii=False)
        if len(encoded.encode("utf-8")) > MAX_EVIDENCE_BYTES:
            raise ValueError("Mechanical evidence is too large")
    if data.get("window_s") is not None:
        window = np.asarray(data["window_s"], dtype=float)
        if window.shape != (2,) or not np.isfinite(window).all() or not 0 <= window[0] < window[1] <= len(arrays[0]) / fs:
            raise ValueError("Analysis window must be inside the finite record")


def write_fem_h5(
    path: str | Path,
    time_s: np.ndarray,
    pressure_pa: np.ndarray,
    tm_displacement_m: np.ndarray,
    stapes_velocity_m_s: np.ndarray,
    sample_rate_hz: float,
    fem_version: str,
    *,
    evidence: dict | None = None,
    window_s=None,
) -> None:
    data = dict(time_s=time_s, pressure_pa=pressure_pa, tm_displacement_m=tm_displacement_m,
                stapes_velocity_m_s=stapes_velocity_m_s, sample_rate_hz=sample_rate_hz, fem_version=fem_version,
                evidence=evidence, window_s=window_s)
    validate_fem_data(data)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with h5py.File(path, "w") as f:
        for key, name in ARRAYS.items():
            f.create_dataset(name, data=np.asarray(data[key], dtype=float))
        meta = f.create_group("metadata")
        meta.attrs["fem_version"] = fem_version
        meta.attrs["sample_rate_hz"] = float(sample_rate_hz)
        if evidence is not None:
            meta.attrs["evidence_json"] = json.dumps(mechanical_evidence(fem_version, evidence),
                                                    ensure_ascii=False, allow_nan=False)
        if window_s is not None:
            meta.attrs["window_s"] = np.asarray(window_s, dtype=float)


def _real_dataset(group, name, max_samples):
    if not isinstance(group.get(name, getlink=True), h5py.HardLink):
        raise ValueError(f"HDF5 entry must be local: {name}")
    dataset = group[name]
    if (not isinstance(dataset, h5py.Dataset) or dataset.ndim != 1 or dataset.dtype.kind not in "iuf"
            or dataset.is_virtual or dataset.external):
        raise ValueError(f"HDF5 entry must be a local real numeric vector: {name}")
    if max_samples is not None and (dataset.size > max_samples or (
            dataset.chunks and dataset.chunks[0] > max_samples)):
        raise ValueError(f"HDF5 arrays must be at most {max_samples} samples")
    return dataset


def read_fem_h5(path: str | Path, *, max_samples: int | None = None) -> dict:
    with h5py.File(path, "r") as f:
        for group in ("metadata", "stimulus", "fem"):
            if not isinstance(f.get(group, getlink=True), h5py.HardLink) or not isinstance(f[group], h5py.Group):
                raise ValueError(f"HDF5 requires local group {group}")
        meta = f["metadata"].attrs
        out = {}
        for key, name in ARRAYS.items():
            group, item = name.split("/")
            out[key] = _real_dataset(f[group], item, max_samples)[:]
        out["sample_rate_hz"] = float(meta["sample_rate_hz"])
        version = meta["fem_version"]
        out["fem_version"] = version.decode("utf-8") if isinstance(version, bytes) else version
        evidence = meta.get("evidence_json")
        if evidence is not None:
            if not isinstance(evidence, (str, bytes)) or len(evidence) > MAX_EVIDENCE_BYTES:
                raise ValueError("Invalid HDF5 mechanical evidence")
            out["evidence"] = json.loads(evidence)
        if "window_s" in meta:
            out["window_s"] = meta["window_s"].tolist()
    validate_fem_data(out)
    out["evidence"] = mechanical_evidence(out["fem_version"], out.get("evidence"))
    return out


def demo_filter(fs_hz, resonance_hz=900., damping_ratio=.35):
    """Digital coefficients of the engineering demonstration filter."""
    from scipy.signal import bilinear
    w0 = 2 * np.pi * resonance_hz
    return bilinear([w0**2], [1., 2 * damping_ratio * w0, w0**2], fs=fs_hz)


def synthetic_transfer_response(
    pressure_pa: np.ndarray,
    fs_hz: float,
    resonance_hz: float = 900.0,
    damping_ratio: float = 0.35,
) -> tuple[np.ndarray, np.ndarray]:
    """Damped reference filter for the software demonstration."""
    from scipy.signal import lfilter
    b, a = demo_filter(fs_hz, resonance_hz, damping_ratio)
    displacement_like = lfilter(b, a, pressure_pa) * 1e-8
    velocity_like = np.gradient(displacement_like, 1 / fs_hz)
    return displacement_like, velocity_like


def flat_reference(pressure_pa, sample_rate_hz, *, anchor_hz=250., transfer=None):
    """Zero-phase, constant gains matching the selected transfer magnitudes at the anchor."""
    fs = sample_rate_hz
    if not 0 < anchor_hz < fs / 2:
        raise ValueError("Flat reference anchor must lie between DC and Nyquist")
    if transfer is None:
        from scipy.signal import freqz
        _, response = freqz(*demo_filter(fs), worN=[anchor_hz], fs=fs)
        tm_gain = float(np.abs(response[0])) * 1e-8
        stapes_gain = tm_gain * fs * np.sin(2*np.pi*anchor_hz/fs)
    else:
        from .mechanical_transfer import transfer_at
        tm_gain, stapes_gain = map(abs, transfer_at(transfer, anchor_hz))
    if stapes_gain <= 0:
        raise ValueError("Cannot anchor a flat comparison at zero velocity gain")
    pressure = np.asarray(pressure_pa)
    evidence = {"kind": "flat_reference", "model_id": "FLAT_250HZ_ANCHOR" if anchor_hz == 250 else "FLAT_ANCHOR",
                "anchor_hz": anchor_hz, "tm_gain_m_per_pa": float(tm_gain),
                "stapes_gain_m_s_per_pa": float(stapes_gain),
                "reference_model": transfer.source["model_id"] if transfer else "SYNTHETIC_REFERENCE_TRANSFER_NOT_OPENEAR_FEM"}
    return pressure * tm_gain, pressure * stapes_gain, mechanical_evidence(evidence["model_id"], evidence)

"""Unit-explicit bridge for complex transfer curves from a linear mechanical model."""
from __future__ import annotations

import csv
from dataclasses import dataclass
import io

import numpy as np
from scipy.fft import irfft, next_fast_len, rfft, rfftfreq

TRANSFER_COLUMNS = (
    "frequency_hz", "tm_real_m_per_Pa", "tm_imag_m_per_Pa",
    "stapes_real_m_s_per_Pa", "stapes_imag_m_s_per_Pa",
)
MODEL_KINDS = ("external_fem", "measured_transfer", "analytic_reference")
MAX_TRANSFER_POINTS = 50_001
MAX_FFT_SAMPLES = 100_000
DEFAULT_MAX_UNSUPPORTED_POWER = 0.01
REQUIRED_SOURCE_FIELDS = (
    "model_id", "source_ref", "method", "pressure_reference", "tm_observable", "stapes_observable",
)


@dataclass(frozen=True)
class Transfer:
    frequency_hz: np.ndarray
    tm_per_pa: np.ndarray
    stapes_per_pa: np.ndarray
    source: dict


def decode_transfer(text: str, source: dict) -> Transfer:
    """Read SI complex ratios and normalize to the exp(+i*omega*t) convention."""
    if not isinstance(source, dict) or source.get("schema") != "ear-malecns-transfer-v1":
        raise ValueError("Transfer metadata requires schema ear-malecns-transfer-v1")
    if source.get("kind") not in MODEL_KINDS:
        raise ValueError("Transfer kind must be external_fem, measured_transfer or analytic_reference")
    phase = source.get("phase_convention")
    if phase not in ("exp(+iwt)", "exp(-iwt)"):
        raise ValueError("Declare phase_convention exp(+iwt) or exp(-iwt)")
    fields = REQUIRED_SOURCE_FIELDS + ("parameters_ref", "validation_ref")
    metadata = {k: source[k] for k in ("schema", "kind", "phase_convention")}
    for key in fields:
        value = source.get(key, "")
        if not isinstance(value, str) or len(value) > 1000 or (key in REQUIRED_SOURCE_FIELDS and not value.strip()):
            raise ValueError(f"Transfer metadata needs a short, nonempty {key}")
        if value.strip():
            metadata[key] = value.strip()
    reader = csv.reader(io.StringIO(text.lstrip("\ufeff")))
    if tuple(next(reader, ())) != TRANSFER_COLUMNS:
        raise ValueError(f"Transfer CSV header must be {', '.join(TRANSFER_COLUMNS)}")
    rows = []
    for n, row in enumerate(reader, 2):
        if not row or all(not value.strip() for value in row):
            continue
        if len(rows) >= MAX_TRANSFER_POINTS or len(row) != len(TRANSFER_COLUMNS):
            raise ValueError(f"Transfer column count or row limit exceeded at line {n}")
        try:
            rows.append([float(value) for value in row])
        except ValueError as exc:
            raise ValueError(f"Non-numeric transfer entry at line {n}") from exc
    data = np.asarray(rows, dtype=float)
    if len(data) < 3 or not np.isfinite(data).all() or (np.abs(data[:, 1:]) > 1e100).any():
        raise ValueError("Transfer requires at least three finite SI frequency rows")
    f = data[:, 0].copy()
    if f[0] < 0 or np.any(np.diff(f) <= 0):
        raise ValueError("Transfer frequencies must be nonnegative, unique and increasing")
    if f[0] == 0 and np.any(np.abs(data[0, [2, 4]]) > np.maximum(1e-30, np.abs(data[0, [1, 3]]) * 1e-9)):
        raise ValueError("DC transfer for a real response must be real")
    sign = 1 if phase == "exp(+iwt)" else -1
    return Transfer(f, data[:, 1] + 1j * sign * data[:, 2], data[:, 3] + 1j * sign * data[:, 4], metadata)


def _band_weights(f, low, high, nyquist, taper_hz):
    mask = ((f >= low) & (f <= high)).astype(float)
    width = min(taper_hz, (high - low) / 4)
    if width > 0:
        if low > 0:
            mask *= np.sin(np.pi / 2 * np.clip((f - low) / width, 0, 1))**2
        if high < nyquist:
            mask *= np.sin(np.pi / 2 * np.clip((high - f) / width, 0, 1))**2
    return mask


def _interpolate_curve(table_f, values, frequencies):
    """Linear interpolation in the complex plane, never outside the source band."""
    return np.interp(frequencies, table_f, values.real, left=0, right=0) + 1j * np.interp(
        frequencies, table_f, values.imag, left=0, right=0,
    )


def transfer_at(table: Transfer, frequency_hz: float) -> tuple[complex, complex]:
    f = table.frequency_hz
    if not np.isfinite(frequency_hz) or not f[0] <= frequency_hz <= f[-1]:
        raise ValueError("Anchor frequency must lie inside the supplied transfer band")
    return tuple(complex(_interpolate_curve(f, x, frequency_hz)) for x in (table.tm_per_pa, table.stapes_per_pa))


def compare_with_measurement(model: Transfer, measured: Transfer, band_hz=None) -> dict:
    """Compare complex ratios in a shared reference frame on measured frequencies."""
    if model.source["kind"] != "external_fem" or measured.source["kind"] != "measured_transfer":
        raise ValueError("Independent comparison requires external_fem and measured_transfer input declarations")
    if model.source["model_id"] == measured.source["model_id"] or model.source["source_ref"] == measured.source["source_ref"]:
        raise ValueError("Model and independent measurement must come from separately identified sources")
    for key in ("pressure_reference", "tm_observable", "stapes_observable"):
        if model.source[key] != measured.source[key]:
            raise ValueError(f"Measured and modeled references differ: {key}")
    lo = max(float(model.frequency_hz[0]), float(measured.frequency_hz[0]))
    hi = min(float(model.frequency_hz[-1]), float(measured.frequency_hz[-1]))
    if band_hz is not None:
        a, b = map(float, band_hz)
        if not np.isfinite([a, b]).all() or not lo <= a < b <= hi:
            raise ValueError("Requested comparison band must be inside both supplied spans")
        lo, hi = a, b
    keep = (measured.frequency_hz >= lo) & (measured.frequency_hz <= hi) & (measured.frequency_hz > 0)
    f = measured.frequency_hz[keep]
    if len(f) < 3:
        raise ValueError("Compare at least three positive measured frequencies within model coverage")
    output = {}
    for quantity, model_h, measured_h in (
        ("tm", model.tm_per_pa, measured.tm_per_pa), ("stapes", model.stapes_per_pa, measured.stapes_per_pa)
    ):
        x = _interpolate_curve(model.frequency_hz, model_h, f)
        y = measured_h[keep]
        threshold = max(abs(x).max(), abs(y).max()) * 1e-9
        valid = (abs(x) > threshold) & (abs(y) > threshold)
        if np.count_nonzero(valid) < 3:
            raise ValueError(f"Too few nonzero {quantity} ratios for meaningful magnitude/phase error")
        ratio = x[valid] / y[valid]
        decibels = 20 * np.log10(abs(ratio))
        phase = np.angle(ratio, deg=True)
        output[quantity] = dict(points=int(np.count_nonzero(valid)),
            near_zero_excluded=int(np.count_nonzero(~valid)), mean_bias_db=float(decibels.mean()),
            rmse_db=float(np.sqrt(np.mean(decibels**2))),
            phase_rmse_deg=float(np.sqrt(np.mean(phase**2))),
            phase_median_absolute_deg=float(np.median(abs(phase))),
            frequency_hz=f[valid].tolist(), magnitude_error_db=decibels.tolist(), phase_error_deg=phase.tolist())
    return dict(comparison_band_hz=[lo, hi], model=model.source, independent_measurement=measured.source,
                result=output, note="Pointwise discrepancies. Scientific acceptance depends on measurement uncertainty and mesh convergence.")


def synthesize(table: Transfer, pressure_pa, sample_rate_hz: float, *, taper_hz: float = 20.0,
               max_unsupported_power: float = DEFAULT_MAX_UNSUPPORTED_POWER):
    """Apply an SI complex transfer with pre/post zero padding and report spectral/time support.

    A band-limited reconstruction can ring. The pre-/post-record power figures
    diagnose support, while the pressure spectrum rejected by the band is a gate.
    Physical validity is outside the scope of this numerical check.
    """
    pressure = np.asarray(pressure_pa, dtype=float)
    fs = float(sample_rate_hz)
    if (pressure.ndim != 1 or not 2 <= len(pressure) <= MAX_FFT_SAMPLES or not np.isfinite(pressure).all()
            or np.max(np.abs(pressure)) > 1e100 or not np.isfinite(fs) or not 0 < fs
            or not np.isfinite(taper_hz) or taper_hz < 0
            or not np.isfinite(max_unsupported_power) or not 0 <= max_unsupported_power <= 1):
        raise ValueError("Invalid pressure, sampling rate, taper or unsupported energy limit")
    n = len(pressure)
    fft_size = next_fast_len(4 * n, real=True)
    f = rfftfreq(fft_size, 1 / fs)
    low, high = float(table.frequency_hz[0]), min(float(table.frequency_hz[-1]), fs / 2)
    if high <= low or np.count_nonzero((f >= low) & (f <= high)) < 3:
        raise ValueError("The transfer must cover at least three bins below Nyquist")
    weights = _band_weights(f, low, high, fs / 2, taper_hz)
    padded = np.zeros(fft_size)
    padded[n:2 * n] = pressure
    spectrum = rfft(padded)
    # Parseval weights double interior positive frequencies for a two-sided fraction.
    power = 2 * np.abs(spectrum)**2
    power[0] *= .5
    if fft_size % 2 == 0:
        power[-1] *= .5
    total = power.sum()
    lost = float(np.clip(1 - np.dot(power, weights**2) / total, 0., 1.)) if total else 0.
    if lost > max_unsupported_power + 1e-12:
        raise ValueError(f"Transfer band/taper excludes {lost:.2%} of pressure spectral energy "
                         f"(limit {max_unsupported_power:.2%}). Extend the supplied band or revise the stimulus.")
    diagnostics = {
        "usable_band_hz": [low, high], "declared_band_hz": [float(table.frequency_hz[0]), float(table.frequency_hz[-1])],
        "frequency_points": len(table.frequency_hz), "largest_frequency_step_hz": float(np.diff(table.frequency_hz).max()),
        "unsupported_pressure_energy_fraction": lost, "unsupported_energy_limit": max_unsupported_power,
        "taper_hz": taper_hz, "fft_size": fft_size, "interpolation": "linear_complex",
    }
    output = []
    for name, curve in [("tm", table.tm_per_pa), ("stapes", table.stapes_per_pa)]:
        y = spectrum * _interpolate_curve(table.frequency_hz, curve, f) * weights
        y[0] = y[0].real
        if fft_size % 2 == 0:
            y[-1] = y[-1].real
        full = irfft(y, fft_size)
        magnitude = float(np.max(np.abs(full)))
        squared = (full / magnitude)**2 if magnitude else full
        norm = squared.sum()
        diagnostics[name + "_pre_record_energy_fraction"] = float(squared[:n].sum() / norm) if norm else 0.
        diagnostics[name + "_post_record_energy_fraction"] = float(squared[2*n:].sum() / norm) if norm else 0.
        output.append(full[n:2*n].copy())
    return output[0], output[1], diagnostics


def transfer_response(table, time_s, pressure_pa, sample_rate_hz, *, source_sha256=None):
    tm, stapes, diagnostics = synthesize(table, pressure_pa, sample_rate_hz)
    evidence = {
        "kind": table.source["kind"], "model_id": table.source["model_id"], "source": table.source,
        "validation_status": "analytic_reference" if table.source["kind"] == "analytic_reference" else "external_unverified",
        "transfer_sha256": source_sha256, "quality": diagnostics,
    }
    return dict(time_s=time_s, pressure_pa=pressure_pa, tm_displacement_m=tm, stapes_velocity_m_s=stapes,
                sample_rate_hz=sample_rate_hz, fem_version=table.source["model_id"], evidence=evidence)


def analytic_fixture():
    """An exact 2 ms shift with chosen gains, solely for reproducible software tests."""
    # The 0.25 Hz grid matches the zero-padded one-second, 10 kHz fixture.
    f = np.arange(20_001.) / 4
    response = np.exp(-2j * np.pi * f * .002)
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(TRANSFER_COLUMNS)
    for hz, value in zip(f, response):
        writer.writerow([hz, *(1e-8 * np.array([value.real, value.imag])),
                         *(1e-5 * np.array([value.real, value.imag]))])
    source = dict(schema="ear-malecns-transfer-v1", kind="analytic_reference", model_id="ANALYTIC_DELAY_2MS",
                  source_ref="ear_malecns.mechanical_transfer.analytic_fixture", method="exact phase delay and fixed gain",
                  phase_convention="exp(+iwt)", pressure_reference="single-point software input",
                  tm_observable="manufactured scalar displacement", stapes_observable="manufactured scalar velocity")
    return stream.getvalue(), source

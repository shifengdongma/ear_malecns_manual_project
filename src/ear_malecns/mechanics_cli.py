"""Prepare and check reusable complex mechanical responses for the local workbench."""
from __future__ import annotations

import argparse
import csv
import io
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

import numpy as np

from .fem_io import write_fem_h5
from .mechanical_bridge import MAX_CSV_BYTES, MAX_SAMPLES, analysis_window, import_transfer
from .mechanical_transfer import analytic_fixture, compare_with_measurement, decode_transfer, transfer_response
from .paths import configure_storage
from .pipeline import calibrate
from .provenance import manifest, sha256, write_json
from .signal_workbench import parameters, source_wave


def pressure_csv(path):
    if path.stat().st_size > MAX_CSV_BYTES:
        raise ValueError("Pressure CSV is too large")
    file = io.StringIO(path.read_text(encoding="utf-8-sig"))
    rows = csv.reader(file)
    if next(rows, None) != ["time_s", "pressure_Pa"]:
        raise ValueError("Pressure CSV needs time_s,pressure_Pa")
    rows = [line for line in rows if line]
    if not 2 <= len(rows) <= MAX_SAMPLES or any(len(r) != 2 for r in rows):
        raise ValueError("Pressure CSV has invalid row size or sample count")
    t, p = np.asarray(rows, dtype=float).T
    if not np.isfinite(t).all() or not np.isfinite(p).all() or not t[1] > t[0]:
        raise ValueError("Pressure data must be finite and times increasing")
    dt = (t[-1] - t[0]) / (len(t)-1)
    if abs(t[0]) > 1e-12 or dt <= 0 or not np.allclose(np.diff(t), dt, rtol=1e-6, atol=1e-12):
        raise ValueError("Pressure CSV must start at zero and use a uniform sample rate")
    return t, p, 1/dt


def load_transfer(curve, source):
    if curve.stat().st_size > MAX_CSV_BYTES or source.stat().st_size > 64 * 1024:
        raise ValueError("Transfer and source metadata exceed their limits")
    return decode_transfer(curve.read_text(encoding="utf-8-sig"), json.loads(source.read_text(encoding="utf-8-sig")))


def _tx(root, name, process):
    if not re.fullmatch("[a-zA-Z0-9_-]{1,50}", name):
        raise ValueError("Output name requires ASCII letters, digits, '_' or '-'")
    parent = root / "fem/hdf5/mechanics"
    parent.mkdir(parents=True, exist_ok=True)
    output = parent / name
    if output.exists():
        raise ValueError("Use a new output name to preserve previous evidence")
    with TemporaryDirectory(prefix=".staged-", dir=parent) as staging:
        folder = Path(staging) / name
        folder.mkdir()
        process(folder)
        files = [p for p in folder.iterdir() if p.is_file()]
        write_json(folder / "manifest.json", manifest(files, source="MECHANICS_EXPORT"))
        folder.rename(output)
    return output


def build_example(root, name):
    """A known fixed shift plus separate training and example evaluation waveforms."""
    def write(folder):
        csv_text, meta = analytic_fixture()
        table = decode_transfer(csv_text, meta)
        curve = folder / "transfer.csv"
        curve.write_text(csv_text, encoding="utf-8", newline="\n")
        write_json(folder / "source.json", meta)
        digest = sha256(curve)
        train = []
        for i, (hz, amplitude) in enumerate([(120,.1),(160,.3),(200,.5),(310,.7),(350,1.),(390,1.5)]):
            t, x = source_wave(parameters(dict(frequency_hz=hz, amplitude_pa=amplitude)))
            response = transfer_response(table, t, x, 10_000., source_sha256=digest)
            path = folder / f"train_{i:02d}.h5"
            write_fem_h5(path, **response, window_s=[.2,.8])
            train.append(path)
        write_json(folder / "calibration.json", calibrate(train, 5.))
        t, x = source_wave(parameters(dict(kind="pulse", ipi_ms=36, rms_match_pa=.5)))
        response = transfer_response(table, t, x, 10_000., source_sha256=digest)
        write_fem_h5(folder / "response.h5", **response, window_s=[.2, .8])
        expected = np.pad(x, (20, 0))[:len(x)]
        summary = dict(evidence="analytic_reference", shift_samples=20, training_count=len(train),
                       evaluation_source="pulse 250 Hz / IPI 36 ms / 0.5 Pa RMS",
                       tm_max_abs_error_m=float(np.max(np.abs(response["tm_displacement_m"]-expected*1e-8))),
                       stapes_max_abs_error_m_s=float(np.max(np.abs(response["stapes_velocity_m_s"]-expected*1e-5))),
                       quality=response["evidence"]["quality"])
        if summary["tm_max_abs_error_m"] > 1e-19 or summary["stapes_max_abs_error_m_s"] > 1e-16:
            raise RuntimeError("Analytic shift verification failed")
        write_json(folder / "check.json", summary)
    return _tx(root, name, write)


def main(argv=None):
    root = configure_storage()
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    example = sub.add_parser("example", help="Generate an analytic delay fixture and separated train/evaluation files")
    example.add_argument("--name", default="analytic_delay")
    synthes = sub.add_parser("synthesize", help="Synthesize an SI HDF5 response to the specified Pa time series")
    for cmd in (synthes,):
        cmd.add_argument("--transfer", type=Path, required=True)
        cmd.add_argument("--source", type=Path, required=True)
        cmd.add_argument("--name", required=True)
    synthes.add_argument("--pressure", type=Path, required=True)
    synthes.add_argument("--window-s", nargs=2, type=float)
    cal = sub.add_parser("calibrate", help="Fit a shared 5 ms envelope scale only from training responses")
    cal.add_argument("--training", type=Path, nargs="+", required=True)
    cal.add_argument("--name", required=True)
    check = sub.add_parser("compare-measurement", help="Audit complex FEM and independent measurement ratios")
    check.add_argument("--transfer", type=Path, required=True)
    check.add_argument("--source", type=Path, required=True)
    check.add_argument("--measured", type=Path, required=True)
    check.add_argument("--measured-source", type=Path, required=True)
    check.add_argument("--band-hz", nargs=2, type=float)
    check.add_argument("--name", required=True)
    register = sub.add_parser("register", help="Freeze a calibrated transfer for use in mechanism studies")
    register.add_argument("--transfer", type=Path, required=True)
    register.add_argument("--source", type=Path, required=True)
    register.add_argument("--calibration", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == "example":
        result = build_example(root, args.name)
    elif args.command == "synthesize":
        table = load_transfer(args.transfer, args.source)
        time, pressure, fs = pressure_csv(args.pressure)
        window = analysis_window(len(time)/fs, args.window_s)
        response = transfer_response(table, time, pressure, fs, source_sha256=sha256(args.transfer))
        def export(folder):
            write_fem_h5(folder / "response.h5", **response, window_s=window)
            write_json(folder / "check.json", dict(evidence=response["evidence"],
                       pressure_file_sha256=sha256(args.pressure), source_file_sha256=sha256(args.source),
                       analysis_window_s=window))
        result = _tx(root, args.name, export)
    elif args.command == "calibrate":
        result = _tx(root, args.name, lambda folder: write_json(folder / "calibration.json", calibrate(args.training, 5.)))
    elif args.command == "compare-measurement":
        model = load_transfer(args.transfer, args.source)
        observed = load_transfer(args.measured, args.measured_source)
        report = compare_with_measurement(model, observed, args.band_hz)
        report["model_csv_sha256"] = sha256(args.transfer)
        report["measurement_csv_sha256"] = sha256(args.measured)
        result = _tx(root, args.name, lambda folder: write_json(folder / "measurement_check.json", report))
    else:
        load_transfer(args.transfer, args.source)
        data = import_transfer(root / "outputs/workbench/imports", args.transfer.read_text(encoding="utf-8-sig"),
                              json.loads(args.source.read_text(encoding="utf-8-sig")),
                              json.loads(args.calibration.read_text(encoding="utf-8-sig")))
        result = json.dumps(data, ensure_ascii=False)
    print(result)
    return 0

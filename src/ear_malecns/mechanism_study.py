"""Paired mechanics, sensory event timing and constrained topology experiments."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from time import perf_counter

import numpy as np
import pandas as pd

from .config import project_config
from .controls import stratified_rewire
from .events import array_digest, as_bins, count_by_channel, event_digest, match_counts, uniform_times
from .fem_io import flat_reference, read_fem_h5, write_fem_h5
from .mechanical_bridge import open_transfer
from .mechanical_transfer import transfer_response
from .paths import configure_storage
from .pipeline import encode_events
from .provenance import code_fingerprints, manifest, sha256, verify_manifest, write_json, write_pointer
from .research import interval, trial_metrics
from .signal_workbench import Engine, mechanical_data, parameters, source_wave

SCHEMA = "ear-malecns-mechanism-study-v1"
WINDOW = (2000, 8000)
DIFFERENCE_METRICS = ("downstream_stimulus_spikes", "input_stimulus_events", "hop1_active_fraction",
                      "hop2_active_fraction")
PRIMARY_METRIC = DIFFERENCE_METRICS[0]
TOPOS = ("original", "stratified")
TIMINGS = ("matched", "uniform")
SOURCE_MODES = ("mechanical", "flat")


def validate_plan(plan):
    if not isinstance(plan, dict) or plan.get("schema") != SCHEMA:
        raise ValueError(f"Study protocol must use schema {SCHEMA}")
    if set(plan) != {"schema", "trial_seeds", "ipi_ms", "reference_ipi_ms", "frequency_hz", "rms_pa",
                     "w0_mv", "sensitivity_w0_mv", "primary_metric", "minimum_changed_edge_fraction"}:
        raise ValueError("Study protocol has missing or unexpected fields")
    seeds, ipis = plan["trial_seeds"], plan["ipi_ms"]
    if (not isinstance(seeds, list) or not 2 <= len(seeds) <= 100 or
            any(type(s) is not int or not 0 <= s < 2**32 for s in seeds) or len(set(seeds)) != len(seeds)):
        raise ValueError("Provide 2–100 distinct 32-bit unsigned seeds")
    if (not isinstance(ipis, list) or not 2 <= len(ipis) <= 6 or
            any(type(x) is not int or not 10 <= x <= 100 for x in ipis) or len(set(ipis)) != len(ipis)
            or plan["reference_ipi_ms"] not in ipis):
        raise ValueError("Provide 2–6 distinct IPIs in 10–100 ms, including the reference")
    gain = plan["w0_mv"]
    scan = plan["sensitivity_w0_mv"]
    if (not isinstance(scan, list) or len(scan) > 4 or
            any(type(x) not in (float, int) or not 0 < x <= 2 for x in [gain, *scan])
            or len(set([gain, *scan])) != len(scan) + 1):
        raise ValueError("Provide unique positive baseline and sensitivity gains <=2 mV")
    if (plan["primary_metric"] != PRIMARY_METRIC or not .01 <= plan["minimum_changed_edge_fraction"] <= 1
            or not 0 < plan["rms_pa"] <= 2):
        raise ValueError("Invalid primary metric, changed-edge criterion or pressure RMS")
    parameters({"frequency_hz": plan["frequency_hz"], "rms_match_pa": plan["rms_pa"]})
    return plan


def _trial_id(seed, ipi, source, timing, topology, gain):
    gain_str = str(float(gain)).replace(".", "p")
    return f"s{seed}_i{ipi}_{source}_{timing}_{topology}_w{gain_str}"


def _rng(seed, purpose, index=0):
    """Domain-separated random streams. A changed step need not change the other controls."""
    return np.random.default_rng(np.random.SeedSequence([seed, purpose, index]))


def _same_events(a, b):
    return np.array_equal(a[0], b[0]) and np.array_equal(a[1], b[1])


def stimulus_responses(engine, plan, out, transfer_id=None):
    transfer, digest = None, None
    if transfer_id is not None:
        if not re.fullmatch("[0-9a-f]{32}", transfer_id):
            raise ValueError("Transfer id must be the 32-hex id of an existing workbench import")
        transfer, cal, digest = open_transfer(engine.directory / "imports", transfer_id)
        src = engine.directory / "imports" / transfer_id
        for file in ("transfer.csv", "source.json"):
            (out / file).write_bytes((src / file).read_bytes())
    else:
        cal = engine.calibrations["demo"]
    response_map, diagnostics = {}, []
    gain = plan["w0_mv"]
    for ipi in plan["ipi_ms"]:
        p = parameters(dict(kind="pulse", mechanical="demo", frequency_hz=plan["frequency_hz"],
                            rms_match_pa=plan["rms_pa"], ipi_ms=ipi, w0_mv=gain))
        t, x = source_wave(p)
        ref = (transfer_response(transfer, t, x, 10_000., source_sha256=digest)
               if transfer is not None else mechanical_data(p))
        ref["window_s"] = [.2, .8]
        tm, v, evidence = flat_reference(x, 10_000., anchor_hz=plan["frequency_hz"], transfer=transfer)
        flat = dict(**{k: ref[k] for k in ["time_s", "pressure_pa", "sample_rate_hz", "window_s"]},
                    tm_displacement_m=tm, stapes_velocity_m_s=v, fem_version=evidence["model_id"], evidence=evidence)
        path_ref = out / "stimuli" / f"ipi_{ipi}_mechanical.h5"
        path_flat = out / "stimuli" / f"ipi_{ipi}_flat.h5"
        if not np.array_equal(ref["pressure_pa"], flat["pressure_pa"]):
            raise RuntimeError("Mechanics contrast changed the source pressure")
        write_fem_h5(path_ref, **ref)
        write_fem_h5(path_flat, **flat)
        response_map[ipi] = dict(mechanical=(ref, path_ref), flat=(flat, path_flat))
        sig = (t >= .2) & (t < .8)
        diagnostics.append(dict(ipi_ms=ipi, pressure_sha256=array_digest(x), rms_pa=float(np.sqrt(np.mean(x[sig]**2))),
                                peak_pa=float(np.abs(x[sig]).max()), digital_peak_pa=float(np.abs(x).max()),
                                mechanical_stapes_rms_m_s=float(np.sqrt(np.mean(ref["stapes_velocity_m_s"][sig]**2))),
                                flat_stapes_rms_m_s=float(np.sqrt(np.mean(v[sig]**2))),
                                evidence=ref["evidence"], flat_evidence=evidence))
    return response_map, cal, diagnostics


def trial_contrasts(rows, plan):
    """Generate per-seed linear contrasts and bootstrap the paired seed differences."""
    index = {(r["seed"], r["ipi_ms"], r["source"], r["timing"], r["topology"], r["w0_mv"]): r
             for r in rows}
    gain, ref = plan["w0_mv"], plan["reference_ipi_ms"]
    specs = []

    def condition(ipi, source="mechanical", timing="raw", topology="original", w0=gain):
        return ipi, source, timing, topology, w0

    for ipi in plan["ipi_ms"]:
        specs.append(("mechanical_vs_flat", ipi, gain, [(1, condition(ipi)), (-1, condition(ipi, source="flat"))]))
        if ipi != ref:
            for timing in ("raw", "matched"):
                specs.append((f"ipi_vs_reference_{timing}", ipi, gain,
                              [(1, condition(ipi, timing=timing)), (-1, condition(ref, timing=timing))]))
        for w0 in [gain, *plan["sensitivity_w0_mv"]] if ipi == ref else [gain]:
            ma = condition(ipi, timing="matched", w0=w0)
            ua = condition(ipi, timing="uniform", w0=w0)
            mb = condition(ipi, timing="matched", topology="stratified", w0=w0)
            ub = condition(ipi, timing="uniform", topology="stratified", w0=w0)
            specs.extend([
                ("timing_original", ipi, w0, [(1, ma), (-1, ua)]),
                ("timing_stratified", ipi, w0, [(1, mb), (-1, ub)]),
                ("topology_matched", ipi, w0, [(1, ma), (-1, mb)]),
                ("timing_topology_interaction", ipi, w0, [(1, ma), (-1, ua), (-1, mb), (1, ub)]),
            ])
    summary, paired = [], []
    for contrast, ipi, w0, conditions in specs:
        effects = {metric: [] for metric in DIFFERENCE_METRICS}
        for seed in plan["trial_seeds"]:
            values = {metric: sum(sign * index[(seed, *c)][metric] for sign, c in conditions)
                      for metric in DIFFERENCE_METRICS}
            paired.append(dict(contrast=contrast, ipi_ms=ipi, w0_mv=w0, seed=seed, **values))
            for metric in DIFFERENCE_METRICS:
                effects[metric].append(values[metric])
        for metric, values in effects.items():
            summary.append(dict(contrast=contrast, ipi_ms=ipi, reference_ipi_ms=ref, w0_mv=w0, metric=metric,
                                primary=(contrast == "timing_topology_interaction" and ipi == ref and
                                         w0 == gain and metric == PRIMARY_METRIC), **interval(values)))
    return summary, paired


def read_latest_study(root):
    study_root = (root / "outputs/mechanism-study").resolve()
    pointer = json.loads((study_root / "latest.json").read_text(encoding="utf-8"))
    folder = study_directory(root,pointer["run_id"])
    if sha256(folder / "manifest.json") != pointer["manifest_sha256"]:
        raise ValueError("Study pointer or completion manifest is inconsistent")
    return folder


def study_directory(root,name):
    study_root = (root / "outputs/mechanism-study").resolve()
    if not isinstance(name, str) or not re.fullmatch(r"mechanism_\d{8}T\d{6}_\d{6}Z", name):
        raise ValueError("Invalid mechanism-study pointer")
    folder = study_root / name
    if folder.resolve().parent != study_root:
        raise ValueError("Study directory is outside the configured output root")
    meta = verify_manifest(folder)
    if meta["source"] != "MALECNS_MECHANISM_STUDY":
        raise ValueError("Not a completed mechanism-study run")
    return folder


def _relative_file(folder, revision, name):
    if not isinstance(name, str) or name not in revision:
        raise ValueError("Requested trial file is not listed in the study")
    path = (folder / name).resolve()
    if not path.is_relative_to(folder.resolve()) or not path.is_file() or sha256(path) != revision[name]:
        raise ValueError(f"Study artifact checksum mismatch: {name}")
    return path


def read_replay(folder, trial_id, engine):
    """Load one checksum-verified trial and all of the exact inputs that generated it."""
    meta = verify_manifest(folder)
    if meta["graph_manifest_sha256"] != sha256(engine.snapshot / "manifest.json"):
        raise ValueError("Study was run on a different MaleCNS snapshot")
    data = json.loads((folder / "results.json").read_text(encoding="utf-8"))
    trial = next((row for row in data["trials"] if row["trial_id"] == trial_id), None)
    if trial is None or trial["timing"] == "zero":
        raise ValueError("Select a completed nonzero stimulus trial")
    artifacts = json.loads((folder / "artifacts.json").read_text(encoding="utf-8"))
    read = lambda name: _relative_file(folder, artifacts, name)
    path = read(trial["input_file"])
    with np.load(path, allow_pickle=False) as raw:
        events = raw["channels"], raw["times_s"]
        if raw["body_ids"].tolist() != engine.seed_ids or event_digest(*events) != trial["input_sha256"]:
            raise ValueError("Frozen trial event signature differs from its record")
    expected = pd.read_parquet(read(trial["spikes_file"]))
    edges = engine.edges if trial["topology"] == "original" else pd.read_parquet(read(trial["edge_file"]))
    response = read_fem_h5(read(trial["mechanical_file"]), max_samples=100_000)
    if array_digest(response["pressure_pa"]) != trial["pressure_sha256"]:
        raise ValueError("Study pressure hash differs from the trial")
    cal = json.loads((folder / "calibration.json").read_text(encoding="utf-8"))
    cfg = json.loads((folder / "model_config.json").read_text(encoding="utf-8"))
    cfg["project"]["seed"] = trial["seed"]
    cfg["snn"]["w0_mv"] = trial["w0_mv"]
    return dict(trial=trial, run_id=folder.name, plan=data['plan'],events=events, expected_spikes=expected,
                edges=edges, response=response, calibration=cal, cfg=cfg, graph_hash=trial["graph_sha256"])


def verify_study(folder, *, full=True):
    meta = verify_manifest(folder)
    if meta["source"] != "MALECNS_MECHANISM_STUDY":
        raise ValueError("Not a completed mechanism-study run")
    data = json.loads((folder / "results.json").read_text(encoding="utf-8"))
    revision = json.loads((folder / "artifacts.json").read_text(encoding="utf-8"))
    rows = data["trials"]
    if (len(rows) != data["trial_count"] or len(revision) != data["artifact_count"]
            or len(set(r["trial_id"] for r in rows)) != len(rows)
            or not all(data["validation"].values())):
        raise ValueError("Study accounting or validation record does not match the frozen results")
    if full:
        files = {name: _relative_file(folder, revision, name) for name in revision}
        shape = (data["graph"]["input_cells"], 10_000, .0001)
        event_audit, pressure, contexts, topology_pairs = {}, {}, {}, {}
        for row in rows:
            key = row["input_file"]
            if key not in event_audit:
                with np.load(files[key], allow_pickle=False) as f:
                    events = f["channels"], f["times_s"]
                channels, bins = as_bins(events, *shape)
                outside = (bins < WINDOW[0]) | (bins >= WINDOW[1])
                event_audit[key] = (event_digest(*events), count_by_channel(events, shape, WINDOW),
                                    event_digest(channels[outside], bins[outside] * shape[2]))
            sign, per_channel, outside_digest = event_audit[key]
            if sign != row["input_sha256"] or per_channel.sum() != row["input_stimulus_events"]:
                raise ValueError("Stored sensory event count or digest differs from the trial ledger")
            if row["timing"] in TIMINGS:
                check = (per_channel.tolist(), outside_digest)
                if contexts.setdefault(row["seed"], check) != check:
                    raise ValueError("Matched and uniform conditions must share counts and baseline events")
            group = (row["seed"], row["ipi_ms"], row["source"], row["timing"])
            if topology_pairs.setdefault(group, sign) != sign:
                raise ValueError("Topology/gain comparisons used different input events")
            wave = row["mechanical_file"]
            if wave not in pressure:
                pressure[wave] = array_digest(read_fem_h5(files[wave], max_samples=100_000)["pressure_pa"])
            if pressure[wave] != row["pressure_sha256"]:
                raise ValueError("Source pressure digest differs from the trial")
            if row["edge_file"] is not None and revision[row["edge_file"]] != row["graph_sha256"]:
                raise ValueError("Frozen control graph digest differs from the trial")
            spikes = pd.read_parquet(files[row["spikes_file"]], columns=["time_ms"])
            if len(spikes) != row["network_spikes"] or (row["timing"] == "zero" and len(spikes)):
                raise ValueError("Stored spikes differ from the trial ledger")
        recomputed, _ = trial_contrasts(rows, data["plan"])
        if recomputed != data["contrasts"]:
            raise ValueError("Paired contrast summaries do not reproduce from the trial ledger")
    return {"run_id": folder.name, "trials": len(rows), "frozen_files": len(revision),
            "all_artifacts_checked": full}


def run_study(root, plan, *, transfer_id=None, publish=True, progress=print):
    plan = validate_plan(plan)
    started_at = perf_counter()
    executed_code = code_fingerprints()
    engine = Engine(root, load_assets=False)
    cfg = engine.cfg
    if (cfg["snn"]["dt_ms"] != .1 or cfg["snn"]["simulation_ms"] != 1000
            or (cfg["fixed_input"]["onset_s"], cfg["fixed_input"]["offset_s"]) != (.2, .8)):
        raise ValueError("Study uses 1,000 ms records with 0.1 ms bins and a 200–800 ms analysis window")
    stamp = datetime.now(timezone.utc).strftime("mechanism_%Y%m%dT%H%M%S_%fZ")
    out = root / "outputs/mechanism-study" / stamp
    out.mkdir(parents=True, exist_ok=False)
    write_json(out / "protocol.json", plan)
    write_json(out / "model_config.json", cfg)
    responses, cal, diagnostics = stimulus_responses(engine, plan, out, transfer_id)
    write_json(out / "calibration.json", cal)
    write_json(out / "source_diagnostics.json", {"responses": diagnostics})
    phases = (len(plan["ipi_ms"]) * 6 + len(plan["sensitivity_w0_mv"]) * 4 + 2)
    ref_ipi = plan["reference_ipi_ms"]
    gain = plan["w0_mv"]
    shape = (len(engine.seed_ids), 10_000, .0001)
    rows, controls = [], []
    parent_graph = sha256(engine.snapshot / "manifest.json")
    original_sha = sha256(engine.snapshot / "edges.parquet")
    body_ids = np.asarray(engine.seed_ids, dtype=np.int64)
    for seed in plan["trial_seeds"]:
        start = len(rows)
        cfg["project"]["seed"] = seed
        cfg["snn"]["w0_mv"] = gain
        topo_seed = int(_rng(seed, 514).integers(0, 2**32, dtype=np.uint32))
        rewire, quality = stratified_rewire(engine.edges, engine.nodes, topo_seed,
                                           uncertain_sign=cfg["snn"]["uncertain_sign"])
        if (1 - quality["original_endpoint_overlap"]) < plan["minimum_changed_edge_fraction"]:
            raise ValueError("Restricted rewiring did not meet the declared minimum edge-change fraction")
        rewire_path = out / "controls" / f"seed_{seed}.parquet"
        rewire_path.parent.mkdir(exist_ok=True)
        rewire.to_parquet(rewire_path, index=False)
        rewired_sha = sha256(rewire_path)
        controls.append(dict(seed=seed, topology_seed=topo_seed, graph_sha256=rewired_sha, **quality))
        raw = {}
        features = {}
        paths = {}
        context = {}
        for ipi, branch in responses.items():
            for source, (response, p) in branch.items():
                c, t, z, rate = encode_events(response, cfg, cal, shape[0])
                raw[ipi, source] = (c, t)
                paths[ipi, source] = p
                ix = slice(*WINDOW)
                features[ipi, source] = dict(mean_feature=float(z[ix].mean()), mean_encoder_hz=float(rate[ix].mean()),
                    clipped_high_fraction=float(np.mean(z[ix] == 1)), clipped_low_fraction=float(np.mean(z[ix] == 0)))
                context[ipi, source] = dict(pressure_sha256=array_digest(response["pressure_pa"]),
                                            mechanical_kind=response["evidence"]["kind"])
        matched, target_counts = match_counts({ipi: raw[ipi, "mechanical"] for ipi in responses}, ref_ipi,
                                               shape, WINDOW, _rng(seed, 209))
        if not target_counts.sum():
            raise ValueError("No common stimulus-window events survived count matching")
        timed_null = {ipi: uniform_times(matched[ipi], shape, WINDOW, _rng(seed, 962, ipi)) for ipi in responses}

        def run_one(ipi, source, timing, topology, w0, events):
            key = _trial_id(seed, ipi, source, timing, topology, w0)
            event_file = out / "events" / f"s{seed}_i{ipi}_{source}_{timing}.npz"
            event_file.parent.mkdir(exist_ok=True)
            if not event_file.exists():
                np.savez_compressed(event_file, body_ids=body_ids, channels=events[0], times_s=events[1],
                                    dt_ms=.1, duration_ms=1000, window_bins=WINDOW)
            sim_path = out / "spikes" / f"{key}.parquet"
            sim_path.parent.mkdir(exist_ok=True)
            cfg["snn"]["w0_mv"] = w0
            network = engine.edges if topology == "original" else rewire
            spikes = engine.simulate(network, *events, cfg, record_voltage=False, record_arrivals=False)[0]
            if timing == "zero" and len(spikes):
                raise RuntimeError("Zero-input check failed")
            spikes.to_parquet(sim_path, index=False)
            result = dict(trial_id=key, seed=seed, ipi_ms=ipi, source=source, timing=timing,
                         topology=topology,topology_seed=topo_seed,w0_mv=w0, **context[ipi, source],
                         input_sha256=event_digest(*events), graph_sha256=original_sha if topology == "original" else rewired_sha,
                         input_file=event_file.relative_to(out).as_posix(), spikes_file=sim_path.relative_to(out).as_posix(),
                         edge_file=None if topology == "original" else rewire_path.relative_to(out).as_posix(),
                         mechanical_file=paths[ipi, source].relative_to(out).as_posix(),
                         **features[ipi, source], **trial_metrics(engine, spikes, *events))
            rows.append(result)

        for ipi in responses:
            for source in SOURCE_MODES:
                run_one(ipi, source, "raw", "original", gain, raw[ipi, source])
            for timing, events in (("matched", matched[ipi]), ("uniform", timed_null[ipi])):
                if not np.array_equal(count_by_channel(events, shape, WINDOW), target_counts):
                    raise RuntimeError("Stimulus window event counts were not matched by channel")
                for w0 in [gain, *plan["sensitivity_w0_mv"]] if ipi == ref_ipi else [gain]:
                    for topology in TOPOS:
                        run_one(ipi, "mechanical", timing, topology, w0, events)
        zero = np.empty(0, dtype=np.int64), np.empty(0)
        for topology in TOPOS:
            run_one(ref_ipi, "mechanical", "zero", topology, gain, zero)
        comparisons = {}
        for result in rows[start:]:
            key = (result["ipi_ms"], result["source"], result["timing"])
            previous = comparisons.setdefault(key, result["input_sha256"])
            if result["input_sha256"] != previous:
                raise RuntimeError("Paired network/gain conditions did not share the same events")
        if any(not _same_events(
            (matched[ipi][0][m], matched[ipi][1][m]), (timed_null[ipi][0][n], timed_null[ipi][1][n]))
            for ipi in responses for m, n in [
                ((matched[ipi][1] < .2) | (matched[ipi][1] >= .8),
                 (timed_null[ipi][1] < .2) | (timed_null[ipi][1] >= .8))
            ]
        ):
            raise RuntimeError("Time null changed outside-window events")
        pd.DataFrame(rows).to_csv(out / "trials.csv", index=False)
        progress(f"{len(rows)}/{len(plan['trial_seeds']) * phases} simulations | seed {seed} | "
                 f"{int(target_counts.sum())} matched sensory events | {quality['changed_edges']} rewired edges")
    if len(rows) != len(plan["trial_seeds"]) * phases:
        raise RuntimeError("Unexpected number of completed model trials")
    summary, paired = trial_contrasts(rows, plan)
    pd.DataFrame(summary).to_csv(out / "paired_effects.csv", index=False)
    pd.DataFrame(paired).to_csv(out / "paired_seed_differences.csv", index=False)
    write_json(out / "control_quality.json", {"controls": controls})
    file_hashes = {p.relative_to(out).as_posix(): sha256(p) for folder in ("stimuli", "events", "spikes", "controls")
                   for p in sorted((out / folder).iterdir()) if p.is_file()}
    write_json(out / "artifacts.json", file_hashes)
    result = dict(schema=SCHEMA, run_id=stamp, created_utc=datetime.now(timezone.utc).isoformat(),
                  plan=plan, trials=rows, contrasts=summary, paired=paired, controls=controls,
                  diagnostics=diagnostics, graph=dict(dataset=engine.graph_meta["dataset"], cells=len(engine.ids),
                      edges=len(engine.edges), input_cells=len(engine.seed_ids), manifest_sha256=parent_graph,
                      discovery_distance_disagreements=sum(engine.shortest_original_hops.get(int(row.bodyId)) != row.hop
                                                          for row in engine.nodes.itertuples()),
                      hop_label_definition="Discovery round with a cap per hop, before induced edges were restored"),
                  evidence=diagnostics[0]["evidence"], calibration=cal, trial_count=len(rows),
                  artifact_count=len(file_hashes), compute_seconds=round(perf_counter()-started_at,2),
                  validation=dict(channel_counts_matched=True, outside_events_shared=True, pressure_paired=True,
                     identical_events_within_network_pairs=True, topology_invariants=True, zero_input_stable=True))
    write_json(out / "results.json", result)
    from .view_templates import study_html
    (out / "index.html").write_text(study_html(result), encoding="utf-8")
    if executed_code != code_fingerprints():
        raise RuntimeError("Source checkout changed during execution. Rerun before publishing these results.")
    write_json(out / "manifest.json", manifest([p for p in out.iterdir() if p.is_file()],
               source="MALECNS_MECHANISM_STUDY", graph_manifest_sha256=parent_graph,
               code_sha256=executed_code, model_config_sha256=sha256(engine.config_path),
               analysis_scope="Paired computational trials on one reconstructed connectome, exploratory uncertainty only"))
    verify_study(out)
    if publish:
        write_pointer(out.parent / "latest.json", {"run_id": stamp, "manifest_sha256": sha256(out / "manifest.json")})
    return out


def main(argv=None):
    root = configure_storage()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--protocol", type=Path, default=project_config(root, "mechanism_study.json"))
    parser.add_argument("--transfer-id", help="Optional frequency transfer already imported into the local workbench")
    parser.add_argument("--no-publish", action="store_true", help="Leave the latest report pointer untouched")
    parser.add_argument("--verify", type=Path, help="Verify frozen report and trial files without re-simulation")
    args = parser.parse_args(argv)
    if args.verify:
        print(json.dumps(verify_study(args.verify), ensure_ascii=False))
    else:
        protocol = json.loads(args.protocol.read_text(encoding="utf-8"))
        print(run_study(root, protocol, transfer_id=args.transfer_id, publish=not args.no_publish,
                        progress=lambda msg: print(msg, flush=True)), flush=True)
    return 0

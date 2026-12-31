"""Compare stapes velocity magnitude with the Koch et al. 2022 reference at point frequencies.

Table 2, lower panel (SFV), DOI 10.1038/s41598-022-21245-w. Uses 125-4000 Hz
of that table. The reported tolerance interval is distinct from a confidence
interval for the population mean. Magnitude agreement cannot validate phase.
"""
from _bootstrap import ROOT
import argparse
from datetime import datetime, timezone
from pathlib import Path
import numpy as np
import pandas as pd
from scipy.signal import freqz

from ear_malecns.config import project_config
from ear_malecns.fem_io import demo_filter
from ear_malecns.provenance import manifest, sha256, write_json


def engineering_gain(frequencies, fs=10_000.):
    """Damped demo transfer with the same centered numerical derivative as the workbench."""
    if (not np.isfinite(frequencies).all() or (frequencies <= 0).any() or (frequencies >= fs / 2).any()):
        raise ValueError("Choose positive frequencies below demo Nyquist")
    _, h = freqz(*demo_filter(fs), worN=frequencies, fs=fs)
    return abs(h) * 1e-8 * fs * abs(np.sin(2*np.pi*frequencies/fs))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--transfer", type=Path)
    p.add_argument("--source", type=Path)
    args = p.parse_args()
    if bool(args.transfer) != bool(args.source):
        p.error("Supply both a transfer CSV and source JSON, or neither for the engineering demo")
    ref_path = project_config(ROOT,"metf_amplitude_reference.csv")
    ref = pd.read_csv(ref_path)
    freq = ref.frequency_hz.to_numpy(dtype=float)
    if args.transfer:
        from ear_malecns.mechanical_transfer import transfer_at
        from ear_malecns.mechanics_cli import load_transfer
        table = load_transfer(args.transfer,args.source)
        if table.source["kind"] != "external_fem":
            raise ValueError("External screening requires a declared FEM model and matched measurement convention")
        if (table.source["pressure_reference"] != "probe_near_tympanic_membrane" or
                table.source["stapes_observable"] != "stapes_footplate_center_normal_velocity"):
            raise ValueError("Match the near-drum pressure and projected footplate-center velocity reference first")
        keep = (freq >= table.frequency_hz[0]) & (freq <= table.frequency_hz[-1])
        freq, ref = freq[keep], ref.loc[keep].copy()
        if not len(freq):
            raise ValueError("Model frequency span does not cover any reference sample")
        gain = np.array([abs(transfer_at(table,f)[1]) for f in freq])
        kind = table.source
        source_hash = sha256(args.transfer)
        title = "External FEM magnitude screening"
    else:
        gain = engineering_gain(freq)
        kind = dict(kind="demo_transfer",model_id="SYNTHETIC_REFERENCE_TRANSFER_NOT_OPENEAR_FEM")
        source_hash = None
        title = "Engineering demo compared with stapes magnitude reference"
    if not np.isfinite(gain).all() or (gain <= 0).any():
        raise ValueError("Amplitude screening needs nonzero finite stapes gains")
    ref["model_m_s_per_pa"] = gain
    ref["model_db_ref_1um_s_per_pa"] = 20*np.log10(gain/1e-6)
    ref["model_minus_reference_mean_db"] = ref.model_db_ref_1um_s_per_pa - ref.mean_db_ref_1um_s_per_pa
    ref["within_published_tolerance"] = ((ref.model_db_ref_1um_s_per_pa>=ref.tolerance_low_db) &
                                           (ref.model_db_ref_1um_s_per_pa<=ref.tolerance_high_db))
    out=ROOT/"outputs/physical-validation"/datetime.now(timezone.utc).strftime("metf_%Y%m%dT%H%M%S_%fZ")
    out.mkdir(parents=True,exist_ok=False)
    ref.to_csv(out/"stapes_magnitude_comparison.csv", index=False)
    import matplotlib.pyplot as plt
    plt.rcParams.update({"font.family":"DejaVu Sans","font.size":10})
    fig,ax=plt.subplots(figsize=(8.2,4.6))
    ax.fill_between(freq, ref.tolerance_low_db, ref.tolerance_high_db, color="#d7e8eb",
                    label="Published 95% population tolerance interval")
    ax.plot(freq,ref.mean_db_ref_1um_s_per_pa,color="#24445d",marker="o",label="Published reference mean")
    ax.plot(freq,ref.model_db_ref_1um_s_per_pa,color="#92631e",marker="s",lw=1.7,label="Model at reference frequencies")
    ax.set_xscale("log");ax.set_xticks(freq,[str(int(f)) for f in freq]);ax.minorticks_off()
    ax.set_xlabel("Frequency (Hz)");ax.set_ylabel("Magnitude (dB re 1 um/s/Pa)")
    ax.set_title(title,loc="left",fontweight="bold");ax.grid(axis="y",alpha=.25)
    ax.legend(fontsize=8,loc="lower left",frameon=False,ncol=1)
    fig.text(.12,.02,"Koch et al. (2022), Table 2 (SFV). Screening only. Phase and TM response were not tested.",fontsize=8)
    fig.tight_layout(rect=(0,.07,1,1));fig.savefig(out/"stapes_magnitude.png",dpi=180)
    fig.savefig(out/"stapes_magnitude.svg");plt.close(fig)
    write_json(out/"summary.json",dict(reference_doi="10.1038/s41598-022-21245-w",reference_table="2, lower panel (SFV)",
        reference_csv_sha256=sha256(ref_path),curve_source=kind,transfer_sha256=source_hash,frequencies_hz=freq.tolist(),
        within_interval=int(ref.within_published_tolerance.sum()),total_points=len(ref),
        limitations=["Magnitude only, exact listed points; tolerance intervals are not the CI of a mean.",
                     "Reference concerns pressure near the drum and single-point stapes footplate motion.",
                     "Agreement does not verify model geometry, phase, mesh convergence or sensation."]))
    write_json(out/"manifest.json",manifest(list(out.iterdir()),source="PUBLISHED_METF_MAGNITUDE_SCREEN"))
    print(out,flush=True)


if __name__ == "__main__":
    main()

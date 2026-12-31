from dataclasses import replace
import io
from pathlib import Path
import csv

import h5py
import numpy as np
import pytest

from ear_malecns.fem_io import feature_input, flat_reference, read_fem_h5, write_fem_h5
from ear_malecns.mechanical_bridge import (analysis_window, import_time_series, import_transfer,
                                          open_transfer, open_time_series, validate_calibration)
from ear_malecns.mechanical_transfer import compare_with_measurement, decode_transfer, synthesize, TRANSFER_COLUMNS
from ear_malecns.pipeline import calibrate
from ear_malecns.signal_workbench import mechanical_data, parameters


def transmission(freqs, *, phase="exp(+iwt)", delay=.002, scale=1.):
    source = dict(schema="ear-malecns-transfer-v1", kind="analytic_reference", model_id="fixture",
                  source_ref="unit tests", method="manufactured delay", phase_convention=phase,
                  pressure_reference="input Pa", tm_observable="TM center normal", stapes_observable="footplate normal")
    text = io.StringIO()
    writer = csv.writer(text)
    writer.writerow(TRANSFER_COLUMNS)
    for f in freqs:
        h = scale * np.exp((-1 if phase == "exp(+iwt)" else 1)*2j*np.pi*f*delay)
        writer.writerow([f, h.real*1e-8, h.imag*1e-8, h.real*1e-5, h.imag*1e-5])
    return text.getvalue(), source


@pytest.mark.parametrize("phase", ["exp(+iwt)", "exp(-iwt)"])
def test_known_delay_and_gain_in_both_phasor_conventions(phase):
    fs = 10_000
    table = decode_transfer(*transmission(np.arange(20_001)/4, phase=phase))
    x = np.zeros(fs)
    x[3000:3017] = np.sin(np.arange(17))
    u, v, report = synthesize(table,x,fs)
    target = np.pad(x,(20,0))[:len(x)]
    np.testing.assert_allclose(u, target*1e-8, rtol=1e-10, atol=1e-22)
    np.testing.assert_allclose(v, target*1e-5, rtol=1e-10, atol=1e-19)
    assert report["unsupported_pressure_energy_fraction"] < 1e-12
    assert report["stapes_pre_record_energy_fraction"] < 1e-22


def test_truncated_band_never_synthesizes_broadband_inputs_silently():
    t = np.arange(10000)/10000
    input_wave = np.sin(2*np.pi*1250*t)
    table = decode_transfer(*transmission([100, 200, 300, 400, 500]))
    with pytest.raises(ValueError, match="spectral energy"):
        synthesize(table,input_wave,10000)
    zero, _, quality = synthesize(table,np.zeros_like(t),10000)
    assert not zero.any() and quality["unsupported_pressure_energy_fraction"] == 0


@pytest.mark.parametrize("freqs", [[0, 100, 100], [-1, 50, 100], [10, 20]])
def test_rejects_invalid_transfer_grids(freqs):
    with pytest.raises(ValueError):
        decode_transfer(*transmission(freqs))


def test_rejects_undeclared_phasor_convention_and_irreal_dc():
    text, source = transmission([0, 100, 200])
    with pytest.raises(ValueError, match="phase_convention"):
        decode_transfer(text,{**source,"phase_convention":"degrees"})
    lines = text.splitlines()
    lines[1] = "0,1e-8,1e-9,1e-5,0"
    with pytest.raises(ValueError, match="DC transfer"):
        decode_transfer("\n".join(lines),source)


def test_measured_comparison_recovers_gain_discrepancy_and_rejects_reference_mismatch():
    csv1, src = transmission([100,200,300,400],scale=2.)
    csv2, _ = transmission([100,200,300,400])
    p = decode_transfer(csv1,{**src,"kind":"external_fem"})
    m = decode_transfer(csv2,{**src,"kind":"measured_transfer","model_id":"study2","source_ref":"independent"})
    summary = compare_with_measurement(p,m)
    assert summary["result"]["stapes"]["rmse_db"] == pytest.approx(20*np.log10(2))
    assert summary["result"]["tm"]["phase_rmse_deg"] == pytest.approx(0, abs=1e-12)
    with pytest.raises(ValueError, match="stapes_observable"):
        compare_with_measurement(p,replace(m,source={**m.source,"stapes_observable":"different projection"}))


def test_new_frequency_import_requires_model_unit_and_training_file_hashes(tmp_path):
    text, source = transmission([0,100,200,300,5000])
    calibration = dict(q_low=-24., q_high=-11., envelope_tau_ms=5.)
    with pytest.raises(ValueError, match="training file hashes"):
        import_transfer(tmp_path, text, source, calibration)
    assert list(tmp_path.iterdir()) == []
    calibration.update(input_unit="m/s", model_id="fixture", training_sources={"train.h5": "a"*64})
    response = import_transfer(tmp_path, text, source, calibration)
    table, check, digest = open_transfer(tmp_path,response["fem_id"])
    assert table.source["kind"] == "analytic_reference" and check["evidence_status"] == "training_declared"
    assert len(digest) == 64
    (tmp_path/response["fem_id"]/"transfer.csv").write_text("bad",encoding="utf-8")
    with pytest.raises(ValueError,match="checksum"):
        open_transfer(tmp_path,response["fem_id"])


def test_legacy_time_series_is_visible_and_invalid_hdf5_never_publishes(tmp_path):
    file=tmp_path/"external.h5"
    data=mechanical_data(parameters({}))
    write_fem_h5(file,**{**data,"window_s":[.1,.6]})
    cal = dict(q_low=-24., q_high=-11., envelope_tau_ms=5.)
    parent=tmp_path/"imports"
    with pytest.raises(OSError):
        import_time_series(parent,b"invalid",cal)
    assert list(parent.iterdir())==[]
    result=import_time_series(parent,file.read_bytes(),cal)
    assert result["calibration_status"] == "legacy_quantiles_unverified"
    assert result["analysis_window_s"] == (.1,.6)
    d, reopened_cal=open_time_series(parent,result["fem_id"])
    assert d["window_s"] == [.1,.6] and reopened_cal["evidence_status"] == "legacy_quantiles_unverified"
    fitted=calibrate([file],5.)
    with pytest.raises(ValueError, match="training sources"):
        import_time_series(parent,file.read_bytes(),fitted)
    assert len(list(parent.iterdir())) == 1


def test_read_hdf5_rejects_external_links_and_oversize(tmp_path):
    path=tmp_path/"wave.h5"
    write_fem_h5(path,**mechanical_data(parameters({})))
    with pytest.raises(ValueError, match="at most"):
        read_fem_h5(path,max_samples=1000)
    with h5py.File(path,"a") as file:
        del file["fem/stapes_velocity_m_s"]
        file["fem/stapes_velocity_m_s"]=h5py.ExternalLink("unknown.h5","/foo")
    with pytest.raises(ValueError,match="local"):
        read_fem_h5(path)


def test_direct_features_preserve_pressure_without_pretend_velocity_and_flat_anchors_demo():
    direct=mechanical_data(parameters({"mechanical":"direct"}))
    assert not direct["stapes_velocity_m_s"].any()
    signal, quantity, unit=feature_input(direct)
    assert np.array_equal(signal,direct["pressure_pa"]) and (quantity,unit)==("pressure","Pa")
    demo=mechanical_data(parameters({}))
    u,v,kind=flat_reference(demo["pressure_pa"],10000.)
    assert np.sqrt(np.mean(v[4000:6000]**2)) == pytest.approx(
        np.sqrt(np.mean(demo["stapes_velocity_m_s"][4000:6000]**2)),rel=1e-7)
    assert kind["kind"]=="flat_reference"
    with pytest.raises(ValueError,match="unit"):
        validate_calibration(dict(q_low=-2.,q_high=1.,envelope_tau_ms=5.,input_unit="Pa"),unit="m/s")


def test_analysis_window_must_fit_record_and_time_step():
    with pytest.raises(ValueError,match="simulation grid"):
        analysis_window(1.000034)
    with pytest.raises(ValueError,match="window"):
        analysis_window(1.,[.7,1.2])
    assert analysis_window(1.,[.1,.9])==(.1,.9)

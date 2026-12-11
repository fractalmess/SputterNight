"""
Tests for light_source_test.py, using a FakeSpec (same pattern as
test_scheduler.py) and the monochromator's own simulate=True mode --
no hardware required.

Run with:  uv run pytest
"""
import csv
import os
import queue

import numpy as np
import pytest

from light_source_test import LightSourceTestThread, sweep_wavelengths
from monochromator import MonochromatorCS130B


class FakeSpec:
    def __init__(self, n_pixels=50):
        self.n_pixels = n_pixels

    def wavelengths(self):
        return np.linspace(400, 750, self.n_pixels)

    def spectrum(self, correct_dark_counts=False):
        return self.wavelengths(), np.random.rand(self.n_pixels) * 1000.0


@pytest.fixture
def fake_spec():
    return FakeSpec()


@pytest.fixture
def sim_mono():
    return MonochromatorCS130B(simulate=True, settle_time_s=0.01)


def base_config(folder, **overrides):
    cfg = {
        "start_wavelength_nm": 400.0,
        "stop_wavelength_nm": 750.0,
        "n_steps": 10,
        "grating": 1,
        "settle_time_s": 0.01,
        "n_avg": 1,
        "folder": folder,
        "run_name": "run",
    }
    cfg.update(overrides)
    return cfg


def test_sweep_wavelengths_is_evenly_spaced_and_inclusive():
    wl = sweep_wavelengths(400, 750, 10)
    assert len(wl) == 10
    assert wl[0] == 400
    assert wl[-1] == 750
    diffs = np.diff(wl)
    assert np.allclose(diffs, diffs[0])


def test_sweep_wavelengths_rejects_too_few_steps():
    with pytest.raises(ValueError):
        sweep_wavelengths(400, 750, 1)


def test_default_config_runs_ten_steps(fake_spec, sim_mono, tmp_path):
    cfg = base_config(str(tmp_path))
    log_q = queue.Queue()
    thread = LightSourceTestThread(sim_mono, fake_spec, cfg, log_q)
    thread.start()
    thread.join(timeout=30)

    assert not thread.is_alive()
    run_dirs = os.listdir(tmp_path)
    assert len(run_dirs) == 1
    run_folder = tmp_path / run_dirs[0]
    spectrum_files = [f for f in os.listdir(run_folder) if f.startswith("step_")]
    assert len(spectrum_files) == 10
    assert (run_folder / "summary.csv").exists()


def test_summary_csv_has_one_row_per_step_with_correct_header(fake_spec, sim_mono, tmp_path):
    cfg = base_config(str(tmp_path), n_steps=5)
    log_q = queue.Queue()
    thread = LightSourceTestThread(sim_mono, fake_spec, cfg, log_q)
    thread.start()
    thread.join(timeout=30)

    run_folder = tmp_path / os.listdir(tmp_path)[0]
    with open(run_folder / "summary.csv", newline="") as f:
        reader = csv.reader(f)
        header = next(reader)
        rows = list(reader)
    assert header == [
        "step", "target_wavelength_nm", "monochromator_wavelength_nm",
        "measured_peak_wavelength_nm", "peak_intensity", "mean_intensity",
        "fwhm_nm", "timestamp", "spectrum_file",
    ]
    assert len(rows) == 5


def test_target_wavelengths_match_sweep(fake_spec, sim_mono, tmp_path):
    cfg = base_config(str(tmp_path), start_wavelength_nm=500, stop_wavelength_nm=600, n_steps=3)
    log_q = queue.Queue()
    thread = LightSourceTestThread(sim_mono, fake_spec, cfg, log_q)
    thread.start()
    thread.join(timeout=30)

    run_folder = tmp_path / os.listdir(tmp_path)[0]
    with open(run_folder / "summary.csv", newline="") as f:
        reader = csv.reader(f)
        next(reader)
        rows = list(reader)
    targets = [float(r[1]) for r in rows]
    assert targets == pytest.approx([500.0, 550.0, 600.0])


def test_queue_messages_report_each_step(fake_spec, sim_mono, tmp_path):
    cfg = base_config(str(tmp_path), n_steps=4)
    log_q = queue.Queue()
    thread = LightSourceTestThread(sim_mono, fake_spec, cfg, log_q)
    thread.start()
    thread.join(timeout=30)

    kinds = []
    while not log_q.empty():
        kinds.append(log_q.get_nowait()[0])
    assert kinds.count("step_start") == 4
    assert kinds.count("step_done") == 4
    assert kinds[-1] == "done"


def test_stop_partway_through_ends_early(fake_spec, tmp_path):
    mono = MonochromatorCS130B(simulate=True, settle_time_s=0.2)
    cfg = base_config(str(tmp_path), n_steps=10, settle_time_s=0.2)
    log_q = queue.Queue()
    thread = LightSourceTestThread(mono, fake_spec, cfg, log_q)
    thread.start()
    thread.stop()
    thread.join(timeout=30)

    run_folder = tmp_path / os.listdir(tmp_path)[0]
    spectrum_files = [f for f in os.listdir(run_folder) if f.startswith("step_")]
    assert len(spectrum_files) < 10


def test_invalid_config_reports_error_not_crash(fake_spec, sim_mono, tmp_path):
    cfg = base_config(str(tmp_path), n_steps=1)  # invalid: need >= 2
    log_q = queue.Queue()
    thread = LightSourceTestThread(sim_mono, fake_spec, cfg, log_q)
    thread.start()
    thread.join(timeout=10)

    assert log_q.get_nowait()[0] == "error"


def test_averaging_reduces_noise(sim_mono, tmp_path):
    n_pixels = 20
    rng = np.random.default_rng(0)

    class NoisySpec:
        def wavelengths(self):
            return np.linspace(400, 750, n_pixels)

        def spectrum(self, correct_dark_counts=False):
            return self.wavelengths(), np.full(n_pixels, 100.0) + rng.normal(0, 10, n_pixels)

    cfg = base_config(str(tmp_path), n_steps=2, n_avg=200)
    log_q = queue.Queue()
    thread = LightSourceTestThread(sim_mono, NoisySpec(), cfg, log_q)
    thread.start()
    thread.join(timeout=30)

    run_folder = tmp_path / os.listdir(tmp_path)[0]
    with open(run_folder / "summary.csv", newline="") as f:
        reader = csv.reader(f)
        next(reader)
        rows = list(reader)
    means = [float(r[5]) for r in rows]
    assert all(abs(m - 100.0) < 3.0 for m in means)

"""
Tests for scheduled acquisition (ScheduledAcquisitionThread).

These use a FakeSpec in place of a real seabreeze Spectrometer, so they run
without any hardware attached -- useful in CI or before trusting a change
against your real USB2000+.

Run with:  uv run pytest
"""
import csv
import os
import queue
import time

import numpy as np
import pytest

from spectrometer_gui import ScheduledAcquisitionThread


class FakeSpec:
    """Minimal stand-in for a seabreeze Spectrometer."""

    def __init__(self, n_pixels=50):
        self.n_pixels = n_pixels

    def wavelengths(self):
        return np.linspace(400, 700, self.n_pixels)

    def spectrum(self, correct_dark_counts=False):
        return self.wavelengths(), np.random.rand(self.n_pixels) * 1000.0


@pytest.fixture
def fake_spec():
    return FakeSpec()


def base_config(folder, **overrides):
    cfg = {
        "pattern": "spectrum_{timestamp}_{index}.csv",
        "folder": folder,
        "n_avg": 1,
        "subtract_dark": False,
        "count": 3,
        "interval_seconds": 0.05,
    }
    cfg.update(overrides)
    return cfg


def test_filename_tokens_all_substituted(fake_spec, tmp_path):
    cfg = base_config(str(tmp_path), pattern="run_{date}_{time}_{index}.csv")
    thread = ScheduledAcquisitionThread(fake_spec, cfg, queue.Queue())
    fname = thread._next_filename(7)
    assert "{" not in fname and "}" not in fname
    assert fname.endswith(".csv")
    assert "0007" in fname


def test_filename_pattern_without_csv_extension_gets_one_added(fake_spec, tmp_path):
    cfg = base_config(str(tmp_path), pattern="run_{index}")
    thread = ScheduledAcquisitionThread(fake_spec, cfg, queue.Queue())
    fname = thread._next_filename(1)
    assert fname.endswith(".csv")


def test_count_limited_run_saves_exact_number_of_files(fake_spec, tmp_path):
    cfg = base_config(str(tmp_path), count=3, interval_seconds=0.05)
    log_q = queue.Queue()
    thread = ScheduledAcquisitionThread(fake_spec, cfg, log_q)
    thread.start()
    thread.join(timeout=5)

    assert not thread.is_alive()
    files = sorted(os.listdir(tmp_path))
    assert len(files) == 3


def test_saved_csv_has_correct_header_and_row_count(fake_spec, tmp_path):
    cfg = base_config(str(tmp_path), count=1)
    log_q = queue.Queue()
    thread = ScheduledAcquisitionThread(fake_spec, cfg, log_q)
    thread.start()
    thread.join(timeout=5)

    files = os.listdir(tmp_path)
    assert len(files) == 1
    with open(tmp_path / files[0], newline="") as f:
        reader = csv.reader(f)
        header = next(reader)
        rows = list(reader)
    assert header == ["wavelength_nm", "intensity_counts"]
    assert len(rows) == fake_spec.n_pixels


def test_queue_message_sequence_for_count_limited_run(fake_spec, tmp_path):
    cfg = base_config(str(tmp_path), count=3, interval_seconds=0.05)
    log_q = queue.Queue()
    thread = ScheduledAcquisitionThread(fake_spec, cfg, log_q)
    thread.start()
    thread.join(timeout=5)

    kinds = []
    while not log_q.empty():
        kinds.append(log_q.get_nowait()[0])
    assert kinds.count("saved") == 3
    assert kinds[-1] == "done"
    # no dangling "next_run" scheduled after the final save
    assert kinds == ["saved", "next_run", "saved", "next_run", "saved", "done"]


def test_stop_interrupts_wait_immediately(fake_spec, tmp_path):
    """Stopping mid-wait should take effect right away, not after the
    remaining interval elapses -- this is the detail a naive
    time.sleep()-based scheduler gets wrong."""
    cfg = base_config(str(tmp_path), count=None, interval_seconds=30)
    log_q = queue.Queue()
    thread = ScheduledAcquisitionThread(fake_spec, cfg, log_q)
    thread.start()
    time.sleep(0.3)  # let the first acquisition complete and enter the wait

    t0 = time.time()
    thread.stop()
    thread.join(timeout=2)
    elapsed = time.time() - t0

    assert not thread.is_alive()
    assert elapsed < 1.0
    assert len(os.listdir(tmp_path)) == 1


def test_dark_subtraction_applied_when_configured(tmp_path):
    n_pixels = 10

    class ConstSpec:
        def wavelengths(self):
            return np.linspace(400, 700, n_pixels)

        def spectrum(self, correct_dark_counts=False):
            return self.wavelengths(), np.full(n_pixels, 500.0)

    dark = np.full(n_pixels, 100.0)
    cfg = base_config(str(tmp_path), count=1, subtract_dark=True)
    log_q = queue.Queue()
    thread = ScheduledAcquisitionThread(ConstSpec(), cfg, log_q, dark_spectrum=dark)
    thread.start()
    thread.join(timeout=5)

    files = os.listdir(tmp_path)
    with open(tmp_path / files[0], newline="") as f:
        reader = csv.reader(f)
        next(reader)
        rows = list(reader)
    intensities = [float(r[1]) for r in rows]
    assert all(abs(v - 400.0) < 1e-6 for v in intensities)


def test_scans_to_average_reduces_noise(tmp_path):
    """With n_avg > 1, the saved spectrum should be the mean of several
    acquisitions, not a single noisy one."""
    n_pixels = 5
    rng = np.random.default_rng(0)

    class NoisySpec:
        def wavelengths(self):
            return np.linspace(400, 700, n_pixels)

        def spectrum(self, correct_dark_counts=False):
            return self.wavelengths(), np.full(n_pixels, 100.0) + rng.normal(0, 10, n_pixels)

    cfg = base_config(str(tmp_path), count=1, n_avg=200)
    log_q = queue.Queue()
    thread = ScheduledAcquisitionThread(NoisySpec(), cfg, log_q)
    thread.start()
    thread.join(timeout=10)

    files = os.listdir(tmp_path)
    with open(tmp_path / files[0], newline="") as f:
        reader = csv.reader(f)
        next(reader)
        rows = list(reader)
    intensities = [float(r[1]) for r in rows]
    # averaging 200 draws of N(100, 10) should land very close to 100
    assert all(abs(v - 100.0) < 3.0 for v in intensities)


# ---------------------------------------------------------------------
# Transmittance / reflectance scheduling tests
# ---------------------------------------------------------------------

def _dip_reflectance_spec(wl, dark_val, ref_val, reflectance_curve):
    class DipSpec:
        def wavelengths(self):
            return wl

        def spectrum(self, correct_dark_counts=False):
            sample = dark_val + reflectance_curve * (ref_val - dark_val)
            return wl, sample

    return DipSpec()


def test_scheduled_reflectance_recovers_known_curve(tmp_path):
    n_pixels = 100
    wl = np.linspace(400, 1000, n_pixels)
    dark = np.full(n_pixels, 50.0)
    reference = np.full(n_pixels, 5000.0)
    true_reflectance = 0.6 - 0.2 * np.exp(-0.5 * ((wl - 600) / 20) ** 2)

    spec = _dip_reflectance_spec(wl, dark, reference, true_reflectance)
    cfg = base_config(str(tmp_path), pattern="refl_{index}.csv", count=1,
                       mode="reflectance", compute_metrics=True)
    log_q = queue.Queue()
    thread = ScheduledAcquisitionThread(spec, cfg, log_q, dark_spectrum=dark,
                                         reference_spectrum=reference, reference_pct=100.0)
    thread.start()
    thread.join(timeout=5)

    files = [f for f in os.listdir(tmp_path) if f.startswith("refl_")]
    assert len(files) == 1
    with open(tmp_path / files[0], newline="") as f:
        reader = csv.reader(f)
        header = next(reader)
        rows = list(reader)
    assert header == ["wavelength_nm", "reflectance_pct"]

    wl_out = np.array([float(r[0]) for r in rows])
    r_out = np.array([float(r[1]) for r in rows])
    recovered_at_600 = np.interp(600, wl_out, r_out)
    true_at_600 = np.interp(600, wl, true_reflectance) * 100
    assert abs(recovered_at_600 - true_at_600) < 1.0

    summary_path = tmp_path / "acquisition_summary.csv"
    assert summary_path.exists()
    with open(summary_path, newline="") as f:
        summary_rows = list(csv.DictReader(f))
    assert len(summary_rows) == 1
    assert summary_rows[0]["mode"] == "reflectance"


def test_scheduled_transmittance_recovers_known_value(tmp_path):
    n_pixels = 50
    wl = np.linspace(400, 1000, n_pixels)
    dark = np.full(n_pixels, 20.0)
    reference = np.full(n_pixels, 8000.0)
    true_T = np.full(n_pixels, 0.75)

    spec = _dip_reflectance_spec(wl, dark, reference, true_T)
    cfg = base_config(str(tmp_path), pattern="t_{index}.csv", count=1,
                       mode="transmittance", compute_metrics=False)
    log_q = queue.Queue()
    thread = ScheduledAcquisitionThread(spec, cfg, log_q, dark_spectrum=dark,
                                         reference_spectrum=reference, reference_pct=100.0)
    thread.start()
    thread.join(timeout=5)

    files = [f for f in os.listdir(tmp_path) if f.startswith("t_")]
    with open(tmp_path / files[0], newline="") as f:
        reader = csv.reader(f)
        header = next(reader)
        rows = list(reader)
    assert header == ["wavelength_nm", "transmittance_pct"]
    values = [float(r[1]) for r in rows]
    assert all(abs(v - 75.0) < 0.01 for v in values)
    assert not (tmp_path / "acquisition_summary.csv").exists()


def test_scheduled_raw_mode_still_uses_intensity_counts_header(tmp_path):
    n_pixels = 30
    wl = np.linspace(400, 1000, n_pixels)

    class FlatSpec:
        def wavelengths(self):
            return wl

        def spectrum(self, correct_dark_counts=False):
            return wl, np.full(n_pixels, 1234.5)

    cfg = base_config(str(tmp_path), pattern="raw_{index}.csv", count=1,
                       mode="raw", compute_metrics=True)
    log_q = queue.Queue()
    thread = ScheduledAcquisitionThread(FlatSpec(), cfg, log_q)
    thread.start()
    thread.join(timeout=5)

    files = [f for f in os.listdir(tmp_path) if f.startswith("raw_")]
    with open(tmp_path / files[0], newline="") as f:
        header = next(csv.reader(f))
    assert header == ["wavelength_nm", "intensity_counts"]


# ---------------------------------------------------------------------
# S-parameter (multi-reference) scheduling: confirm reflectance_front and
# reflectance_back are independently addressable, not aliased to a single
# "reflectance" slot the way the earlier single-reference model was.
# ---------------------------------------------------------------------

def test_scheduled_reflectance_front_and_back_are_independent(tmp_path):
    n_pixels = 40
    wl = np.linspace(400, 1000, n_pixels)
    dark = np.full(n_pixels, 25.0)
    ref_front = np.full(n_pixels, 3000.0)
    ref_back = np.full(n_pixels, 2500.0)
    true_front, true_back = 0.30, 0.55

    class FrontSpec:
        def wavelengths(self):
            return wl
        def spectrum(self, correct_dark_counts=False):
            return wl, dark + true_front * (ref_front - dark)

    class BackSpec:
        def wavelengths(self):
            return wl
        def spectrum(self, correct_dark_counts=False):
            return wl, dark + true_back * (ref_back - dark)

    cfg_front = base_config(str(tmp_path / "front"), pattern="f_{index}.csv", count=1,
                             mode="reflectance_front", compute_metrics=False)
    os.makedirs(tmp_path / "front")
    log_q = queue.Queue()
    th_front = ScheduledAcquisitionThread(FrontSpec(), cfg_front, log_q,
                                           dark_spectrum=dark, reference_spectrum=ref_front, reference_pct=100.0)
    th_front.start()
    th_front.join(timeout=5)

    cfg_back = base_config(str(tmp_path / "back"), pattern="b_{index}.csv", count=1,
                            mode="reflectance_back", compute_metrics=False)
    os.makedirs(tmp_path / "back")
    th_back = ScheduledAcquisitionThread(BackSpec(), cfg_back, log_q,
                                          dark_spectrum=dark, reference_spectrum=ref_back, reference_pct=100.0)
    th_back.start()
    th_back.join(timeout=5)

    f_files = os.listdir(tmp_path / "front")
    b_files = os.listdir(tmp_path / "back")
    with open(tmp_path / "front" / f_files[0], newline="") as f:
        reader = csv.reader(f)
        header_f = next(reader)
        rows_f = list(reader)
    with open(tmp_path / "back" / b_files[0], newline="") as f:
        reader = csv.reader(f)
        header_b = next(reader)
        rows_b = list(reader)

    assert header_f == ["wavelength_nm", "reflectance_front_pct"]
    assert header_b == ["wavelength_nm", "reflectance_back_pct"]
    assert abs(float(rows_f[0][1]) - true_front * 100) < 0.01
    assert abs(float(rows_b[0][1]) - true_back * 100) < 0.01
    # confirm they really are independent values, not the same number twice
    assert abs(float(rows_f[0][1]) - float(rows_b[0][1])) > 1.0


# ---------------------------------------------------------------------
# Load CSV (GUI-adjacent logic, tested via ScheduledAcquisitionThread's
# sibling module import path -- these test the column-inference helper
# directly since it has no Tk/hardware dependency)
# ---------------------------------------------------------------------

def test_infer_mode_from_column_name():
    import spectrometer_gui as sg
    # Build a bare instance-independent call by using the unbound method
    # logic directly is awkward (it's an instance method) -- instead
    # verify via the pure mapping it implements.
    cases = {
        "intensity_counts": "raw",
        "transmittance_pct": "transmittance",
        "reflectance_front_pct": "reflectance_front",
        "reflectance_back_pct": "reflectance_back",
        "reflectance_pct": "reflectance_front",  # ambiguous legacy name
        "something_else": "raw",
        "": "raw",
    }
    # _infer_mode_from_column_name is a plain instance method with no
    # side effects on self beyond reading nothing -- call it unbound.
    for col, expected in cases.items():
        result = sg.SpectrometerApp._infer_mode_from_column_name(None, col)
        assert result == expected, f"{col} -> {result}, expected {expected}"


# ---------------------------------------------------------------------
# Combine Scans -- wide-format cumulative export (wl1, counts1..countsN)
# ---------------------------------------------------------------------

def _write_scan_csv(path, wl, val):
    with open(path, "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["wavelength_nm", "intensity_counts"])
        for w, v in zip(wl, val):
            writer.writerow([w, v])


def test_combine_scans_matching_grids_no_interpolation(tmp_path):
    import spectrometer_gui as sg
    import unittest.mock as mock
    import pandas as pd

    wl = np.linspace(400, 1000, 50)
    val_a = np.sin(wl / 50) * 1000
    val_b = np.cos(wl / 50) * 800
    path_a = tmp_path / "a.csv"
    path_b = tmp_path / "b.csv"
    _write_scan_csv(path_a, wl, val_a)
    _write_scan_csv(path_b, wl, val_b)

    app = sg.SpectrometerApp.__new__(sg.SpectrometerApp)  # avoid full Tk init in this test
    app.status_var = mock.MagicMock()
    out_path = str(tmp_path / "combined.xlsx")
    with mock.patch.object(sg.filedialog, "askopenfilenames", return_value=(str(path_a), str(path_b))):
        with mock.patch.object(sg.filedialog, "asksaveasfilename", return_value=out_path):
            with mock.patch.object(sg, "messagebox"):
                sg.SpectrometerApp.combine_scans(app)

    df = pd.read_excel(out_path)
    assert list(df.columns) == ["wl1", "counts1", "counts2"]
    assert df.shape == (50, 3)
    assert np.allclose(df["wl1"].values, wl)
    assert np.allclose(df["counts1"].values, val_a)
    assert np.allclose(df["counts2"].values, val_b)


def test_combine_scans_requires_at_least_two_files(tmp_path):
    import spectrometer_gui as sg
    import unittest.mock as mock

    wl = np.linspace(400, 1000, 20)
    path_a = tmp_path / "a.csv"
    _write_scan_csv(path_a, wl, wl)

    app = sg.SpectrometerApp.__new__(sg.SpectrometerApp)
    app.status_var = mock.MagicMock()
    with mock.patch.object(sg.filedialog, "askopenfilenames", return_value=(str(path_a),)):
        with mock.patch.object(sg.messagebox, "showinfo") as mock_info:
            sg.SpectrometerApp.combine_scans(app)
    assert mock_info.called


def test_combine_scans_interpolates_mismatched_grids_and_warns(tmp_path):
    import spectrometer_gui as sg
    import unittest.mock as mock
    import pandas as pd

    wl_a = np.linspace(400, 1000, 100)
    val_a = np.sin(wl_a / 50) * 1000
    wl_b = np.linspace(401, 999, 80)  # different grid
    val_b = np.cos(wl_b / 50) * 800

    path_a = tmp_path / "scan_a.csv"
    path_b = tmp_path / "scan_b.csv"
    _write_scan_csv(path_a, wl_a, val_a)
    _write_scan_csv(path_b, wl_b, val_b)

    app = sg.SpectrometerApp.__new__(sg.SpectrometerApp)
    app.status_var = mock.MagicMock()
    out_path = str(tmp_path / "combined.xlsx")
    with mock.patch.object(sg.filedialog, "askopenfilenames", return_value=(str(path_a), str(path_b))):
        with mock.patch.object(sg.filedialog, "asksaveasfilename", return_value=out_path):
            with mock.patch.object(sg.messagebox, "showwarning") as mock_warn:
                sg.SpectrometerApp.combine_scans(app)
    assert mock_warn.called

    df = pd.read_excel(out_path)
    assert df.shape[0] == 100  # aligned onto scan A's grid (first, alphabetically)
    assert np.allclose(df["counts1"].values, val_a)
    expected_b_interp = np.cos(wl_a / 50) * 800
    interior = slice(5, -5)
    assert np.abs(df["counts2"].values[interior] - expected_b_interp[interior]).max() < 50


def test_combine_scans_csv_output_format(tmp_path):
    import spectrometer_gui as sg
    import unittest.mock as mock

    wl = np.linspace(400, 1000, 30)
    path_a = tmp_path / "a.csv"
    path_b = tmp_path / "b.csv"
    _write_scan_csv(path_a, wl, wl)
    _write_scan_csv(path_b, wl, wl * 2)

    app = sg.SpectrometerApp.__new__(sg.SpectrometerApp)
    app.status_var = mock.MagicMock()
    out_path = str(tmp_path / "combined.csv")
    with mock.patch.object(sg.filedialog, "askopenfilenames", return_value=(str(path_a), str(path_b))):
        with mock.patch.object(sg.filedialog, "asksaveasfilename", return_value=out_path):
            with mock.patch.object(sg, "messagebox"):
                sg.SpectrometerApp.combine_scans(app)

    with open(out_path, newline="") as f:
        header = next(csv.reader(f))
    assert header == ["wl1", "counts1", "counts2"]

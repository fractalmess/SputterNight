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

"""
light_source_test.py
=====================

One-click "Light Source Test": steps the CS130B-3-MC monochromator
through N evenly spaced wavelengths across the light source's operating
band, and at each step records a measurement from the USB2000
spectrometer.

Follows the same thread -> queue -> GUI pattern as
ScheduledAcquisitionThread in spectrometer_gui.py: the worker thread
never touches Tk widgets directly, it only puts progress tuples on a
queue for the GUI thread to drain and display.

Default settings (DEFAULT_CONFIG below) are set up so the test can be
run with a single click and no configuration -- adjust
DEFAULT_CONFIG or pass overrides for a different light source / band.
"""

import csv
import os
import threading
import time
from datetime import datetime

import numpy as np

from spectral_analysis import spectral_summary_stats

# --------------------------------------------------------------------
# Default settings for "the" light source test. Edit these to match
# your standard light source (currently set for a rough visible-range
# xenon lamp band; tighten to your actual lensed-lamp spec once known).
# --------------------------------------------------------------------
DEFAULT_CONFIG = {
    "start_wavelength_nm": 400.0,
    "stop_wavelength_nm": 750.0,
    "n_steps": 10,               # evenly spaced, inclusive of both ends
    "grating": 1,
    "settle_time_s": 0.5,        # extra dwell after the move completes
    "n_avg": 3,                  # spectrometer scans averaged per step
    "folder": os.path.expanduser("~/light_source_tests"),
    "run_name": "light_source_test_{timestamp}",
}

SUMMARY_COLUMNS = [
    "step", "target_wavelength_nm", "monochromator_wavelength_nm",
    "measured_peak_wavelength_nm", "peak_intensity", "mean_intensity",
    "fwhm_nm", "timestamp", "spectrum_file",
]


def sweep_wavelengths(start_nm, stop_nm, n_steps):
    """N evenly spaced wavelengths from start_nm to stop_nm, inclusive."""
    if n_steps < 2:
        raise ValueError("n_steps must be at least 2 (need both endpoints).")
    return np.linspace(start_nm, stop_nm, n_steps)


class LightSourceTestThread(threading.Thread):
    """Runs the full sweep once, saving a spectrum CSV per step plus one
    summary CSV for the whole run. Reports progress via log_queue with
    tuples of the form:

        ("step_start", step_index, target_wavelength_nm)
        ("step_done", step_index, summary_row_dict)
        ("done", run_folder)
        ("error", message)

    `mono` and `spec` are injected (not constructed here) so tests can
    swap in fakes -- same pattern as ScheduledAcquisitionThread taking
    a `spec` object rather than doing hardware discovery itself.
    """

    def __init__(self, mono, spec, config, log_queue):
        super().__init__(daemon=True)
        self.mono = mono
        self.spec = spec
        self.config = {**DEFAULT_CONFIG, **config}
        self.log_queue = log_queue
        self._stop_event = threading.Event()

    def stop(self):
        self._stop_event.set()

    def run(self):
        cfg = self.config
        try:
            wavelengths = sweep_wavelengths(
                cfg["start_wavelength_nm"], cfg["stop_wavelength_nm"], cfg["n_steps"]
            )
        except ValueError as exc:
            self.log_queue.put(("error", str(exc)))
            return

        run_name = cfg["run_name"].replace(
            "{timestamp}", datetime.now().strftime("%Y%m%d_%H%M%S")
        )
        run_folder = os.path.join(cfg["folder"], run_name)
        try:
            os.makedirs(run_folder, exist_ok=True)
        except OSError as exc:
            self.log_queue.put(("error", f"Could not create output folder: {exc}"))
            return

        if cfg.get("grating") is not None:
            try:
                self.mono.select_grating(cfg["grating"])
            except Exception as exc:
                self.log_queue.put(("error", f"Failed to select grating: {exc}"))
                return

        summary_path = os.path.join(run_folder, "summary.csv")
        with open(summary_path, "w", newline="") as f:
            csv.writer(f).writerow(SUMMARY_COLUMNS)

        for i, target_wl in enumerate(wavelengths):
            if self._stop_event.is_set():
                self.log_queue.put(("done", run_folder))
                return
            self.log_queue.put(("step_start", i, float(target_wl)))

            try:
                self.mono.goto_wavelength_nm(float(target_wl))
                actual_wl = self.mono.get_wavelength_nm()
            except Exception as exc:
                self.log_queue.put(("error", f"Monochromator move failed at step {i}: {exc}"))
                return

            try:
                wl_grid = self.spec.wavelengths()
                acc = np.zeros_like(wl_grid, dtype=np.float64)
                for _ in range(max(1, cfg["n_avg"])):
                    _, intensities = self.spec.spectrum(correct_dark_counts=False)
                    acc += intensities
                acc /= max(1, cfg["n_avg"])
            except Exception as exc:
                self.log_queue.put(("error", f"Spectrometer acquisition failed at step {i}: {exc}"))
                return

            stats = spectral_summary_stats(wl_grid, acc)

            timestamp = datetime.now().isoformat(timespec="seconds")
            spectrum_filename = f"step_{i:02d}_{target_wl:.1f}nm.csv"
            spectrum_path = os.path.join(run_folder, spectrum_filename)
            with open(spectrum_path, "w", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(["wavelength_nm", "intensity_counts"])
                for w, v in zip(wl_grid, acc):
                    writer.writerow([w, v])

            row = {
                "step": i,
                "target_wavelength_nm": round(float(target_wl), 3),
                "monochromator_wavelength_nm": round(float(actual_wl), 3),
                "measured_peak_wavelength_nm": round(stats["peak_wavelength_nm"], 3),
                "peak_intensity": round(stats["peak_intensity"], 3),
                "mean_intensity": round(stats["mean_intensity"], 3),
                "fwhm_nm": stats["fwhm_nm"],
                "timestamp": timestamp,
                "spectrum_file": spectrum_filename,
            }
            with open(summary_path, "a", newline="") as f:
                csv.writer(f).writerow([row.get(c, "") for c in SUMMARY_COLUMNS])

            self.log_queue.put(("step_done", i, row))

        self.log_queue.put(("done", run_folder))

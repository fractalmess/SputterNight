#!/usr/bin/env python3
"""
USB2000+ Spectrometer GUI
==========================

A small Tkinter + Matplotlib application for talking to an Ocean Optics
USB2000+ (or most other Ocean Optics / Ocean Insight spectrometers) through
the `python-seabreeze` library.

Features
--------
- Auto-detects and connects to the first attached Ocean Optics spectrometer
- Live streaming spectrum view (intensity vs. wavelength)
- Adjustable integration time (µs) and scans-to-average
- Capture & subtract a "dark" (blocked-light) reference spectrum
- Single-shot "Acquire" that freezes the current trace for inspection
- Save the currently displayed spectrum to CSV or the plot to PNG
- Live status bar (device name, serial, integration time, max counts / saturation)

Requirements
------------
    pip install seabreeze matplotlib numpy

The very first time you use seabreeze you also need to install the backend
drivers once (choose ONE):

    # Easiest cross-platform option: pulls in a driver backend for you
    seabreeze_os_setup

  or, if you prefer the manual pyusb/libusb backend:

    pip install seabreeze[pyusb]
    # Linux only: also install udev rules so the USB2000+ doesn't need root
    python -m seabreeze.os_setup   # (does the same thing as the CLI above)

On Windows, seabreeze can instead use the vendor's official OmniDriver/driver
package if you have it installed; the pip route above is usually simpler.

Run
---
    python spectrometer_gui.py
"""

import sys
import os
import time
import threading
import queue
import csv
from datetime import datetime

import numpy as np
import pandas as pd
import tkinter as tk
from tkinter import ttk, messagebox, filedialog

import matplotlib
matplotlib.use("TkAgg")
from matplotlib.figure import Figure
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk

from spectral_analysis import (
    band_ratio,
    compute_absorbance,
    compute_ratio_spectrum,
    detect_bands,
    estimate_thickness_fft,
    find_fringes,
    spectral_derivative,
    spectral_moments,
    spectral_summary_stats,
)

try:
    import seabreeze.spectrometers as sb
    SEABREEZE_AVAILABLE = True
except ImportError:
    SEABREEZE_AVAILABLE = False


# --------------------------------------------------------------------------
# Background acquisition thread
# --------------------------------------------------------------------------
class AcquisitionThread(threading.Thread):
    """Continuously pulls spectra from the spectrometer and drops them in a
    queue for the GUI thread to consume, so the UI never blocks on I/O."""

    def __init__(self, spec, out_queue, poll_interval=0.05):
        super().__init__(daemon=True)
        self.spec = spec
        self.out_queue = out_queue
        self.poll_interval = poll_interval
        self._stop_event = threading.Event()

    def stop(self):
        self._stop_event.set()

    def run(self):
        while not self._stop_event.is_set():
            try:
                wavelengths, intensities = self.spec.spectrum(correct_dark_counts=False)
                # Keep only the newest frame in the queue (drop stale ones)
                if not self.out_queue.empty():
                    try:
                        self.out_queue.get_nowait()
                    except queue.Empty:
                        pass
                self.out_queue.put((wavelengths, intensities))
            except Exception as exc:
                self.out_queue.put(("__error__", str(exc)))
                break
            time.sleep(self.poll_interval)


# --------------------------------------------------------------------------
# Scheduled acquisition: config dialog + background thread
# --------------------------------------------------------------------------
def parse_two_column_csv(path):
    """Parse a (wavelength, value) CSV with a header row, tolerant of stray
    non-numeric rows. Shared by load_csv and combine_scans so both have
    identical, single-source-of-truth parsing behavior.

    Returns (wavelengths, values, value_column_name) as numpy arrays sorted
    by wavelength, plus the header's second column name. Raises ValueError
    with a human-readable message on malformed input.
    """
    wavelengths, values = [], []
    with open(path, "r", newline="") as f:
        reader = csv.reader(f)
        header = next(reader, None)
        if header is None or len(header) < 2:
            raise ValueError("CSV must have a header row with at least two columns "
                              "(wavelength, value).")
        value_col_name = header[1]
        for row in reader:
            if len(row) < 2:
                continue
            try:
                w, v = float(row[0]), float(row[1])
            except ValueError:
                continue  # skip any stray non-numeric/comment rows
            wavelengths.append(w)
            values.append(v)
    if not wavelengths:
        raise ValueError("No numeric wavelength/value rows found in this file.")

    wavelengths = np.array(wavelengths, dtype=np.float64)
    values = np.array(values, dtype=np.float64)
    order = np.argsort(wavelengths)
    return wavelengths[order], values[order], value_col_name


class ScheduleConfigDialog(tk.Toplevel):
    """Modal dialog to configure a scheduled/automated acquisition run.
    This is where the person is asked how/where to save -- once, up front --
    since a real automated schedule can't pop a save dialog on every run."""

    def __init__(self, parent, initial=None):
        super().__init__(parent)
        self.title("Configure Scheduled Acquisition")
        self.resizable(False, False)
        self.result = None
        self.transient(parent)
        self.grab_set()

        initial = initial or {}
        pad = {"padx": 10, "pady": 6}

        ttk.Label(self, text="Save folder:").grid(row=0, column=0, sticky="w", **pad)
        self.folder_var = tk.StringVar(value=initial.get("folder", os.path.expanduser("~")))
        ttk.Entry(self, textvariable=self.folder_var, width=38).grid(row=0, column=1, **pad)
        ttk.Button(self, text="Browse...", command=self._browse_folder).grid(row=0, column=2, **pad)

        ttk.Label(self, text="Filename pattern:").grid(row=1, column=0, sticky="w", **pad)
        self.pattern_var = tk.StringVar(value=initial.get("pattern", "spectrum_{timestamp}.csv"))
        ttk.Entry(self, textvariable=self.pattern_var, width=38).grid(row=1, column=1, columnspan=2, sticky="w", **pad)
        ttk.Label(self, text="Tokens: {timestamp} {date} {time} {index}",
                  foreground="#666").grid(row=2, column=1, columnspan=2, sticky="w", padx=10)

        ttk.Label(self, text="Interval:").grid(row=3, column=0, sticky="w", **pad)
        interval_frame = ttk.Frame(self)
        interval_frame.grid(row=3, column=1, sticky="w", **pad)
        self.interval_var = tk.StringVar(value=str(initial.get("interval_value", 5)))
        ttk.Entry(interval_frame, textvariable=self.interval_var, width=8).pack(side="left")
        self.interval_unit_var = tk.StringVar(value=initial.get("interval_unit", "minutes"))
        ttk.Combobox(interval_frame, textvariable=self.interval_unit_var,
                     values=["seconds", "minutes", "hours"], width=10, state="readonly").pack(side="left", padx=(6, 0))

        ttk.Label(self, text="Scans to average:").grid(row=4, column=0, sticky="w", **pad)
        self.avg_var = tk.StringVar(value=str(initial.get("n_avg", 1)))
        ttk.Entry(self, textvariable=self.avg_var, width=8).grid(row=4, column=1, sticky="w", **pad)

        ttk.Label(self, text="Run:").grid(row=5, column=0, sticky="w", **pad)
        self.stop_mode_var = tk.StringVar(value=initial.get("stop_mode", "indefinite"))
        stop_frame = ttk.Frame(self)
        stop_frame.grid(row=5, column=1, columnspan=2, sticky="w", **pad)
        ttk.Radiobutton(stop_frame, text="Until stopped", variable=self.stop_mode_var, value="indefinite",
                        command=self._toggle_count_entry).pack(side="left")
        ttk.Radiobutton(stop_frame, text="For", variable=self.stop_mode_var, value="count",
                        command=self._toggle_count_entry).pack(side="left", padx=(10, 4))
        self.count_var = tk.StringVar(value=str(initial.get("count", 10)))
        self.count_entry = ttk.Entry(stop_frame, textvariable=self.count_var, width=6, state="disabled")
        self.count_entry.pack(side="left")
        ttk.Label(stop_frame, text="acquisitions").pack(side="left", padx=(4, 0))
        self._toggle_count_entry()

        self.subtract_dark_var = tk.BooleanVar(value=initial.get("subtract_dark", False))
        ttk.Checkbutton(self, text="Subtract dark spectrum (if one has been captured)",
                        variable=self.subtract_dark_var).grid(row=6, column=1, columnspan=2, sticky="w", **pad)

        ttk.Label(self, text="Spectrum output:").grid(row=7, column=0, sticky="w", **pad)
        self.output_mode_var = tk.StringVar(value=initial.get("mode", "raw"))
        ttk.Combobox(self, textvariable=self.output_mode_var, state="readonly", width=15,
                     values=["raw", "transmittance", "reflectance_front", "reflectance_back"]).grid(row=7, column=1, sticky="w", **pad)

        self.compute_metrics_var = tk.BooleanVar(value=initial.get("compute_metrics", True))
        ttk.Checkbutton(self, text="Also log peak wavelength / amplitude / FWHM to a summary CSV",
                        variable=self.compute_metrics_var).grid(row=8, column=1, columnspan=2, sticky="w", **pad)

        btn_frame = ttk.Frame(self)
        btn_frame.grid(row=9, column=0, columnspan=3, pady=(10, 10))
        ttk.Button(btn_frame, text="Start Schedule", command=self._on_ok).pack(side="left", padx=6)
        ttk.Button(btn_frame, text="Cancel", command=self.destroy).pack(side="left", padx=6)

        self.wait_window(self)

    def _toggle_count_entry(self):
        self.count_entry.config(state="normal" if self.stop_mode_var.get() == "count" else "disabled")

    def _browse_folder(self):
        path = filedialog.askdirectory(initialdir=self.folder_var.get() or os.path.expanduser("~"))
        if path:
            self.folder_var.set(path)

    def _on_ok(self):
        folder = self.folder_var.get().strip()
        pattern = self.pattern_var.get().strip()
        if not folder or not os.path.isdir(folder):
            messagebox.showerror("Invalid folder", "Please choose a valid, existing save folder.", parent=self)
            return
        if not pattern:
            messagebox.showerror("Invalid pattern", "Please enter a filename pattern.", parent=self)
            return
        try:
            interval_value = float(self.interval_var.get())
            if interval_value <= 0:
                raise ValueError
        except ValueError:
            messagebox.showerror("Invalid interval", "Interval must be a positive number.", parent=self)
            return
        unit_seconds = {"seconds": 1, "minutes": 60, "hours": 3600}[self.interval_unit_var.get()]
        interval_seconds = interval_value * unit_seconds

        try:
            n_avg = max(1, int(float(self.avg_var.get())))
        except ValueError:
            n_avg = 1

        stop_mode = self.stop_mode_var.get()
        count = None
        if stop_mode == "count":
            try:
                count = max(1, int(float(self.count_var.get())))
            except ValueError:
                messagebox.showerror("Invalid count", "Acquisition count must be a positive integer.", parent=self)
                return

        output_mode = self.output_mode_var.get()
        reference_spectra = getattr(self.master, "reference_spectra", {})
        if output_mode != "raw" and reference_spectra.get(output_mode) is None:
            label = getattr(self.master, "MODE_LABELS", {}).get(output_mode, output_mode)
            messagebox.showerror(
                "No reference captured",
                f"{label} requires its reference spectrum -- capture one (reference type "
                f"'{output_mode}') via 'Capture Reference' on the main window before "
                "configuring this.", parent=self
            )
            return

        self.result = {
            "folder": folder,
            "pattern": pattern,
            "interval_value": interval_value,
            "interval_unit": self.interval_unit_var.get(),
            "interval_seconds": interval_seconds,
            "n_avg": n_avg,
            "stop_mode": stop_mode,
            "count": count,
            "subtract_dark": self.subtract_dark_var.get(),
            "mode": output_mode,
            "compute_metrics": self.compute_metrics_var.get(),
        }
        self.destroy()


class ScheduledAcquisitionThread(threading.Thread):
    """Runs periodic acquisitions on a configured interval, saving each one
    straight to disk. Never touches Tk widgets directly -- only reports
    progress back to the GUI thread via a queue, same pattern as
    AcquisitionThread above.

    config["mode"] selects raw / transmittance / reflectance output (see
    compute_ratio_spectrum in spectral_analysis.py). If not "raw", both
    reference_spectrum and reference_pct must be supplied.

    If config["compute_metrics"] is true, each acquisition's peak
    wavelength/amplitude/FWHM and fringe count are appended as a row to
    <folder>/acquisition_summary.csv, alongside the individual per-sweep
    spectrum CSV -- so a whole scheduled run produces one file per sweep
    plus a single running summary ready to feed into SPC/control-chart
    analysis without manual re-processing.
    """

    SUMMARY_COLUMNS = [
        "timestamp", "index", "filename", "mode",
        "peak_wavelength_nm", "peak_value", "fwhm_nm",
        "n_fringe_peaks", "n_fringe_valleys",
    ]

    def __init__(self, spec, config, log_queue, dark_spectrum=None,
                 reference_spectrum=None, reference_pct=100.0):
        super().__init__(daemon=True)
        self.spec = spec
        self.config = config
        self.log_queue = log_queue
        self.dark_spectrum = dark_spectrum
        self.reference_spectrum = reference_spectrum
        self.reference_pct = reference_pct
        self._stop_event = threading.Event()

    def stop(self):
        self._stop_event.set()

    def _next_filename(self, index):
        now = datetime.now()
        name = self.config["pattern"]
        name = name.replace("{timestamp}", now.strftime("%Y%m%d_%H%M%S"))
        name = name.replace("{date}", now.strftime("%Y%m%d"))
        name = name.replace("{time}", now.strftime("%H%M%S"))
        name = name.replace("{index}", f"{index:04d}")
        if not name.lower().endswith(".csv"):
            name += ".csv"
        return name

    def _append_summary_row(self, row):
        summary_path = os.path.join(self.config["folder"], "acquisition_summary.csv")
        write_header = not os.path.exists(summary_path)
        with open(summary_path, "a", newline="") as f:
            writer = csv.writer(f)
            if write_header:
                writer.writerow(self.SUMMARY_COLUMNS)
            writer.writerow([row.get(col, "") for col in self.SUMMARY_COLUMNS])

    def _acquire_and_save(self, index):
        wavelengths = self.spec.wavelengths()
        acc = np.zeros_like(wavelengths, dtype=np.float64)
        for _ in range(self.config["n_avg"]):
            _, intensities = self.spec.spectrum(correct_dark_counts=False)
            acc += intensities
        acc /= self.config["n_avg"]

        mode = self.config.get("mode", "raw")
        if mode == "raw":
            values = acc.copy()
            if self.config["subtract_dark"] and self.dark_spectrum is not None:
                values = values - self.dark_spectrum
            value_column = "intensity_counts"
        else:
            dark = self.dark_spectrum if self.dark_spectrum is not None else np.zeros_like(acc)
            values = compute_ratio_spectrum(
                acc, dark, self.reference_spectrum, self.reference_pct / 100.0
            ) * 100.0
            value_column = f"{mode}_pct"

        filename = self._next_filename(index)
        path = os.path.join(self.config["folder"], filename)
        with open(path, "w", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["wavelength_nm", value_column])
            for w, v in zip(wavelengths, values):
                writer.writerow([f"{w:.4f}", f"{v:.4f}"])

        finite_mask = np.isfinite(values)
        peak_value = float(values[finite_mask].max()) if finite_mask.any() else 0.0

        if self.config.get("compute_metrics", False) and finite_mask.sum() >= 10:
            wl_finite = wavelengths[finite_mask]
            val_finite = values[finite_mask]
            stats = spectral_summary_stats(wl_finite, val_finite)
            peaks, valleys = find_fringes(wl_finite, val_finite)
            self._append_summary_row({
                "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "index": index,
                "filename": filename,
                "mode": mode,
                "peak_wavelength_nm": f"{stats['peak_wavelength_nm']:.4f}",
                "peak_value": f"{stats['peak_intensity']:.4f}",
                "fwhm_nm": f"{stats['fwhm_nm']:.4f}" if stats["fwhm_nm"] is not None else "",
                "n_fringe_peaks": len(peaks),
                "n_fringe_valleys": len(valleys),
            })

        return path, peak_value

    def run(self):
        index = 0
        count = self.config["count"]
        interval = self.config["interval_seconds"]

        while not self._stop_event.is_set():
            index += 1
            try:
                path, peak = self._acquire_and_save(index)
                self.log_queue.put(("saved", path, peak, index))
            except Exception as exc:
                self.log_queue.put(("error", str(exc)))
                return

            if count is not None and index >= count:
                self.log_queue.put(("done", index))
                return

            next_run_at = time.time() + interval
            self.log_queue.put(("next_run", next_run_at))
            # Cancellable wait: Stop takes effect immediately instead of
            # waiting out however much of the interval is left.
            if self._stop_event.wait(timeout=interval):
                return


# --------------------------------------------------------------------------
# Main application
# --------------------------------------------------------------------------
class SpectrometerApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Ocean Optics USB2000+ \u2014 Spectrum Viewer")
        self.geometry("1000x650")
        self.minsize(800, 550)

        self.spec = None
        self.acq_thread = None
        self.data_queue = queue.Queue()

        self.dark_spectrum = None          # stored dark trace (counts), shared across all modes
        self.subtract_dark = tk.BooleanVar(value=False)

        # S-parameter support: transmittance is S21=S12 (reciprocal passive film),
        # front reflectance is S11, back reflectance is S22. Each needs its own
        # reference (100%/blank for T, a reflectance standard for each R side)
        # since these are physically different measurement setups.
        S_PARAM_TYPES = ("transmittance", "reflectance_front", "reflectance_back")
        self.reference_spectra = {k: None for k in S_PARAM_TYPES}
        self.captured_samples = {k: None for k in S_PARAM_TYPES}  # (wavelengths, intensities) tuples
        self.reference_capture_type = tk.StringVar(value="transmittance")
        self.sample_capture_type = tk.StringVar(value="transmittance")

        self.spectrum_mode = tk.StringVar(value="raw")   # raw / transmittance / reflectance_front / reflectance_back
        self.reference_pct_var = tk.StringVar(value="100")  # known T or R of the reference standard, %
        self.last_mode = "raw"
        self.is_streaming = False
        self.last_wavelengths = None
        self.last_intensities = None
        self._last_raw_intensities = None
        self._last_single_shot = False
        # True when _last_raw_intensities is genuinely raw detector counts
        # (live acquisition, or a loaded CSV whose column was raw counts).
        # False after loading an ALREADY-computed transmittance/reflectance
        # CSV -- that data can't be mode-switched or re-used as an
        # S-parameter sample, since compute_ratio_spectrum needs true raw
        # counts to combine with a dark/reference.
        self._raw_data_is_true_counts = True
        self._fringe_markers = []

        self.schedule_config = None
        self.schedule_thread = None
        self.schedule_queue = queue.Queue()
        self.schedule_next_run_at = None
        self.schedule_saved_count = 0

        self._build_style()
        self._build_layout()
        self._poll_queue()  # start the periodic queue-checker
        self._poll_schedule_queue()

        if not SEABREEZE_AVAILABLE:
            messagebox.showwarning(
                "seabreeze not found",
                "The 'seabreeze' package isn't installed.\n\n"
                "Install it with:\n    pip install seabreeze\n\n"
                "then, once, set up the USB drivers with:\n"
                "    seabreeze_os_setup\n\n"
                "You can still explore the interface, but Connect will be disabled."
            )
            self.connect_btn.config(state="disabled")

    # ---------------------------------------------------------- styling ---
    def _build_style(self):
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("TButton", padding=6)
        style.configure("Header.TLabel", font=("Segoe UI", 12, "bold"))
        style.configure("Status.TLabel", font=("Segoe UI", 9))

    # ----------------------------------------------------------- layout ---
    def _build_layout(self):
        # ---- Top control bar -------------------------------------------------
        top = ttk.Frame(self, padding=10)
        top.pack(side="top", fill="x")

        self.connect_btn = ttk.Button(top, text="\U0001F50C Connect", command=self.toggle_connect)
        self.connect_btn.pack(side="left", padx=(0, 10))

        ttk.Label(top, text="Integration time (\u00b5s):").pack(side="left")
        self.integration_var = tk.StringVar(value="10000")
        integration_entry = ttk.Entry(top, textvariable=self.integration_var, width=10)
        integration_entry.pack(side="left", padx=(4, 10))
        integration_entry.bind("<Return>", lambda e: self.apply_integration_time())
        ttk.Button(top, text="Set", command=self.apply_integration_time).pack(side="left", padx=(0, 15))

        ttk.Label(top, text="Scans to average:").pack(side="left")
        self.avg_var = tk.StringVar(value="1")
        ttk.Entry(top, textvariable=self.avg_var, width=5).pack(side="left", padx=(4, 15))

        self.stream_btn = ttk.Button(top, text="\u25B6 Start Live", command=self.toggle_streaming, state="disabled")
        self.stream_btn.pack(side="left", padx=(0, 10))

        self.acquire_btn = ttk.Button(top, text="\U0001F4F8 Acquire Single", command=self.acquire_single, state="disabled")
        self.acquire_btn.pack(side="left", padx=(0, 10))

        # ---- Second control row: dark subtraction / saving --------------------
        top2 = ttk.Frame(self, padding=(10, 0, 10, 10))
        top2.pack(side="top", fill="x")

        self.dark_btn = ttk.Button(top2, text="\u26AB Capture Dark", command=self.capture_dark, state="disabled")
        self.dark_btn.pack(side="left", padx=(0, 10))

        self.subtract_chk = ttk.Checkbutton(
            top2, text="Subtract dark", variable=self.subtract_dark, state="disabled"
        )
        self.subtract_chk.pack(side="left", padx=(0, 20))

        ttk.Button(top2, text="\U0001F4BE Save CSV", command=self.save_csv).pack(side="left", padx=(0, 10))
        ttk.Button(top2, text="\U0001F5BC Save PNG", command=self.save_png).pack(side="left", padx=(0, 10))
        ttk.Button(top2, text="\U0001F4C2 Load CSV", command=self.load_csv).pack(side="left", padx=(0, 10))
        ttk.Button(top2, text="\U0001F5C2 Combine Scans", command=self.combine_scans).pack(side="left", padx=(0, 10))

        # ---- Second-and-a-half control row: S-parameter references -----------
        top2b = ttk.Frame(self, padding=(10, 0, 10, 5))
        top2b.pack(side="top", fill="x")

        ttk.Label(top2b, text="Reference type:").pack(side="left")
        ttk.Combobox(
            top2b, textvariable=self.reference_capture_type, state="readonly", width=16,
            values=["transmittance", "reflectance_front", "reflectance_back"],
        ).pack(side="left", padx=(4, 10))
        self.reference_btn = ttk.Button(
            top2b, text="\U0001F4A1 Capture Reference", command=self.capture_reference, state="disabled"
        )
        self.reference_btn.pack(side="left", padx=(0, 15))

        ttk.Label(top2b, text="Reference standard (%):").pack(side="left")
        ttk.Entry(top2b, textvariable=self.reference_pct_var, width=6).pack(side="left", padx=(4, 15))

        self.reference_status_var = tk.StringVar(value=self._reference_status_text())
        ttk.Label(top2b, textvariable=self.reference_status_var, foreground="#555").pack(side="left")

        # ---- Second-and-three-quarters row: sample slots + S-param export -----
        top2c = ttk.Frame(self, padding=(10, 0, 10, 10))
        top2c.pack(side="top", fill="x")

        ttk.Label(top2c, text="Capture current reading as:").pack(side="left")
        ttk.Combobox(
            top2c, textvariable=self.sample_capture_type, state="readonly", width=16,
            values=["transmittance", "reflectance_front", "reflectance_back"],
        ).pack(side="left", padx=(4, 10))
        ttk.Button(top2c, text="\U0001F4E5 Capture Sample", command=self.capture_sample_as).pack(side="left", padx=(0, 15))

        ttk.Label(top2c, text="Display mode:").pack(side="left")
        self.mode_combo = ttk.Combobox(
            top2c, textvariable=self.spectrum_mode, state="readonly", width=15,
            values=["raw", "transmittance", "reflectance_front", "reflectance_back"],
        )
        self.mode_combo.pack(side="left", padx=(4, 15))
        self.mode_combo.bind("<<ComboboxSelected>>", lambda e: self._on_mode_changed())

        ttk.Button(top2c, text="\U0001F4CA Export S-Parameters",
                   command=self.export_s_parameters).pack(side="left", padx=(0, 10))

        self.sample_status_var = tk.StringVar(value=self._sample_status_text())
        ttk.Label(self, textvariable=self.sample_status_var, foreground="#555",
                  padding=(10, 0, 10, 5)).pack(side="top", anchor="w")

        # ---- Third control row: scheduled/automated acquisition ---------------
        top3 = ttk.Frame(self, padding=(10, 0, 10, 10))
        top3.pack(side="top", fill="x")

        ttk.Button(top3, text="\U0001F5D3 Configure Schedule...",
                   command=self.open_schedule_dialog).pack(side="left", padx=(0, 10))

        self.schedule_toggle_btn = ttk.Button(
            top3, text="\u25B6 Start Schedule", command=self.toggle_schedule, state="disabled"
        )
        self.schedule_toggle_btn.pack(side="left", padx=(0, 10))

        self.schedule_status_var = tk.StringVar(value="No schedule configured.")
        ttk.Label(top3, textvariable=self.schedule_status_var).pack(side="left", padx=(10, 0))

        # ---- Schedule activity log --------------------------------------------
        log_frame = ttk.Frame(self, padding=(10, 0, 10, 5))
        log_frame.pack(side="top", fill="x")
        ttk.Label(log_frame, text="Schedule log:").pack(side="top", anchor="w")
        log_scroll = ttk.Scrollbar(log_frame, orient="vertical")
        self.schedule_log = tk.Listbox(log_frame, height=4, yscrollcommand=log_scroll.set)
        log_scroll.config(command=self.schedule_log.yview)
        self.schedule_log.pack(side="left", fill="x", expand=True)
        log_scroll.pack(side="left", fill="y")

        # ---- Thin-film spectral analysis (lightweight) ------------------------
        analysis_frame = ttk.Frame(self, padding=(10, 0, 10, 5))
        analysis_frame.pack(side="top", fill="x")
        ttk.Label(analysis_frame, text="Analysis (current spectrum):").pack(side="top", anchor="w")

        analysis_row = ttk.Frame(analysis_frame)
        analysis_row.pack(side="top", fill="x", pady=(2, 0))

        ttk.Button(analysis_row, text="\U0001F50D Find Fringes",
                   command=self.run_find_fringes).pack(side="left", padx=(0, 10))

        ttk.Label(analysis_row, text="Film index (n):").pack(side="left")
        self.film_index_var = tk.StringVar(value="1.5")
        ttk.Entry(analysis_row, textvariable=self.film_index_var, width=6).pack(side="left", padx=(4, 10))
        ttk.Button(analysis_row, text="\U0001F4CF Estimate Thickness (FFT)",
                   command=self.run_estimate_thickness).pack(side="left", padx=(0, 10))

        ttk.Button(analysis_row, text="\U0001F4CA Spectral Stats",
                   command=self.run_spectral_stats).pack(side="left", padx=(0, 10))

        self.analysis_result_var = tk.StringVar(value="No analysis run yet.")
        ttk.Label(analysis_frame, textvariable=self.analysis_result_var,
                  wraplength=960, justify="left").pack(side="top", anchor="w", pady=(4, 0))

        analysis_row2 = ttk.Frame(analysis_frame)
        analysis_row2.pack(side="top", fill="x", pady=(6, 0))

        ttk.Button(analysis_row2, text="\U0001F4C8 Detect Bands",
                   command=self.run_detect_bands).pack(side="left", padx=(0, 10))
        ttk.Button(analysis_row2, text="\U0001F522 Spectral Moments",
                   command=self.run_spectral_moments).pack(side="left", padx=(0, 10))
        ttk.Button(analysis_row2, text="\U0001F4C9 Show Derivative",
                   command=self.run_show_derivative).pack(side="left", padx=(0, 10))
        ttk.Button(analysis_row2, text="\U0001F52C Absorbance View",
                   command=self.run_absorbance_view).pack(side="left", padx=(0, 10))

        analysis_row3 = ttk.Frame(analysis_frame)
        analysis_row3.pack(side="top", fill="x", pady=(4, 0))
        ttk.Label(analysis_row3, text="Band ratio: \u03bbA").pack(side="left")
        self.band_ratio_a_var = tk.StringVar(value="500")
        ttk.Entry(analysis_row3, textvariable=self.band_ratio_a_var, width=7).pack(side="left", padx=(2, 8))
        ttk.Label(analysis_row3, text="\u03bbB").pack(side="left")
        self.band_ratio_b_var = tk.StringVar(value="600")
        ttk.Entry(analysis_row3, textvariable=self.band_ratio_b_var, width=7).pack(side="left", padx=(2, 8))
        ttk.Button(analysis_row3, text="Compute Ratio", command=self.run_band_ratio).pack(side="left")

        # ---- Plot area ----------------------------------------------------
        plot_frame = ttk.Frame(self)
        plot_frame.pack(side="top", fill="both", expand=True, padx=10, pady=(0, 5))

        self.fig = Figure(figsize=(6, 4), dpi=100)
        self.ax = self.fig.add_subplot(111)
        self.ax.set_xlabel("Wavelength (nm)")
        self.ax.set_ylabel("Intensity (counts)")
        self.ax.set_title("No data yet \u2014 connect and start streaming")
        self.line, = self.ax.plot([], [], lw=1.2)
        self.fig.tight_layout()

        self.canvas = FigureCanvasTkAgg(self.fig, master=plot_frame)
        self.canvas.draw()
        self.canvas.get_tk_widget().pack(side="top", fill="both", expand=True)

        toolbar = NavigationToolbar2Tk(self.canvas, plot_frame)
        toolbar.update()

        # ---- Status bar -----------------------------------------------------
        self.status_var = tk.StringVar(value="Not connected.")
        status_bar = ttk.Label(self, textvariable=self.status_var, style="Status.TLabel",
                                anchor="w", relief="sunken", padding=4)
        status_bar.pack(side="bottom", fill="x")

    # ------------------------------------------------------- connection ---
    def toggle_connect(self):
        if self.spec is None:
            self.connect()
        else:
            self.disconnect()

    def connect(self):
        try:
            devices = sb.list_devices()
            if not devices:
                messagebox.showerror("No device found",
                                      "No Ocean Optics spectrometer was detected.\n\n"
                                      "Check the USB cable, and make sure the driver/udev "
                                      "setup step (seabreeze_os_setup) has been run.")
                return
            self.spec = sb.Spectrometer(devices[0])
            self.apply_integration_time()  # push the current UI value to the device

            self.connect_btn.config(text="\u274C Disconnect")
            self.stream_btn.config(state="normal")
            self.acquire_btn.config(state="normal")
            self.dark_btn.config(state="normal")
            self.subtract_chk.config(state="normal")
            self.reference_btn.config(state="normal")

            self.status_var.set(
                f"Connected: {self.spec.model}  |  Serial: {self.spec.serial_number}  |  "
                f"Wavelength range: {self.spec.wavelengths().min():.1f}\u2013"
                f"{self.spec.wavelengths().max():.1f} nm"
            )
        except Exception as exc:
            messagebox.showerror("Connection failed", str(exc))
            self.spec = None

    def disconnect(self):
        if self.is_streaming:
            self.toggle_streaming()
        if self.schedule_thread is not None:
            self.stop_schedule()
        if self.spec is not None:
            try:
                self.spec.close()
            except Exception:
                pass
        self.spec = None
        self.connect_btn.config(text="\U0001F50C Connect")
        self.stream_btn.config(state="disabled")
        self.acquire_btn.config(state="disabled")
        self.dark_btn.config(state="disabled")
        self.subtract_chk.config(state="disabled")
        self.reference_btn.config(state="disabled")
        self.status_var.set("Disconnected.")

    # ------------------------------------------------------ acquisition ---
    def apply_integration_time(self):
        if self.spec is None:
            return
        try:
            micros = int(float(self.integration_var.get()))
            self.spec.integration_time_micros(micros)
        except Exception as exc:
            messagebox.showerror("Invalid integration time", str(exc))

    def toggle_streaming(self):
        if not self.is_streaming:
            self.is_streaming = True
            self.stream_btn.config(text="\u23F9 Stop Live")
            self.acq_thread = AcquisitionThread(self.spec, self.data_queue)
            self.acq_thread.start()
        else:
            self.is_streaming = False
            self.stream_btn.config(text="\u25B6 Start Live")
            if self.acq_thread is not None:
                self.acq_thread.stop()
                self.acq_thread = None

    def acquire_single(self):
        if self.spec is None:
            return
        try:
            n_avg = max(1, int(float(self.avg_var.get())))
        except ValueError:
            n_avg = 1
        try:
            wavelengths = self.spec.wavelengths()
            acc = np.zeros_like(wavelengths, dtype=np.float64)
            for _ in range(n_avg):
                _, intensities = self.spec.spectrum(correct_dark_counts=False)
                acc += intensities
            acc /= n_avg
            self._update_plot(wavelengths, acc, single_shot=True)
        except Exception as exc:
            messagebox.showerror("Acquisition failed", str(exc))

    def capture_dark(self):
        if self.spec is None:
            return
        if not messagebox.askokcancel(
            "Capture dark spectrum",
            "Block all light from reaching the detector (cap the probe / close the shutter), "
            "then click OK to record the dark spectrum."
        ):
            return
        try:
            _, intensities = self.spec.spectrum(correct_dark_counts=False)
            self.dark_spectrum = intensities.copy()
            self.status_var.set("Dark spectrum captured. Enable 'Subtract dark' to apply it.")
        except Exception as exc:
            messagebox.showerror("Dark capture failed", str(exc))

    MODE_LABELS = {
        "transmittance": "Transmittance (S21/S12)",
        "reflectance_front": "Reflectance, front (S11)",
        "reflectance_back": "Reflectance, back (S22)",
    }

    def _reference_status_text(self):
        parts = []
        for k in ("transmittance", "reflectance_front", "reflectance_back"):
            mark = "\u2713" if self.reference_spectra.get(k) is not None else "\u2717"
            parts.append(f"{k}:{mark}")
        return "References captured -- " + "  ".join(parts)

    def _sample_status_text(self):
        parts = []
        for k in ("transmittance", "reflectance_front", "reflectance_back"):
            mark = "\u2713" if self.captured_samples.get(k) is not None else "\u2717"
            parts.append(f"{k}:{mark}")
        return "Samples captured -- " + "  ".join(parts)

    def capture_reference(self):
        if self.spec is None:
            return
        ref_type = self.reference_capture_type.get()
        label = self.MODE_LABELS.get(ref_type, ref_type)
        if not messagebox.askokcancel(
            "Capture reference spectrum",
            f"Capturing reference for: {label}\n\n"
            "Place your reference standard in the beam path:\n"
            "  \u2022 open beam / blank substrate, for transmittance\n"
            "  \u2022 a reflectance standard or mirror, at the appropriate side, for reflectance\n\n"
            "Then click OK to record it."
        ):
            return
        try:
            _, intensities = self.spec.spectrum(correct_dark_counts=False)
            self.reference_spectra[ref_type] = intensities.copy()
            self.reference_status_var.set(self._reference_status_text())
            self.status_var.set(f"Reference captured for {label}.")
        except Exception as exc:
            messagebox.showerror("Reference capture failed", str(exc))

    def capture_sample_as(self):
        if self.last_wavelengths is None or self._last_raw_intensities is None:
            messagebox.showinfo("No spectrum", "Acquire or stream a spectrum first, then capture it as a sample.")
            return
        if not self._raw_data_is_true_counts:
            messagebox.showwarning(
                "Can't capture as S-parameter sample",
                "The current spectrum is already processed (loaded as "
                f"'{self.last_mode}', not raw counts), so it can't be combined with a "
                "dark/reference spectrum for S-parameter export. Load a raw-counts CSV, "
                "or acquire live, instead."
            )
            return
        sample_type = self.sample_capture_type.get()
        label = self.MODE_LABELS.get(sample_type, sample_type)
        self.captured_samples[sample_type] = (self.last_wavelengths.copy(), self._last_raw_intensities.copy())
        self.sample_status_var.set(self._sample_status_text())
        self.status_var.set(f"Current reading captured as the {label} sample.")

    def export_s_parameters(self):
        available = {k: v for k, v in self.captured_samples.items() if v is not None}
        if not available:
            messagebox.showinfo(
                "Nothing to export",
                "No S-parameter samples captured yet. Acquire a spectrum, then use "
                "'Capture Sample' for each configuration (transmittance / reflectance "
                "front / reflectance back) you have measured."
            )
            return

        # Use whichever captured sample's wavelength axis is available first;
        # all should share the same grid since they're from the same instrument.
        wavelengths = next(iter(available.values()))[0]
        dark = self.dark_spectrum if self.dark_spectrum is not None else np.zeros_like(wavelengths)
        try:
            ref_pct = float(self.reference_pct_var.get()) / 100.0
        except ValueError:
            ref_pct = 1.0

        column_map = {
            "reflectance_front": "S11_reflectance_front_pct",
            "transmittance": "S21_S12_transmittance_pct",
            "reflectance_back": "S22_reflectance_back_pct",
        }
        results = {}
        skipped = []
        for s_type, (wl, raw) in available.items():
            reference = self.reference_spectra.get(s_type)
            if reference is None:
                skipped.append(s_type)
                continue
            results[column_map[s_type]] = compute_ratio_spectrum(raw, dark, reference, ref_pct) * 100.0

        if not results:
            messagebox.showwarning(
                "No references available",
                "Sample(s) captured, but no matching reference spectrum has been captured yet "
                "for any of them -- capture the corresponding reference(s) first."
            )
            return

        path = filedialog.asksaveasfilename(
            defaultextension=".csv",
            filetypes=[("CSV files", "*.csv")],
            initialfile=f"sparams_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv",
        )
        if not path:
            return

        all_columns = ["S11_reflectance_front_pct", "S21_S12_transmittance_pct", "S22_reflectance_back_pct"]
        try:
            with open(path, "w", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(["wavelength_nm"] + all_columns)
                for i, w in enumerate(wavelengths):
                    row = [f"{w:.4f}"]
                    for col in all_columns:
                        if col in results:
                            row.append(f"{results[col][i]:.4f}")
                        else:
                            row.append("")  # not captured / no reference -- left blank, not fabricated
                    writer.writerow(row)
            note = f" (skipped, no reference: {', '.join(skipped)})" if skipped else ""
            self.status_var.set(f"Saved S-parameters to {path}{note}")
        except Exception as exc:
            messagebox.showerror("Export failed", str(exc))

    def _on_mode_changed(self):
        mode = self.spectrum_mode.get()
        if not self._raw_data_is_true_counts:
            messagebox.showwarning(
                "Loaded spectrum is already processed",
                f"This spectrum was loaded already in '{self.last_mode}' form and can't be "
                "reprocessed into a different mode. Load a raw-counts CSV (or acquire live) "
                "if you need mode switching."
            )
            self.spectrum_mode.set(self.last_mode)
            return
        if mode != "raw" and self.reference_spectra.get(mode) is None:
            label = self.MODE_LABELS.get(mode, mode)
            messagebox.showwarning(
                "No reference captured",
                f"{label} needs its reference spectrum captured first (reference type "
                f"'{mode}'). Staying in raw mode for now."
            )
            self.spectrum_mode.set("raw")
            return
        # Re-render the currently displayed spectrum in the new mode, if any.
        if self.last_wavelengths is not None and self._last_raw_intensities is not None:
            self._update_plot(self.last_wavelengths, self._last_raw_intensities,
                               single_shot=self._last_single_shot)

    # ---------------------------------------------------- scheduled run ---
    def open_schedule_dialog(self):
        dialog = ScheduleConfigDialog(self, initial=self.schedule_config)
        if dialog.result is not None:
            self.schedule_config = dialog.result
            unit = self.schedule_config["interval_unit"]
            val = self.schedule_config["interval_value"]
            stop_desc = (f"{self.schedule_config['count']} acquisitions"
                         if self.schedule_config["stop_mode"] == "count" else "until stopped")
            output_mode = self.schedule_config["mode"]
            self.schedule_status_var.set(
                f"Configured: every {val:g} {unit}, {stop_desc}, output={output_mode}, saving to "
                f"{self.schedule_config['folder']}"
            )
            self.schedule_toggle_btn.config(state="normal")

    def toggle_schedule(self):
        if self.schedule_thread is None:
            self.start_schedule()
        else:
            self.stop_schedule()

    def start_schedule(self):
        if self.spec is None:
            messagebox.showerror("Not connected", "Connect to the spectrometer before starting a schedule.")
            return
        if self.schedule_config is None:
            return
        self.schedule_saved_count = 0
        self.schedule_log.delete(0, tk.END)
        try:
            ref_pct = float(self.reference_pct_var.get())
        except ValueError:
            ref_pct = 100.0
        schedule_mode = self.schedule_config.get("mode", "raw")
        reference_for_mode = self.reference_spectra.get(schedule_mode) if schedule_mode != "raw" else None
        # Pass dark/reference unconditionally -- the thread's mode-specific
        # logic decides how to use them (raw mode honors the "subtract
        # dark" checkbox; transmittance/reflectance always use dark
        # correction when available, since it matters for ratio accuracy
        # regardless of that checkbox's state).
        self.schedule_thread = ScheduledAcquisitionThread(
            self.spec, self.schedule_config, self.schedule_queue,
            dark_spectrum=self.dark_spectrum,
            reference_spectrum=reference_for_mode,
            reference_pct=ref_pct,
        )
        self.schedule_thread.start()
        self.schedule_toggle_btn.config(text="\u23F9 Stop Schedule")
        self.schedule_status_var.set("Schedule running...")

    def stop_schedule(self):
        if self.schedule_thread is not None:
            self.schedule_thread.stop()
            self.schedule_thread = None
        self.schedule_toggle_btn.config(text="\u25B6 Start Schedule")
        self.schedule_status_var.set(f"Schedule stopped. {self.schedule_saved_count} saved this run.")
        self.schedule_next_run_at = None

    def _poll_schedule_queue(self):
        try:
            while True:
                item = self.schedule_queue.get_nowait()
                kind = item[0]
                if kind == "saved":
                    _, path, peak, index = item
                    self.schedule_saved_count = index
                    fname = os.path.basename(path)
                    output_mode = self.schedule_config["mode"] if self.schedule_config else "raw"
                    unit = "%" if output_mode != "raw" else " counts"
                    peak_str = f"{peak:.1f}{unit}" if output_mode != "raw" else f"{peak:.0f}{unit}"
                    self.schedule_log.insert(
                        tk.END, f"[{datetime.now().strftime('%H:%M:%S')}] #{index}  {fname}  (peak {peak_str})"
                    )
                    self.schedule_log.see(tk.END)
                elif kind == "next_run":
                    self.schedule_next_run_at = item[1]
                elif kind == "done":
                    self.schedule_log.insert(tk.END, f"Schedule complete: {item[1]} acquisitions saved.")
                    self.schedule_log.see(tk.END)
                    self.schedule_thread = None
                    self.schedule_toggle_btn.config(text="\u25B6 Start Schedule")
                    self.schedule_next_run_at = None
                elif kind == "error":
                    self.schedule_log.insert(tk.END, f"ERROR: {item[1]}")
                    self.schedule_log.see(tk.END)
                    self.schedule_thread = None
                    self.schedule_toggle_btn.config(text="\u25B6 Start Schedule")
                    self.schedule_next_run_at = None
                    messagebox.showerror("Scheduled acquisition failed", item[1])
        except queue.Empty:
            pass

        # Live countdown to the next scheduled acquisition, if running.
        if self.schedule_thread is not None and self.schedule_next_run_at is not None:
            remaining = max(0, self.schedule_next_run_at - time.time())
            mins, secs = divmod(int(remaining), 60)
            self.schedule_status_var.set(
                f"Schedule running \u2014 {self.schedule_saved_count} saved \u2014 "
                f"next acquisition in {mins:02d}:{secs:02d}"
            )

        self.after(500, self._poll_schedule_queue)

    # ------------------------------------------------------- queue poll ---
    def _poll_queue(self):
        try:
            while True:
                item = self.data_queue.get_nowait()
                if isinstance(item, tuple) and len(item) == 2 and isinstance(item[0], str) and item[0] == "__error__":
                    self.is_streaming = False
                    self.stream_btn.config(text="\u25B6 Start Live")
                    messagebox.showerror("Streaming error", item[1])
                    break
                wavelengths, intensities = item
                self._update_plot(wavelengths, intensities, single_shot=False)
        except queue.Empty:
            pass
        self.after(50, self._poll_queue)

    # -------------------------------------------------------- plotting ---
    def _update_plot(self, wavelengths, intensities, single_shot):
        raw_intensities = np.asarray(intensities, dtype=np.float64)
        self._last_raw_intensities = raw_intensities
        self._last_single_shot = single_shot
        self._raw_data_is_true_counts = True

        mode = self.spectrum_mode.get()
        saturation_note = ""
        max_raw = raw_intensities.max() if len(raw_intensities) else 0
        if max_raw > 64000:
            saturation_note = "  \u26A0 NEAR SATURATION"

        if mode == "raw":
            display_values = raw_intensities.copy()
            if self.subtract_dark.get() and self.dark_spectrum is not None:
                display_values = display_values - self.dark_spectrum
            ylabel = "Intensity (counts)"
            peak_label = f"peak: {display_values.max():.0f} counts" if len(display_values) else "peak: n/a"
        else:
            reference = self.reference_spectra.get(mode)
            if reference is None:
                # Defensive fallback -- shouldn't normally happen since
                # _on_mode_changed already guards mode selection, but avoid
                # crashing the plot-update path (called every live-stream
                # frame) if it does.
                mode = "raw"
                display_values = raw_intensities.copy()
                if self.subtract_dark.get() and self.dark_spectrum is not None:
                    display_values = display_values - self.dark_spectrum
                ylabel = "Intensity (counts)"
                peak_label = f"peak: {display_values.max():.0f} counts" if len(display_values) else "peak: n/a"
            else:
                dark = self.dark_spectrum if self.dark_spectrum is not None else np.zeros_like(raw_intensities)
                try:
                    ref_pct = float(self.reference_pct_var.get())
                except ValueError:
                    ref_pct = 100.0
                display_values = compute_ratio_spectrum(
                    raw_intensities, dark, reference, ref_pct / 100.0
                ) * 100.0
                ylabel = f"{self.MODE_LABELS.get(mode, mode)} (%)"
                finite = display_values[np.isfinite(display_values)]
                peak_label = f"peak: {finite.max():.1f}%" if len(finite) else "peak: n/a"

        self.last_wavelengths = wavelengths
        self.last_intensities = display_values
        self.last_mode = mode
        self._clear_fringe_markers()

        self.line.set_data(wavelengths, display_values)
        self.ax.set_ylabel(ylabel)
        self.ax.relim()
        self.ax.autoscale_view()

        title = "Single acquisition" if single_shot else "Live spectrum"
        self.ax.set_title(f"{title} ({mode})  \u2014  {peak_label}{saturation_note}")

        self.canvas.draw_idle()
        self.status_var.set(
            f"{'Snapshot' if single_shot else 'Streaming'} ({mode}) \u2014 "
            f"{peak_label}{saturation_note}  |  {time.strftime('%H:%M:%S')}"
        )

    # ------------------------------------------------------------ saving ---
    def save_csv(self):
        if self.last_wavelengths is None:
            messagebox.showinfo("Nothing to save", "Acquire or stream a spectrum first.")
            return
        column_names = {
            "raw": "intensity_counts",
            "transmittance": "transmittance_pct",
            "reflectance_front": "reflectance_front_pct",
            "reflectance_back": "reflectance_back_pct",
        }
        value_column = column_names.get(self.last_mode, "intensity_counts")
        path = filedialog.asksaveasfilename(
            defaultextension=".csv",
            filetypes=[("CSV files", "*.csv")],
            initialfile=f"{self.last_mode}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv",
        )
        if not path:
            return
        try:
            with open(path, "w", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(["wavelength_nm", value_column])
                for w, i in zip(self.last_wavelengths, self.last_intensities):
                    writer.writerow([f"{w:.4f}", f"{i:.4f}"])
            self.status_var.set(f"Saved CSV to {path}")
        except Exception as exc:
            messagebox.showerror("Save failed", str(exc))

    def _infer_mode_from_column_name(self, col_name):
        col = (col_name or "").strip().lower()
        if "transmittance" in col:
            return "transmittance"
        if "reflectance" in col and "back" in col:
            return "reflectance_back"
        if "reflectance" in col:
            # covers "reflectance_front_pct" and a bare "reflectance_pct"
            # from an older/external file -- default the ambiguous case
            # to front, the more common single-side measurement.
            return "reflectance_front"
        return "raw"

    def load_csv(self):
        path = filedialog.askopenfilename(
            filetypes=[("CSV files", "*.csv"), ("All files", "*.*")]
        )
        if not path:
            return

        try:
            wavelengths, values, value_col_name = parse_two_column_csv(path)
        except Exception as exc:
            messagebox.showerror("Load failed", str(exc))
            return

        mode = self._infer_mode_from_column_name(value_col_name)

        if mode == "raw":
            # Genuinely raw counts -- full parity with a live acquisition:
            # mode-switching, Capture Sample, everything works normally.
            self.spectrum_mode.set("raw")
            self._update_plot(wavelengths, values, single_shot=True)
        else:
            # Already-computed transmittance/reflectance -- display as-is,
            # but flag it as non-raw so mode-switching and S-parameter
            # capture are correctly blocked (see _on_mode_changed /
            # capture_sample_as) rather than silently reprocessing
            # already-converted percentages as if they were counts.
            self.last_wavelengths = wavelengths
            self.last_intensities = values
            self._last_raw_intensities = values
            self._last_single_shot = True
            self.last_mode = mode
            self.spectrum_mode.set(mode)
            self._raw_data_is_true_counts = False
            self._clear_fringe_markers()

            self.line.set_data(wavelengths, values)
            self.ax.set_ylabel(f"{self.MODE_LABELS.get(mode, mode)} (%)")
            self.ax.relim()
            self.ax.autoscale_view()
            self.ax.set_title(f"Loaded: {os.path.basename(path)}  ({mode})")
            self.canvas.draw_idle()

        self.status_var.set(
            f"Loaded {len(wavelengths)} points from {os.path.basename(path)}  "
            f"(column '{value_col_name}' \u2192 mode '{mode}')"
        )

    def combine_scans(self):
        """Combine several (wavelength, value) scan CSVs into one wide
        table: a single wl1 column plus counts1..countsN, one per input
        file -- matching the layout of an existing 'cumulative' export
        (wl1, counts1, counts2, ...)."""
        paths = filedialog.askopenfilenames(
            title="Select scan CSV files to combine",
            filetypes=[("CSV files", "*.csv"), ("All files", "*.*")]
        )
        if not paths:
            return
        if len(paths) < 2:
            messagebox.showinfo("Select multiple files",
                                 "Select two or more CSV files to combine.")
            return

        scans = []
        for p in paths:
            try:
                wl, val, _ = parse_two_column_csv(p)
            except Exception as exc:
                messagebox.showerror("Load failed", f"Could not load {os.path.basename(p)}:\n{exc}")
                return
            scans.append((os.path.basename(p), wl, val))

        # Sort by filename so the combined columns land in a predictable,
        # human-sensible order (e.g. timestamped filenames sort chronologically).
        scans.sort(key=lambda s: s[0])

        # Use the first scan's wavelength axis as the canonical wl1 column.
        # Later scans are used directly if their wavelength grid matches
        # closely (the normal case -- same instrument, same session); if
        # not, they're interpolated onto the reference grid and flagged,
        # rather than silently assuming every file lines up exactly.
        ref_wl = scans[0][1]
        columns = {"wl1": ref_wl}
        interpolated = []
        for i, (fname, wl, val) in enumerate(scans, start=1):
            same_grid = (len(wl) == len(ref_wl)) and np.allclose(wl, ref_wl, atol=0.01)
            if same_grid:
                aligned = val
            else:
                aligned = np.interp(ref_wl, wl, val)
                interpolated.append(fname)
            columns[f"counts{i}"] = aligned

        df = pd.DataFrame(columns)

        save_path = filedialog.asksaveasfilename(
            defaultextension=".xlsx",
            filetypes=[("Excel files", "*.xlsx"), ("CSV files", "*.csv")],
            initialfile=f"cumulative_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx",
        )
        if not save_path:
            return

        try:
            if save_path.lower().endswith(".csv"):
                df.to_csv(save_path, index=False)
            else:
                df.to_excel(save_path, index=False)
        except Exception as exc:
            messagebox.showerror("Save failed", str(exc))
            return

        note = (f"  (interpolated onto scan 1's wavelength grid: {', '.join(interpolated)})"
                if interpolated else "")
        self.status_var.set(f"Combined {len(scans)} scans into {save_path}{note}")
        if interpolated:
            messagebox.showwarning(
                "Some scans were interpolated",
                "These scans didn't share scan 1's exact wavelength grid and were "
                f"interpolated onto it instead:\n\n{chr(10).join(interpolated)}\n\n"
                "Combined file was still saved."
            )

    def save_png(self):
        path = filedialog.asksaveasfilename(
            defaultextension=".png",
            filetypes=[("PNG image", "*.png")],
            initialfile=f"spectrum_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png",
        )
        if not path:
            return
        try:
            self.fig.savefig(path, dpi=150)
            self.status_var.set(f"Saved plot to {path}")
        except Exception as exc:
            messagebox.showerror("Save failed", str(exc))

    # ------------------------------------------------------------ analysis ---
    def _current_spectrum_or_warn(self):
        if self.last_wavelengths is None or self.last_intensities is None:
            messagebox.showinfo("No spectrum", "Acquire or stream a spectrum first.")
            return None, None
        return self.last_wavelengths, self.last_intensities

    def _clear_fringe_markers(self):
        if hasattr(self, "_fringe_markers"):
            for artist in self._fringe_markers:
                artist.remove()
        self._fringe_markers = []

    def run_find_fringes(self):
        wl, I = self._current_spectrum_or_warn()
        if wl is None:
            return
        try:
            peaks, valleys = find_fringes(wl, I)
        except Exception as exc:
            messagebox.showerror("Fringe detection failed", str(exc))
            return

        self._clear_fringe_markers()
        if len(peaks):
            peak_vals = np.interp(peaks, wl, I)
            self._fringe_markers.append(
                self.ax.scatter(peaks, peak_vals, marker="^", color="red", s=40, zorder=5, label="peak")
            )
        if len(valleys):
            valley_vals = np.interp(valleys, wl, I)
            self._fringe_markers.append(
                self.ax.scatter(valleys, valley_vals, marker="v", color="blue", s=40, zorder=5, label="valley")
            )
        self.canvas.draw_idle()

        self.analysis_result_var.set(
            f"Found {len(peaks)} peak(s) at {np.round(peaks, 1).tolist()} nm and "
            f"{len(valleys)} valley(s) at {np.round(valleys, 1).tolist()} nm."
        )

    def run_estimate_thickness(self):
        wl, I = self._current_spectrum_or_warn()
        if wl is None:
            return
        try:
            n = float(self.film_index_var.get())
            if n <= 0:
                raise ValueError
        except ValueError:
            messagebox.showerror("Invalid index", "Film refractive index must be a positive number.")
            return

        thickness = estimate_thickness_fft(wl, I, n)
        if thickness is None:
            self.analysis_result_var.set(
                "Could not estimate thickness -- spectrum may be too short, too flat, "
                "or not show a clear fringe pattern."
            )
            return
        self.analysis_result_var.set(
            f"Estimated film thickness: {thickness:.1f} nm  (assuming n = {n:g}, constant over range). "
            f"Note: this assumes a single, non-dispersive layer -- treat as a quick-look estimate."
        )

    def run_spectral_stats(self):
        wl, I = self._current_spectrum_or_warn()
        if wl is None:
            return
        try:
            stats = spectral_summary_stats(wl, I)
        except Exception as exc:
            messagebox.showerror("Analysis failed", str(exc))
            return

        fwhm_str = f"{stats['fwhm_nm']:.2f} nm" if stats["fwhm_nm"] is not None else "n/a"
        self.analysis_result_var.set(
            f"Peak: {stats['peak_wavelength_nm']:.1f} nm ({stats['peak_intensity']:.0f} counts)  |  "
            f"FWHM: {fwhm_str}  |  mean: {stats['mean_intensity']:.1f}  |  "
            f"std: {stats['std_intensity']:.1f}  |  SNR (edge-region estimate): {stats['snr_estimate']:.1f}"
        )

    def run_detect_bands(self):
        wl, I = self._current_spectrum_or_warn()
        if wl is None:
            return
        try:
            bands = detect_bands(wl, I)
        except Exception as exc:
            messagebox.showerror("Band detection failed", str(exc))
            return

        self._clear_fringe_markers()
        if bands:
            band_wls = [b["wavelength_nm"] for b in bands]
            band_vals = np.interp(band_wls, wl, I)
            self._fringe_markers.append(
                self.ax.scatter(band_wls, band_vals, marker="*", color="purple", s=90, zorder=6, label="band")
            )
        self.canvas.draw_idle()

        if not bands:
            self.analysis_result_var.set("No bands found above the prominence threshold.")
            return
        top = bands[:5]
        parts = []
        for b in top:
            fwhm_str = f"{b['fwhm_nm']:.1f}nm" if b["fwhm_nm"] is not None else "n/a"
            parts.append(f"{b['wavelength_nm']:.1f}nm (h={b['height']:.2f}, FWHM={fwhm_str})")
        self.analysis_result_var.set(
            f"Found {len(bands)} band(s), top {len(top)} by prominence: " + "; ".join(parts)
        )

    def run_spectral_moments(self):
        wl, I = self._current_spectrum_or_warn()
        if wl is None:
            return
        try:
            m = spectral_moments(wl, I)
        except Exception as exc:
            messagebox.showerror("Analysis failed", str(exc))
            return
        self.analysis_result_var.set(
            f"mean={m['mean']:.3f}  std={m['std']:.3f}  skewness={m['skewness']:.3f}  "
            f"kurtosis={m['kurtosis']:.3f} (excess)  centroid={m['spectral_centroid_nm']:.2f} nm  "
            f"spread={m['spectral_spread_nm']:.2f} nm"
        )

    def run_show_derivative(self):
        wl, I = self._current_spectrum_or_warn()
        if wl is None:
            return
        d1 = spectral_derivative(wl, I, order=1)

        win = tk.Toplevel(self)
        win.title("First derivative")
        fig = Figure(figsize=(6, 4), dpi=100)
        ax = fig.add_subplot(111)
        ax.plot(wl, d1, lw=1, color="darkorange")
        ax.set_xlabel("Wavelength (nm)")
        ax.set_ylabel("d(signal)/d\u03bb")
        ax.set_title("First derivative of the current spectrum")
        fig.tight_layout()
        canvas = FigureCanvasTkAgg(fig, master=win)
        canvas.draw()
        canvas.get_tk_widget().pack(fill="both", expand=True)

    def run_absorbance_view(self):
        wl, I = self._current_spectrum_or_warn()
        if wl is None:
            return
        if self.last_mode != "transmittance":
            messagebox.showinfo(
                "Absorbance needs transmittance",
                "Absorbance (A = -log10 T) is defined relative to transmittance. "
                "Switch Display mode to 'transmittance' first (capture a transmittance "
                "reference if you haven't already)."
            )
            return
        # last_intensities is stored as a percent for T/R modes -- convert
        # back to the 0-1 fraction compute_absorbance expects.
        T_fraction = I / 100.0
        A = compute_absorbance(T_fraction)

        win = tk.Toplevel(self)
        win.title("Absorbance")
        fig = Figure(figsize=(6, 4), dpi=100)
        ax = fig.add_subplot(111)
        ax.plot(wl, A, lw=1, color="darkred")
        ax.set_xlabel("Wavelength (nm)")
        ax.set_ylabel("Absorbance (A = -log10 T)")
        ax.set_title("Absorbance (from current transmittance spectrum)")
        fig.tight_layout()
        canvas = FigureCanvasTkAgg(fig, master=win)
        canvas.draw()
        canvas.get_tk_widget().pack(fill="both", expand=True)

    def run_band_ratio(self):
        wl, I = self._current_spectrum_or_warn()
        if wl is None:
            return
        try:
            wl_a = float(self.band_ratio_a_var.get())
            wl_b = float(self.band_ratio_b_var.get())
        except ValueError:
            messagebox.showerror("Invalid wavelengths", "Enter numeric wavelengths for both \u03bbA and \u03bbB.")
            return
        ratio = band_ratio(wl, I, wl_a, wl_b)
        self.analysis_result_var.set(f"Band ratio [{wl_a:g} nm / {wl_b:g} nm] = {ratio:.4f}")

    # ---------------------------------------------------------- cleanup ---
    def on_close(self):
        self.disconnect()
        self.destroy()


def main():
    app = SpectrometerApp()
    app.protocol("WM_DELETE_WINDOW", app.on_close)
    app.mainloop()


if __name__ == "__main__":
    main()

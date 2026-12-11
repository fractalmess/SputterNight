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
import tkinter as tk
from tkinter import ttk, messagebox, filedialog

import matplotlib
matplotlib.use("TkAgg")
from matplotlib.figure import Figure
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk

from spectral_analysis import estimate_thickness_fft, find_fringes, spectral_summary_stats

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

        btn_frame = ttk.Frame(self)
        btn_frame.grid(row=7, column=0, columnspan=3, pady=(10, 10))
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
        }
        self.destroy()


class ScheduledAcquisitionThread(threading.Thread):
    """Runs periodic acquisitions on a configured interval, saving each one
    straight to disk. Never touches Tk widgets directly -- only reports
    progress back to the GUI thread via a queue, same pattern as
    AcquisitionThread above."""

    def __init__(self, spec, config, log_queue, dark_spectrum=None):
        super().__init__(daemon=True)
        self.spec = spec
        self.config = config
        self.log_queue = log_queue
        self.dark_spectrum = dark_spectrum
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

    def _acquire_and_save(self, index):
        wavelengths = self.spec.wavelengths()
        acc = np.zeros_like(wavelengths, dtype=np.float64)
        for _ in range(self.config["n_avg"]):
            _, intensities = self.spec.spectrum(correct_dark_counts=False)
            acc += intensities
        acc /= self.config["n_avg"]

        if self.config["subtract_dark"] and self.dark_spectrum is not None:
            acc = acc - self.dark_spectrum

        filename = self._next_filename(index)
        path = os.path.join(self.config["folder"], filename)
        with open(path, "w", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["wavelength_nm", "intensity_counts"])
            for w, i in zip(wavelengths, acc):
                writer.writerow([f"{w:.4f}", f"{i:.4f}"])
        return path, float(acc.max()) if len(acc) else 0.0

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

        self.dark_spectrum = None          # stored dark trace (counts)
        self.subtract_dark = tk.BooleanVar(value=False)
        self.is_streaming = False
        self.last_wavelengths = None
        self.last_intensities = None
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

    # ---------------------------------------------------- scheduled run ---
    def open_schedule_dialog(self):
        dialog = ScheduleConfigDialog(self, initial=self.schedule_config)
        if dialog.result is not None:
            self.schedule_config = dialog.result
            unit = self.schedule_config["interval_unit"]
            val = self.schedule_config["interval_value"]
            mode = (f"{self.schedule_config['count']} acquisitions"
                    if self.schedule_config["stop_mode"] == "count" else "until stopped")
            self.schedule_status_var.set(
                f"Configured: every {val:g} {unit}, {mode}, saving to "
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
        dark = self.dark_spectrum if self.schedule_config["subtract_dark"] else None
        self.schedule_thread = ScheduledAcquisitionThread(
            self.spec, self.schedule_config, self.schedule_queue, dark_spectrum=dark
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
                    self.schedule_log.insert(
                        tk.END, f"[{datetime.now().strftime('%H:%M:%S')}] #{index}  {fname}  (peak {peak:.0f} counts)"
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
        intensities = np.asarray(intensities, dtype=np.float64)
        if self.subtract_dark.get() and self.dark_spectrum is not None:
            intensities = intensities - self.dark_spectrum

        self.last_wavelengths = wavelengths
        self.last_intensities = intensities
        self._clear_fringe_markers()

        self.line.set_data(wavelengths, intensities)
        self.ax.relim()
        self.ax.autoscale_view()

        max_counts = intensities.max() if len(intensities) else 0
        saturation_note = "  \u26A0 NEAR SATURATION" if max_counts > 64000 else ""
        title = "Single acquisition" if single_shot else "Live spectrum"
        self.ax.set_title(f"{title}  \u2014  peak: {max_counts:.0f} counts{saturation_note}")

        self.canvas.draw_idle()
        self.status_var.set(
            f"{'Snapshot' if single_shot else 'Streaming'} \u2014 "
            f"peak {max_counts:.0f} counts{saturation_note}  |  "
            f"{time.strftime('%H:%M:%S')}"
        )

    # ------------------------------------------------------------ saving ---
    def save_csv(self):
        if self.last_wavelengths is None:
            messagebox.showinfo("Nothing to save", "Acquire or stream a spectrum first.")
            return
        path = filedialog.asksaveasfilename(
            defaultextension=".csv",
            filetypes=[("CSV files", "*.csv")],
            initialfile=f"spectrum_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv",
        )
        if not path:
            return
        try:
            with open(path, "w", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(["wavelength_nm", "intensity_counts"])
                for w, i in zip(self.last_wavelengths, self.last_intensities):
                    writer.writerow([f"{w:.4f}", f"{i:.4f}"])
            self.status_var.set(f"Saved CSV to {path}")
        except Exception as exc:
            messagebox.showerror("Save failed", str(exc))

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

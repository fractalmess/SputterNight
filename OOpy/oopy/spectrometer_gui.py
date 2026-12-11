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

        self._build_style()
        self._build_layout()
        self._poll_queue()  # start the periodic queue-checker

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

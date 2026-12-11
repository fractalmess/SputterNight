"""
light_source_test_gui.py
=========================

Adds a "Light Source Test" dialog styled like ScheduleConfigDialog in
spectrometer_gui.py. It opens pre-filled with DEFAULT_CONFIG, so the
whole test is a single click on "Run Test" -- the settings fields are
there for when you need to change something, not required.

Wiring this into the existing app (see integration notes at the bottom
of this file / the reply that shipped with it).
"""

import queue
import tkinter as tk
from tkinter import ttk, messagebox

from light_source_test import DEFAULT_CONFIG, LightSourceTestThread


class LightSourceTestDialog(tk.Toplevel):
    """Pre-filled settings + a Run button. Runs the sweep in a background
    thread and shows live progress; never blocks the Tk event loop."""

    def __init__(self, parent, mono_factory, spec_getter, initial=None):
        """
        mono_factory : callable() -> a MonochromatorCS130B-like object
            Called once when Run is pressed, so the dialog doesn't need
            to hold a live connection while just sitting open.
        spec_getter : callable() -> a connected seabreeze spectrometer
            (or a fake with the same .wavelengths()/.spectrum() interface),
            or None if not connected -- checked before allowing Run.
        """
        super().__init__(parent)
        self.title("Light Source Test")
        self.resizable(False, False)
        self.mono_factory = mono_factory
        self.spec_getter = spec_getter
        self.thread = None
        self.log_queue = queue.Queue()

        cfg = {**DEFAULT_CONFIG, **(initial or {})}
        pad = {"padx": 10, "pady": 6}

        ttk.Label(self, text="Start wavelength (nm):").grid(row=0, column=0, sticky="w", **pad)
        self.start_var = tk.StringVar(value=str(cfg["start_wavelength_nm"]))
        ttk.Entry(self, textvariable=self.start_var, width=10).grid(row=0, column=1, sticky="w", **pad)

        ttk.Label(self, text="Stop wavelength (nm):").grid(row=1, column=0, sticky="w", **pad)
        self.stop_var = tk.StringVar(value=str(cfg["stop_wavelength_nm"]))
        ttk.Entry(self, textvariable=self.stop_var, width=10).grid(row=1, column=1, sticky="w", **pad)

        ttk.Label(self, text="Number of steps:").grid(row=2, column=0, sticky="w", **pad)
        self.steps_var = tk.StringVar(value=str(cfg["n_steps"]))
        ttk.Entry(self, textvariable=self.steps_var, width=10).grid(row=2, column=1, sticky="w", **pad)
        ttk.Label(self, text="(default 10, evenly spaced across the band)",
                  foreground="#666").grid(row=2, column=2, sticky="w", padx=(0, 10))

        ttk.Label(self, text="Grating:").grid(row=3, column=0, sticky="w", **pad)
        self.grating_var = tk.StringVar(value=str(cfg["grating"]))
        ttk.Combobox(self, textvariable=self.grating_var, state="readonly", width=8,
                     values=["1", "2", "3"]).grid(row=3, column=1, sticky="w", **pad)

        ttk.Label(self, text="Settle time (s):").grid(row=4, column=0, sticky="w", **pad)
        self.settle_var = tk.StringVar(value=str(cfg["settle_time_s"]))
        ttk.Entry(self, textvariable=self.settle_var, width=10).grid(row=4, column=1, sticky="w", **pad)

        ttk.Label(self, text="Scans to average per step:").grid(row=5, column=0, sticky="w", **pad)
        self.avg_var = tk.StringVar(value=str(cfg["n_avg"]))
        ttk.Entry(self, textvariable=self.avg_var, width=10).grid(row=5, column=1, sticky="w", **pad)

        ttk.Label(self, text="Save folder:").grid(row=6, column=0, sticky="w", **pad)
        self.folder_var = tk.StringVar(value=cfg["folder"])
        ttk.Entry(self, textvariable=self.folder_var, width=32).grid(row=6, column=1, columnspan=2, sticky="w", **pad)

        btn_frame = ttk.Frame(self)
        btn_frame.grid(row=7, column=0, columnspan=3, pady=(6, 4))
        self.run_btn = ttk.Button(btn_frame, text="\u25B6 Run Test", command=self._on_run)
        self.run_btn.pack(side="left", padx=6)
        ttk.Button(btn_frame, text="Close", command=self._on_close).pack(side="left", padx=6)

        self.progress = ttk.Progressbar(self, orient="horizontal", length=340, mode="determinate")
        self.progress.grid(row=8, column=0, columnspan=3, padx=10, pady=(4, 2))

        self.status_var = tk.StringVar(value="Ready.")
        ttk.Label(self, textvariable=self.status_var, wraplength=360, justify="left").grid(
            row=9, column=0, columnspan=3, sticky="w", padx=10, pady=(0, 10)
        )

        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # -------------------------------------------------------------- run ---
    def _read_config(self):
        try:
            start = float(self.start_var.get())
            stop = float(self.stop_var.get())
            n_steps = int(self.steps_var.get())
            settle = float(self.settle_var.get())
            n_avg = int(self.avg_var.get())
        except ValueError:
            messagebox.showerror("Invalid input", "Wavelengths, steps, settle time and "
                                  "averages must be numeric.", parent=self)
            return None
        if n_steps < 2:
            messagebox.showerror("Invalid input", "Number of steps must be at least 2.", parent=self)
            return None
        if stop <= start:
            messagebox.showerror("Invalid input", "Stop wavelength must be greater than "
                                  "start wavelength.", parent=self)
            return None
        folder = self.folder_var.get().strip()
        if not folder:
            messagebox.showerror("Invalid input", "Please provide a save folder.", parent=self)
            return None
        return {
            "start_wavelength_nm": start,
            "stop_wavelength_nm": stop,
            "n_steps": n_steps,
            "grating": int(self.grating_var.get()),
            "settle_time_s": settle,
            "n_avg": n_avg,
            "folder": folder,
        }

    def _on_run(self):
        if self.thread is not None and self.thread.is_alive():
            messagebox.showinfo("Already running", "A test is already in progress.", parent=self)
            return

        spec = self.spec_getter()
        if spec is None:
            messagebox.showerror("Not connected", "Connect the spectrometer before running "
                                  "the light source test.", parent=self)
            return

        cfg = self._read_config()
        if cfg is None:
            return

        try:
            mono = self.mono_factory()
        except Exception as exc:
            messagebox.showerror("Monochromator error", f"Could not open the monochromator:\n{exc}",
                                  parent=self)
            return

        self.progress.config(maximum=cfg["n_steps"], value=0)
        self.status_var.set("Starting...")
        self.run_btn.config(state="disabled")

        self.log_queue = queue.Queue()
        self.thread = LightSourceTestThread(mono, spec, cfg, self.log_queue)
        self.thread.start()
        self.after(100, self._poll_queue)

    def _poll_queue(self):
        try:
            while True:
                msg = self.log_queue.get_nowait()
                kind = msg[0]
                if kind == "step_start":
                    _, i, target_wl = msg
                    self.status_var.set(f"Step {i + 1}/{self.progress['maximum']}: "
                                         f"moving to {target_wl:.1f} nm...")
                elif kind == "step_done":
                    _, i, row = msg
                    self.progress.config(value=i + 1)
                    self.status_var.set(
                        f"Step {i + 1}/{self.progress['maximum']} done -- "
                        f"target {row['target_wavelength_nm']:.1f} nm, "
                        f"peak {row['peak_intensity']:.0f} counts at "
                        f"{row['measured_peak_wavelength_nm']:.1f} nm"
                    )
                elif kind == "done":
                    _, run_folder = msg
                    self.status_var.set(f"Done. Results saved to:\n{run_folder}")
                    self.run_btn.config(state="normal")
                    return
                elif kind == "error":
                    _, message = msg
                    self.status_var.set(f"Error: {message}")
                    messagebox.showerror("Test failed", message, parent=self)
                    self.run_btn.config(state="normal")
                    return
        except queue.Empty:
            pass
        self.after(100, self._poll_queue)

    def _on_close(self):
        if self.thread is not None and self.thread.is_alive():
            self.thread.stop()
        self.destroy()

#!/usr/bin/env python3
"""
Manufacturing Traveller — desktop app
--------------------------------------
A standalone Tkinter GUI for creating, editing, saving, and recalling
manufacturing traveller records, with a one-click export to a formatted,
printable Excel workbook.

Run:
    python3 traveller_app.py

Requires:
    Python 3.8+  (tkinter ships with most standard Python installs)
    openpyxl     (only needed for the "Export to Excel" button)
        pip install openpyxl

Saved travellers are stored as individual .json files in the "travellers/"
folder next to this script, so closing and reopening the app (or moving the
whole folder to another computer) preserves everything.
"""

import os
import sys
import json
import glob
import shutil
import datetime
import tkinter as tk
from tkinter import ttk, messagebox, filedialog

APP_DIR = os.path.dirname(os.path.abspath(__file__))
SAVE_DIR = os.path.join(APP_DIR, "travellers")
os.makedirs(SAVE_DIR, exist_ok=True)

CHECK_ON = "\u2611"   # ☑
CHECK_OFF = "\u2610"  # ☐


# ============================================================
# Small helpers
# ============================================================
def sanitize_filename(name):
    name = (name or "").strip()
    if not name:
        name = "unit_" + datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    keep = "-_.() " + "".join(chr(c) for c in range(ord("a"), ord("z") + 1)) \
        + "".join(chr(c) for c in range(ord("A"), ord("Z") + 1)) \
        + "".join(str(d) for d in range(10))
    cleaned = "".join(c if c in keep else "_" for c in name)
    return cleaned.strip() or "unit"


def now_iso():
    return datetime.datetime.now().isoformat(timespec="seconds")


def blank_traveller():
    return {
        "meta": {
            "customer_name": "",
            "unit_order": "",
            "serial_number": "",
            "objective_lens_size": "",
            "add_ons": "",
        },
        "section1": {
            "bom_file": "",
            "bom_attached": False,
            "parts": [],
        },
        "section2": {
            "fpi_rows": [],
        },
        "section3": {
            "cal_rows": [],
        },
        "section4": {
            "val_rows": [],
        },
        "section5": {
            "case_contamination": False,
            "case_contamination_notes": "",
            "loose_hardware": False,
            "loose_hardware_notes": "",
            "objective": False,
            "objective_notes": "",
            "validation_avian": False,
            "validation_small": False,
            "validation_large": False,
            "validation_notes": "",
            "coc_rma": False,
            "coc_rma_notes": "",
            "customer_download": False,
            "customer_download_notes": "",
            "packing_list": False,
            "packing_list_notes": "",
            "tracker_updated": False,
            "tracker_updated_notes": "",
        },
        "section6": {
            "shipping_type": "Domestic",
            "address": "",
            "contact": "",
            "commercial_invoice_file": "",
        },
        "section7": {
            "followups": [],
        },
        "created_at": now_iso(),
        "saved_at": None,
        "save_filename": None,
    }


PARTS_COLS = [
    ("part_no", "Part #", "text", 12),
    ("description", "Description", "text", 30),
    ("qty", "Qty", "text", 6),
    ("ordered", "Ordered", "check", 8),
    ("received", "Received", "check", 8),
    ("notes", "Notes", "text", 30),
]

FPI_COLS = [
    ("fpi", "FPI", "text", 8),
    ("case", "Case", "text", 10),
    ("torque", "Torque", "text", 10),
    ("lowest_before", "Lowest Poss.\nOrder Before Anneal", "text", 14),
    ("orders_before", "# Orders\nBefore Anneal", "text", 10),
    ("lowest_after", "Lowest Poss.\nOrders After Anneal", "text", 14),
    ("orders_after", "# Orders\nAfter Anneal", "text", 10),
    ("passed_cal", "Passed\nSpec. Cal?", "check", 8),
    ("passed_val", "Passed\nSpec. Val?", "check", 8),
    ("failed", "Failed?", "check", 7),
    ("why", "If So, Why", "text", 24),
]

CAL_VAL_COLS = [
    ("fpi", "FPI #", "text", 10),
    ("file_ref", "File / Reference (digital)", "text", 34),
    ("file_attached", "File\nAttached", "check", 9),
    ("reviewed", "Reviewed", "check", 9),
    ("passed", "Passed", "check", 9),
]

FOLLOWUP_COLS = [
    ("date", "Date", "text", 12),
    ("type", "Type", "text", 16),
    ("description", "Description", "text", 36),
    ("owner", "Owner", "text", 14),
    ("status", "Status", "text", 14),
]


# ============================================================
# Dynamic table widget (editable rows the user can add/remove)
# ============================================================
class DynamicTable(ttk.Frame):
    def __init__(self, parent, columns, initial_rows=3, **kwargs):
        super().__init__(parent, **kwargs)
        self.columns = columns  # list of (key, label, type, width)
        self.row_widgets = []   # list of dict(key -> widget/var)

        self.header = ttk.Frame(self)
        self.header.pack(fill="x")
        for key, label, ctype, width in self.columns:
            w = width if ctype == "text" else max(width, 6)
            lbl = ttk.Label(self.header, text=label, width=w, anchor="center",
                             background="#4472C4", foreground="white",
                             font=("Arial", 9, "bold"), wraplength=width * 7,
                             justify="center", padding=3)
            lbl.pack(side="left", padx=1, pady=1)

        self.rows_frame = ttk.Frame(self)
        self.rows_frame.pack(fill="x")

        btns = ttk.Frame(self)
        btns.pack(fill="x", pady=(4, 8))
        ttk.Button(btns, text="+ Add Row", command=self.add_row).pack(side="left")
        ttk.Button(btns, text="- Remove Last Row", command=self.remove_row).pack(side="left", padx=6)

        for _ in range(initial_rows):
            self.add_row()

    def add_row(self, data=None):
        data = data or {}
        row_frame = ttk.Frame(self.rows_frame)
        row_frame.pack(fill="x")
        widgets = {}
        for key, label, ctype, width in self.columns:
            if ctype == "text":
                var = tk.StringVar(value=data.get(key, ""))
                ent = ttk.Entry(row_frame, width=width, textvariable=var)
                ent.pack(side="left", padx=1, pady=1)
                widgets[key] = var
            else:  # checkbox
                var = tk.BooleanVar(value=bool(data.get(key, False)))
                chk = ttk.Checkbutton(row_frame, variable=var)
                chk.pack(side="left", padx=1, pady=1, ipadx=max(width, 6))
                widgets[key] = var
        self.row_widgets.append({"frame": row_frame, "vars": widgets})

    def remove_row(self):
        if not self.row_widgets:
            return
        last = self.row_widgets.pop()
        last["frame"].destroy()

    def get_data(self):
        out = []
        for row in self.row_widgets:
            item = {}
            for key, var in row["vars"].items():
                item[key] = var.get()
            out.append(item)
        return out

    def load_data(self, rows):
        for row in list(self.row_widgets):
            row["frame"].destroy()
        self.row_widgets = []
        rows = rows or []
        if not rows:
            self.add_row()
            return
        for r in rows:
            self.add_row(r)


# ============================================================
# Section header helper
# ============================================================
def section_header(parent, text):
    frm = ttk.Frame(parent)
    frm.pack(fill="x", pady=(16, 6))
    lbl = tk.Label(frm, text=text, font=("Arial", 13, "bold"), fg="white",
                    bg="#1F3864", anchor="w", padx=10, pady=6)
    lbl.pack(fill="x")
    return frm


def labeled_entry(parent, label, width=40, textvar=None, label_width=26):
    frm = ttk.Frame(parent)
    frm.pack(fill="x", pady=2)
    ttk.Label(frm, text=label, width=label_width, anchor="e",
              font=("Arial", 10, "bold")).pack(side="left", padx=(0, 6))
    var = textvar if textvar is not None else tk.StringVar()
    ent = ttk.Entry(frm, textvariable=var, width=width)
    ent.pack(side="left", fill="x", expand=True)
    return var


# ============================================================
# Scrollable frame
# ============================================================
class ScrollableFrame(ttk.Frame):
    def __init__(self, parent, **kwargs):
        super().__init__(parent, **kwargs)
        canvas = tk.Canvas(self, highlightthickness=0)
        vscroll = ttk.Scrollbar(self, orient="vertical", command=canvas.yview)
        self.inner = ttk.Frame(canvas)

        self.inner.bind(
            "<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all"))
        )
        canvas_window = canvas.create_window((0, 0), window=self.inner, anchor="nw")
        canvas.configure(yscrollcommand=vscroll.set)

        def _resize_inner(event):
            canvas.itemconfig(canvas_window, width=event.width)
        canvas.bind("<Configure>", _resize_inner)

        canvas.pack(side="left", fill="both", expand=True)
        vscroll.pack(side="right", fill="y")

        def _on_mousewheel(event):
            delta = -1 * (event.delta // 120) if event.delta else 0
            canvas.yview_scroll(int(delta), "units")

        canvas.bind_all("<MouseWheel>", _on_mousewheel)         # Windows/macOS
        canvas.bind_all("<Button-4>", lambda e: canvas.yview_scroll(-1, "units"))  # Linux
        canvas.bind_all("<Button-5>", lambda e: canvas.yview_scroll(1, "units"))


# ============================================================
# Traveller Editor window
# ============================================================
class TravellerEditor(tk.Toplevel):
    def __init__(self, master, app, data=None):
        super().__init__(master)
        self.app = app
        self.data = data or blank_traveller()
        self.title("Manufacturing Traveller")
        self.geometry("1150x780")

        self._build_ui()
        self._load_from_data(self.data)

    # ---------------- UI construction ----------------
    def _build_ui(self):
        top = ttk.Frame(self, padding=8)
        top.pack(fill="x")
        ttk.Button(top, text="Save", command=self.save).pack(side="left")
        ttk.Button(top, text="Save As New Copy", command=self.save_as_new).pack(side="left", padx=6)
        ttk.Button(top, text="Export to Excel...", command=self.export_excel).pack(side="left", padx=6)
        ttk.Button(top, text="Close", command=self.close).pack(side="right")
        self.status_var = tk.StringVar(value="Unsaved unit")
        ttk.Label(top, textvariable=self.status_var, foreground="#555").pack(side="right", padx=12)

        scroller = ScrollableFrame(self)
        scroller.pack(fill="both", expand=True)
        body = scroller.inner

        # ---- Title block ----
        title_frm = ttk.Frame(body, padding=10)
        title_frm.pack(fill="x")
        tk.Label(title_frm, text="MANUFACTURING TRAVELLER", font=("Arial", 18, "bold"),
                  fg="white", bg="#1F3864", pady=10).pack(fill="x")

        meta_frm = ttk.Frame(body, padding=(10, 6))
        meta_frm.pack(fill="x")
        self.v_customer = labeled_entry(meta_frm, "Customer Name:")
        self.v_unit_order = labeled_entry(meta_frm, "Unit Order #:")
        self.v_serial = labeled_entry(meta_frm, "Serial Number:")
        self.v_lens = labeled_entry(meta_frm, "Objective Lens Size:")
        self.v_addons = labeled_entry(meta_frm, "Add-Ons:")

        # ---- Section 1: Build ----
        section_header(body, "SECTION 1 \u2014 BUILD")
        s1 = ttk.Frame(body, padding=(10, 0))
        s1.pack(fill="x")
        self.v_bom_file = labeled_entry(s1, "BOM File / Reference (digital):", label_width=33)
        chk_frm = ttk.Frame(s1)
        chk_frm.pack(fill="x", pady=4)
        ttk.Label(chk_frm, text="", width=33).pack(side="left", padx=(0, 6))
        self.v_bom_attached = tk.BooleanVar(value=False)
        ttk.Checkbutton(chk_frm, text="BOM Attached", variable=self.v_bom_attached).pack(side="left")
        ttk.Label(s1, text="Parts Order Status", font=("Arial", 11, "bold")).pack(anchor="w", pady=(8, 2))
        self.tbl_parts = DynamicTable(s1, PARTS_COLS, initial_rows=4)
        self.tbl_parts.pack(fill="x")

        # ---- Section 2: FPI Validation ----
        section_header(body, "SECTION 2 \u2014 FPI VALIDATION")
        s2 = ttk.Frame(body, padding=(10, 0))
        s2.pack(fill="x")
        ttk.Label(s2, text="FPI Tracker", font=("Arial", 11, "bold")).pack(anchor="w", pady=(0, 2))
        self.tbl_fpi = DynamicTable(s2, FPI_COLS, initial_rows=4)
        self.tbl_fpi.pack(fill="x")

        # ---- Section 3: Spectral Calibration ----
        section_header(body, "SECTION 3 \u2014 SPECTRAL CALIBRATION")
        s3 = ttk.Frame(body, padding=(10, 0))
        s3.pack(fill="x")
        ttk.Label(s3, text="Repeat one row per FPI that reaches spectral calibration.",
                  font=("Arial", 9, "italic")).pack(anchor="w")
        self.tbl_cal = DynamicTable(s3, CAL_VAL_COLS, initial_rows=3)
        self.tbl_cal.pack(fill="x")

        # ---- Section 4: Spectral Validation ----
        section_header(body, "SECTION 4 \u2014 SPECTRAL VALIDATION")
        s4 = ttk.Frame(body, padding=(10, 0))
        s4.pack(fill="x")
        ttk.Label(s4, text="Repeat one row per FPI that reaches spectral validation.",
                  font=("Arial", 9, "italic")).pack(anchor="w")
        self.tbl_val = DynamicTable(s4, CAL_VAL_COLS, initial_rows=3)
        self.tbl_val.pack(fill="x")

        # ---- Section 5: Outgoing Inspection ----
        # Laid out on a grid (rather than stacked pack() frames) so the
        # "Complete" checkboxes and "Notes" fields line up in fixed columns
        # no matter how wide any one row's content is.
        section_header(body, "SECTION 5 \u2014 OUTGOING INSPECTION")
        s5 = ttk.Frame(body, padding=10)
        s5.pack(fill="x")
        s5.columnconfigure(2, weight=1)

        hdr_font = ("Arial", 9, "bold")
        ttk.Label(s5, text="Complete", font=hdr_font, foreground="#1F3864").grid(
            row=0, column=1, sticky="w", padx=(0, 14))
        ttk.Label(s5, text="Notes", font=hdr_font, foreground="#1F3864").grid(
            row=0, column=2, sticky="w")
        ttk.Separator(s5, orient="horizontal").grid(row=1, column=0, columnspan=3, sticky="ew", pady=(2, 6))

        next_row = iter(range(2, 999))

        def inspect_row(label):
            r = next(next_row)
            ttk.Label(s5, text=label, anchor="w").grid(row=r, column=0, sticky="w", pady=4, padx=(0, 14))
            var = tk.BooleanVar(value=False)
            ttk.Checkbutton(s5, variable=var).grid(row=r, column=1, sticky="w", pady=4, padx=(0, 14))
            notes_var = tk.StringVar(value="")
            ttk.Entry(s5, textvariable=notes_var).grid(row=r, column=2, sticky="ew", pady=4)
            return var, notes_var

        self.v_case_contam, self.v_case_contam_notes = inspect_row("Case Contamination:")
        self.v_loose_hw, self.v_loose_hw_notes = inspect_row("Loose or Attached Hardware:")
        self.v_objective, self.v_objective_notes = inspect_row("Objective:")

        vr = next(next_row)
        ttk.Label(s5, text="Validation Complete:", anchor="w").grid(row=vr, column=0, sticky="w", pady=4, padx=(0, 14))
        val_frm = ttk.Frame(s5)
        val_frm.grid(row=vr, column=1, sticky="w", pady=4, padx=(0, 14))
        self.v_val_avian = tk.BooleanVar(value=False)
        self.v_val_small = tk.BooleanVar(value=False)
        self.v_val_large = tk.BooleanVar(value=False)
        for lbl, var in [("Avian", self.v_val_avian), ("Small", self.v_val_small), ("Large", self.v_val_large)]:
            ttk.Checkbutton(val_frm, text=lbl, variable=var).pack(side="left", padx=(0, 8))
        self.v_val_notes = tk.StringVar(value="")
        ttk.Entry(s5, textvariable=self.v_val_notes).grid(row=vr, column=2, sticky="ew", pady=4)

        self.v_coc_rma, self.v_coc_rma_notes = inspect_row("COC or RMA Complete:")
        self.v_cust_download, self.v_cust_download_notes = inspect_row("Customer Download Folder Complete:")
        self.v_packing_list, self.v_packing_list_notes = inspect_row("Packing List Complete:")
        self.v_tracker_updated, self.v_tracker_updated_notes = inspect_row("Tracker Updated:")

        # ---- Section 6: Shipping ----
        section_header(body, "SECTION 6 \u2014 SHIPPING")
        s6 = ttk.Frame(body, padding=10)
        s6.pack(fill="x")
        type_row = ttk.Frame(s6)
        type_row.pack(fill="x", pady=3)
        ttk.Label(type_row, text="Shipping Type:", width=37, anchor="e").pack(side="left", padx=(0, 6))
        self.v_shipping_type = tk.StringVar(value="Domestic")
        ttk.Radiobutton(type_row, text="Domestic (US)", variable=self.v_shipping_type, value="Domestic").pack(side="left")
        ttk.Radiobutton(type_row, text="International", variable=self.v_shipping_type, value="International").pack(side="left", padx=10)

        addr_frm = ttk.Frame(s6)
        addr_frm.pack(fill="x", pady=3)
        ttk.Label(addr_frm, text="Shipping Address:", width=37, anchor="ne").pack(side="left", padx=(0, 6))
        self.txt_address = tk.Text(addr_frm, height=3, width=60)
        self.txt_address.pack(side="left", fill="x", expand=True)

        self.v_contact = labeled_entry(s6, "Customer Contact Info:", width=60, label_width=37)

        # Commercial invoice file location — only relevant (and shown) for
        # international shipments.
        self.comm_invoice_frm = ttk.Frame(s6)
        ttk.Label(self.comm_invoice_frm, text="Commercial Invoice File / Reference:",
                  width=37, anchor="e", font=("Arial", 10, "bold")).pack(side="left", padx=(0, 6))
        self.v_comm_invoice = tk.StringVar()
        ttk.Entry(self.comm_invoice_frm, textvariable=self.v_comm_invoice, width=60).pack(
            side="left", fill="x", expand=True)

        def _update_shipping_visibility(*_args):
            if self.v_shipping_type.get() == "International":
                if not self.comm_invoice_frm.winfo_ismapped():
                    self.comm_invoice_frm.pack(fill="x", pady=3, before=addr_frm)
            else:
                self.comm_invoice_frm.pack_forget()

        self.v_shipping_type.trace_add("write", _update_shipping_visibility)
        _update_shipping_visibility()

        # ---- Section 7: Follow Ups ----
        section_header(body, "SECTION 7 \u2014 FOLLOW UPS")
        s7 = ttk.Frame(body, padding=(10, 0))
        s7.pack(fill="x")
        ttk.Label(s7, text="Drawing updates, redesigns, restock orders, documentation updates, testing abnormalities.",
                  font=("Arial", 9, "italic")).pack(anchor="w")
        self.tbl_followups = DynamicTable(s7, FOLLOWUP_COLS, initial_rows=4)
        self.tbl_followups.pack(fill="x", pady=(2, 20))

    # ---------------- Data <-> UI ----------------
    def _load_from_data(self, data):
        meta = data.get("meta", {})
        self.v_customer.set(meta.get("customer_name", ""))
        self.v_unit_order.set(meta.get("unit_order", ""))
        self.v_serial.set(meta.get("serial_number", ""))
        self.v_lens.set(meta.get("objective_lens_size", ""))
        self.v_addons.set(meta.get("add_ons", ""))

        s1 = data.get("section1", {})
        self.v_bom_file.set(s1.get("bom_file", ""))
        self.v_bom_attached.set(bool(s1.get("bom_attached", False)))
        self.tbl_parts.load_data(s1.get("parts", []))

        s2 = data.get("section2", {})
        self.tbl_fpi.load_data(s2.get("fpi_rows", []))

        s3 = data.get("section3", {})
        self.tbl_cal.load_data(s3.get("cal_rows", []))

        s4 = data.get("section4", {})
        self.tbl_val.load_data(s4.get("val_rows", []))

        s5 = data.get("section5", {})
        self.v_case_contam.set(bool(s5.get("case_contamination", False)))
        self.v_case_contam_notes.set(s5.get("case_contamination_notes", ""))
        self.v_loose_hw.set(bool(s5.get("loose_hardware", False)))
        self.v_loose_hw_notes.set(s5.get("loose_hardware_notes", ""))
        self.v_objective.set(bool(s5.get("objective", False)))
        self.v_objective_notes.set(s5.get("objective_notes", ""))
        self.v_val_avian.set(bool(s5.get("validation_avian", False)))
        self.v_val_small.set(bool(s5.get("validation_small", False)))
        self.v_val_large.set(bool(s5.get("validation_large", False)))
        self.v_val_notes.set(s5.get("validation_notes", ""))
        self.v_coc_rma.set(bool(s5.get("coc_rma", False)))
        self.v_coc_rma_notes.set(s5.get("coc_rma_notes", ""))
        self.v_cust_download.set(bool(s5.get("customer_download", False)))
        self.v_cust_download_notes.set(s5.get("customer_download_notes", ""))
        self.v_packing_list.set(bool(s5.get("packing_list", False)))
        self.v_packing_list_notes.set(s5.get("packing_list_notes", ""))
        self.v_tracker_updated.set(bool(s5.get("tracker_updated", False)))
        self.v_tracker_updated_notes.set(s5.get("tracker_updated_notes", ""))

        s6 = data.get("section6", {})
        self.v_shipping_type.set(s6.get("shipping_type", "Domestic"))
        self.txt_address.delete("1.0", "end")
        self.txt_address.insert("1.0", s6.get("address", ""))
        self.v_contact.set(s6.get("contact", ""))
        self.v_comm_invoice.set(s6.get("commercial_invoice_file", ""))

        s7 = data.get("section7", {})
        self.tbl_followups.load_data(s7.get("followups", []))

        fname = data.get("save_filename")
        if fname:
            self.status_var.set(f"Editing: {fname}")
        else:
            self.status_var.set("Unsaved unit")

    def _collect_data(self):
        d = blank_traveller()
        d["meta"] = {
            "customer_name": self.v_customer.get(),
            "unit_order": self.v_unit_order.get(),
            "serial_number": self.v_serial.get(),
            "objective_lens_size": self.v_lens.get(),
            "add_ons": self.v_addons.get(),
        }
        d["section1"] = {
            "bom_file": self.v_bom_file.get(),
            "bom_attached": self.v_bom_attached.get(),
            "parts": self.tbl_parts.get_data(),
        }
        d["section2"] = {"fpi_rows": self.tbl_fpi.get_data()}
        d["section3"] = {"cal_rows": self.tbl_cal.get_data()}
        d["section4"] = {"val_rows": self.tbl_val.get_data()}
        d["section5"] = {
            "case_contamination": self.v_case_contam.get(),
            "case_contamination_notes": self.v_case_contam_notes.get(),
            "loose_hardware": self.v_loose_hw.get(),
            "loose_hardware_notes": self.v_loose_hw_notes.get(),
            "objective": self.v_objective.get(),
            "objective_notes": self.v_objective_notes.get(),
            "validation_avian": self.v_val_avian.get(),
            "validation_small": self.v_val_small.get(),
            "validation_large": self.v_val_large.get(),
            "validation_notes": self.v_val_notes.get(),
            "coc_rma": self.v_coc_rma.get(),
            "coc_rma_notes": self.v_coc_rma_notes.get(),
            "customer_download": self.v_cust_download.get(),
            "customer_download_notes": self.v_cust_download_notes.get(),
            "packing_list": self.v_packing_list.get(),
            "packing_list_notes": self.v_packing_list_notes.get(),
            "tracker_updated": self.v_tracker_updated.get(),
            "tracker_updated_notes": self.v_tracker_updated_notes.get(),
        }
        d["section6"] = {
            "shipping_type": self.v_shipping_type.get(),
            "address": self.txt_address.get("1.0", "end").strip(),
            "contact": self.v_contact.get(),
            "commercial_invoice_file": self.v_comm_invoice.get(),
        }
        d["section7"] = {"followups": self.tbl_followups.get_data()}
        d["created_at"] = self.data.get("created_at", now_iso())
        d["save_filename"] = self.data.get("save_filename")
        return d

    # ---------------- Actions ----------------
    def _pick_filename(self, force_new=False):
        d = self._collect_data()
        existing = d.get("save_filename")
        if existing and not force_new:
            return existing
        base = d["meta"].get("serial_number") or d["meta"].get("unit_order") or ""
        candidate = sanitize_filename(base) + ".json"
        path = os.path.join(SAVE_DIR, candidate)
        n = 1
        while os.path.exists(path) and force_new:
            candidate = sanitize_filename(base) + f"_{n}.json"
            path = os.path.join(SAVE_DIR, candidate)
            n += 1
        return candidate

    def save(self):
        d = self._collect_data()
        filename = self._pick_filename(force_new=False)
        d["save_filename"] = filename
        d["saved_at"] = now_iso()
        path = os.path.join(SAVE_DIR, filename)
        with open(path, "w") as f:
            json.dump(d, f, indent=2)
        self.data = d
        self.status_var.set(f"Saved: {filename}  ({d['saved_at']})")
        self.app.refresh_list()
        messagebox.showinfo("Saved", f"Traveller saved to:\n{path}")

    def save_as_new(self):
        d = self._collect_data()
        filename = self._pick_filename(force_new=True)
        d["save_filename"] = filename
        d["saved_at"] = now_iso()
        d["created_at"] = now_iso()
        path = os.path.join(SAVE_DIR, filename)
        with open(path, "w") as f:
            json.dump(d, f, indent=2)
        self.data = d
        self.status_var.set(f"Saved: {filename}  ({d['saved_at']})")
        self.app.refresh_list()
        messagebox.showinfo("Saved", f"Traveller saved as a new copy:\n{path}")

    def export_excel(self):
        try:
            from excel_export import export_traveller_to_excel
        except ImportError:
            messagebox.showerror(
                "Missing dependency",
                "Excel export requires 'openpyxl' and the excel_export.py helper "
                "file to be in the same folder as this app.\n\n"
                "Install with:  pip install openpyxl"
            )
            return
        d = self._collect_data()
        suggested = sanitize_filename(d["meta"].get("serial_number") or d["meta"].get("unit_order") or "traveller")
        path = filedialog.asksaveasfilename(
            defaultextension=".xlsx",
            initialfile=f"{suggested}_Traveller.xlsx",
            filetypes=[("Excel Workbook", "*.xlsx")],
        )
        if not path:
            return
        try:
            export_traveller_to_excel(d, path)
        except Exception as e:
            messagebox.showerror("Export failed", str(e))
            return
        messagebox.showinfo("Exported", f"Excel traveller saved to:\n{path}")

    def close(self):
        self.destroy()


# ============================================================
# Main application window
# ============================================================
class TravellerApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Manufacturing Traveller \u2014 Unit Manager")
        self.geometry("640x480")

        header = tk.Label(self, text="MANUFACTURING TRAVELLER", font=("Arial", 16, "bold"),
                           fg="white", bg="#1F3864", pady=10)
        header.pack(fill="x")

        btn_frm = ttk.Frame(self, padding=10)
        btn_frm.pack(fill="x")
        ttk.Button(btn_frm, text="+ New Unit", command=self.new_unit).pack(side="left")
        ttk.Button(btn_frm, text="Open Selected", command=self.open_selected).pack(side="left", padx=6)
        ttk.Button(btn_frm, text="Delete Selected", command=self.delete_selected).pack(side="left", padx=6)
        ttk.Button(btn_frm, text="Refresh", command=self.refresh_list).pack(side="left", padx=6)

        list_frm = ttk.Frame(self, padding=(10, 0, 10, 10))
        list_frm.pack(fill="both", expand=True)

        cols = ("customer", "unit_order", "serial", "saved_at")
        self.tree = ttk.Treeview(list_frm, columns=cols, show="headings", selectmode="browse")
        self.tree.heading("customer", text="Customer")
        self.tree.heading("unit_order", text="Unit Order #")
        self.tree.heading("serial", text="Serial Number")
        self.tree.heading("saved_at", text="Last Saved")
        self.tree.column("customer", width=160)
        self.tree.column("unit_order", width=120)
        self.tree.column("serial", width=120)
        self.tree.column("saved_at", width=160)
        self.tree.pack(fill="both", expand=True, side="left")
        self.tree.bind("<Double-1>", lambda e: self.open_selected())

        vsb = ttk.Scrollbar(list_frm, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")

        footer = ttk.Label(self, text=f"Save folder: {SAVE_DIR}", foreground="#666", padding=6)
        footer.pack(fill="x")

        self.file_index = {}  # tree item id -> filepath
        self.refresh_list()

    def refresh_list(self):
        for row in self.tree.get_children():
            self.tree.delete(row)
        self.file_index = {}
        files = sorted(glob.glob(os.path.join(SAVE_DIR, "*.json")))
        for path in files:
            try:
                with open(path) as f:
                    d = json.load(f)
            except Exception:
                continue
            meta = d.get("meta", {})
            item = self.tree.insert("", "end", values=(
                meta.get("customer_name", ""),
                meta.get("unit_order", ""),
                meta.get("serial_number", ""),
                d.get("saved_at", ""),
            ))
            self.file_index[item] = path

    def new_unit(self):
        TravellerEditor(self, self, data=blank_traveller())

    def _get_selected_path(self):
        sel = self.tree.selection()
        if not sel:
            messagebox.showinfo("No selection", "Select a traveller from the list first.")
            return None
        return self.file_index.get(sel[0])

    def open_selected(self):
        path = self._get_selected_path()
        if not path:
            return
        with open(path) as f:
            d = json.load(f)
        TravellerEditor(self, self, data=d)

    def delete_selected(self):
        path = self._get_selected_path()
        if not path:
            return
        if messagebox.askyesno("Delete traveller", f"Permanently delete:\n{os.path.basename(path)} ?"):
            os.remove(path)
            self.refresh_list()


if __name__ == "__main__":
    app = TravellerApp()
    app.mainloop()

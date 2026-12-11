"""
excel_export.py
----------------
Turns a traveller data dict (see traveller_app.blank_traveller) into a
formatted, printable .xlsx workbook — the same look as the original
Manufacturing Traveller template, but filled in with real data and sized
to however many rows the user actually entered.

Requires: openpyxl   (pip install openpyxl)
"""

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.worksheet.pagebreak import Break
from openpyxl.utils import get_column_letter

NAVY = "1F3864"
STEEL = "2E5395"
LIGHT_BLUE = "D9E2F3"
YELLOW = "FFF2CC"
GREY = "F2F2F2"
WHITE = "FFFFFF"

FONT_NAME = "Arial"
CB_ON = "\u2611"
CB_OFF = "\u2610"

NCOLS = 11


def export_traveller_to_excel(data, filepath):
    wb = Workbook()
    ws = wb.active
    ws.title = "Traveller"

    title_font = Font(name=FONT_NAME, size=20, bold=True, color=WHITE)
    section_font = Font(name=FONT_NAME, size=13, bold=True, color=WHITE)
    subhead_font = Font(name=FONT_NAME, size=11, bold=True)
    label_font = Font(name=FONT_NAME, size=10, bold=True)
    entry_font = Font(name=FONT_NAME, size=10)
    header_font = Font(name=FONT_NAME, size=9, bold=True, color=WHITE)
    note_font = Font(name=FONT_NAME, size=9, italic=True, color="595959")
    check_font = Font(name=FONT_NAME, size=12)

    title_fill = PatternFill("solid", fgColor=NAVY)
    section_fill = PatternFill("solid", fgColor=STEEL)
    header_fill = PatternFill("solid", fgColor="4472C4")
    entry_fill = PatternFill("solid", fgColor=YELLOW)
    label_fill = PatternFill("solid", fgColor=LIGHT_BLUE)
    zebra_fill = PatternFill("solid", fgColor=GREY)

    thin = Side(style="thin", color="BFBFBF")
    box_border = Border(left=thin, right=thin, top=thin, bottom=thin)

    LAST_COL = get_column_letter(NCOLS)
    dv = DataValidation(type="list", formula1=f'"{CB_OFF},{CB_ON}"', allow_blank=True)
    ws.add_data_validation(dv)

    def cb_text(val):
        return CB_ON if val else CB_OFF

    def checkbox_cell(row, col, value):
        cell = ws.cell(row=row, column=col)
        cell.value = cb_text(value)
        cell.font = check_font
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = box_border
        dv.add(cell)

    def set_row_height(row, h):
        ws.row_dimensions[row].height = h

    def merge_label_entry(row, l1, l2, e1, e2, label, value=""):
        lc1, lc2 = get_column_letter(l1), get_column_letter(l2)
        ec1, ec2 = get_column_letter(e1), get_column_letter(e2)
        ws.merge_cells(f"{lc1}{row}:{lc2}{row}")
        lab = ws[f"{lc1}{row}"]
        lab.value = label
        lab.font = label_font
        lab.fill = label_fill
        lab.alignment = Alignment(horizontal="right", vertical="center", indent=1)
        for c in range(l1, l2 + 1):
            ws.cell(row=row, column=c).border = box_border
            ws.cell(row=row, column=c).fill = label_fill
        ws.merge_cells(f"{ec1}{row}:{ec2}{row}")
        ent = ws[f"{ec1}{row}"]
        ent.value = value
        ent.font = entry_font
        ent.alignment = Alignment(horizontal="left", vertical="center", indent=1)
        for c in range(e1, e2 + 1):
            cell = ws.cell(row=row, column=c)
            cell.border = box_border
            cell.fill = entry_fill

    def section_header(row, text):
        ws.merge_cells(f"A{row}:{LAST_COL}{row}")
        cell = ws[f"A{row}"]
        cell.value = text
        cell.font = section_font
        cell.fill = section_fill
        cell.alignment = Alignment(horizontal="left", vertical="center", indent=1)
        set_row_height(row, 24)
        for c in range(1, NCOLS + 1):
            ws.cell(row=row, column=c).fill = section_fill

    def sub_header(row, text):
        ws.merge_cells(f"A{row}:{LAST_COL}{row}")
        cell = ws[f"A{row}"]
        cell.value = text
        cell.font = subhead_font
        cell.alignment = Alignment(horizontal="left", vertical="center", indent=1)
        set_row_height(row, 18)

    def note(row, text):
        ws.merge_cells(f"A{row}:{LAST_COL}{row}")
        cell = ws[f"A{row}"]
        cell.value = text
        cell.font = note_font
        cell.alignment = Alignment(horizontal="left", vertical="center", indent=1)

    def table_header(row, headers, spans):
        for text, (c1, c2) in zip(headers, spans):
            l1, l2 = get_column_letter(c1), get_column_letter(c2)
            if c1 != c2:
                ws.merge_cells(f"{l1}{row}:{l2}{row}")
            cell = ws[f"{l1}{row}"]
            cell.value = text
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            for c in range(c1, c2 + 1):
                ws.cell(row=row, column=c).border = box_border
                ws.cell(row=row, column=c).fill = header_fill
        set_row_height(row, 30)

    def data_row(row, values, spans, checks=(), zebra=False):
        """values: list matching spans (text); checks: set of span-indices that are checkboxes"""
        for i, ((c1, c2), val) in enumerate(zip(spans, values)):
            l1, l2 = get_column_letter(c1), get_column_letter(c2)
            if c1 != c2:
                ws.merge_cells(f"{l1}{row}:{l2}{row}")
            if i in checks:
                checkbox_cell(row, c1, bool(val))
                for c in range(c1, c2 + 1):
                    ws.cell(row=row, column=c).border = box_border
                    if zebra:
                        ws.cell(row=row, column=c).fill = zebra_fill
            else:
                cell = ws.cell(row=row, column=c1)
                cell.value = val
                cell.font = entry_font
                cell.alignment = Alignment(horizontal="center", vertical="center")
                for c in range(c1, c2 + 1):
                    ws.cell(row=row, column=c).border = box_border
                    if zebra:
                        ws.cell(row=row, column=c).fill = zebra_fill
        set_row_height(row, 18)

    # ============================================================
    meta = data.get("meta", {})
    r = 1
    ws.merge_cells(f"A{r}:{LAST_COL}{r}")
    c = ws[f"A{r}"]
    c.value = "MANUFACTURING TRAVELLER"
    c.font = title_font
    c.fill = title_fill
    c.alignment = Alignment(horizontal="center", vertical="center")
    set_row_height(r, 34)
    for col in range(1, NCOLS + 1):
        ws.cell(row=r, column=col).fill = title_fill

    r += 1
    note(r, "Legend:  Yellow cells = entered data      \u2610/\u2611 = check box")
    set_row_height(r, 16)

    r += 2
    merge_label_entry(r, 1, 2, 3, 5, "Customer Name:", meta.get("customer_name", ""))
    merge_label_entry(r, 6, 7, 8, 11, "Unit Order #:", meta.get("unit_order", ""))
    set_row_height(r, 20)

    r += 1
    merge_label_entry(r, 1, 2, 3, 5, "Serial Number:", meta.get("serial_number", ""))
    merge_label_entry(r, 6, 7, 8, 11, "Objective Lens Size:", meta.get("objective_lens_size", ""))
    set_row_height(r, 20)

    r += 1
    merge_label_entry(r, 1, 2, 3, 11, "Add-Ons:", meta.get("add_ons", ""))
    set_row_height(r, 20)

    # ---------------- Section 1: Build ----------------
    r += 2
    section_header(r, "SECTION 1 \u2014 BUILD")

    r += 1
    sub_header(r, "Bill of Materials (BOM)")

    s1 = data.get("section1", {})
    r += 1
    merge_label_entry(r, 1, 3, 4, 9, "BOM File / Reference (digital):", s1.get("bom_file", ""))
    lab = ws.cell(row=r, column=10)
    lab.value = "BOM Attached"
    lab.font = label_font
    lab.fill = label_fill
    lab.alignment = Alignment(horizontal="right", vertical="center", wrap_text=True, indent=1)
    lab.border = box_border
    checkbox_cell(r, 11, s1.get("bom_attached", False))
    set_row_height(r, 26)

    r += 1
    sub_header(r, "Parts Order Status")

    r += 1
    parts_spans = [(1, 1), (2, 4), (5, 5), (6, 6), (7, 7), (8, 11)]
    table_header(r, ["Part #", "Description", "Qty", "Ordered", "Received", "Notes"], parts_spans)

    parts = s1.get("parts", [])
    for i, p in enumerate(parts):
        r += 1
        vals = [p.get("part_no", ""), p.get("description", ""), p.get("qty", ""),
                p.get("ordered", False), p.get("received", False), p.get("notes", "")]
        data_row(r, vals, parts_spans, checks={3, 4}, zebra=(i % 2 == 1))

    # ---------------- Section 2: FPI Validation ----------------
    r += 2
    section_header(r, "SECTION 2 \u2014 FPI VALIDATION")

    r += 1
    sub_header(r, "FPI Tracker")

    r += 1
    fpi_headers = [
        "FPI", "Case", "Torque",
        "Lowest Possible\nOrder Before Anneal", "# Orders\nBefore Anneal",
        "Lowest Possible\nOrders After Anneal", "# Orders\nAfter Anneal",
        "Passed Spectral\nCalibration?", "Passed Spectral\nValidation?",
        "Failed?", "If So, Why",
    ]
    fpi_spans = [(i, i) for i in range(1, 12)]
    table_header(r, fpi_headers, fpi_spans)
    set_row_height(r, 40)

    fpi_rows = data.get("section2", {}).get("fpi_rows", [])
    for i, fr in enumerate(fpi_rows):
        r += 1
        vals = [
            fr.get("fpi", ""), fr.get("case", ""), fr.get("torque", ""),
            fr.get("lowest_before", ""), fr.get("orders_before", ""),
            fr.get("lowest_after", ""), fr.get("orders_after", ""),
            fr.get("passed_cal", False), fr.get("passed_val", False),
            fr.get("failed", False), fr.get("why", ""),
        ]
        data_row(r, vals, fpi_spans, checks={7, 8, 9}, zebra=(i % 2 == 1))

    # ---------------- Section 3 & 4: Calibration / Validation ----------------
    cal_val_spans = [(1, 1), (2, 5), (6, 7), (8, 9), (10, 11)]

    def cal_val_section(row, title, note_text, rows_data, file_key):
        section_header(row, title)
        row += 1
        note(row, note_text)
        set_row_height(row, 14)
        row += 1
        table_header(row, ["FPI #", "File / Reference (digital)", "File\nAttached", "Reviewed", "Passed"],
                     cal_val_spans)
        for i, rr in enumerate(rows_data):
            row += 1
            vals = [rr.get("fpi", ""), rr.get(file_key, rr.get("file_ref", "")),
                    rr.get("file_attached", False), rr.get("reviewed", False), rr.get("passed", False)]
            data_row(row, vals, cal_val_spans, checks={2, 3, 4}, zebra=(i % 2 == 1))
        return row

    r += 2
    r = cal_val_section(
        r, "SECTION 3 \u2014 SPECTRAL CALIBRATION",
        "Repeat one row per FPI that reaches spectral calibration.",
        data.get("section3", {}).get("cal_rows", []), "file_ref",
    )
    sec3_start_marker = None  # not needed

    r += 2
    sec4_row_start = r
    r = cal_val_section(
        r, "SECTION 4 \u2014 SPECTRAL VALIDATION",
        "Repeat one row per FPI that reaches spectral validation.",
        data.get("section4", {}).get("val_rows", []), "file_ref",
    )

    # ---------------- Section 5: Outgoing Inspection ----------------
    r += 2
    sec5_start = r
    section_header(r, "SECTION 5 \u2014 OUTGOING INSPECTION")

    s5 = data.get("section5", {})

    def inspection_row(row, label, value, notes=""):
        ws.merge_cells(f"A{row}:F{row}")
        lab = ws[f"A{row}"]
        lab.value = label
        lab.font = label_font
        lab.alignment = Alignment(horizontal="left", vertical="center", indent=1)
        for cc in range(1, 7):
            ws.cell(row=row, column=cc).border = box_border
        checkbox_cell(row, 7, value)
        ws.merge_cells(f"H{row}:I{row}")
        notes_lab = ws.cell(row=row, column=8)
        notes_lab.value = "Notes:"
        notes_lab.font = label_font
        notes_lab.fill = label_fill
        notes_lab.alignment = Alignment(horizontal="right", vertical="center", indent=1)
        for cc in (8, 9):
            ws.cell(row=row, column=cc).fill = label_fill
            ws.cell(row=row, column=cc).border = box_border
        ws.merge_cells(f"J{row}:K{row}")
        notes_val = ws.cell(row=row, column=10)
        notes_val.value = notes
        notes_val.font = entry_font
        notes_val.fill = entry_fill
        notes_val.alignment = Alignment(horizontal="left", vertical="center", indent=1)
        for cc in (10, 11):
            ws.cell(row=row, column=cc).fill = entry_fill
            ws.cell(row=row, column=cc).border = box_border
        set_row_height(row, 20)

    r += 1
    inspection_row(r, "Case Contamination:", s5.get("case_contamination", False),
                    s5.get("case_contamination_notes", ""))
    r += 1
    inspection_row(r, "Loose or Attached Hardware:", s5.get("loose_hardware", False),
                    s5.get("loose_hardware_notes", ""))
    r += 1
    inspection_row(r, "Objective:", s5.get("objective", False), s5.get("objective_notes", ""))

    r += 1
    ws.merge_cells(f"A{r}:C{r}")
    lab = ws[f"A{r}"]
    lab.value = "Validation Complete:"
    lab.font = label_font
    lab.alignment = Alignment(horizontal="left", vertical="center", indent=1)
    for cc in range(1, 4):
        ws.cell(row=r, column=cc).border = box_border
    sub_positions = [
        ("Avian", 4, 5, 6, s5.get("validation_avian", False)),
        ("Small", 7, 8, 9, s5.get("validation_small", False)),
        ("Large", 10, 10, 11, s5.get("validation_large", False)),
    ]
    for name, lab_c1, lab_c2, cb_c, val in sub_positions:
        ws.merge_cells(f"{get_column_letter(lab_c1)}{r}:{get_column_letter(lab_c2)}{r}")
        lab2 = ws.cell(row=r, column=lab_c1)
        lab2.value = name
        lab2.font = label_font
        lab2.alignment = Alignment(horizontal="right", vertical="center", indent=1)
        for cc in range(lab_c1, lab_c2 + 1):
            ws.cell(row=r, column=cc).border = box_border
        checkbox_cell(r, cb_c, val)
    set_row_height(r, 20)

    r += 1
    merge_label_entry(r, 1, 3, 4, 11, "Validation Notes:", s5.get("validation_notes", ""))
    set_row_height(r, 20)

    r += 1
    inspection_row(r, "COC or RMA Complete:", s5.get("coc_rma", False), s5.get("coc_rma_notes", ""))
    r += 1
    inspection_row(r, "Customer Download Folder Complete:", s5.get("customer_download", False),
                    s5.get("customer_download_notes", ""))
    r += 1
    inspection_row(r, "Packing List Complete:", s5.get("packing_list", False),
                    s5.get("packing_list_notes", ""))
    r += 1
    inspection_row(r, "Tracker Updated:", s5.get("tracker_updated", False),
                    s5.get("tracker_updated_notes", ""))

    # ---------------- Section 6: Shipping ----------------
    r += 2
    sec6_start = r
    section_header(r, "SECTION 6 \u2014 SHIPPING")

    s6 = data.get("section6", {})
    r += 1
    ws.merge_cells(f"A{r}:B{r}")
    lab = ws[f"A{r}"]
    lab.value = "Shipping Type:"
    lab.font = label_font
    lab.alignment = Alignment(horizontal="left", vertical="center", indent=1)
    ws.merge_cells(f"C{r}:D{r}")
    lab2 = ws.cell(row=r, column=3)
    lab2.value = "Domestic (US)"
    lab2.font = label_font
    lab2.alignment = Alignment(horizontal="right", vertical="center", indent=1)
    checkbox_cell(r, 5, s6.get("shipping_type") == "Domestic")
    ws.merge_cells(f"F{r}:G{r}")
    lab3 = ws.cell(row=r, column=6)
    lab3.value = "International"
    lab3.font = label_font
    lab3.alignment = Alignment(horizontal="right", vertical="center", indent=1)
    checkbox_cell(r, 8, s6.get("shipping_type") == "International")
    for cc in range(1, 9):
        ws.cell(row=r, column=cc).border = box_border
    set_row_height(r, 20)

    r += 1
    merge_label_entry(r, 1, 2, 3, 11, "Shipping Address:", s6.get("address", ""))
    ws[f"C{r}"].alignment = Alignment(horizontal="left", vertical="top", wrap_text=True, indent=1)
    set_row_height(r, 32)

    r += 1
    merge_label_entry(r, 1, 2, 3, 11, "Customer Contact Info:", s6.get("contact", ""))
    set_row_height(r, 22)

    if s6.get("shipping_type") == "International":
        r += 1
        merge_label_entry(r, 1, 2, 3, 11, "Commercial Invoice File / Reference:",
                           s6.get("commercial_invoice_file", ""))
        set_row_height(r, 22)

    # ---------------- Section 7: Follow Ups ----------------
    r += 2
    sec7_start = r
    section_header(r, "SECTION 7 \u2014 FOLLOW UPS")

    r += 1
    note(r, "Drawing updates, redesigns, restock orders, documentation updates, testing abnormalities.")
    set_row_height(r, 14)

    r += 1
    followup_spans = [(1, 1), (2, 3), (4, 7), (8, 9), (10, 11)]
    table_header(r, ["Date", "Type", "Description", "Owner", "Status"], followup_spans)

    followups = data.get("section7", {}).get("followups", [])
    for i, fu in enumerate(followups):
        r += 1
        vals = [fu.get("date", ""), fu.get("type", ""), fu.get("description", ""),
                fu.get("owner", ""), fu.get("status", "")]
        data_row(r, vals, followup_spans, checks=set(), zebra=(i % 2 == 1))

    last_row = r + 1

    # ---------------- Column widths & print setup ----------------
    widths = [16, 13, 13, 15, 13, 15, 13, 13, 13, 10, 15]
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w

    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.page_setup.paperSize = ws.PAPERSIZE_LETTER
    ws.print_area = f"A1:{LAST_COL}{last_row}"
    ws.page_margins.left = 0.3
    ws.page_margins.right = 0.3
    ws.page_margins.top = 0.4
    ws.page_margins.bottom = 0.4
    ws.page_margins.header = 0.2
    ws.page_margins.footer = 0.2

    ws.oddFooter.center.text = "Page &P of &N"
    ws.oddFooter.right.text = "&D"
    ws.oddHeader.left.text = "&B Manufacturing Traveller"

    for br_row in [sec5_start - 1, sec6_start - 1, sec7_start - 1]:
        ws.row_breaks.append(Break(id=br_row))

    ws.sheet_view.showGridLines = False
    ws.freeze_panes = "A8"

    wb.save(filepath)
    return filepath

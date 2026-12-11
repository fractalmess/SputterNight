MANUFACTURING TRAVELLER — DESKTOP APP
======================================

WHAT'S IN THIS FOLDER
  traveller_app.py   - the GUI app (run this)
  excel_export.py    - helper used by the "Export to Excel" button
  README.txt          - this file

REQUIREMENTS
  Python 3.8+ (tkinter ships with most standard Python installs on
  Windows/macOS; on Linux you may need: sudo apt install python3-tk)

  For the Excel export button only:
      pip install openpyxl

RUNNING IT
  python3 traveller_app.py

HOW IT WORKS
  - Click "+ New Unit" to start a fresh traveller. Fill in the title
    block, then work through Sections 1-7 (Build, FPI Validation,
    Spectral Calibration, Spectral Validation, Outgoing Inspection,
    Shipping, Follow Ups). Use "+ Add Row" / "- Remove Last Row" under
    each table to match however many parts, FPIs, or follow-up items
    a given unit needs.
  - Click "Save" to write the traveller to a .json file in the
    "travellers" folder (created automatically next to the script).
    Re-clicking Save updates the same file; "Save As New Copy" forks
    it into a new file instead.
  - Close the editor and you'll see every saved unit listed in the
    main window (customer, unit order #, serial #, last saved time).
    Double-click a row (or select it and click "Open Selected") to
    recall and keep editing it. "Delete Selected" removes a save file.
  - "Export to Excel..." turns the current state of the open traveller
    into a formatted, landscape, print-ready .xlsx — the same layout
    as the original template, sized to however many rows you actually
    filled in, with real checkboxes for the digital copy and clean
    boxes for a printed copy.

DATA / BACKUP
  Every unit is just one plain .json file in "travellers/". To back up
  or move everything to another computer, copy that whole folder.

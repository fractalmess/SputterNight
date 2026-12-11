# Manufacturing Traveller — Browser App

A self-contained, browser-based version of the Manufacturing Traveller.
Create units, save them, recall them later, and print or export a backup —
no install, no server, no account.

## Opening it

Double-click `Manufacturing_Traveller_App.html` (or drag it into any modern
browser — Chrome, Edge, Firefox, Safari all work). That's it.

## Using it

- **+ New Unit** — starts a blank traveller: title block, then all 7
  sections (Build, FPI Validation, Spectral Calibration, Spectral
  Validation, Outgoing Inspection, Shipping, Follow Ups).
- **+ Add Row** under any table (Parts, FPI Tracker, Calibration,
  Validation, Follow Ups) — add as many rows as that unit needs.
- **Save** — writes the unit to the list on the home screen. Re-saving the
  same unit updates it in place.
- **Save As New Copy** — forks the current unit into a brand-new saved
  record instead of overwriting the one you opened.
- **Duplicate** (from the home screen, on any unit's card) — clones that
  unit, clears the serial number, and drops you into the editor to fill in
  the rest. Handy for near-identical builds off the same order.
- **Print / Export** — opens your browser's print dialog with a clean,
  paper-formatted layout (buttons and navigation are hidden automatically).
  Use "Save as PDF" in the print dialog if you want a digital copy instead
  of a physical printout.
- **Search** on the home screen filters by customer name, unit order #, or
  serial number.
- If you try to leave a unit with unsaved changes, the app will ask first
  so you don't lose work by accident.

## Saving your data long-term (important)

Everything is stored inside this app itself — there's no separate file per
unit like a typical desktop program. That's convenient day-to-day, but it
means your data lives with *this specific app instance*, not as portable
files you can casually email around or drop in a shared drive.

**Back up regularly:**

- **Export All (JSON)** on the home screen downloads every saved unit into
  one `.json` file — this is your backup and your way to move data to
  another browser or computer.
- **Import Backup** reads that file back in and restores the records.

A simple habit: export after any batch of units you don't want to risk
losing, and keep that file somewhere backed up (shared drive, email to
yourself, etc.).

## What's inside this package

```
Manufacturing_Traveller_App.html   the app — this is the only file you need
README.md                          this file
```

## If you outgrow the browser version

There's also a desktop (Python/Tkinter) edition of this same traveller
that saves each unit as its own `.json` file on disk in a `travellers/`
folder — better suited if you want per-unit files you can browse, back up
with a normal file sync tool, or version control. Ask if you'd like that
version (again).

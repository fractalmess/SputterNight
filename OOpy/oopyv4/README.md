cd # oopy

A Tkinter + Matplotlib GUI for Ocean Optics / Ocean Insight spectrometers
(USB2000+ and most others supported by
[python-seabreeze](https://github.com/ap--/python-seabreeze)).

## Features

- Auto-detects and connects to the first attached spectrometer
- Live streaming spectrum view, adjustable integration time and scan averaging
- Dark-spectrum capture and subtraction
- Single-shot acquisition, save to CSV or PNG
- **Scheduled / automated acquisition**: configure a save folder, filename
  pattern, and interval once, then let it run unattended -- each acquisition
  is saved straight to disk with a live countdown and activity log in the GUI

## Setup

### Using uv (recommended)

```bash
uv sync
```

This installs into a local `.venv` using the exact versions pinned in
`uv.lock`.

### Using plain pip

```bash
python -m venv .venv
source .venv/bin/activate  # .venv\Scripts\activate on Windows
pip install -r requirements.txt
```

For development (running the test suite):

```bash
pip install -r requirements-dev.txt
```

### Spectrometer USB drivers (one-time, either install method)

`seabreeze` needs its USB backend set up once:

```bash
seabreeze_os_setup
```

On Linux this also installs udev rules so the spectrometer doesn't need
root access. See the
[python-seabreeze docs](https://github.com/ap--/python-seabreeze) for
Windows/OmniDriver alternatives.

## Running

```bash
uv run main.py
# or, with a manually-activated venv:
python main.py
```

## Testing

The scheduled-acquisition logic is covered by a pytest suite that runs
against a mock spectrometer, so it doesn't require real hardware attached:

```bash
uv run pytest
```

Note: these tests validate the scheduling/threading/file-saving logic in
isolation. They are not a substitute for a real hardware smoke test before
trusting an unattended run against your actual instrument.

## Requirements files

- `requirements.txt` -- runtime dependencies only, exported from `uv.lock`
- `requirements-dev.txt` -- runtime + dev dependencies (pytest), also
  exported from `uv.lock`

Both are generated with `uv export` and kept in sync with `pyproject.toml` /
`uv.lock`, which remain the source of truth. Regenerate after changing
dependencies:

```bash
uv export --no-hashes --no-header --no-dev --format requirements-txt -o requirements.txt
uv export --no-hashes --no-header --format requirements-txt -o requirements-dev.txt
```

Note: newer `uv` versions include the `dev` dependency group by default in
`uv export`, so `requirements.txt` needs the explicit `--no-dev` flag or it
will silently pull in pytest and its dependencies too -- caught by diffing
the two output files against each other before trusting them.

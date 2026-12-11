"""
monochromator.py
=================

Minimal driver for a Newport Cornerstone CS130B-3-MC (1/8 m, motor-
controlled, triple-grating turret) monochromator over RS-232/USB-serial.

*** IMPORTANT ***
The exact command strings below (GOTO_TEMPLATE, QUERY_WAVELENGTH, etc.)
are Newport's typical Cornerstone command syntax, but firmware/command
sets vary by controller revision. VERIFY EVERY COMMAND STRING against
your CS130B-3-MC's programming manual before trusting this against real
hardware. They are isolated at the top of MonochromatorCS130B on purpose
so they're easy to correct in one place.

Until you've verified the commands, run with `simulate=True` (the
default) -- it fakes wavelength moves with realistic timing so the rest
of the program (light_source_test.py, its GUI, its tests) can be built
and tested without touching the instrument.

Requires `pyserial` for real hardware use:
    pip install pyserial
"""

import time


class MonochromatorError(RuntimeError):
    pass


class MonochromatorCS130B:
    """Talks to one Newport CS130B-3-MC over a serial connection.

    Parameters
    ----------
    port : str
        Serial port, e.g. "COM5" (Windows) or "/dev/ttyUSB0" (Linux).
        Ignored when simulate=True.
    baudrate : int
        Default 9600 -- CONFIRM against your controller's DIP-switch /
        menu-configured baud rate.
    grating : int or None
        Grating index to select on connect (1/2/3 for the triple
        turret), or None to leave whatever grating is already active.
    simulate : bool
        If True (the default), no serial port is opened and all moves
        are faked with a short sleep proportional to distance moved --
        safe for development and for running the test suite without
        hardware attached.
    settle_time_s : float
        Extra dwell time after the monochromator reports it has
        reached the target wavelength, to let the output stabilize
        before a measurement is taken. Also used, scaled, in the
        simulated move timing.
    """

    # --- Command templates: VERIFY against the CS130B-3-MC manual -----
    GOTO_TEMPLATE = "GOWAVE {wavelength_nm:.2f}\r"
    QUERY_WAVELENGTH = "WAVE?\r"
    SELECT_GRATING_TEMPLATE = "GRAT {grating}\r"
    QUERY_GRATING = "GRAT?\r"
    # ---------------------------------------------------------------

    def __init__(self, port="COM5", baudrate=9600, grating=None,
                 simulate=True, settle_time_s=0.5, move_timeout_s=30.0):
        self.port = port
        self.baudrate = baudrate
        self.settle_time_s = settle_time_s
        self.move_timeout_s = move_timeout_s
        self.simulate = simulate
        self._ser = None
        self._sim_wavelength_nm = 500.0  # arbitrary simulated starting point

        if not simulate:
            try:
                import serial  # pyserial
            except ImportError as exc:
                raise MonochromatorError(
                    "pyserial is required for real hardware use. "
                    "Install it with: pip install pyserial"
                ) from exc
            self._ser = serial.Serial(port=port, baudrate=baudrate, timeout=2)

        if grating is not None:
            self.select_grating(grating)

    # ------------------------------------------------------------ I/O ---
    def _send(self, command):
        if self.simulate:
            return ""
        self._ser.write(command.encode("ascii"))
        # Most Newport controllers echo/terminate replies with \r\n;
        # adjust this read logic if your unit behaves differently.
        return self._ser.readline().decode("ascii", errors="replace").strip()

    def close(self):
        if self._ser is not None:
            self._ser.close()
            self._ser = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # ------------------------------------------------------ grating -----
    def select_grating(self, grating):
        self._send(self.SELECT_GRATING_TEMPLATE.format(grating=grating))
        if self.simulate:
            time.sleep(0.2)

    # ---------------------------------------------------- wavelength ----
    def get_wavelength_nm(self):
        if self.simulate:
            return self._sim_wavelength_nm
        reply = self._send(self.QUERY_WAVELENGTH)
        try:
            return float(reply)
        except ValueError:
            raise MonochromatorError(f"Unexpected reply to wavelength query: {reply!r}")

    def goto_wavelength_nm(self, wavelength_nm, poll_interval_s=0.2):
        """Move to `wavelength_nm` and block until the move completes
        (polling get_wavelength_nm() until it's within 0.05 nm of the
        target, or move_timeout_s elapses)."""
        if self.simulate:
            distance = abs(wavelength_nm - self._sim_wavelength_nm)
            # Fake ~50 nm/s scan speed -- not a real spec, just plausible
            # timing so the rest of the program can be exercised end to end.
            time.sleep(min(2.0, 0.02 * distance))
            self._sim_wavelength_nm = wavelength_nm
            time.sleep(self.settle_time_s)
            return

        self._send(self.GOTO_TEMPLATE.format(wavelength_nm=wavelength_nm))
        start = time.time()
        while time.time() - start < self.move_timeout_s:
            current = self.get_wavelength_nm()
            if abs(current - wavelength_nm) < 0.05:
                time.sleep(self.settle_time_s)
                return
            time.sleep(poll_interval_s)
        raise MonochromatorError(
            f"Timed out waiting for monochromator to reach {wavelength_nm:.2f} nm "
            f"(move_timeout_s={self.move_timeout_s})."
        )

"""MCP tools for the RF Explorer Signal Generator Combo."""

import functools
import os
import sys
import time

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations

from .generator import MAX_DBM, Generator, GeneratorError
from .link import LinkError, SerialLink, candidate_ports

PORT = os.environ.get("RFE_PORT", "auto")
MAX_POWER = float(os.environ.get("RFE_MAX_POWER_DBM", str(MAX_DBM)))
KEEP_RF_ON = os.environ.get("RFE_KEEP_RF_ON", "0").lower() in ("1", "true", "yes")

mcp = MCPServer(
    name="rfexplorer-gen",
    instructions=(
        "Controls an RF Explorer Signal Generator Combo (100 kHz to 6 GHz, 1 kHz steps, unmodulated carrier) over USB "
        f"serial (port: {PORT}). Start with get_status. set_cw, sweep_frequency, sweep_amplitude and step_list EMIT RF "
        "POWER immediately; rf_off stops it. Levels are in dBm on a 0.25 dB grid, calibrated only from -40 to +10 dBm "
        "(up to 0 dBm at 1 MHz and below, +5 dBm up to 10 MHz, 0 dBm above 5.2 GHz); typical accuracy 1.5 dB. "
        f"Frequencies are in Hz. Configured power limit: {MAX_POWER:g} dBm. "
        "SAFETY: before the first use ask the user what is connected to the RF output. The output needs a 50 ohm load, "
        "and the level must suit the connected input. With an antenna only licence-exempt bands at low power are "
        "acceptable (the user is responsible). Prefer duration_s, so that RF goes off by itself, and call rf_off when "
        "done. RF started here is also switched off when this server ends. The port is opened only during a call."
    ),
)

READ = ToolAnnotations(read_only_hint=True, destructive_hint=False)
SAFE = ToolAnnotations(read_only_hint=False, destructive_hint=False)
ACTIVE = ToolAnnotations(read_only_hint=False, destructive_hint=True)

_gen = Generator(SerialLink(PORT), MAX_POWER)


def tool(annotations: ToolAnnotations):
    """Register a tool; every exception reaches the AI client with its real message."""

    def deco(fn):
        @functools.wraps(fn)
        def wrapper(*a, **k):
            try:
                return fn(*a, **k)
            except ToolError:
                raise
            except (LinkError, GeneratorError) as e:
                raise ToolError(str(e)) from e
            except Exception as e:  # noqa: BLE001
                raise ToolError(f"{type(e).__name__}: {e}") from e

        return mcp.tool(annotations=annotations)(wrapper)

    return deco


@tool(READ)
def list_ports() -> dict:
    """CP210x USB serial ports on this PC and the configured port. Does not touch the device."""
    return {"configured": PORT, "candidates": candidate_ports()}


@tool(READ)
def get_status() -> dict:
    """Model, firmware, serial number, mode, frequency, level, RF on/off, temperature and auto-off state.

    "stored" holds the settings of all modes. The level is what the device reports, not a measured value.
    """
    st = _gen.require_combo()
    st = {"port": _gen.link.port, "model": "RFE6GEN Signal Generator Combo"} | st
    st["max_power_limit_dbm"] = MAX_POWER
    if _gen.auto_off_at is not None:
        st["auto_off_in_s"] = round(max(0.0, _gen.auto_off_at - time.monotonic()), 1)
    if _gen.last_auto_off:
        st["last_auto_off"] = _gen.last_auto_off
    return st


@tool(ACTIVE)
def set_cw(
    frequency_hz: float, power_dbm: float, duration_s: float | None = None, allow_uncalibrated: bool = False
) -> dict:
    """Emit an unmodulated carrier NOW (also changes a running one).

    frequency_hz: 100 kHz to 6 GHz in 1 kHz steps. power_dbm: 0.25 dB steps. duration_s: RF goes off automatically
    after this time; without it RF stays on until rf_off or the end of this server.
    """
    return _gen.cw(frequency_hz, power_dbm, duration_s, allow_uncalibrated)


@tool(ACTIVE)
def sweep_frequency(
    start_hz: float, stop_hz: float, power_dbm: float, steps: int = 100, step_delay_ms: int = 100,
    duration_s: float | None = None, allow_uncalibrated: bool = False,
) -> dict:
    """Start a repeating stepped frequency sweep in the device NOW.

    steps+1 frequencies from start to stop; (stop-start)/steps must be a multiple of 1 kHz. The device adds its own
    settling time to step_delay_ms. Not synchronised with any receiver: use max hold, or step_list/set_cw.
    """
    return _gen.sweep_frequency(start_hz, stop_hz, steps, power_dbm, step_delay_ms, duration_s, allow_uncalibrated)


@tool(ACTIVE)
def sweep_amplitude(
    frequency_hz: float, start_dbm: float, stop_dbm: float, step_db: float = 1.0, step_delay_ms: int = 500,
    duration_s: float | None = None, allow_uncalibrated: bool = False,
) -> dict:
    """Start a repeating amplitude sweep at one frequency in the device NOW (start below stop, step >= 0.25 dB)."""
    return _gen.sweep_amplitude(
        frequency_hz, start_dbm, stop_dbm, step_db, step_delay_ms, duration_s, allow_uncalibrated
    )


@tool(ACTIVE)
def step_list(points: list[list[float]], dwell_s: float = 1.0, allow_uncalibrated: bool = False) -> dict:
    """Emit a list of [frequency_hz, power_dbm] carriers one after the other, then switch RF off.

    Blocks until finished (max 600 s; about 0.3 s per point is added to dwell_s). All points are validated first.
    """
    if any(len(p) != 2 for p in points):
        raise GeneratorError("Every point must be [frequency_hz, power_dbm]")
    return _gen.step_list([(p[0], p[1]) for p in points], dwell_s, allow_uncalibrated)


@tool(SAFE)
def rf_off() -> dict:
    """Switch the RF output off, stop any sweep and verify it by reading the state back."""
    return _gen.rf_off()


def main() -> None:
    try:
        mcp.run()
    finally:
        if not KEEP_RF_ON:
            try:
                _gen.shutdown()
            except Exception as e:  # noqa: BLE001
                print(f"RF could not be switched off at exit: {e}", file=sys.stderr)


if __name__ == "__main__":
    main()

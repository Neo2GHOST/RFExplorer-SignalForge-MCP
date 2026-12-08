"""RF Explorer Signal Generator Combo (RFE6GEN main board + RFEGEN expansion): protocol and limits.

Protocol: https://github.com/RFExplorer/RFExplorer-for-.NET/wiki/RF-Explorer-UART-API-interface-specification
Calibrated level limits: GetSignalGeneratorExpansionAdjustedAmplitude in RFExplorer-for-.NET.
"""

import math
import threading
import time

from .link import LinkError, SerialLink

MODEL_MAIN, MODEL_EXPANSION = 60, 61
MIN_KHZ, MAX_KHZ = 100, 6_000_000
MIN_DBM, MAX_DBM = -60.0, 15.0
MIN_CAL_DBM = -40.0
MAX_STEPS, MAX_DELAY_MS = 9999, 65_535


class GeneratorError(Exception):
    pass


# ------------------------------------------------------------------------------------------- units
def to_khz(frequency_hz: float, name: str = "frequency_hz") -> int:
    if not math.isfinite(frequency_hz):
        raise GeneratorError(f"{name}={frequency_hz} is not a frequency")
    khz = round(frequency_hz / 1000)
    if abs(frequency_hz - khz * 1000) > 1e-3:
        raise GeneratorError(f"{name}={frequency_hz:.12g}: the generator resolution is 1 kHz")
    if not MIN_KHZ <= khz <= MAX_KHZ:
        raise GeneratorError(f"{name}={frequency_hz:.12g}: the range is 100 kHz to 6 GHz")
    return khz


def check_grid(value: float, name: str) -> float:
    if not math.isfinite(value) or abs(value * 4 - round(value * 4)) > 1e-6:
        raise GeneratorError(f"{name}={value}: the level resolution is 0.25 dB")
    return round(value * 4) / 4


def power_text(dbm: float) -> str:
    """-30.25 -> '-30.2': one decimal, truncated, as the firmware itself reports quarter-dB levels."""
    tenths = int(abs(dbm) * 10 + 1e-6)
    return f"{'-' if dbm < 0 else '+'}{tenths // 10:02d}.{tenths % 10}"


def power_value(text: str) -> float:
    """'-30.2' -> -30.25 (the firmware drops the last digit of .25 and .75)."""
    v = float(text)
    tenths = round(abs(v) * 10) % 10
    return math.copysign(round(abs(v) + (0.05 if tenths in (2, 7) else 0.0), 2), v) if v else 0.0


def calibrated_max_dbm(khz: int) -> float:
    if khz <= 1_000:
        return 0.0
    if khz <= 10_000:
        return 5.0
    if khz <= 5_200_000:
        return 10.0
    return 0.0


def calibrated_range(khz_lo: int, khz_hi: int) -> tuple[float, float]:
    # the limit rises and then falls with frequency, so the lower of both band ends applies
    return MIN_CAL_DBM, min(calibrated_max_dbm(khz_lo), calibrated_max_dbm(khz_hi))


# ----------------------------------------------------------------------------------------- parsing
def parse_mode_line(line: str) -> dict | None:
    """Parse #C5-G (CW), #C5-F (frequency sweep), #C5-A (amplitude sweep)."""
    if not line.startswith(("#C5-G:", "#C5-F:", "#C5-A:")):
        return None
    f = line[6:].split(",")
    try:
        if line[4] == "G":
            return {"mode": "CW", "frequency_hz": int(f[0]) * 1000, "power_dbm": power_value(f[1]), "rf_on": f[2] == "1"}
        if line[4] == "F":
            start, steps, step = int(f[0]), int(f[1]), int(f[2])
            return {
                "mode": "FREQUENCY_SWEEP", "start_hz": start * 1000, "stop_hz": (start + steps * step) * 1000,
                "step_hz": step * 1000, "steps": steps, "power_dbm": power_value(f[3]), "rf_on": f[4] == "1",
                "step_delay_ms": int(f[5]),
            }
        return {
            "mode": "AMPLITUDE_SWEEP", "frequency_hz": int(f[0]) * 1000, "step_db": power_value(f[1]),
            "start_dbm": power_value(f[2]), "stop_dbm": power_value(f[3]), "rf_on": f[4] == "1",
            "step_delay_ms": int(f[5]),
        }
    except (IndexError, ValueError) as e:
        raise GeneratorError(f"Cannot parse the device reply {line!r}") from e


def parse_config(lines: list[str]) -> dict:
    """Reply to C0 -> identification and current state."""
    out: dict = {"mode": "UNKNOWN"}
    try:
        for ln in lines:
            if ln.startswith("#Sn"):
                out["serial"] = ln[3:19]
            elif ln.startswith("#C3-M:"):
                f = ln[6:].split(",")
                out |= {"main_model": int(f[0]), "expansion_model": int(f[1]), "firmware": f[2].strip()}
            elif ln.startswith("#C5-*:"):
                f = ln[6:].split(",")
                # all settings, also those of inactive modes
                out["stored"] = {
                    "sweep_start_hz": int(f[0]) * 1000, "cw_hz": int(f[1]) * 1000, "sweep_steps": int(f[2]),
                    "sweep_step_hz": int(f[3]) * 1000, "power_dbm": power_value(f[4]), "amp_step_db": power_value(f[5]),
                    "amp_start_dbm": power_value(f[6]), "amp_stop_dbm": power_value(f[7]), "step_delay_ms": int(f[9]),
                }
                out["rf_on"] = f[8] == "1"
            elif ln.startswith("#CAL:"):
                out["calibration"] = {"main_board": ln[5:6] == "1", "expansion": ln[6:7] == "1"}
            elif ln.startswith("#T:"):
                code = int(ln[3:])
                out["temperature_c_range"] = [10 * code - 10, 10 * code]
            elif (m := parse_mode_line(ln)) is not None:
                out |= m
    except (IndexError, ValueError) as e:
        raise GeneratorError(f"Cannot parse the device reply {ln!r}") from e
    return out


# --------------------------------------------------------------------------------------- generator
class Generator:
    def __init__(self, link: SerialLink, max_power_dbm: float = MAX_DBM):
        self.link = link
        self.max_power_dbm = max_power_dbm
        self.rf_started_here = False
        self.auto_off_at: float | None = None
        self.last_auto_off: str | None = None
        self._timer: threading.Timer | None = None
        self._token = 0

    # -- state ----------------------------------------------------------------------------------
    def status(self) -> dict:
        lines = self.link.transact("C0", ("#T:",), timeout=2.0)
        st = parse_config(lines)
        if "main_model" not in st:
            raise GeneratorError(f"No RF Explorer answered on {self.link.port} (received {lines!r})")
        return st

    def require_combo(self) -> dict:
        st = self.status()
        if (st["main_model"], st["expansion_model"]) != (MODEL_MAIN, MODEL_EXPANSION):
            raise GeneratorError(
                f"Connected RF Explorer model {st['main_model']}/{st['expansion_model']} is not the Signal Generator "
                "Combo (60/61); only the Combo is supported"
            )
        return st

    # -- limits ---------------------------------------------------------------------------------
    def check_level(self, dbm: float, khz_lo: int, khz_hi: int, allow_uncalibrated: bool, name: str) -> tuple[float, bool]:
        """Validated level and whether it is inside the calibrated range."""
        dbm = check_grid(dbm, name)
        if not MIN_DBM <= dbm <= MAX_DBM:
            raise GeneratorError(f"{name}={dbm}: the range is {MIN_DBM:g} to {MAX_DBM:+g} dBm")
        if dbm > self.max_power_dbm:
            raise GeneratorError(f"{name}={dbm} exceeds the configured safety limit RFE_MAX_POWER_DBM={self.max_power_dbm:g}")
        lo, hi = calibrated_range(khz_lo, khz_hi)
        calibrated = lo <= dbm <= hi
        if not calibrated and not allow_uncalibrated:
            raise GeneratorError(
                f"{name}={dbm} is outside the calibrated range {lo:g} to {hi:+g} dBm at this frequency; "
                "set allow_uncalibrated=true to use it anyway"
            )
        return dbm, calibrated

    # -- output ---------------------------------------------------------------------------------
    def _start(self, cmd: str, prefix: str, expected: dict, duration_s: float | None) -> dict:
        if duration_s is not None and not 0 < duration_s <= 86_400:
            raise GeneratorError("duration_s must be between 0 and 86400")
        with self.link.session():
            self.require_combo()
            self._cancel_timer()
            self.rf_started_here = True  # from here on the output may be on
            try:
                lines = self.link.transact(cmd, (prefix,), timeout=2.0)
                reply = next((m for ln in lines if ln.startswith(prefix) and (m := parse_mode_line(ln))), None)
                if reply is None:
                    raise GeneratorError(f"The generator did not confirm '{cmd}' (received {lines!r}).")
                wrong = {k: (v, reply.get(k)) for k, v in expected.items() if reply.get(k) != v}
                if not reply["rf_on"] or wrong:
                    raise GeneratorError(f"The generator reports other settings than requested: {wrong or 'RF is off'}.")
            except Exception as e:
                try:
                    self.rf_off()
                    note = "RF was switched off."
                except Exception as e2:  # noqa: BLE001
                    note = f"SWITCHING RF OFF FAILED TOO ({e2}); switch it off at the device."
                raise GeneratorError(f"{e} {note}") from e
            if duration_s is not None:
                self._arm_timer(duration_s)
                reply["auto_off_after_s"] = duration_s
        if extra := [ln for ln in lines if not ln.startswith(prefix)]:
            reply["device_messages"] = extra
        return reply

    def cw(self, frequency_hz: float, power_dbm: float, duration_s=None, allow_uncalibrated=False) -> dict:
        khz = to_khz(frequency_hz)
        dbm, cal = self.check_level(power_dbm, khz, khz, allow_uncalibrated, "power_dbm")
        res = self._start(
            f"C5-F:{khz:07d},{power_text(dbm)}", "#C5-G:", {"frequency_hz": khz * 1000, "power_dbm": dbm}, duration_s
        )
        return res | {"level_calibrated": cal}

    def sweep_frequency(
        self, start_hz: float, stop_hz: float, steps: int, power_dbm: float, step_delay_ms: int,
        duration_s=None, allow_uncalibrated=False,
    ) -> dict:
        start, stop = to_khz(start_hz, "start_hz"), to_khz(stop_hz, "stop_hz")
        if stop <= start:
            raise GeneratorError("stop_hz must be above start_hz")
        if not 1 <= steps <= MAX_STEPS:
            raise GeneratorError(f"steps must be 1 to {MAX_STEPS}")
        if (stop - start) % steps:
            raise GeneratorError(f"(stop_hz - start_hz) / steps must be a multiple of 1 kHz, got {(stop - start) / steps:g} kHz")
        self._check_delay(step_delay_ms)
        step = (stop - start) // steps
        dbm, cal = self.check_level(power_dbm, start, stop, allow_uncalibrated, "power_dbm")
        res = self._start(
            f"C5-F:{start:07d},{power_text(dbm)},{steps:04d},{step:07d},{step_delay_ms:05d}", "#C5-F:",
            {"start_hz": start * 1000, "stop_hz": stop * 1000, "steps": steps, "step_hz": step * 1000,
             "power_dbm": dbm, "step_delay_ms": step_delay_ms},
            duration_s,
        )
        return res | {"level_calibrated": cal}

    def sweep_amplitude(
        self, frequency_hz: float, start_dbm: float, stop_dbm: float, step_db: float, step_delay_ms: int,
        duration_s=None, allow_uncalibrated=False,
    ) -> dict:
        khz = to_khz(frequency_hz)
        a, cal_a = self.check_level(start_dbm, khz, khz, allow_uncalibrated, "start_dbm")
        b, cal_b = self.check_level(stop_dbm, khz, khz, allow_uncalibrated, "stop_dbm")
        if b <= a:
            raise GeneratorError("stop_dbm must be above start_dbm")
        step = check_grid(step_db, "step_db")
        if step <= 0 or abs((b - a) / step - round((b - a) / step)) > 1e-9:
            raise GeneratorError("step_db must be positive and divide stop_dbm - start_dbm without a remainder")
        self._check_delay(step_delay_ms)
        res = self._start(
            f"C5-A:{khz:07d},{power_text(a)},{power_text(step)},{power_text(b)},{step_delay_ms:05d}", "#C5-A:",
            {"frequency_hz": khz * 1000, "start_dbm": a, "stop_dbm": b, "step_db": step, "step_delay_ms": step_delay_ms},
            duration_s,
        )
        return res | {"level_calibrated": cal_a and cal_b}

    @staticmethod
    def _check_delay(ms: int) -> None:
        if not 1 <= ms <= MAX_DELAY_MS:
            raise GeneratorError(f"step_delay_ms must be 1 to {MAX_DELAY_MS}")

    def step_list(self, points: list[tuple[float, float]], dwell_s: float, allow_uncalibrated=False) -> dict:
        """Play (frequency_hz, power_dbm) points one after the other, then switch RF off."""
        if not points:
            raise GeneratorError("points is empty")
        if not 0 <= dwell_s or len(points) * (dwell_s + 0.4) > 600:
            raise GeneratorError("dwell_s must not be negative and the list must not take more than 600 s")
        checked = []
        for f, p in points:  # validate everything before the first one is transmitted
            khz = to_khz(f)
            checked.append((khz * 1000, self.check_level(p, khz, khz, allow_uncalibrated, "power_dbm")[0]))
        log, t0 = [], time.monotonic()
        with self.link.session():
            try:
                for f, p in checked:
                    self.cw(f, p, allow_uncalibrated=allow_uncalibrated)
                    log.append({"t_s": round(time.monotonic() - t0, 3), "frequency_hz": f, "power_dbm": p})
                    time.sleep(dwell_s)
            finally:
                final = self.rf_off()
        return {"points": log, "rf_on": final["rf_on"]}

    def rf_off(self) -> dict:
        """Switch RF off and verify it with a separate status query."""
        with self.link.session():
            st: dict = {}
            for _ in range(3):
                self.link.transact("CP0", ("#C5-",), timeout=0.6)
                st = self.status()
                if st.get("rf_on") is False:
                    self._cancel_timer()
                    self.rf_started_here = False
                    return st
        raise GeneratorError(f"RF IS STILL ON after three switch-off commands: {st}. Switch it off at the device.")

    # -- auto-off -------------------------------------------------------------------------------
    def _cancel_timer(self) -> None:
        self._token += 1
        if self._timer is not None:
            self._timer.cancel()
        self._timer = None
        self.auto_off_at = None

    def _arm_timer(self, seconds: float) -> None:
        self.auto_off_at = time.monotonic() + seconds
        self._timer = threading.Timer(seconds, self._auto_off, (self._token,))
        self._timer.daemon = True
        self._timer.start()

    def _auto_off(self, token: int) -> None:
        for _ in range(20):
            with self.link.lock:
                if token != self._token:
                    return  # superseded by a newer command
                try:
                    self.rf_off()
                    self.last_auto_off = "ok"
                    return
                except (LinkError, GeneratorError) as e:
                    self.last_auto_off = f"FAILED: {e}"
            time.sleep(1)

    def shutdown(self) -> None:
        with self.link.lock:
            if self.rf_started_here:
                self.rf_off()

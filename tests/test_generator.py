"""Offline tests against a simulated Combo (replies modelled on the real device, firmware 01.35)."""

import time
from contextlib import contextmanager
from threading import RLock

import pytest

from rfexplorer_gen_mcp import generator as g
from rfexplorer_gen_mcp.link import LinkError, frame

RECORDED = [
    "#Sn0123456789ABCDEF",
    "#C5-*:2457376,2435000,0008,0004051,+15.0,+01.0,-35.0,-15.0,0,00001",
    "#C3-M:060,061,01.35", "#QA:2", "CD:221112163204", "#CAL:110", "#C5-G:2435000,+15.0,0", "#T:3",
]


class FakeLink:
    port = "COMX"

    def __init__(self, model="060,061"):
        self.lock, self.sent, self.model = RLock(), [], model
        self.mode_line, self.on = "#C5-G:2435000,-30.0,{}", 0
        self.ignore_off = False
        self.echo_override = None

    @contextmanager
    def session(self):
        with self.lock:
            yield

    def transact(self, cmd, until, timeout=2.0):
        self.sent.append(cmd)
        if cmd == "C0":
            return [f"#C3-M:{self.model},01.35",
                    f"#C5-*:2430000,2435000,0010,0001000,-30.0,+01.0,-40.0,-30.0,{self.on},00100",
                    self.mode_line.format(self.on), "#T:3"]
        if cmd == "CP0":
            if not self.ignore_off:
                self.on = 0
            return [self.mode_line.format(self.on)]
        f = cmd[5:].split(",")
        self.on = 1
        if cmd.startswith("C5-F:") and len(f) == 2:
            self.mode_line = f"#C5-G:{f[0]},{f[1]},{{}}"
        elif cmd.startswith("C5-F:"):
            self.mode_line = f"#C5-F:{f[0]},{f[2]},{f[3]},{f[1]},{{}},{f[4]}"
        elif cmd.startswith("C5-A:"):
            self.mode_line = f"#C5-A:{f[0]},{f[2]},{f[1]},{f[3]},{{}},{f[4]}"
        if self.echo_override:
            return [self.echo_override]
        return [self.mode_line.format(self.on)]


@pytest.fixture
def gen():
    return g.Generator(FakeLink())


def rf_commands(gen):
    return [c for c in gen.link.sent if c.startswith("C5")]


def test_frame():
    assert frame("C0") == b"#\x04C0"
    assert frame("C5-F:2435000,-30.0")[1] == 20
    with pytest.raises(LinkError):
        frame("x" * 63)


def test_parse_recorded_config():
    st = g.parse_config(RECORDED)
    assert st["serial"] == "0123456789ABCDEF"
    assert (st["main_model"], st["expansion_model"], st["firmware"]) == (60, 61, "01.35")
    assert st["mode"] == "CW" and st["frequency_hz"] == 2_435_000_000
    assert st["power_dbm"] == 15 and st["rf_on"] is False
    assert st["temperature_c_range"] == [20, 30]
    assert st["calibration"] == {"main_board": True, "expansion": True}


def test_garbled_config_is_an_error():
    with pytest.raises(g.GeneratorError, match="Cannot parse"):
        g.parse_config(["#C5-*:24573"])


@pytest.mark.parametrize("dbm,text", [
    (-30, "-30.0"), (-30.25, "-30.2"), (-30.5, "-30.5"), (-30.75, "-30.7"), (0, "+00.0"), (-0.25, "-00.2"),
    (5.75, "+05.7"), (15, "+15.0"), (-60, "-60.0"),
])
def test_power_round_trip(dbm, text):
    assert g.power_text(dbm) == text
    assert g.power_value(text) == dbm


def test_whole_grid_round_trips():
    for q in range(-240, 61):
        assert g.power_value(g.power_text(q / 4)) == q / 4


def test_cw(gen):
    r = gen.cw(2.435e9, -30.25)
    assert rf_commands(gen) == ["C5-F:2435000,-30.2"]
    assert r["rf_on"] and r["power_dbm"] == -30.25 and r["level_calibrated"]
    assert gen.rf_started_here


def test_frequency_sweep(gen):
    r = gen.sweep_frequency(2.43e9, 2.44e9, 10, -30, 100)
    assert rf_commands(gen) == ["C5-F:2430000,-30.0,0010,0001000,00100"]
    assert r["stop_hz"] == 2_440_000_000


def test_amplitude_sweep(gen):
    r = gen.sweep_amplitude(2.435e9, -40, -30, 1, 200)
    assert rf_commands(gen) == ["C5-A:2435000,-40.0,+01.0,-30.0,00200"]
    assert r["stop_dbm"] == -30


@pytest.mark.parametrize("call", [
    lambda x: x.cw(2.4350005e9, -30),
    lambda x: x.cw(float("nan"), -30),
    lambda x: x.cw(50e3, -30),
    lambda x: x.cw(6.001e9, -30),
    lambda x: x.cw(2.435e9, -30.1),
    lambda x: x.cw(2.435e9, float("nan")),
    lambda x: x.cw(2.435e9, 15.25, allow_uncalibrated=True),
    lambda x: x.cw(2.435e9, 11),
    lambda x: x.cw(2.435e9, -41),
    lambda x: x.cw(5.8e9, 1),
    lambda x: x.cw(5e6, 6),
    lambda x: x.cw(2.435e9, -30, duration_s=0),
    lambda x: x.sweep_frequency(2.44e9, 2.43e9, 10, -30, 100),
    lambda x: x.sweep_frequency(2.43e9, 2.44e9, 7, -30, 100),
    lambda x: x.sweep_frequency(2.43e9, 2.44e9, 0, -30, 100),
    lambda x: x.sweep_frequency(2.43e9, 2.44e9, 10, -30, 0),
    lambda x: x.sweep_frequency(5.1e9, 5.3e9, 10, 5, 100),
    lambda x: x.sweep_amplitude(2.435e9, -30, -40, 1, 100),
    lambda x: x.sweep_amplitude(2.435e9, -40, -30, 3, 100),
    lambda x: x.sweep_amplitude(2.435e9, -40, -30, 0, 100),
    lambda x: x.step_list([(2.435e9, -30), (2.435e9, 20)], 0),
    lambda x: x.step_list([], 0),
    lambda x: x.step_list([(2.435e9, -30)], 601),
])
def test_refused_before_any_rf(gen, call):
    with pytest.raises(g.GeneratorError):
        call(gen)
    assert rf_commands(gen) == []


def test_power_limit():
    x = g.Generator(FakeLink(), max_power_dbm=-10)
    with pytest.raises(g.GeneratorError, match="RFE_MAX_POWER_DBM"):
        x.cw(2.435e9, -9.75)
    x.cw(2.435e9, -10)


def test_uncalibrated_needs_opt_in(gen):
    assert gen.cw(2.435e9, -50, allow_uncalibrated=True)["level_calibrated"] is False


def test_other_model_refused():
    x = g.Generator(FakeLink(model="060,255"))
    with pytest.raises(g.GeneratorError, match="only the Combo"):
        x.cw(2.435e9, -30)
    assert rf_commands(x) == []


@pytest.mark.parametrize("echo", ["#C5-G:2435000,-10.0,1", "#C5-G:2435000,-30.0,0", "garbage"])
def test_wrong_confirmation_switches_off(gen, echo):
    gen.link.echo_override = echo
    with pytest.raises(g.GeneratorError, match="RF was switched off"):
        gen.cw(2.435e9, -30)
    assert gen.link.on == 0 and not gen.rf_started_here


def test_rf_off_failure_is_reported(gen):
    gen.cw(2.435e9, -30)
    gen.link.ignore_off = True
    with pytest.raises(g.GeneratorError, match="STILL ON"):
        gen.rf_off()
    assert gen.rf_started_here


def test_auto_off(gen):
    gen.cw(2.435e9, -30, duration_s=0.05)
    assert gen.link.on == 1
    time.sleep(0.4)
    assert gen.link.on == 0 and gen.last_auto_off == "ok"


def test_newer_command_cancels_auto_off(gen):
    gen.cw(2.435e9, -30, duration_s=0.1)
    gen.cw(2.436e9, -30)
    time.sleep(0.4)
    assert gen.link.on == 1


def test_step_list_ends_with_rf_off(gen):
    r = gen.step_list([(2.43e9, -30), (2.44e9, -31)], 0)
    assert len(r["points"]) == 2 and r["rf_on"] is False and gen.link.on == 0


def test_shutdown_only_stops_own_rf(gen):
    gen.link.on = 1
    gen.shutdown()
    assert gen.link.sent == []
    gen.cw(2.435e9, -30)
    gen.shutdown()
    assert gen.link.on == 0


def test_c3_power_commands_are_never_sent(gen):
    # on the Combo C3-F switches RF on at the last C5 level, ignoring its own level fields
    gen.cw(2.435e9, -30)
    gen.sweep_frequency(2.43e9, 2.44e9, 10, -30, 100)
    gen.rf_off()
    assert not any(c.startswith(("C3-", "CP1")) for c in gen.link.sent)

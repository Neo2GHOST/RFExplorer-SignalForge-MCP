# RF Explorer SignalForge MCP — AI control of the RF Explorer 6 GHz signal generator

<p align="center">
  <img src="docs/images/rf-explorer-signal-generator-combo.jpg" alt="RF Explorer handheld RF signal generator (Signal Generator Combo)" width="420">
</p>

<p align="center"><sub>RF Explorer handheld RF signal generator (Signal Generator Combo) — the instrument this server was developed and tested on. Photo: Neo2GHOST.</sub></p>

**RF Explorer SignalForge** is a [Model Context Protocol (MCP)](https://modelcontextprotocol.io) server that lets an
AI assistant use an **RF Explorer Signal Generator Combo** (100 kHz – 6 GHz, −60 … +15 dBm) as a programmable RF source
over USB, for example to test receivers, filters or power sensors automatically.

What it offers:

- **CW carrier** at any frequency (1 kHz steps) and level (0.25 dB grid) — `set_cw`.
- **Frequency sweep** and **amplitude sweep** with dwell time — `sweep_frequency`, `sweep_amplitude`.
- **Step lists** of arbitrary frequency/level pairs — `step_list`.
- **Safety**: configurable power limit, optional `duration_s` so RF switches itself off, RF switched off when the
  server ends, and warnings outside the calibrated level range.

Verification results and device quirks: [docs/NOTES.md](docs/NOTES.md).

## Compatible instruments

| Instrument | Status |
|---|---|
| **RF Explorer Signal Generator Combo** (RFE6GEN main board + expansion board, firmware 01.35) | ✅ **Verified** |
| RF Explorer RFE6GEN with the separately sold Signal Generator Expansion board (user-assembled Combo) | ⚠️ Untested — reports the same models; level accuracy per the manufacturer may differ |
| RF Explorer Signal Generator RFE6GEN (baseline, 23.4 MHz – 6 GHz, no expansion) | ⚠️ Untested / needs work — same protocol; the server accepts only the Combo, so the model check and level limits in `generator.py` must be adapted |

Untested instruments are listed because they share the same protocol or SCPI command set. Reports and pull requests from owners of these instruments are welcome.

---

## Technical documentation (RF Explorer Signal Generator MCP server)

MCP server that lets an AI assistant control an **RF Explorer Signal Generator Combo** (RFE6GEN main board 60 + RFEGEN
expansion 61) over USB: unmodulated carrier, frequency sweep, amplitude sweep and lists of carriers.

| Item | Value |
|---|---|
| Instrument | Signal Generator Combo, firmware 01.35, 100 kHz to 6 GHz (other RF Explorer models are refused) |
| Connection | CP210x USB-UART, 500 kBd, port found automatically |
| Level | -60 to +15 dBm, 0.25 dB grid; calibrated -40 to +10 dBm (max. 0 dBm up to 1 MHz and above 5.2 GHz, +5 dBm up to 10 MHz) |

## Installation

Windows needs the Silicon Labs CP210x driver.

```sh
cd "C:\path\to\RFExplorer-SignalForge-MCP"
python -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
.venv\Scripts\python -m pytest
claude mcp add --scope user rfexplorer-gen -e RFE_PORT=auto -- "C:\path\to\RFExplorer-SignalForge-MCP\.venv\Scripts\python.exe" -m rfexplorer_gen_mcp
```

Other MCP clients: see [config/mcp.example.json](config/mcp.example.json). Restart the client after code changes.

| Variable | Default | Meaning |
|---|---|---|
| `RFE_PORT` | `auto` | `COM6`, or `auto` = the only CP210x port |
| `RFE_MAX_POWER_DBM` | `15` | Levels above this are refused |
| `RFE_KEEP_RF_ON` | `0` | `1` = leave RF on when the server ends |

## Safety

- `set_cw`, `sweep_frequency`, `sweep_amplitude` and `step_list` **emit RF immediately**. Connect a 50 ohm load, and
  check the maximum level of the connected input. With an antenna, transmit only where and as strongly as you may.
- Every start is checked against the device's confirmation; if it differs, RF is switched off.
- `duration_s` switches RF off automatically. RF started by the server also goes off when the server ends normally (not if
  the process is killed or the PC loses power: the generator keeps transmitting on its own).
- Levels outside the calibrated range need `allow_uncalibrated=true`.

## Tools

| Tool | Purpose |
|---|---|
| `list_ports`, `get_status` | Port, identification, state, temperature |
| `set_cw` | Carrier at a frequency and level, optional `duration_s` |
| `sweep_frequency`, `sweep_amplitude` | Repeating sweeps run by the device |
| `step_list` | List of [Hz, dBm] carriers, then RF off (blocks until finished) |
| `rf_off` | RF off, verified |

## Examples

- "Emit 2.45 GHz at -30 dBm for 20 s."
- "Sweep 2.43-2.44 GHz in 10 steps at -20 dBm and take a max hold on the FieldFox."

Verification results and device quirks: [docs/NOTES.md](docs/NOTES.md).

## License

[MIT](LICENSE) © 2026 Neo2GHOST. Third-party trademarks and product names belong to their owners; this project is not
affiliated with or endorsed by any instrument manufacturer.

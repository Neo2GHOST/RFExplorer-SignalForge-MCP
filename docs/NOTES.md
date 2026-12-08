# Technical notes

## Verified (2026-11-23, firmware 01.35)

Through the MCP stdio interface, received on a Keysight FieldFox N9917B **over the air** (not by cable), -60 to -10 dBm in
the 433/868/2400/5800 MHz bands.

- Frequency: 433.92 MHz to 5.8 GHz, error -0.2 to -1.4 ppm against the FieldFox's internal reference (neither is calibrated
  against the other; the generator is specified for 1 ppm above 250 MHz). A 1 kHz step is seen as 1 kHz.
- On/off, frequency sweep (steps+1 lines, start and stop included), amplitude sweep (ascending, repeating; a 300 ms delay
  gives about 310 ms per step), `step_list`, auto-off and RF off at server exit.
- RF state survives opening and closing the port by other software.
- Relative level, over the air: -35 to -10 dBm at 2.47 GHz within +1.3/-0.2 dB of nominal relative to -30 dBm, 0.25 dB steps
  within about 0.2 dB; -40 to -20 dBm at 433.92 MHz within 0.7 dB.

**Not verified:** the absolute level (needs a cable), frequencies outside the bands above, levels above -10 dBm.

## Level anomaly at low levels

Seen over the air; the device confirms the requested level in every case.

| Frequency | Observation |
|---|---|
| 433.92 MHz | monotonic down to -60 dBm (slope shrinks below -45 dBm) |
| 2.41, 2.47 GHz | received level jumps **up** by about 4 dB from -37 to -38 dBm; at 2.47 GHz nearly constant below -45 dBm |
| 5.8 GHz | jumps up by about 7 dB between -40 and -45 dBm |

Likely an internal range switch and/or leakage past the attenuator; over the air the two cannot be told apart. Until it is
measured by cable, use -35 dBm or more at 2.4 GHz and an external attenuator for weaker signals.

## Protocol quirks

- Frame: `#`, total length (one byte), command. Reply lines end with CR LF; `C0` ends with `#T:`.
- The RF flag in the replies is 1 = **on** (the official specification says the opposite; confirmed with the FieldFox).
- **Never send `C3-F` to a Combo**: it switches RF on at the last `C5` level and ignores its own level fields.
- Levels are sent and reported with one decimal, quarter dB truncated: `-30.2` means -30.25 dBm.
- The device accepts levels below -60 dBm (`-70.0` is confirmed, with an extra line `#EA<byte>`), so the server checks.
- `CP0`/`CP1` are confirmed with the mode line, except in tracking mode (`C5-T`), which is not used here: no reply at all.
- RFExplorer-for-Python is not reliable for generators: high-power commands lack the level, calibration bytes are unsigned.
- `<StepDelay>` is sent with 5 digits.

Sources: https://github.com/RFExplorer/RFExplorer-for-.NET/wiki/RF-Explorer-UART-API-interface-specification,
https://j3.rf-explorer.com/rf-explorer-signal-generator-combo-specifications

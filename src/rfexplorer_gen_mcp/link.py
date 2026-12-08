"""Serial link to the RF Explorer (CP210x USB-UART, 500 kBd)."""

import threading
import time
from contextlib import contextmanager

import serial
from serial.tools import list_ports

BAUD = 500_000
USB_ID = (0x10C4, 0xEA60)  # Silicon Labs CP210x


class LinkError(Exception):
    pass


def frame(cmd: str) -> bytes:
    """'#', total length as one byte, command."""
    raw = cmd.encode("ascii")
    size = len(raw) + 2
    if not 3 <= size <= 64:
        raise LinkError(f"Command length {len(raw)} is out of range")
    return b"#" + bytes([size]) + raw


def candidate_ports() -> list[dict]:
    return [
        {"port": p.device, "description": p.description, "usb_serial": p.serial_number}
        for p in list_ports.comports()
        if (p.vid, p.pid) == USB_ID
    ]


def resolve_port(setting: str) -> str:
    if setting.strip().lower() not in ("", "auto"):
        return setting.strip()
    ports = candidate_ports()
    if len(ports) == 1:
        return ports[0]["port"]
    if not ports:
        raise LinkError("No CP210x USB serial port found. Is the RF Explorer connected and switched on?")
    raise LinkError(f"Several CP210x ports found ({', '.join(p['port'] for p in ports)}); set RFE_PORT to the right one")


class SerialLink:
    """Opens the port only for the duration of a transaction, so other programs can use the device in between."""

    def __init__(self, port_setting: str = "auto", busy_wait: float = 3.0):
        self.port_setting = port_setting
        self.busy_wait = busy_wait
        self.lock = threading.RLock()
        self.port: str | None = None
        self._ser: serial.Serial | None = None

    def _open(self) -> None:
        self.port = resolve_port(self.port_setting)
        deadline = time.monotonic() + self.busy_wait
        while True:
            s = serial.Serial()
            s.port, s.baudrate, s.timeout, s.write_timeout = self.port, BAUD, 0.02, 2
            s.dtr = s.rts = False
            try:
                s.open()
                self._ser = s
                return
            except serial.SerialException as e:
                if time.monotonic() > deadline:
                    raise LinkError(
                        f"Cannot open {self.port}: {e}. Another program (RF Explorer for Windows, another MCP session) "
                        "may be using it."
                    ) from e
                time.sleep(0.2)

    @contextmanager
    def session(self):
        """Keep the port open for several commands (re-entrant)."""
        with self.lock:
            outer = self._ser is None
            if outer:
                self._open()
            try:
                yield
            finally:
                if outer and self._ser is not None:
                    try:
                        self._ser.close()
                    finally:
                        self._ser = None

    def transact(self, cmd: str, until: tuple[str, ...], timeout: float = 2.0) -> list[str]:
        """Send a command and collect text lines until one starts with any prefix in `until`.

        Returns all lines received; the caller has to check whether the awaited one is there.
        """
        with self.session():
            try:
                self._ser.reset_input_buffer()
                self._ser.write(frame(cmd))
                self._ser.flush()
                buf, lines = b"", []
                deadline = time.monotonic() + timeout
                while time.monotonic() < deadline:
                    buf += self._ser.read(max(1, self._ser.in_waiting))
                    while b"\n" in buf:
                        line, _, buf = buf.partition(b"\n")
                        text = line.rstrip(b"\r").decode("latin-1")
                        if text:
                            lines.append(text)
                            if text.startswith(until):
                                return lines
                return lines
            except (serial.SerialException, OSError) as e:
                raise LinkError(f"Communication on {self.port} failed during '{cmd}': {e}") from e

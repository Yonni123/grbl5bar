"""Serial link to the 5-bar GRBL fork: one command in flight, plus a hardware emergency stop."""

import queue
import re
import threading
import time
from collections import deque

try:
    import serial
    from serial.tools import list_ports
except ImportError:  # pragma: no cover
    raise SystemExit("pyserial is required.  Install it with:  pip install pyserial")

BOOT_TIMEOUT_S = 6.0
POLL_S = 0.2
HOMING_TIMEOUT_S = 300

ERRORS = {
    "1": "G-code word not recognised", "2": "bad number", "3": "unknown $ command",
    "5": "homing is disabled ($22=0)", "7": "EEPROM read failed", "8": "only allowed while idle",
    "9": "locked: alarm or jogging", "11": "line too long", "15": "jog target too far",
    "20": "unsupported G-code", "100": "pen not configured ($30/$31 must be 10-40)",
    "101": "invalid pen S value (use 0, 1 or 10-40)",
}
ALARMS = {
    "1": "hard limit switch triggered", "3": "reset while moving, position lost",
    "6": "homing was reset", "8": "homing failed: switch still pressed after pull-off",
    "9": "homing failed: switch not found",
}


def available_ports():
    return [f"{p.device} - {p.description}" for p in sorted(list_ports.comports(), key=lambda p: p.device)]


class Command:
    def __init__(self, kind, line="", done=None, timeout=8.0, fn=None):
        self.kind, self.line, self.done, self.timeout, self.fn = kind, line, done, timeout, fn
        self.lines = []
        self.started = 0.0
        self.idle_count = 0


class GrblLink:
    """All public methods must be called from the UI thread; call pump() about every 20 ms."""

    def __init__(self, on_change, on_message):
        self.on_change = on_change        # state/position changed
        self.on_message = on_message      # (text, level)
        self.on_ready = lambda: None
        self.on_log = lambda text: None
        self.ser = None
        self.rx = queue.Queue()
        self.queue = deque()
        self.current = None
        self._reset_state()

    def _reset_state(self):
        self.ready = False
        self.state = "-"
        self.pos = [0.0, 0.0]
        self.wco = [0.0, 0.0]
        self.pins = ""
        self.boot_deadline = 0.0
        self.last_poll = 0.0
        self.boot_is_reset = False

    # ------------------------------------------------------------- connection
    @property
    def connected(self):
        return self.ser is not None

    def connect(self, port, baud=115200):
        self.disconnect()
        self.ser = serial.Serial(port, baud, timeout=0.05, write_timeout=1)
        self.stop_reading = threading.Event()
        self.boot_deadline = time.time() + BOOT_TIMEOUT_S
        try:
            self.ser.reset_input_buffer()          # drop anything left over from before
        except Exception:
            pass
        self._pulse_dtr()
        threading.Thread(target=self._reader, args=(self.ser, self.stop_reading), daemon=True).start()
        self.on_change()

    def disconnect(self):
        if self.ser:
            self.stop_reading.set()
            try:
                self.ser.close()
            except Exception:
                pass
        self.ser = None
        self.queue.clear()
        self.current = None
        self.rx = queue.Queue()
        self._reset_state()
        self.on_change()

    def _reader(self, ser, stop):
        rx, buf = self.rx, b""
        while not stop.is_set():
            try:
                buf += ser.read(ser.in_waiting or 1)
            except Exception:
                if not stop.is_set():
                    rx.put(None)
                return
            *lines, buf = buf.split(b"\n")
            for raw in lines:
                rx.put(raw.decode("ascii", "replace").strip())

    def _write(self, data):
        try:
            self.ser.write(data)
        except Exception as error:
            self.disconnect()
            self.on_message(f"Serial write failed: {error}", "error")

    def _pulse_dtr(self):
        """Reset the Arduino through its DTR line."""
        try:
            self.ser.dtr = False
            time.sleep(0.1)
            self.ser.dtr = True
        except Exception as error:
            self.on_message(f"Could not toggle DTR ({error}). CUT THE POWER if the robot is moving.", "error")

    def emergency_stop(self, why="Emergency stop."):
        """Hardware reset. A soft reset (Ctrl-X) is NOT enough with this firmware during homing."""
        if not self.ser:
            return
        command, self.current = self.current, None
        self.queue.clear()
        self.ready = False
        self.boot_is_reset = True
        self.boot_deadline = time.time() + BOOT_TIMEOUT_S
        self._pulse_dtr()
        self.state = "Resetting"
        self.on_message(f"{why} Controller reset - home again before drawing.", "warn")
        if command and command.done:
            command.done(False, command.lines, why)
            self.queue.clear()
        self.on_change()

    # ---------------------------------------------------------------- commands
    @property
    def busy(self):
        return self.current is not None or bool(self.queue)

    def send(self, line, done=None, timeout=8.0):
        """done(ok, response_lines, error_text). A failure drops everything queued after it."""
        kind = "home" if line == "$H" else "line"
        self.queue.append(Command(kind, line, done, HOMING_TIMEOUT_S if kind == "home" else timeout))

    def wait_idle(self, done=None, timeout=240.0):
        self.queue.append(Command("idle", done=done, timeout=timeout))

    def call(self, fn):
        self.queue.append(Command("call", fn=fn))

    def unlock_if_needed(self):
        def check():
            if self.state not in ("Idle", "Jog", "Run"):
                self.queue.appendleft(Command("line", "$X"))
        self.call(check)

    def jog_cancel(self):
        if self.ser:
            self._write(b"\x85")

    def _finish(self, ok, error=""):
        command, self.current = self.current, None
        if not ok:
            self.queue.clear()
            self.on_message(f"{command.line or 'Waiting for idle'}: {error}", "error")
        if command.done:
            command.done(ok, command.lines, error)
        self.on_change()

    def pump(self):
        if not self.ser:
            return
        while self.ser:
            try:
                line = self.rx.get_nowait()
            except queue.Empty:
                break
            if line is None:
                self.disconnect()
                self.on_message("Serial connection lost.", "error")
                return
            if line:
                self._handle(line)
        if not self.ser:
            return
        now = time.time()
        if not self.ready:
            if self.boot_deadline and now > self.boot_deadline:
                self.boot_deadline = 0
                self.on_message("No Grbl greeting after reset. Wrong port/baud, or this board ignores DTR so "
                                "STOP will NOT work. If the robot is moving, CUT THE POWER.", "error")
                self._write(b"?")          # a status reply shows GRBL is there even without a reset
            return
        while self.current is None and self.queue:
            command = self.queue.popleft()
            if command.kind == "call":
                command.fn()
                continue
            self.current = command
            command.started = now
            if command.kind != "idle":
                self.on_log(f"> {command.line}")
                self._write((command.line + "\n").encode("ascii"))
        current = self.current
        if current and now - current.started > current.timeout:
            if current.kind == "home":
                self.emergency_stop("Homing took too long.")
            else:
                self._finish(False, "no answer from the controller")
            return
        # No polling while homing (not answered) or during EEPROM writes (can drop characters).
        writing = current and current.kind == "line" and re.match(r"^\$(N?\d+)=", current.line)
        if now - self.last_poll > POLL_S and not writing and not (current and current.kind == "home"):
            self.last_poll = now
            self._write(b"?")

    def _handle(self, line):
        if line.startswith("<"):
            self._parse_status(line)
            return
        self.on_log(line)
        if line.startswith("Grbl "):
            if self.ready and not self.boot_is_reset:       # unexpected (button, power glitch)
                self.queue.clear()
                self.current = None
                self.on_message("The controller restarted on its own.", "warn")
            self.ready = True
            self.boot_deadline = 0
            was_reset, self.boot_is_reset = self.boot_is_reset, False
            self.state = "-"
            self.on_message("Controller reset and answering." if was_reset else "Connected.", "ok")
            self.on_ready()
            return
        if not self.ready:
            return
        current = self.current
        if line.startswith("ALARM:"):
            code = line[6:]
            text = ALARMS.get(code, "alarm " + code)
            self.state = "Alarm"
            if current and current.kind == "home":
                # Firmware carries on with the 180 degree back-off after a failed X homing.
                self.emergency_stop(f"ALARM {code}: {text}.")
            else:
                self.queue.clear()
                if current:
                    self._finish(False, text)
                self.on_message(f"ALARM {code}: {text}. Press STOP to reset, then home.", "error")
            self.on_change()
        elif line == "ok" and current and current.kind != "idle":
            self._finish(True)
        elif line.startswith("error:") and current and current.kind != "idle":
            code = line[6:]
            self._finish(False, ERRORS.get(code, "error " + code))
        elif current:
            current.lines.append(line)

    def _parse_status(self, line):
        if not self.ready and not self.boot_deadline and not self.boot_is_reset:
            self.ready = True
            self.on_message("Connected, but the board did not reset: do not rely on STOP.", "error")
            self.on_ready()
        fields = line.strip("<>").split("|")
        self.state = fields[0].split(":")[0]
        self.pins = ""
        for field in fields[1:]:
            name, _, value = field.partition(":")
            try:
                if name in ("WPos", "MPos"):
                    xy = [float(v) for v in value.split(",")[:2]]
                    self.pos = xy if name == "WPos" else [xy[0] - self.wco[0], xy[1] - self.wco[1]]
                elif name == "WCO":
                    self.wco = [float(v) for v in value.split(",")[:2]]
                elif name == "Pn":
                    self.pins = value
            except ValueError:
                return
        current = self.current
        if current and current.kind == "idle" and time.time() - current.started > 0.25:
            current.idle_count = current.idle_count + 1 if self.state == "Idle" else 0
            if current.idle_count >= 2:
                self._finish(True)
            elif self.state == "Alarm":
                self._finish(False, "alarm during motion")
        self.on_change()

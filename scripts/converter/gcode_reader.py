import math
import re
import sys
from pathlib import Path
PROJECT_ROOT = Path(__file__).parent.parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
from scripts.config.config import CONFIG

WORKSPACE = CONFIG["workspace"]
PEN_DOWN_REGEX = re.compile(CONFIG["converter"]["input_gcode"]["pen_down_pattern"])
PEN_UP_REGEX = re.compile(CONFIG["converter"]["input_gcode"]["pen_up_pattern"])
CURVE_TOLERANCE = 0.05
MOVES = {"G0", "G1", "G2", "G3"}
IGNORED = {"G4", "G17", "G21", "G28", "G90", "G94", "M3", "M5", "M6"}
END = {"M2", "M30"}
WORDS = set("XYIJFSZTP")

PEN_DOWN_STATE = True
PEN_UP_STATE = False


def parse_line(line):
    """Parse one G-code line into (commands, params)."""
    count = 1
    while count:
        line, count = re.subn(r"\([^()]*\)", "", line)
    line = line.split(";")[0].strip().upper()
    if not line or line.startswith("%"):
        return [], {}

    word = r"([A-Z])\s*([+-]?(?:\d+\.?\d*|\.\d+))"
    leftover = re.sub(word, "", line).strip()
    if leftover:
        raise ValueError(f"cannot understand '{leftover}'")

    commands, params = [], {}
    for letter, number in re.findall(word, line):
        if letter in "GM":
            commands.append(f"{letter}{float(number):g}")
        elif letter != "N":
            params[letter] = float(number)
    return commands, params


def arc_points(start, end, params, clockwise):
    """Points along a G2/G3 arc (I/J centre), excluding its start."""
    cx, cy = start[0] + params.get("I", 0), start[1] + params.get("J", 0)
    radius = math.dist((cx, cy), start)
    if radius == 0 or abs(radius - math.dist((cx, cy), end)) > CURVE_TOLERANCE:
        raise ValueError("arc needs I/J and its start and end must fit one circle")

    a0 = math.atan2(start[1] - cy, start[0] - cx)
    a1 = math.atan2(end[1] - cy, end[0] - cx)
    sweep = (a0 - a1 if clockwise else a1 - a0) % (2 * math.pi)
    if math.dist(start, end) < 1e-6:
        sweep = 2 * math.pi

    step = 2 * math.acos(max(0.0, 1 - CURVE_TOLERANCE / radius))
    steps = max(1, math.ceil(sweep / step))
    sign = -1 if clockwise else 1
    return [
        (cx + radius * math.cos(a0 + sign * sweep * i / steps),
         cy + radius * math.sin(a0 + sign * sweep * i / steps))
        for i in range(1, steps)
    ] + [end]


def check_margins(x, y):
    """Raise ValueError if (x, y) violates the border or corner margin."""
    w, h = WORKSPACE["paper_width"], WORKSPACE["paper_height"]
    border, corner = WORKSPACE["border_margin"], WORKSPACE["corner_margin"]
    eps = 1e-6
    if not (border - eps <= x <= w - border + eps and border - eps <= y <= h - border + eps):
        raise ValueError(f"({x:.2f}, {y:.2f}) is outside the border margin")
    if min(x, w - x) + min(y, h - y) < corner - eps:
        raise ValueError(f"({x:.2f}, {y:.2f}) is inside the corner margin")


def _validate_line(line):
    """Parse a line and validate its commands and parameters."""
    commands, params = parse_line(line)

    if "G20" in commands:
        raise ValueError("G20 (inches) is not supported, use G21 (mm) instead")

    if "G91" in commands:
        raise ValueError("G91 (relative positioning) is not supported; use G90 (absolute positioning)")

    unknown = set(params) - WORDS
    if unknown:
        raise ValueError(f"unsupported words: {', '.join(sorted(unknown))}")

    movement_commands = [command for command in commands if command in MOVES]
    if len(movement_commands) > 1:
        raise ValueError("multiple G0/G1/G2/G3 commands on one line")

    return commands, params


def _check_pen_movement(line):
    """Detect pen changes."""
    down = bool(PEN_DOWN_REGEX.search(line))
    up = bool(PEN_UP_REGEX.search(line))

    if down and up:
        raise ValueError("line matches both pen_down_pattern and pen_up_pattern")

    return PEN_DOWN_STATE if down else PEN_UP_STATE if up else None


def process_move(x, y, pen, movement_command, params):
    """Generate movement coordinates and validate workspace margins."""
    if movement_command is None:
        raise ValueError("coordinates before any G0/G1/G2/G3")

    if pen is None:
        raise ValueError("coordinates before any pen up/down command")

    end = (params.get("X", x), params.get("Y", y))

    if movement_command in ("G0", "G1"):
        path = [end]
    else:
        path = arc_points((x, y), end, params, movement_command == "G2")

    if pen:
        for px, py in path:
            check_margins(px, py)

    return path


def read_gcode(filename):
    """Return a list of (x, y, pen_down) tuples; raise ValueError with the line number on problems."""
    x = y = 0.0
    seen_down = seen_up = False # Just flags to check if file contains at least one pen down and one pen up command
    current_pen_state = None
    last_movement_command = None
    points = []

    with open(filename, "r", encoding="utf-8-sig", errors="replace") as file:
        for number, line in enumerate(file, start=1):
            try:
                # Validate the line and extract its commands and parameters
                commands, params = _validate_line(line)

                # Detect pen changes
                pen_state = _check_pen_movement(line)
                if pen_state is not None:
                    current_pen_state = pen_state

                # Update pen seen flags
                if current_pen_state == PEN_DOWN_STATE:
                    seen_down = True
                elif current_pen_state == PEN_UP_STATE:
                    seen_up = True

                # Validate commands and update the last movement command
                stop_processing = False
                for command in commands:
                    if command in END:
                        stop_processing = True
                        break
                    if command in MOVES:
                        last_movement_command = command
                    elif command not in IGNORED:
                        raise ValueError(f"unsupported command {command}")

                if stop_processing:
                    break

                # Process movement and collect its points
                if set(params) & set("XYIJ"):
                    path = process_move(
                        x, y, current_pen_state, last_movement_command, params
                    )

                    points.extend(
                        (px, py, current_pen_state) for px, py in path
                    )

                    x, y = path[-1]
            except ValueError as error:
                raise ValueError(f"line {number}: {error}") from None

    if not seen_down or not seen_up:
        raise ValueError("pen patterns not found in the file")

    return points

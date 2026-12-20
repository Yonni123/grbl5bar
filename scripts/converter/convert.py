"""Convert XY G-code into joint-angle G-code (1 mm in the output = 1 degree)."""

import math
import sys
from pathlib import Path
PROJECT_ROOT = Path(__file__).parent.parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from scripts.config.config import CONFIG
from scripts.converter.gcode_reader import read_gcode
from scripts.kinematics.fivebar import FIVEBAR_ROBOT
from scripts.calibration.correction import t1_correction, t2_correction

SETTINGS = CONFIG["converter"]


def to_degrees(x, y):
    """Return the CORRECTED joint angles (theta1, theta2) in degrees for XY position (x, y)."""
    theta1, theta2 = FIVEBAR_ROBOT.ik(x, y)     # Inverse kinematics
    theta1 += t1_correction(x, y)               # Apply correction terms to the angles
    theta2 += t2_correction(x, y)               # based on the calibration data
    return theta1, theta2


def segment(points):
    """Split every movement so that none is longer than max_segment_length."""
    longest = SETTINGS["max_segment_length"]
    out = [points[0]]
    for (x0, y0, _), (x1, y1, pen) in zip(points, points[1:]):
        steps = max(1, math.ceil(math.hypot(x1 - x0, y1 - y0) / longest))
        out += [(x0 + (x1 - x0) * i / steps, y0 + (y1 - y0) * i / steps, pen)
                for i in range(1, steps + 1)]
    return out


def convert(points):
    """Return G-code lines with angles on X (theta1) and Y (theta2)."""
    lines, current_pen_pos = [], None
    lines += SETTINGS["gcode_header"]
    for x, y, pen_pos in segment(points):   # pen_pos is True for down, False for up

        if pen_pos != current_pen_pos:  # zero-length pen change: no movement needed
            current_pen_pos = pen_pos
            lines += SETTINGS["pen_down_commands" if current_pen_pos else "pen_up_commands"]  

        theta1, theta2 = to_degrees(x, y)
        lines.append(f"G1 X{theta1:.4f} Y{theta2:.4f}")

    lines += SETTINGS["gcode_footer"]
    return lines


if __name__ == "__main__":
    source = sys.argv[1] if len(sys.argv) > 1 else SETTINGS["default_input_file"]
    target = sys.argv[2] if len(sys.argv) > 2 else SETTINGS["default_output_file"]
    try:
        lines = convert(read_gcode(source))
    except (OSError, ValueError) as error:
        sys.exit(f"Error: {error}")
    with open(target, "w") as file:
        file.write("\n".join(lines) + "\n")
    print(f"Wrote {len(lines)} lines to {target}")

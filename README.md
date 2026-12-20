![grbl5bar](media/cover.png)

# grbl5bar

Firmware and Python tools for a **five-bar pen plotter**: two motors, four arms, one pen.
The firmware is a fork of [GRBL 1.1](https://github.com/gnea/grbl) for the Arduino Uno (ATmega328p).
The original GRBL README is kept in [ORIG_GRBL_README.md](ORIG_GRBL_README.md).

| Front | Top |
|---|---|
| ![Front view](media/robot_front.jpg) | ![Top view](media/robot_top.jpg) |

## Results
<img src="media/result_mona_lisa.jpg" alt="Mona Lisa line drawing plotted on A5 paper" width="500">

## How it works
GRBL only moves motors. On this machine, **1 GRBL "mm" is 1 degree of arm rotation**:
X is the angle of the X motor and Y is the angle of the Y motor. The firmware knows nothing about the arms.

Everything else happens on the computer. You draw in normal XY millimetres on the paper,
and the converter turns that drawing into motor angles:

1. **Inverse kinematics** (`scripts/kinematics/fivebar.py`) finds the two angles that put the pen at each point.
2. **A calibration correction** (`scripts/calibration/correction.py`) fixes what the ideal maths gets wrong
   (arm lengths, mounting, switch positions).
3. **Short segments**: a straight line on paper is a curve in motor space, so every line is cut into pieces
   of at most 5 mm before it is converted.

## Firmware changes
| Area | Change |
|---|---|
| Pen | The spindle PWM on **D11** drives a hobby servo at about 61 Hz (timer prescaler 1/1024). |
| Pen commands | `M3 S0` = pen up, `M3 S1` = pen down, `M3 S10`–`S40` = servo position directly. |
| `$30` / `$31` | Repurposed from spindle max/min RPM to the servo value for **pen up** / **pen down** (10–40). |
| `$12` | Repurposed from arc tolerance to the **pen move delay** in seconds (capped at 2 s). |
| `$20` | Soft limits are disabled: writing `$20` is refused. |
| Enable pins | Split per motor: **X enable on D7**, Y enable on D8, so one motor can be released while the other moves. |
| Z axis | Removed: Z direction moved from D7 to D4, and the Z limit is no longer read. |
| Homing | Pen lifts → X homes with the Y motor released → X turns 180° away → Y homes. Refused until `$30`/`$31` are set. |
| Arcs | `G2`/`G3` are rejected: arcs mean nothing in motor space. The converter flattens them first. |
| Defaults | Homing feed 20, seek 200, pull-off 0.5 (degrees). |

| Pin | Use | Pin | Use |
|---|---|---|---|
| D2 / D3 | X / Y step | D7 / D8 | X / Y enable |
| D5 / D6 | X / Y direction | D9 / D10 | X / Y limit switch |
| D11 | Pen servo signal | | |

## Requirements
- Arduino Uno, two stepper drivers, two limit switches, one hobby servo.
- [Arduino IDE](https://www.arduino.cc/en/software) to flash the firmware (see below).
- Python 3 with Tkinter, plus: `pip install pyserial numpy matplotlib pillow`
- A G-code sender such as [Universal Gcode Sender](https://winder.github.io/ugs_website/) (UGS).

## Flashing the firmware
1. In the Arduino IDE, choose **Sketch → Include Library → Add .ZIP Library…** and select this repo's
   `grbl/` folder. If an older GRBL library is already installed, delete it from your
   `Arduino/libraries` folder first, or the IDE may build that one instead.
2. Open **File → Examples → grbl → grblUpload**.
3. Select **Arduino Uno** and its port, then press **Upload**.

The library is a copy. After changing anything in `grbl/`, replace the installed library and upload again.

## Getting started

### Run once, in this order
Each step depends on the one before it. If you skip ahead, later steps will use wrong numbers.

**1. Setup wizard**: `python scripts/setup/wizard.py`

It walks through the firmware settings on the board, one page at a time: pen servo, steps per degree,
motor directions, homing, speed, the zero position, and your robot and paper sizes in `config.json`.
The pen has to be set up first, because the firmware refuses to home without it. The zero position
you set here is the reference for everything after it. Details are in [scripts/setup/README.md](scripts/setup/README.md).

**2. Collect calibration points**: `python scripts/calibration/point_collector.py`

Connect and home, generate a grid of target points, then jog the pen onto each target on the paper
and press Assign. Every point records where the pen really is (XY) next to the motor angles that got it there.
Points are saved to `scripts/calibration/calibration_points.json` as you go.

**3. Fit the correction**: `python scripts/calibration/fit_c.py`

This fits one polynomial per motor to the difference between the measured angles and the ideal kinematics,
and writes `scripts/calibration/correction_term.json`. Check the plots: the remaining error should be small
and should not show a pattern.

Repeat steps 2 and 3 whenever you change the zero position, the homing setup or the mechanics.

### Run every time you draw
**1. Line up the drawing on a template.**
Generate a blank template that shows the paper, the border margin and the corner squares (where the paper magnets sit):

    python scripts/template_generators/svg_template.py       # Inkscape SVG
    python scripts/template_generators/png_template.py       # transparent PNG overlay
    python scripts/template_generators/drawbot_template.py   # DrawingBotV3 project

Put your SVG, photo or artwork inside the template, and keep every line out of the red areas.
The converter refuses drawings that touch them.

**2. Turn the drawing into G-code.**
Use any tool that writes XY G-code in millimetres: for example, export G-code from DrawingBotV3,
or use Trace Bitmap in Inkscape followed by a G-code extension. The converter expects absolute
coordinates (`G90`) with `G0` for pen-up travel and `G1` for drawing. Change
`converter.input_gcode` in `scripts/config/config.json` if your tool marks the pen differently.

**3. Convert to motor space.**

    python scripts/convert.py drawing.gcode drawing_motor.gcode

This applies the margins, kinematics, calibration and segmentation described above.
Any error names the input line that caused it. Details are in [scripts/README_converter.md](scripts/README_converter.md).

**4. Send it to the robot.**
Open the output in UGS (or any GRBL sender), home with `$H`, and start the job.

## Repository layout
| Path | Contents |
|---|---|
| `grbl/` | Firmware source (the fork) |
| `scripts/setup/` | First-time setup wizard |
| `scripts/calibration/` | Point collector, correction fitting, correction runtime |
| `scripts/kinematics/` | Five-bar forward and inverse kinematics |
| `scripts/converter/`, `scripts/convert.py` | XY G-code to motor-angle G-code |
| `scripts/template_generators/` | SVG, PNG and DrawingBotV3 templates |
| `scripts/config/config.json` | Robot, paper, converter and calibration settings |

## Known firmware issues (not fixed yet)
1. A reset during X homing does not stop the 180° back-off that follows (`mc_homing_cycle`).
   Fix: after `limits_go_home(HOMING_CYCLE_0)`, add `protocol_execute_realtime(); if (sys.abort) { return; }`.
2. A reset during that back-off freezes the board (`move_axis_by_angle` never checks for a reset).
   Fix: in its wait loop, `if (sys_rt_exec_state & EXEC_RESET) { return; }`. Then call
   `protocol_execute_realtime()` and check `sys.abort` before homing Y.
3. The back-off stops about 1° short (`st_reset()` runs too early), so the home spot moves slightly
   with speed and acceleration.
4. The "pen not configured" message swaps `$30` and `$31`. The code uses `$30` = up, `$31` = down.
5. With `$30`/`$31` unset, every motion segment prints that message and floods the serial line.
6. If stock GRBL left soft limits on in EEPROM, `$20=0` cannot clear them. Send `$22=0` then `$22=1` instead.

Issues 1, 2, 4 and 5 were reproduced in an AVR simulator.

## License
GPLv3, like GRBL. See [COPYING](COPYING).

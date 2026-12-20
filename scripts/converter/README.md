# G-code to motor-angle converter

Turns ordinary XY G-code (mm on the paper) into G-code for the grbl5bar firmware,
where 1 GRBL "mm" = 1 degree of motor arm: X = theta1, Y = theta2.

    python convert.py                      # paths from config/config.json > converter
    python convert.py in.gcode out.gcode

Defaults: `data/in.gcode` -> `data/out.gcode`. Relative paths in `config.json`
are relative to the `config` folder.

All settings below are defined in `config/config.json`.

## Pipeline
1. **Read** (`converter/gcode_reader.py`): parses the file into `(x, y, pen_state)` points,
   turns G2/G3 arcs into short lines, and checks the margins.
2. **Segment** (`converter/convert.py`): splits every move so none is longer than
   `converter.max_segment_length`. A straight line on paper is a curve in joint
   space, so long moves would otherwise bow.
3. **Inverse kinematics** (`kinematics/fivebar.py`): paper XY -> motor angles, using
   `robot` (arm lengths, motor spacing) and `kinematics.coordinate_transform`
   (zero offset and axis flips).
4. **Correction** (`calibration/correction.py`): adds the fitted polynomials
   `C1(x, y)`, `C2(x, y)` from `correction_term.json`. These also contain the homing offset.
5. **Write**: `gcode_header`, then one `G1 X<theta1> Y<theta2>` per point, with
   `pen_down_commands` / `pen_up_commands` inserted when the pen changes, then `gcode_footer`.

## Before converting
The correction file must exist and match the current zero point:

1. `python setup/wizard.py`: first-time GRBL setup, writes `config.json` (see `setup/README.md`).
2. `python calibration/point_collector.py`: jog to grid targets, writes `calibration_points.json`.
3. `python calibration/fit_c.py [data.json] [degree]`: fits `correction_term.json`
   (automatic degree if omitted) and plots the residuals.

Check a single point with `python calibration/correction.py X Y`,
or the kinematics with `python kinematics/fivebar.py`.

## Pen detection (config.json > converter.input_gcode)
Each line is matched against two regular expressions. The pen state is modal: it
stays until another line matches.

| Key | Default | Matches |
|---|---|---|
| pen_down_pattern | `(?i)^\s*G0*1\b` | G1, G01 |
| pen_up_pattern | `(?i)^\s*G0*0\b` | G0, G00 |

G2/G3 match neither, so arcs keep the current state (drawn after a G1).
The file must contain at least one pen-down and one pen-up line.

## Supported input
- Moves: G0, G1, G2, G3 (arcs need I/J; R is not supported). Modal moves without
  a G word are allowed.
- Ignored: G4, G17, G21, G28, G90, G94, M3, M5, M6, and the words F, S, Z, T, P.
- End of program: M2, M30 (the rest of the file is skipped).
- Rejected: G20 (inches), G91 (relative), unknown commands or words, two moves on one line,
  and coordinates before the first move or pen state.

Comments `( )` and `;`, line numbers `N`, and `%` lines are removed.
Errors stop the conversion and name the input line.

## Behaviour
- Only drawn points (including arc points) are checked against `workspace.border_margin`
  and `corner_margin`. Pen-up travel is not checked, but it is output as G1 moves.
- Input feed rates and dwells are ignored. The feed comes from `gcode_header`, and the
  pen settle time from the `G4` in the pen commands.
- G28 does not move the tracked position.
- Output angles have 4 decimals.

## Templates (template_generators/)
Blank drawing templates with the border strips and corner squares from `workspace`:

| Script | Output |
|---|---|
| svg_template.py [out.svg] | Inkscape SVG with layers |
| png_template.py [out.png] [dpi] | Transparent PNG overlay (default 300 DPI) |
| drawbot_template.py [out.drawingbotv3] | Empty DrawingBotV3 project with safe padding |

Each script writes `TEMPLATE.*` next to itself when no output path is given.

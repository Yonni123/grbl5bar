# First-time setup wizard

A Tkinter app that sets up the grbl5bar firmware over USB, page by page.
On this fork 1 GRBL "mm" = 1 degree of motor arm.

    pip install pyserial          # Linux may also need: sudo apt install python3-tk
    python wizard.py              # edits ../config/config.json
    python wizard.py --config path/to/config.json

## Safety
- **STOP / Esc** resets the Arduino over USB (DTR). Test it on page 1 before moving anything.
  Whether this works depends on the board.
- The first time, stand next to the motor power switch.
- Every motion asks for confirmation first.

## Pages
Work through them in order. Pages 2 to 6 need the pen servo set up first.

| Page | What it does | Saved to |
|---|---|---|
| 1 · Connect and prepare | Port, baud rate, STOP test, factory reset (`$RST=$`) | board |
| 2 · Pen servo | Pen up/down positions (`$30` up, `$31` down, 10-40). Signal wire on D11 | board |
| 3 · Steps per degree | Calculates the value, then corrects it from a measured move | board |
| 4 · Arm directions | A plus move must turn each arm counter-clockwise (seen from above) | board |
| 5 · Limit switches and homing | Switch test, then `$H` | board |
| 6 · Speed and acceleration | Swing test to find the limits before steps are lost | board |
| 7 · Home position (0,0) and startup moves | Stores the homed spot as zero, plus the `$N0`/`$N1` startup lines | board |
| 8 · Robot and drawing | Arm lengths, paper size, margins, where paper (0,0) sits | config.json |
| 9 · Review | Every setting with its meaning in this fork; backup and restore | text file |

Homing order in this fork: the pen lifts, X drives to its switch and turns 180° back
(Y motor released), then Y drives to its switch. Make sure X has room for that turn.

Page 8 changes only the values it shows, keeps the comments in `config.json`,
and writes the old file to `config.json.bak`.

The backup on page 9 is a plain list of `$n=value` and `$N` lines.
Restoring skips `$20`, because this fork refuses writes to it.

## After setup
Setting zero (page 7) invalidates an older `calibration/correction_term.json`,
which was fitted against a different zero. Collect calibration points and fit the
correction again (see `../README_converter.md`).

Known firmware issues are listed in the README at the project root.

## Files
| File | Responsibility |
|---|---|
| wizard.py | The app and its pages |
| grbl_link.py | Serial link: one command in flight, emergency stop |
| drawings.py | Top-view sketches of the arms |
| jsonedit.py | Edits values in config.json without losing its comments |

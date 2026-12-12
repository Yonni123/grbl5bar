#!/usr/bin/env python3
"""First time setup for the grbl5bar fork.   1 GRBL "mm" = 1 degree of motor arm.

    pip install pyserial
    python setup_wizard.py [--config path/to/config.json]
"""

import argparse
import json
import math
import re
import shutil
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import drawings as dr
import jsonedit
from grbl_link import GrblLink, available_ports

DEFAULT_CONFIG = Path(__file__).resolve().parent.parent / "config" / "config.json"

# number: (name, unit)
SETTINGS = {
    0: ("Step pulse length", "µs"), 1: ("Motor idle release (255 = always locked)", "ms"),
    2: ("Invert step pulse", "mask"), 3: ("Invert motor direction", "mask"),
    4: ("Invert motor enable pin", "0/1"), 5: ("Invert limit switch pins", "0/1"),
    10: ("Status report content", "mask"), 11: ("Junction deviation", "deg"),
    12: ("Pen lift wait before homing (was: arc tolerance)", "s"), 13: ("Report in inches", "0/1"),
    20: ("Soft limits (hard disabled in this fork)", "0/1"), 21: ("Hard limit switches", "0/1"),
    22: ("Homing enabled", "0/1"), 23: ("Homing direction", "mask"), 24: ("Homing slow (locate) speed", "°/min"),
    25: ("Homing fast (search) speed", "°/min"), 26: ("Switch debounce", "ms"),
    27: ("Pull-off from switch", "deg"), 30: ("Pen UP servo value (was: max spindle rpm)", "S"),
    31: ("Pen DOWN servo value (was: min spindle rpm)", "S"), 32: ("Laser mode", "0/1"),
    100: ("X arm steps per degree", "steps/°"), 101: ("Y arm steps per degree", "steps/°"),
    110: ("X arm maximum speed", "°/min"), 111: ("Y arm maximum speed", "°/min"),
    120: ("X arm acceleration", "°/s²"), 121: ("Y arm acceleration", "°/s²"),
    130: ("X homing search range (searches 1.5×)", "deg"), 131: ("Y homing search range (searches 1.5×)", "deg"),
}
# Values this robot always wants; no reason to ask.
CONSTANTS = {0: 10, 1: 255, 2: 0, 10: 0, 11: 0.01, 13: 0, 22: 1, 32: 0}
# Changing any of these moves where 0,0 ends up after homing.
ZERO_AFFECTING = {3, 23, 24, 25, 26, 27, 100, 101, 110, 111, 120, 121, 130, 131}

BG, CARD, MUTED = "#f3f4f6", "#ffffff", "#6b7280"


def number(text, name, low=None, high=None):
    try:
        value = float(str(text).strip().replace(",", "."))
    except ValueError:
        raise ValueError(f"{name} must be a number.")
    if not math.isfinite(value) or (low is not None and value < low) or (high is not None and value > high):
        limits = f" ({low} to {high})" if high is not None else f" (at least {low})"
        raise ValueError(f"{name} is out of range{limits}.")
    return value


def fmt(value):
    return f"{value:.3f}".rstrip("0").rstrip(".")


class Scrollable(ttk.Frame):
    def __init__(self, parent):
        super().__init__(parent)
        self.canvas = tk.Canvas(self, bg=BG, highlightthickness=0)
        bar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.body = ttk.Frame(self.canvas, padding=14)
        item = self.canvas.create_window(0, 0, window=self.body, anchor="nw")
        self.body.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(item, width=e.width))
        self.canvas.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)


# =========================================================================== pages
class Page(Scrollable):
    title = ""
    intro = ""
    needs_pen = False          # any motion needs a configured pen, see PenPage

    def __init__(self, parent, app):
        super().__init__(parent)
        self.app, self.link = app, app.link
        self.gated = []        # widgets disabled unless connected and idle enough
        ttk.Label(self.body, text=self.title, style="Title.TLabel").grid(row=0, column=0, columnspan=2, sticky="w")
        ttk.Label(self.body, text=self.intro, style="Intro.TLabel", wraplength=900, justify="left").grid(
            row=1, column=0, columnspan=2, sticky="w", pady=(2, 10))
        self.left = ttk.Frame(self.body)
        self.left.grid(row=2, column=0, sticky="nw", padx=(0, 14))
        self.right = ttk.Frame(self.body)
        self.right.grid(row=2, column=1, sticky="nw")
        self.body.columnconfigure(1, weight=1)
        self.build()

    def build(self):
        pass

    def load(self):
        """Fill the fields from the controller's settings."""

    def tick(self):
        """Called whenever the status changes."""

    def card(self, parent, title):
        outer = tk.Frame(parent, bg=CARD, highlightbackground="#d9dce1", highlightthickness=1)
        outer.pack(fill="x", pady=(0, 10))
        ttk.Label(outer, text=title, style="CardTitle.TLabel").pack(anchor="w", padx=12, pady=(9, 2))
        inner = ttk.Frame(outer, style="Card.TFrame")
        inner.pack(fill="x", padx=12, pady=(2, 11))
        return inner

    def note(self, parent, text, style="Muted.TLabel", width=390):
        label = ttk.Label(parent, text=text, style=style, wraplength=width, justify="left")
        label.pack(anchor="w", pady=(2, 2))
        return label

    def button(self, parent, text, command, gated=True, **pack):
        widget = ttk.Button(parent, text=text, command=self.app.guard(command), takefocus=False)
        if gated:
            self.gated.append(widget)
        if pack:
            widget.pack(**pack)
        return widget

    def field(self, parent, row, label, var, hint="", width=10):
        ttk.Label(parent, text=label, style="Card.TLabel").grid(row=row, column=0, sticky="w", pady=2)
        entry = ttk.Entry(parent, textvariable=var, width=width, justify="left" if width > 20 else "right")
        entry.grid(row=row, column=1, padx=8, pady=2)
        ttk.Label(parent, text=hint, style="Muted.TLabel").grid(row=row, column=2, sticky="w")
        return entry

    def setting_field(self, parent, row, n, vars_, label=None):
        vars_[n] = tk.StringVar()
        self.field(parent, row, f"${n}  {label or SETTINGS[n][0]}", vars_[n], SETTINGS[n][1])


class ConnectPage(Page):
    title = "1 · Connect and prepare"
    intro = ("Connect, make sure the emergency stop works, keep a backup of what is on the board, then write the "
             "settings that never need tuning. Flashing this fork over stock GRBL keeps the old stored settings, "
             "so do not skip this page.")

    def build(self):
        box = self.card(self.left, "Serial port")
        self.port = tk.StringVar()
        row = ttk.Frame(box, style="Card.TFrame")
        row.pack(fill="x")
        self.ports = ttk.Combobox(row, textvariable=self.port, width=36)
        self.ports.pack(side="left")
        self.button(row, "⟳", self.refresh, gated=False, side="left", padx=4)
        self.connect_button = self.button(box, "Connect (115200)", self.toggle, gated=False, anchor="w", pady=(6, 0))

        box = self.card(self.left, "Safety check")
        self.note(box, "The red STOP button (or Esc) resets the Arduino through USB. This depends on your board, "
                       "so try it once now while nothing is moving. Keep the motor power switch within reach.")
        self.button(box, "Test emergency stop", lambda: self.link.emergency_stop("Test."), anchor="w", pady=4)

        box = self.card(self.left, "Backup and reset")
        self.button(box, "Save backup of current settings…", self.app.save_backup, anchor="w", pady=2)
        self.button(box, "Restore a backup…", self.app.restore_backup, anchor="w", pady=2)
        self.button(box, "Factory reset to fork defaults ($RST=$)", self.factory_reset, anchor="w", pady=2)

        box = self.card(self.left, "Motors: $4 motor enable polarity")
        self.note(box, "After one small move the arms should stay stiff. If they are limp while connected, or never "
                       "move at all, flip this.")
        self.enable_label = self.note(box, "", "Card.TLabel")
        self.button(box, "Flip $4", lambda: self.app.write({4: 0 if self.app.value(4) else 1}), anchor="w")

        box = self.card(self.right, "Fixed settings for this robot")
        self.tree = ttk.Treeview(box, columns=("n", "name", "now", "want"), show="headings",
                                 height=len(CONSTANTS), selectmode="none")
        for key, text, width in (("n", "$", 45), ("name", "Setting", 245), ("now", "Now", 55),
                                 ("want", "Wanted", 60)):
            self.tree.heading(key, text=text)
            self.tree.column(key, width=width, anchor="w")
        self.tree.tag_configure("bad", foreground=dr.BAD)
        self.tree.pack()
        self.button(box, "Write fixed settings", self.apply, anchor="w", pady=(8, 0))
        self.note(box, "Red rows differ. These keep the motors locked, report positions from 0,0, enable homing and "
                       "turn laser mode off.")
        self.startup_warning = self.note(box, "", "Warn.TLabel")
        self.refresh()

    def refresh(self):
        ports = available_ports()
        self.ports["values"] = ports
        if not self.port.get() and ports:
            self.port.set(ports[0])

    def toggle(self):
        if self.link.connected:
            self.link.disconnect()
            return
        port = self.port.get().split(" - ")[0].strip()
        if not port:
            raise ValueError("Choose a serial port first.")
        self.link.connect(port)

    def apply(self):
        changes = dict(CONSTANTS)
        if self.app.value(20):           # $20=0 is refused by the fork; turning homing off clears it
            self.link.send("$22=0")
        self.app.write(changes, force=True)

    def factory_reset(self):
        if not messagebox.askyesno("Factory reset", "Overwrite every $ setting with the fork's defaults?\n"
                                   "Startup lines are cleared first so nothing moves. Save a backup before this."):
            return
        self.link.unlock_if_needed()
        self.link.send("$N0=")
        self.link.send("$N1=")
        self.link.call(lambda: setattr(self.link, "boot_is_reset", True))   # $RST restarts GRBL
        self.link.send("$RST=$")
        self.app.zero_dirty = True

    def tick(self):
        self.connect_button["text"] = "Disconnect" if self.link.connected else "Connect (115200)"

    def load(self):
        self.tree.delete(*self.tree.get_children())
        for n, want in CONSTANTS.items():
            now = self.app.settings.get(n)
            bad = now is None or abs(now - want) > 1e-6
            self.tree.insert("", "end", values=(f"${n}", SETTINGS[n][0], "-" if now is None else fmt(now),
                                                fmt(want)), tags=("bad",) if bad else ())
        self.enable_label["text"] = f"Now: $4 = {fmt(self.app.settings.get(4, 0))}"
        lines = [f"$N{i}={t}" for i, t in enumerate(self.app.startup) if t]
        self.startup_warning["text"] = (
            "Stored startup lines: " + "  ".join(lines) + "\nThey run after every homing (and at power-up if "
            "homing is off). See page 7." if lines else "")


class PenPage(Page):
    title = "2 · Pen servo"
    intro = ("Do this before moving any motor: until $30 and $31 hold values from 10 to 40, homing is refused and "
             "every move floods the serial line with warnings. Signal wire on Arduino pin D11. Slide until the pen "
             "is where you want it, then store that position.")

    def build(self):
        self.current = None
        self.up, self.down = tk.IntVar(value=26), tk.IntVar(value=20)
        self.slider = tk.IntVar(value=23)
        self.delay = tk.StringVar(value="0.3")
        box = self.card(self.left, "Find the two positions (the servo moves live)")
        self.value_label = self.note(box, "", "Big.TLabel")
        scale = ttk.Scale(box, from_=10, to=40, length=420, command=self.slide)
        scale.set(self.slider.get())
        scale.pack(anchor="w")
        self.scale = scale
        row = ttk.Frame(box, style="Card.TFrame")
        row.pack(anchor="w", pady=6)
        for text, step in (("− 1", -1), ("+ 1", 1)):
            self.button(row, text, lambda s=step: self.nudge(s), side="left", padx=(0, 4))
        self.button(row, "Store as PEN UP", lambda: self.store(self.up), side="left", padx=(16, 4))
        self.button(row, "Store as PEN DOWN", lambda: self.store(self.down), side="left")

        box = self.card(self.left, "Values to save")
        grid = ttk.Frame(box, style="Card.TFrame")
        grid.pack(anchor="w")
        self.field(grid, 0, "$30  Pen UP (M3 S0)", self.up, "10-40")
        self.field(grid, 1, "$31  Pen DOWN (M3 S1)", self.down, "10-40")
        self.field(grid, 2, "$12  Wait after lifting before homing", self.delay, "seconds, max 2")
        row = ttk.Frame(box, style="Card.TFrame")
        row.pack(anchor="w", pady=6)
        self.button(row, "Save $30 $31 $12", self.save, side="left")
        self.button(row, "Test: down (M3 S1)", lambda: self.test(1), side="left", padx=4)
        self.button(row, "Test: up (M3 S0)", lambda: self.test(0), side="left")
        self.note(box, "$12 only applies to the automatic lift before homing. The pause inside drawings is the "
                       "G4 line in config.json (page 8). M5 releases the servo.")

        box = self.card(self.right, "Side view")
        self.canvas = tk.Canvas(box, width=320, height=250, bg=CARD, highlightthickness=0)
        self.canvas.pack()
        self.redraw()

    def redraw(self):
        s = self.slider.get()
        self.value_label["text"] = f"S{s}   =   {(s + 1) * 0.064:.2f} ms pulse"
        try:
            dr.draw_pen(self.canvas, self.up.get(), self.down.get(), self.current)
        except tk.TclError:
            pass

    def slide(self, text):
        value = int(round(float(text)))
        if value != self.slider.get():
            self.slider.set(value)
            if hasattr(self, "canvas"):
                self.current = value
                self.redraw()
                self.schedule_move()

    def schedule_move(self):
        if getattr(self, "pending", None):
            self.after_cancel(self.pending)
        self.pending = self.after(120, self.move)

    def move(self):
        self.pending = None
        if self.link.ready and not self.link.busy:
            self.link.unlock_if_needed()
            self.link.send(f"M3 S{self.slider.get()}")
        elif self.link.ready:
            self.schedule_move()

    def nudge(self, step):
        value = min(40, max(10, self.slider.get() + step))
        self.scale.set(value)
        if value == self.slider.get():
            self.current = value
            self.schedule_move()
            self.redraw()

    def store(self, var):
        var.set(self.slider.get())
        self.redraw()

    def values(self):
        up = int(number(self.up.get(), "Pen up", 10, 40))
        down = int(number(self.down.get(), "Pen down", 10, 40))
        return up, down

    def save(self):
        up, down = self.values()
        if up == down:
            raise ValueError("Pen up and pen down are the same value.")
        self.app.write({30: up, 31: down, 12: number(self.delay.get(), "$12", 0, 2)})

    def test(self, s):
        if not self.app.pen_configured():
            raise ValueError("Save $30 and $31 first.")
        self.current = self.app.value(31 if s else 30)
        self.redraw()
        self.link.unlock_if_needed()
        self.link.send(f"M3 S{s}")

    def load(self):
        if self.app.pen_configured():
            self.up.set(int(self.app.value(30)))
            self.down.set(int(self.app.value(31)))
        self.delay.set(fmt(self.app.settings.get(12, 0.3)))
        self.redraw()


class JogMixin:
    def jog(self, axis, degrees, feed):
        self.app.require_pen()
        self.link.unlock_if_needed()
        self.link.send(f"$J=G91 G21 {'XY'[axis]}{fmt(degrees)} F{fmt(feed)}")


class StepsPage(Page, JogMixin):
    title = "3 · Steps per degree"
    needs_pen = True
    intro = ("Make 1 GRBL unit equal 1 real degree of the main arm. Start from the calculation, then command a move, "
             "measure what the arm really did and let the app correct the value. Disconnect the forearms or check "
             "there is room before moving.")

    def build(self):
        self.vars = {}
        box = self.card(self.left, "A. Calculate a starting value")
        grid = ttk.Frame(box, style="Card.TFrame")
        grid.pack(anchor="w")
        self.full, self.micro, self.gear = tk.StringVar(value="200"), tk.StringVar(value="16"), tk.StringVar(value="1")
        self.field(grid, 0, "Motor full steps per turn", self.full, "200 = 1.8° motor")
        self.field(grid, 1, "Driver microstepping", self.micro, "jumpers: 1, 8, 16 …")
        self.field(grid, 2, "Gear ratio (motor turns per arm turn)", self.gear, "1 = direct")
        self.button(box, "Calculate and fill both", self.calculate, gated=False, anchor="w", pady=4)

        box = self.card(self.left, "B. Values")
        grid = ttk.Frame(box, style="Card.TFrame")
        grid.pack(anchor="w")
        self.setting_field(grid, 0, 100, self.vars)
        self.setting_field(grid, 1, 101, self.vars)
        self.button(box, "Save $100 $101", self.save, anchor="w", pady=4)

        box = self.card(self.left, "C. Test and correct")
        self.axis, self.amount = tk.IntVar(value=0), tk.StringVar(value="30")
        self.feed, self.measured = tk.StringVar(value="300"), tk.StringVar()
        row = ttk.Frame(box, style="Card.TFrame")
        row.pack(anchor="w")
        for i, name in enumerate(("X arm", "Y arm")):
            ttk.Radiobutton(row, text=name, variable=self.axis, value=i, style="Card.TRadiobutton").pack(side="left")
        grid = ttk.Frame(box, style="Card.TFrame")
        grid.pack(anchor="w")
        self.field(grid, 0, "Test angle", self.amount, "degrees; bigger = more accurate")
        self.field(grid, 1, "Test speed", self.feed, "°/min")
        row = ttk.Frame(box, style="Card.TFrame")
        row.pack(anchor="w", pady=4)
        self.button(row, "Move +", lambda: self.test(1), side="left")
        self.button(row, "Move −", lambda: self.test(-1), side="left", padx=4)
        self.button(row, "Stop move", self.link.jog_cancel, side="left")
        grid = ttk.Frame(box, style="Card.TFrame")
        grid.pack(anchor="w")
        self.field(grid, 0, "Angle the arm REALLY moved", self.measured, "degrees")
        self.button(box, "Correct steps/degree from measurement", self.correct, anchor="w", pady=4)
        self.result = self.note(box, "", "Card.TLabel")
        self.last = None

        box = self.card(self.right, "What you should see")
        self.canvas = tk.Canvas(box, width=360, height=305, bg=CARD, highlightthickness=0)
        self.canvas.pack()
        self.note(box, "Mark the arm's starting line on paper, move, mark again and measure between the marks with "
                       "a protractor. Direction does not matter yet (next page).", width=350)
        self.amount.trace_add("write", lambda *a: self.redraw())
        self.redraw()

    def redraw(self, sign=1):
        try:
            dr.draw_protractor(self.canvas, sign * float(self.amount.get()))
        except ValueError:
            self.canvas.delete("all")

    def calculate(self):
        value = (number(self.full.get(), "Full steps", 1) * number(self.micro.get(), "Microstepping", 1)
                 * number(self.gear.get(), "Gear ratio", 0.01) / 360)
        self.vars[100].set(fmt(value))
        self.vars[101].set(fmt(value))

    def save(self):
        changes = {n: number(self.vars[n].get(), f"${n}", 0.1, 5000) for n in (100, 101)}
        for n, value in changes.items():
            self.app.check_step_rate(value, self.app.settings.get(n + 10, 500))
        self.app.write(changes)

    def test(self, sign):
        degrees = sign * number(self.amount.get(), "Test angle", 0.1, 360)
        self.redraw(sign)
        self.last = (self.axis.get(), abs(degrees))
        self.jog(self.axis.get(), degrees, number(self.feed.get(), "Test speed", 1, 20000))

    def correct(self):
        if not self.last:
            raise ValueError("Do a test move first.")
        axis, commanded = self.last
        measured = number(self.measured.get(), "Measured angle", 0.1, 3600)
        n = 100 + axis
        old = self.app.value(n)
        new = old * commanded / measured
        if not 0.5 < new / old < 2 and not messagebox.askyesno(
                "Large correction", f"${n} would change from {fmt(old)} to {fmt(new)}. Is the measurement right?"):
            return
        self.app.write({n: round(new, 3)})
        self.last = None
        self.measured.set("")
        self.result["text"] = f"${n}: {fmt(old)} → {fmt(new)}. Move again to confirm."

    def load(self):
        for n in (100, 101):
            self.vars[n].set(fmt(self.app.value(n)))


class DirectionPage(Page, JogMixin):
    title = "4 · Arm directions"
    needs_pen = True
    intro = ("Looking down on the robot with the X motor on the left, Y motor on the right and the arms pointing "
             "away from you: a PLUS move must turn an arm counter-clockwise (to the left at the top). The kinematics "
             "in your repo depend on this.")

    def build(self):
        self.step = tk.StringVar(value="15")
        self.moving = None
        self.phase = 0
        for axis in (0, 1):
            box = self.card(self.left, f"{dr.NAMES[axis]} arm")
            row = ttk.Frame(box, style="Card.TFrame")
            row.pack(anchor="w")
            self.button(row, "↺  Move +  (counter-clockwise)", lambda a=axis: self.test(a, 1), side="left")
            self.button(row, "↻  Move −", lambda a=axis: self.test(a, -1), side="left", padx=4)
            row = ttk.Frame(box, style="Card.TFrame")
            row.pack(anchor="w", pady=(6, 0))
            self.button(row, f"It went the WRONG way: flip $3 for {dr.NAMES[axis]}",
                        lambda a=axis: self.flip(a), side="left")
        box = self.card(self.left, "Options")
        grid = ttk.Frame(box, style="Card.TFrame")
        grid.pack(anchor="w")
        self.field(grid, 0, "Test angle", self.step, "degrees")
        self.button(box, "Stop move", self.link.jog_cancel, anchor="w", pady=4)
        self.mask_label = self.note(box, "", "Card.TLabel")
        self.note(box, "If the WRONG motor moved (you pressed X and the right arm turned), swap the motor cables or "
                       "drivers. No setting fixes that.")
        box = self.card(self.right, "Correct behaviour of a PLUS move")
        self.canvas = dr.RobotCanvas(box, self.app.robot, 420, 390)
        self.canvas.pack()
        self.after(50, self.animate)

    def animate(self):
        self.after(50, self.animate)
        if not self.app.visible(self):
            return
        self.phase = (self.phase + 1) % 50
        c = self.canvas
        c.robot = self.app.robot
        c.fit_arms()
        c.delete("all")
        c.base()
        home = [115.0, 65.0]
        angles = list(home)
        axis, sign = self.moving or (0, 1)
        angles[axis] += sign * 35 * min(1, self.phase / 35)
        c.arms(home, faded=True)
        c.arms(angles, highlight=axis)
        d = c.robot["motor_spacing"]
        for i, m in enumerate(((0, 0), (d, 0))):
            s = sign if i == axis else 1
            start = home[i] - 25 if s > 0 else home[i] + 25
            c.arc_arrow(m, c.robot["main_arm"] * 0.55, start, start + s * 50, dr.COLORS[i],
                        "+" if s > 0 else "−", width=4 if i == axis else 2)

    def test(self, axis, sign):
        self.moving, self.phase = (axis, sign), 0
        self.jog(axis, sign * number(self.step.get(), "Test angle", 0.1, 90), 600)

    def flip(self, axis):
        self.app.write({3: int(self.app.value(3)) ^ (1 << axis)})

    def load(self):
        mask = int(self.app.value(3))
        self.mask_label["text"] = (f"$3 = {mask}   (X {'inverted' if mask & 1 else 'normal'}, "
                                   f"Y {'inverted' if mask & 2 else 'normal'})")


class HomingPage(Page):
    title = "5 · Limit switches and homing"
    needs_pen = True
    intro = ("Homing order in this fork: the pen lifts, X drives to its switch, X turns 180° back the other way "
             "(Y motor released), then Y drives to its switch. Test the switches by hand first. Make sure X has "
             "room for that 180° turn.")

    def build(self):
        self.vars = {}
        self.dirs = [tk.IntVar(value=0), tk.IntVar(value=0)]
        self.hard = tk.IntVar(value=0)
        self.frame_no = 0
        box = self.card(self.left, "A. Press each switch by hand")
        row = ttk.Frame(box, style="Card.TFrame")
        row.pack(anchor="w")
        self.lamps = [dr.SwitchLamp(row, dr.NAMES[i], dr.COLORS[i]) for i in (0, 1)]
        for lamp in self.lamps:
            lamp.pack(side="left")
        self.note(box, "Switches on D9 (X) and D10 (Y). Both lamps must be off when nothing is touched. If they "
                       "are lit until pressed, flip $5. If X lights the Y lamp, the wires are swapped.")
        self.button(box, "Flip $5 (switch type)", lambda: self.app.write({5: 0 if self.app.value(5) else 1}),
                    anchor="w")

        box = self.card(self.left, "B. $23: which way each arm turns to find its switch")
        for axis in (0, 1):
            row = ttk.Frame(box, style="Card.TFrame")
            row.pack(anchor="w")
            ttk.Label(row, text=f"{dr.NAMES[axis]} arm", style="Card.TLabel", width=7).pack(side="left")
            for value, text in ((0, "counter-clockwise (+)"), (1, "clockwise (−)")):
                ttk.Radiobutton(row, text=text, variable=self.dirs[axis], value=value,
                                style="Card.TRadiobutton").pack(side="left", padx=4)

        box = self.card(self.left, "C. Homing motion")
        grid = ttk.Frame(box, style="Card.TFrame")
        grid.pack(anchor="w")
        for row, (n, label) in enumerate(((25, "Fast search speed"), (24, "Slow locate speed"),
                                          (27, "Pull-off"), (26, "Debounce"), (130, "X search range"),
                                          (131, "Y search range"))):
            self.setting_field(grid, row, n, self.vars, label)
        ttk.Checkbutton(box, text="$21  Alarm if a switch is hit while drawing", variable=self.hard,
                        style="Card.TCheckbutton").pack(anchor="w", pady=(4, 0))
        row = ttk.Frame(box, style="Card.TFrame")
        row.pack(anchor="w", pady=6)
        self.button(row, "Save", self.save, side="left")
        self.button(row, "Save and home ($H)", self.home, side="left", padx=4)
        self.result = self.note(box, "", "Card.TLabel")

        box = self.card(self.right, "Preview of the homing sequence")
        self.canvas = dr.RobotCanvas(box, self.app.robot, 420, 390)
        self.canvas.pack()
        self.caption = self.note(box, "", "Big.TLabel", 400)
        self.note(box, "Arm positions are schematic. Speeds here also set the 180° back-off speed. A failed search "
                       "makes the app reset the board at once, because the firmware would otherwise still "
                       "perform the back-off.", width=400)
        self.after(60, self.animate)

    def animate(self):
        self.after(60, self.animate)
        if not self.app.visible(self):
            return
        self.frame_no = (self.frame_no + 1) % 150
        f = self.frame_no
        c = self.canvas
        c.robot = self.app.robot
        c.fit_arms()
        c.delete("all")
        c.base()
        sx, sy = (-1 if v.get() else 1 for v in self.dirs)
        start = [110.0, 70.0]
        switch = [start[0] + sx * 40, start[1] + sy * 40]
        progress = min(1, (f % 50) / 40)
        ease = lambda a, b: a + (b - a) * progress
        angles = list(start)
        if f < 50:
            angles[0] = ease(start[0], switch[0])
            text, axis = "1. X searches for its switch", 0
        elif f < 100:
            angles[0] = ease(switch[0], switch[0] - sx * 180)
            text, axis = "2. X backs off 180°  (Y motor released)", 0
        else:
            angles[0] = switch[0] - sx * 180
            angles[1] = ease(start[1], switch[1])
            text, axis = "3. Y searches for its switch", 1
        d, r = c.robot["motor_spacing"], c.robot["main_arm"]
        for i, m in enumerate(((0, 0), (d, 0))):
            tip = dr.polar(m, r * 1.08, switch[i])
            x, y = c.to_px(tip)
            c.create_rectangle(x - 7, y - 7, x + 7, y + 7, fill=dr.COLORS[i], outline="black")
            c.text(tip, f"{dr.NAMES[i]} switch", dy=-16, fill=dr.COLORS[i])
        c.arms(angles, forearms=False, highlight=axis)
        m = (0, 0) if axis == 0 else (d, 0)
        s = (sx, sy)[axis]
        if 50 <= f < 100:
            c.arc_arrow((0, 0), r * 0.5, switch[0], switch[0] - sx * 180, dr.X_COLOR, "180°")
        else:
            c.arc_arrow(m, r * 0.5, start[axis], switch[axis], dr.COLORS[axis], "CCW" if s > 0 else "CW")
        self.caption["text"] = text

    def changes(self):
        mask = int(self.app.value(23)) & ~3
        # A set bit means "home toward minus"
        mask |= self.dirs[0].get() | (self.dirs[1].get() << 1)
        seek = number(self.vars[25].get(), "$25 search speed", 1, 20000)
        changes = {23: mask, 21: self.hard.get(), 25: seek,
                   24: number(self.vars[24].get(), "$24 locate speed", 1, seek),
                   27: number(self.vars[27].get(), "$27 pull-off", 0.1, 45),
                   26: int(number(self.vars[26].get(), "$26 debounce", 0, 1000)),
                   130: number(self.vars[130].get(), "$130 search range", 10, 360),
                   131: number(self.vars[131].get(), "$131 search range", 10, 360)}
        return changes

    def save(self):
        self.app.write(self.changes())

    def home(self):
        changes = self.changes()
        self.app.require_pen()
        if not self.app.confirm_motion("Start homing?", "Both arms will move, X including a 180° turn."):
            return
        self.app.write(changes)
        self.result["text"] = "Homing… (no position updates until it finishes)"

        def done(ok, lines, error):
            self.result["text"] = "Homing succeeded." if ok else f"Homing failed: {error}"

        self.link.send("$H", done)

    def tick(self):
        for axis, lamp in enumerate(self.lamps):
            pressed = "XY"[axis] in self.link.pins
            if getattr(lamp, "state_", None) != pressed:
                lamp.state_ = pressed
                lamp.set(pressed)

    def load(self):
        mask = int(self.app.value(23))
        self.dirs[0].set(mask & 1)
        self.dirs[1].set((mask >> 1) & 1)
        self.hard.set(int(self.app.value(21)))
        for n, var in self.vars.items():
            var.set(fmt(self.app.value(n)))


class SpeedPage(Page, JogMixin):
    title = "6 · Speed and acceleration"
    needs_pen = True
    intro = ("Raise these until the motors stall or the arms shake, then back off by a third. The test swings an arm "
             "out and back; if it does not return to the same mark, steps were lost and you must home again.")

    def build(self):
        self.vars = {}
        box = self.card(self.left, "Limits")
        grid = ttk.Frame(box, style="Card.TFrame")
        grid.pack(anchor="w")
        for row, n in enumerate((110, 111, 120, 121)):
            self.setting_field(grid, row, n, self.vars)
        self.button(box, "Save", self.save, anchor="w", pady=4)
        self.info = self.note(box, "", "Muted.TLabel")
        box = self.card(self.left, "Swing test")
        self.amount, self.repeats = tk.StringVar(value="30"), tk.StringVar(value="5")
        grid = ttk.Frame(box, style="Card.TFrame")
        grid.pack(anchor="w")
        self.field(grid, 0, "Swing", self.amount, "degrees each way")
        self.field(grid, 1, "Repeats", self.repeats)
        row = ttk.Frame(box, style="Card.TFrame")
        row.pack(anchor="w", pady=4)
        for axis in (0, 1):
            self.button(row, f"Swing {dr.NAMES[axis]}", lambda a=axis: self.swing(a), side="left", padx=(0, 4))
        self.button(box, "Stop swinging", self.stop, gated=False, anchor="w")

    def save(self):
        changes = {n: number(self.vars[n].get(), f"${n}", 1, 100000) for n in (110, 111, 120, 121)}
        self.app.check_step_rate(self.app.value(100), changes[110])
        self.app.check_step_rate(self.app.value(101), changes[111])
        self.app.write(changes)

    def swing(self, axis):
        amount = number(self.amount.get(), "Swing", 1, 90)
        count = int(number(self.repeats.get(), "Repeats", 1, 30))
        feed = self.app.value(110 + axis)
        for i in range(count):
            for sign in (1, -1):
                self.jog(axis, sign * amount, feed)
                self.link.wait_idle()

    def stop(self):
        self.link.queue.clear()
        if self.link.current and self.link.current.kind == "idle":
            self.link.current = None
        self.link.jog_cancel()

    def load(self):
        for n, var in self.vars.items():
            var.set(fmt(self.app.value(n)))
        rates = [self.app.value(100 + i) * self.app.value(110 + i) / 60 / 1000 for i in (0, 1)]
        self.info["text"] = (f"Step rate at these speeds: X {rates[0]:.1f} kHz, Y {rates[1]:.1f} kHz "
                             "(an Arduino manages about 30 kHz).")


class ZeroPage(Page):
    title = "7 · Home position (0,0) and startup moves"
    needs_pen = True
    intro = ("Where homing finishes becomes X0 Y0. $N0 and $N1 are two G-code lines GRBL runs by itself after every "
             "homing. Saving a line ALSO RUNS IT IMMEDIATELY, so this page homes first and saves in order.")

    def build(self):
        self.lines = [tk.StringVar(), tk.StringVar()]
        box = self.card(self.left, "A. Make the homed position 0,0")
        self.note(box, "Clears $N0/$N1 (their text stays in the boxes below), homes, then stores the spot as zero "
                       "with G10 L20 P1 X0 Y0. Redo this if you change homing, direction, step or speed settings.")
        self.button(box, "Home and set 0,0", self.set_zero, anchor="w", pady=4)
        self.zero_label = self.note(box, "", "Card.TLabel")

        box = self.card(self.left, "B. Write the startup moves")
        grid = ttk.Frame(box, style="Card.TFrame")
        grid.pack(anchor="w")
        self.field(grid, 0, "$N0", self.lines[0], "", 36)
        self.field(grid, 1, "$N1", self.lines[1], "", 36)
        self.note(box, "Example: G90 G0 X-45 Y30. Use G90 (absolute) so a repeat cannot walk the arm further. "
                       "M3 S0 / M3 S1 and G4 P1 work too.")
        helper = ttk.Frame(box, style="Card.TFrame")
        helper.pack(anchor="w", pady=4)
        self.tx, self.ty, self.target = tk.StringVar(value="0"), tk.StringVar(value="0"), tk.StringVar(value="$N0")
        for text, var in (("X", self.tx), ("Y", self.ty)):
            ttk.Label(helper, text=text, style="Card.TLabel").pack(side="left")
            ttk.Entry(helper, textvariable=var, width=7).pack(side="left", padx=(2, 8))
        ttk.Combobox(helper, textvariable=self.target, values=("$N0", "$N1"), width=5,
                     state="readonly").pack(side="left")
        self.button(helper, "Insert move", self.insert, gated=False, side="left", padx=4)
        self.button(helper, "Use current position", self.use_position, side="left")

        box = self.card(self.left, "C. Try, then save")
        row = ttk.Frame(box, style="Card.TFrame")
        row.pack(anchor="w")
        self.button(row, "Try the lines (not saved)", self.try_lines, side="left")
        self.button(row, "Go to 0,0", lambda: self.move("G90 G0 X0 Y0"), side="left", padx=4)
        row = ttk.Frame(box, style="Card.TFrame")
        row.pack(anchor="w", pady=4)
        self.button(row, "Home, then save to $N0/$N1", self.save, side="left")
        self.button(row, "Clear both", self.clear, side="left", padx=4)
        self.stored = self.note(box, "", "Card.TLabel")

        box = self.card(self.right, "Move to a position")
        self.note(box, "Angles are relative to the homed spot. + is counter-clockwise. Check the path is clear: "
                       "both arms move at once and nothing limits their travel.", width=300)
        pad = ttk.Frame(box, style="Card.TFrame")
        pad.pack(anchor="w", pady=4)
        self.nudge_step = tk.StringVar(value="5")
        for row_, axis in enumerate("XY"):
            ttk.Label(pad, text=axis + " arm", style="Card.TLabel").grid(row=row_, column=0, padx=(0, 8))
            for column, (label, sign) in enumerate((("↻ −", -1), ("↺ +", 1)), 1):
                self.button(pad, label, lambda a=axis, s=sign: self.nudge(a, s)).grid(row=row_, column=column, padx=2)
        grid = ttk.Frame(box, style="Card.TFrame")
        grid.pack(anchor="w")
        self.field(grid, 0, "Step", self.nudge_step, "degrees", 7)

    def cleaned(self):
        result = []
        for i, var in enumerate(self.lines):
            line = var.get().strip().upper()
            if "$" in line or "\n" in line or "?" in line or "!" in line or "~" in line:
                raise ValueError(f"$N{i} may only contain G-code.")
            if len(line.replace(" ", "")) > 70:
                raise ValueError(f"$N{i} is too long (70 characters).")
            if re.search(r"G0*91(?!\d)", line) and not messagebox.askyesno(
                    "Relative move", f"$N{i} uses G91. Startup lines can run more than once. Keep it?"):
                raise ValueError("Change the line to G90.")
            result.append(line)
        return result

    def move(self, line):
        self.app.require_pen()
        self.link.unlock_if_needed()
        self.link.send(line)
        self.link.send("G4 P0.01", timeout=240)        # "ok" only once the move has finished
        self.link.wait_idle()

    def nudge(self, axis, sign):
        self.app.require_pen()
        step = number(self.nudge_step.get(), "Step", 0.1, 90)
        self.link.unlock_if_needed()
        self.link.send(f"$J=G91 G21 {axis}{fmt(sign * step)} F600")

    def insert(self):
        x, y = number(self.tx.get(), "X", -360, 360), number(self.ty.get(), "Y", -360, 360)
        self.lines[int(self.target.get()[-1])].set(f"G90 G0 X{fmt(x)} Y{fmt(y)}")

    def use_position(self):
        self.tx.set(fmt(self.link.pos[0]))
        self.ty.set(fmt(self.link.pos[1]))
        self.insert()

    def clear_stored(self):
        self.link.unlock_if_needed()
        for i in (0, 1):
            self.link.send(f"$N{i}=")

        def forget():
            self.app.startup[:] = ["", ""]
        self.link.call(forget)

    def set_zero(self):
        self.app.require_pen()
        if not self.app.confirm_motion("Home and set zero?", "Both arms will home. $N0/$N1 are cleared first."):
            return
        for i, var in enumerate(self.lines):
            var.set(var.get() or self.app.startup[i])
        self.clear_stored()
        self.link.send("$H", lambda *result: homed(*result))
        self.link.wait_idle()

        def done(ok, lines, error):
            if ok:
                self.app.zero_dirty = False
                self.zero_label["text"] = "0,0 stored. The position read-out above should show 0, 0."
                self.app.read_all()

        def homed(ok, lines, error):
            if not ok:
                self.zero_label["text"] = f"Homing failed, 0,0 NOT set: {error}"

        self.link.send("G10 L20 P1 X0 Y0", done)

    def try_lines(self):
        lines = [line for line in self.cleaned() if line]
        if lines and self.app.confirm_motion("Run these lines?", "\n".join(lines) + "\n\nThe arms move from "
                                             "where they are now."):
            for line in lines:
                self.move(line)

    def save(self):
        lines = self.cleaned()
        self.app.require_pen()
        if not self.app.confirm_motion("Home and save?", "The robot homes, then each line is stored AND RUN:\n\n"
                                       f"$N0={lines[0]}\n$N1={lines[1]}"):
            return
        self.clear_stored()
        self.link.send("$H")
        self.link.wait_idle()
        for i, line in enumerate(lines):
            if line:
                self.link.send(f"$N{i}={line}", timeout=240)
                self.link.send("G4 P0.01", timeout=240)
                self.link.wait_idle()
        self.link.call(self.app.read_all)

    def clear(self):
        self.clear_stored()
        self.link.call(self.app.read_all)

    def load(self):
        for var, line in zip(self.lines, self.app.startup):
            if line:
                var.set(line)
        self.stored["text"] = "On the board now:  " + "   ".join(
            f"$N{i}={t or '(empty)'}" for i, t in enumerate(self.app.startup))
        if self.app.zero_dirty:
            self.zero_label["text"] = "Settings that move the home spot changed: set 0,0 again."


class ConfigPage(Page):
    title = "8 · Robot and drawing (config.json)"
    intro = ("Used by your Python converter, not by GRBL. The fields start with what is in the file now. Saving "
             "changes only these values, keeps the comments and writes config.json.bak.")

    FIELDS = (
        ("Robot (mm)", (("robot", "motor_spacing", "Motor spacing"), ("robot", "main_arm", "Main arm"),
                        ("robot", "forearm", "Forearm"))),
        ("Paper and where it sits (mm)", (
            ("workspace", "paper_width", "Paper width"), ("workspace", "paper_height", "Paper height"),
            ("workspace", "border_margin", "Border margin"), ("workspace", "corner_margin", "Corner margin"),
            (("kinematics", "coordinate_transform", "zero_offset"), "x", "Paper (0,0): right of X motor"),
            (("kinematics", "coordinate_transform", "zero_offset"), "y", "Paper (0,0): above X motor"))),
    )

    def build(self):
        self.vars, self.flips = {}, {}
        for title, fields in self.FIELDS:
            box = self.card(self.left, title)
            grid = ttk.Frame(box, style="Card.TFrame")
            grid.pack(anchor="w")
            for row, (section, key, label) in enumerate(fields):
                path = (section if isinstance(section, tuple) else (section,)) + (key,)
                self.vars[path] = tk.StringVar()
                self.field(grid, row, label, self.vars[path])
                self.vars[path].trace_add("write", lambda *a: self.after_idle(self.redraw))
        box = self.card(self.left, "Converter")
        for key, label in (("flipX", "Paper X runs toward the X motor side (flipX)"),
                           ("flipY", "Paper Y runs toward the motors (flipY)")):
            self.flips[key] = tk.BooleanVar()
            ttk.Checkbutton(box, text=label, variable=self.flips[key], command=self.redraw,
                            style="Card.TCheckbutton").pack(anchor="w")
        grid = ttk.Frame(box, style="Card.TFrame")
        grid.pack(anchor="w")
        self.wait, self.feed, self.segment = tk.StringVar(), tk.StringVar(), tk.StringVar()
        self.field(grid, 0, "Pen wait in drawings (G4 P)", self.wait, "seconds")
        self.field(grid, 1, "Drawing speed (F in header)", self.feed, "°/min")
        self.field(grid, 2, "Longest segment", self.segment, "mm")
        row = ttk.Frame(box, style="Card.TFrame")
        row.pack(anchor="w", pady=6)
        self.button(row, "Save config.json", self.save, gated=False, side="left")
        self.button(row, "Reload", self.read, gated=False, side="left", padx=4)
        self.button(row, "Open other…", self.open, gated=False, side="left")
        self.path_label = self.note(box, "")

        box = self.card(self.right, "Preview (angles as the converter computes them)")
        self.canvas = dr.RobotCanvas(box, self.app.robot, 420, 430)
        self.canvas.pack()
        self.reach = self.note(box, "", "Card.TLabel", 400)
        self.read()

    def open(self):
        path = filedialog.askopenfilename(filetypes=[("JSON", "*.json")])
        if path:
            self.app.config_path = Path(path)
            self.read()

    @staticmethod
    def dig(data, path):
        for key in path:
            data = data[key]
        return data

    def read(self):
        self.path_label["text"] = str(self.app.config_path)
        try:
            data = json.loads(self.app.config_path.read_text(encoding="utf-8"))
            for path, var in self.vars.items():
                var.set(str(self.dig(data, path)))
            for key, var in self.flips.items():
                var.set(data["kinematics"]["coordinate_transform"][key])
            conv = data["converter"]
            waits = [m.group(1) for line in conv["pen_down_commands"] for m in [re.search(r"G4 P([\d.]+)", line)] if m]
            feeds = [m.group(1) for line in conv["gcode_header"] for m in [re.search(r"\bF([\d.]+)", line)] if m]
            self.wait.set(waits[0] if waits else "")
            self.feed.set(feeds[0] if feeds else "")
            self.segment.set(str(conv["max_segment_length"]))
            self.app.robot.update(data["robot"])
        except (OSError, ValueError, KeyError) as error:
            self.path_label["text"] = f"Could not read {self.app.config_path}: {error}"

    def numbers(self):
        out = {}
        for path, var in self.vars.items():
            low = 0 if path[0] == "workspace" else (None if path[0] == "kinematics" else 1)
            out[path] = number(var.get(), path[-1], low)
        return out

    def redraw(self):
        try:
            v = self.numbers()
        except ValueError:
            return
        robot = {k: v[("robot", k)] for k in ("motor_spacing", "main_arm", "forearm")}
        w, h = v[("workspace", "paper_width")], v[("workspace", "paper_height")]
        zero = [v[("kinematics", "coordinate_transform", "zero_offset", k)] for k in "xy"]
        sign = [-1 if self.flips[k].get() else 1 for k in ("flipX", "flipY")]
        place = lambda x, y: (x * sign[0] + zero[0], y * sign[1] + zero[1])
        corners = [place(*p) for p in ((0, 0), (w, 0), (w, h), (0, h))]
        low, high = abs(robot["main_arm"] - robot["forearm"]), robot["main_arm"] + robot["forearm"]
        edge = [place(w * i / 40, h * j / 40) for i in range(41) for j in range(41)]
        bad = [p for p in edge if any(not low <= math.hypot(p[0] - mx, p[1]) <= high
                                      for mx in (0, robot["motor_spacing"]))]
        c = self.canvas
        c.robot = robot
        xs = [p[0] for p in corners] + [-robot["main_arm"], robot["motor_spacing"] + robot["main_arm"]]
        ys = [p[1] for p in corners] + [-30, robot["main_arm"]]
        c.view = (min(xs) - 25, max(xs) + 25, min(ys) - 20, max(ys) + 30)
        c.delete("all")
        c.create_polygon(*[v_ for p in corners for v_ in c.to_px(p)], fill="#fefce8", outline="#a16207", width=2)
        for point in bad:
            c.dot(point, 2, fill=dr.BAD, outline="")
        c.base()
        centre = place(w / 2, h / 2)
        angles = []
        for motor, side in ((0, 1), (robot["motor_spacing"], -1)):
            dx, dist = centre[0] - motor, math.hypot(centre[0] - motor, centre[1])
            if not low <= dist <= high or dist == 0:
                break
            cos_b = (robot["main_arm"] ** 2 + dist ** 2 - robot["forearm"] ** 2) / (2 * robot["main_arm"] * dist)
            angles.append(math.degrees(math.atan2(centre[1], dx) + side * math.acos(max(-1, min(1, cos_b)))))
        if len(angles) == 2:
            c.arms(angles)
        c.text(place(0, 0), "paper 0,0", dy=12, fill="#a16207")
        c.text(place(w, 0), "+X", dy=12, fill="#a16207")
        c.text(place(0, h), "+Y", dy=-12, fill="#a16207")
        self.reach["text"] = ("Red area is out of reach: adjust the paper position or lengths." if bad
                              else "The whole sheet is within reach.")

    def save(self):
        changes = dict(self.numbers())
        for key, var in self.flips.items():
            changes[("kinematics", "coordinate_transform", key)] = bool(var.get())
        changes[("converter", "max_segment_length")] = number(self.segment.get(), "Longest segment", 0.1)
        text = self.app.config_path.read_text(encoding="utf-8")
        conv = json.loads(text)["converter"]
        replace = []
        if self.wait.get().strip():
            wait = fmt(number(self.wait.get(), "Pen wait", 0, 10))
            replace += [(k, r"(G4 P)[\d.]+", wait) for k in ("pen_down_commands", "pen_up_commands")]
        if self.feed.get().strip():
            replace.append(("gcode_header", r"(\bF)[\d.]+", fmt(number(self.feed.get(), "Drawing speed", 1))))
        for key, pattern, value in replace:
            for i, line in enumerate(conv[key]):
                changes[("converter", key, i)] = re.sub(pattern, lambda m: m.group(1) + value, line)
        new = jsonedit.set_values(text, changes)
        shutil.copyfile(self.app.config_path, str(self.app.config_path) + ".bak")
        self.app.config_path.write_text(new, encoding="utf-8")
        self.app.say("config.json saved (old copy in config.json.bak).", "ok")
        self.read()


class ReviewPage(Page):
    title = "9 · Review"
    intro = "Everything on the board, with what each number means in this fork. Save a backup when you are happy."

    def build(self):
        box = self.card(self.left, "Settings")
        self.tree = ttk.Treeview(box, columns=("n", "name", "value", "unit"), show="headings", height=18,
                                 selectmode="none")
        for key, text, width in (("n", "$", 55), ("name", "Meaning", 330), ("value", "Value", 90),
                                 ("unit", "Unit", 70)):
            self.tree.heading(key, text=text)
            self.tree.column(key, width=width, anchor="w")
        self.tree.pack(side="left")
        bar = ttk.Scrollbar(box, command=self.tree.yview)
        self.tree.configure(yscrollcommand=bar.set)
        bar.pack(side="left", fill="y")
        box = self.card(self.right, "Finish")
        self.button(box, "Re-read from board", self.app.read_all, anchor="w", pady=2)
        self.button(box, "Save backup…", self.app.save_backup, anchor="w", pady=2)
        self.summary = self.note(box, "", "Card.TLabel", 280)

    def load(self):
        self.tree.delete(*self.tree.get_children())
        for n, value in sorted(self.app.settings.items()):
            if n in SETTINGS:
                name, unit = SETTINGS[n]
                self.tree.insert("", "end", values=(f"${n}", name, fmt(value), unit))
        for i, line in enumerate(self.app.startup):
            self.tree.insert("", "end", values=(f"$N{i}", "Runs after homing", line or "(empty)", ""))
        problems = [f"• ${n} should be {fmt(v)} (page 1)" for n, v in CONSTANTS.items()
                    if abs(self.app.settings.get(n, -1) - v) > 1e-6]
        if not self.app.pen_configured():
            problems.append("• Pen not configured (page 2)")
        if self.app.zero_dirty:
            problems.append("• Set 0,0 again (page 7)")
        self.summary["text"] = "\n".join(problems) or "No problems found."


PAGES = (ConnectPage, PenPage, StepsPage, DirectionPage, HomingPage, SpeedPage, ZeroPage, ConfigPage, ReviewPage)


# ============================================================================= app
class App:
    def __init__(self, root, config_path):
        self.root, self.config_path = root, Path(config_path)
        self.settings, self.startup = {}, ["", ""]
        self.zero_dirty = False
        self.robot = {"motor_spacing": 80.0, "main_arm": 120.0, "forearm": 155.0}
        try:
            self.robot.update(json.loads(self.config_path.read_text(encoding="utf-8"))["robot"])
        except (OSError, ValueError, KeyError):
            pass
        self.link = GrblLink(self.changed, self.say)
        self.link.on_ready = self.read_all
        self.link.on_log = self.log
        self.style()
        self.build()
        self.show(0)
        root.bind_all("<Escape>", lambda e: self.link.emergency_stop())
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.pump()

    def style(self):
        s = ttk.Style()
        s.theme_use("clam")
        s.configure(".", background=BG, foreground="#111827")
        s.configure("Card.TFrame", background=CARD)
        for name in ("Card.TLabel", "Card.TRadiobutton", "Card.TCheckbutton"):
            s.configure(name, background=CARD)
            s.map(name, background=[("active", CARD)])
        s.configure("Muted.TLabel", background=CARD, foreground=MUTED)
        s.configure("Warn.TLabel", background=CARD, foreground=dr.BAD)
        s.configure("Big.TLabel", background=CARD, font=("TkDefaultFont", 13, "bold"))
        s.configure("CardTitle.TLabel", background=CARD, font=("TkDefaultFont", 10, "bold"))
        s.configure("Title.TLabel", font=("TkDefaultFont", 16, "bold"))
        s.configure("Intro.TLabel", foreground="#374151")
        s.configure("Nav.TButton", anchor="w", padding=(10, 7))
        s.configure("NavOn.TButton", anchor="w", padding=(10, 7), background="#2563eb", foreground="white")
        s.map("NavOn.TButton", background=[("active", "#1d4ed8")])

    def build(self):
        root = self.root
        root.title("grbl5bar - first time setup")
        root.geometry("1280x820")
        root.minsize(980, 620)
        root.configure(bg=BG)
        top = ttk.Frame(root, padding=(14, 8))
        top.pack(fill="x")
        self.status_text = tk.StringVar()
        ttk.Label(top, textvariable=self.status_text, font=("TkFixedFont", 12, "bold")).pack(side="left")
        tk.Button(top, text="■  STOP  (Esc)", bg=dr.BAD, fg="white", activebackground="#7f1d1d",
                  activeforeground="white", font=("TkDefaultFont", 15, "bold"), padx=26, pady=6,
                  command=self.link.emergency_stop, takefocus=False).pack(side="right")

        bottom = ttk.Frame(root)
        bottom.pack(side="bottom", fill="x")
        self.message = tk.Label(bottom, anchor="w", bg="#e5e7eb", padx=12, pady=5)
        self.message.pack(fill="x")
        self.console = tk.Text(bottom, height=4, bg="#111827", fg="#d1d5db", relief="flat", state="disabled",
                               font=("TkFixedFont", 9))
        self.console.pack(fill="x")

        nav = ttk.Frame(root, padding=(10, 4))
        nav.pack(side="left", fill="y")
        holder = ttk.Frame(root)
        holder.pack(side="left", fill="both", expand=True)
        holder.rowconfigure(0, weight=1)
        holder.columnconfigure(0, weight=1)
        self.pages, self.nav = [], []
        for i, cls in enumerate(PAGES):
            page = cls(holder, self)
            page.grid(row=0, column=0, sticky="nsew")
            self.pages.append(page)
            button = ttk.Button(nav, text=cls.title.split(" (")[0].replace(" · ", "  "), width=30,
                                command=lambda i=i: self.show(i), takefocus=False)
            button.pack(fill="x", pady=1)
            self.nav.append(button)
        row = ttk.Frame(nav)
        row.pack(fill="x", pady=(12, 0))
        ttk.Button(row, text="← Back", command=lambda: self.show(self.index - 1), takefocus=False).pack(
            side="left", expand=True, fill="x")
        ttk.Button(row, text="Next →", command=lambda: self.show(self.index + 1), takefocus=False).pack(
            side="left", expand=True, fill="x")
        for sequence, delta in (("<Button-4>", -3), ("<Button-5>", 3)):
            root.bind_all(sequence, lambda e, d=delta: self.scroll(d))
        root.bind_all("<MouseWheel>", lambda e: self.scroll(-3 if e.delta > 0 else 3))

    def scroll(self, units):
        canvas = self.pages[self.index].canvas
        if canvas.yview() != (0.0, 1.0):
            canvas.yview_scroll(units, "units")

    def show(self, index):
        index = max(0, min(len(PAGES) - 1, index))
        self.index = index
        page = self.pages[index]
        page.tkraise()
        for i, button in enumerate(self.nav):
            button.configure(style="NavOn.TButton" if i == index else "Nav.TButton")
        if self.settings:
            page.load()
            if page.needs_pen and not self.pen_configured():
                self.say("Set up the pen on page 2 before moving anything.", "warn")
        self.changed()

    # ------------------------------------------------------------- helpers
    def say(self, text, level="info"):
        if hasattr(self, "message"):
            color = {"ok": dr.GOOD, "error": dr.BAD, "warn": "#c2410c"}.get(level, "#111827")
            self.message.configure(text=text, fg=color)
            self.log("-- " + text)

    def log(self, text):
        if not hasattr(self, "console"):
            return
        self.console.configure(state="normal")
        self.console.insert("end", text + "\n")
        if int(self.console.index("end-1c").split(".")[0]) > 300:
            self.console.delete("1.0", "100.0")
        self.console.see("end")
        self.console.configure(state="disabled")

    def guard(self, command):
        def run():
            try:
                command()
            except (ValueError, KeyError) as error:
                text = f"Setting {error} not read yet." if isinstance(error, KeyError) else str(error)
                self.say(text, "error")
            except (OSError, RuntimeError) as error:
                self.say(str(error), "error")
        return run

    def value(self, n):
        return self.settings[n]

    def pen_configured(self):
        return all(10 <= self.settings.get(n, -1) <= 40 for n in (30, 31))

    def require_pen(self):
        if not self.pen_configured():
            raise ValueError("Save the pen values on page 2 first.")

    @staticmethod
    def check_step_rate(steps_per_degree, speed):
        if steps_per_degree * speed / 60 > 30000:
            raise ValueError(f"{fmt(speed)} °/min at {fmt(steps_per_degree)} steps/° is over 30 kHz. Lower it.")

    def confirm_motion(self, title, text):
        return messagebox.askokcancel(title, text + "\n\nKeep clear. STOP or Esc resets the board.",
                                      icon="warning")

    def write(self, changes, force=False):
        """Queue $n=value for every value that differs, then read the settings back."""
        sent = False
        for n, value in changes.items():
            if force or n not in self.settings or abs(self.settings[n] - value) > 1e-4:
                self.link.send(f"${n}={fmt(value)}")
                if n in ZERO_AFFECTING:
                    self.zero_dirty = True
                sent = True
        if sent:
            def saved():
                self.say("Saved to the board.", "ok")
                self.read_all()
            self.link.call(saved)
        else:
            self.say("Nothing changed.")

    def read_all(self):
        def settings_done(ok, lines, error):
            if ok:
                for line in lines:
                    match = re.match(r"\$(\d+)=(-?[\d.]+)", line)
                    if match:
                        self.settings[int(match.group(1))] = float(match.group(2))

        def startup_done(ok, lines, error):
            if ok:
                found = dict(m.groups() for m in (re.match(r"\$N(\d)=(.*)", t) for t in lines) if m)
                self.startup[:] = [found.get("0", ""), found.get("1", "")]
                self.reload_page()

        self.link.send("$$", settings_done)
        self.link.send("$N", startup_done)

    def visible(self, page):
        return self.pages[self.index] is page

    def reload_page(self):
        self.pages[self.index].load()
        self.changed()

    def save_backup(self):
        if not self.settings:
            raise ValueError("Connect first.")
        path = filedialog.asksaveasfilename(defaultextension=".txt", initialfile="grbl5bar_settings.txt")
        if path:
            lines = [f"${n}={fmt(v)}" for n, v in sorted(self.settings.items())]
            lines += [f"$N{i}={t}" for i, t in enumerate(self.startup)]
            Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")
            self.say(f"Backup saved to {path}", "ok")

    def restore_backup(self):
        path = filedialog.askopenfilename(filetypes=[("Text", "*.txt"), ("All", "*")])
        if not path:
            return
        changes, startup = {}, []
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            match = re.match(r"\$(\d+)=(-?[\d.]+)\s*$", line)
            if match and int(match.group(1)) != 20:
                changes[int(match.group(1))] = float(match.group(2))
            elif re.match(r"\$N\d=.", line):
                startup.append(line)
        if not changes:
            raise ValueError("No settings found in that file.")
        note = ("\n\nStartup lines are NOT restored (saving them moves the robot):\n" + "\n".join(startup)
                if startup else "")
        if messagebox.askyesno("Restore", f"Write {len(changes)} settings to the board?{note}"):
            self.write(changes)

    # ---------------------------------------------------------------- loop
    def changed(self):
        if not hasattr(self, "pages"):
            return
        link = self.link
        if not link.connected:
            self.status_text.set("Not connected")
            self.settings.clear()
        else:
            self.status_text.set(f"{link.state:<9}  X {link.pos[0]:8.2f}°   Y {link.pos[1]:8.2f}°")
        page = self.pages[self.index]
        idle = link.ready and not link.busy
        for p in self.pages:
            for widget in p.gated:
                # Stop-type buttons stay usable while something is queued or moving.
                stop = str(widget.cget("text")).startswith("Stop")
                widget.state(["!disabled"] if (link.ready and (idle or stop)) else ["disabled"])
        page.tick()
        self.pages[0].tick()

    def pump(self):
        was_busy = self.link.busy
        self.link.pump()
        if was_busy != self.link.busy:
            self.changed()
        self.root.after(20, self.pump)

    def close(self):
        if self.link.connected and (self.link.busy or self.link.state in ("Run", "Jog", "Home")):
            self.link.emergency_stop()
        self.link.disconnect()
        self.root.destroy()


def main():
    parser = argparse.ArgumentParser(description="First time setup for the grbl5bar fork.")
    parser.add_argument("--config", default=DEFAULT_CONFIG, help="config.json used by the converter")
    args = parser.parse_args()
    root = tk.Tk()
    App(root, args.config)
    root.mainloop()


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""
Calibration point collector for a 5-bar linkage running a modified GRBL.

Workflow
  1. Pick COM port + baud rate, press Connect.
  2. Press Home ($H). Jogging and assigning stay locked until homing succeeds.
  3. Generate the target grid (Xmax, Ymax, Xstep, Ystep; always starts at 0).
  4. Jog (D-pad, arrow keys or WASD) until the end effector sits on the
     highlighted target, then press Assign (Space / Enter).
  5. Every assigned point is written to a JSON file immediately.

GRBL "mm" == degrees on this machine, so X = t1 and Y = t2 (jog and readout).

Requires:  pip install pyserial
"""

import json
import math
import os
import queue
import re
import threading
import time
import tkinter as tk
from datetime import datetime
from tkinter import filedialog, messagebox, ttk
from tkinter import font as tkfont

try:
    import serial
    from serial.tools import list_ports
except ImportError:  # pragma: no cover
    raise SystemExit("pyserial is required.  Install it with:  pip install pyserial")

import sys
from pathlib import Path
PROJECT_ROOT = Path(__file__).parent.parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from scripts.config.config import CONFIG

# --------------------------------------------------------------------------
# Constants
# --------------------------------------------------------------------------
DEFAULT_BAUD = 115200
BAUD_RATES = [9600, 19200, 38400, 57600, 115200, 230400, 250000, 460800, 921600]
DEFAULT_STEP = "1"
DEFAULT_FEED = "1499"
STEP_PRESETS = ["0.01", "0.05", "0.1", "0.5", "1", "5"]

CONNECT_SETTLE_MS = 1500      # many boards reset when the port opens
POLL_MS = 250                 # status report ("?") interval
HOMING_TIMEOUT_S = 120
ASSIGN_TIMEOUT_MS = 1000
MAX_JOGS_IN_FLIGHT = 4        # stops key-repeat from flooding GRBL's RX buffer
MAX_POINTS = 100_000
SHIFT_MULT = 10               # holding Shift while jogging multiplies the step size

# <Idle|WPos:0.006,-0.020,0.000|Bf:15,127|FS:0,32>   (MPos accepted as well)
STATUS_RE = re.compile(
    r"<([A-Za-z]+)(?::\d+)?\|(?:WPos|MPos):(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?)"
)

# keysym (lower-case) -> (dx, dy)
JOG_KEYS = {
    "up": (0, 1), "w": (0, 1),
    "down": (0, -1), "s": (0, -1),
    "left": (-1, 0), "a": (-1, 0),
    "right": (1, 0), "d": (1, 0),
}

# Palette
BG = "#f3f4f6"
CARD = "#ffffff"
BORDER = "#d9dce1"
TEXT = "#111827"
MUTED = "#6b7280"
ACCENT = "#2563eb"
ACCENT_DARK = "#1d4ed8"
GREEN = "#15803d"
ORANGE = "#c2410c"
RED = "#b91c1c"
BLUE = "#1d4ed8"
GREY = "#9ca3af"


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------
def fmt_num(v):
    """Compact number for G-code: 0.1, -0.1, 1499 ..."""
    s = f"{v:.4f}".rstrip("0").rstrip(".")
    return s if s not in ("", "-0") else "0"


def axis_values(maxv, step):
    """0, step, 2*step ... maxv. Last step may be smaller. Returns (values, has_short_last_step)."""
    n = int(math.floor(maxv / step + 1e-9))
    vals = [round(i * step, 6) for i in range(n + 1)]
    short = maxv - vals[-1] > 1e-9
    if short:
        vals.append(round(maxv, 6))
    return vals, short


def build_grid(xmax, ymax, xstep, ystep, serpentine=True):
    """Return (points, warnings). Rows run along X; Y is the outer loop."""
    xs, x_short = axis_values(xmax, xstep)
    ys, y_short = axis_values(ymax, ystep)
    warnings = []
    if x_short:
        warnings.append(
            f"Xmax ({xmax:g}) is not divisible by Xstep ({xstep:g}). "
            f"The last X step will be {xs[-1] - xs[-2]:g} instead of {xstep:g}."
        )
    if y_short:
        warnings.append(
            f"Ymax ({ymax:g}) is not divisible by Ystep ({ystep:g}). "
            f"The last Y step will be {ys[-1] - ys[-2]:g} instead of {ystep:g}."
        )
    points = []
    for yi, y in enumerate(ys):
        row = xs[::-1] if (serpentine and yi % 2 == 1) else xs
        for x in row:
            points.append((x, y))
    return points, warnings


def grid_point_count(xmax, ymax, xstep, ystep):
    """Upper bound on the number of grid points (used to reject absurd grids)."""
    return (int(xmax / xstep + 1e-9) + 2) * (int(ymax / ystep + 1e-9) + 2)


# --------------------------------------------------------------------------
# Application
# --------------------------------------------------------------------------
class CalibrationApp:
    def __init__(self, root):
        self.root = root
        root.title("5-Bar Calibration Collector")
        root.minsize(1000, 740)
        root.configure(bg=BG)

        # --- connection / machine state
        self.ser = None
        self.stop_evt = None
        self.rxq = queue.Queue()
        self.conn = "disconnected"       # disconnected | connecting | connected
        self.homed = False
        self.homing = False
        self.homing_deadline = 0.0
        self.jog_outstanding = 0
        self.mstate = None               # last GRBL state string
        self.t1 = None
        self.t2 = None
        self.assign_pending = False
        self.assign_after_id = None

        # --- calibration data
        self.targets = []                # [(x, y)]
        self.results = []                # [{"x","y","t1","t2"}] for assigned points
        self.grid_meta = {}
        self.editing = None              # index of an already-assigned point being re-assigned
        self._click_mult = 1             # 10 when a D-pad button was clicked with Shift held

        # --- tk variables
        self.port_var = tk.StringVar()
        self.baud_var = tk.StringVar(value=str(DEFAULT_BAUD))
        self.step_var = tk.StringVar(value=DEFAULT_STEP)
        self.feed_var = tk.StringVar(value=DEFAULT_FEED)
        self.xmax_var = tk.StringVar(value="100")
        self.ymax_var = tk.StringVar(value="100")
        self.xstep_var = tk.StringVar(value="10")
        self.ystep_var = tk.StringVar(value="10")
        self.serp_var = tk.BooleanVar(value=True)
        self.path_var = tk.StringVar()
        self.status_var = tk.StringVar(value="Ready.")
        self.next_var = tk.StringVar()
        self.counter_var = tk.StringVar()
        self.hint_var = tk.StringVar()
        self.t1_var = tk.StringVar(value="—")
        self.t2_var = tk.StringVar(value="—")
        self.mstate_var = tk.StringVar(value="—")
        self.conn_var = tk.StringVar()
        self.home_var = tk.StringVar()

        self.pad_buttons = {}

        self._setup_style()
        self._build_ui()
        self._bind_keys()
        self.refresh_ports()
        self._update_conn_labels()
        self._update_progress()
        self._update_ui_state()

        root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(20, self._pump)
        self.root.after(POLL_MS, self._poll)

    # ------------------------------------------------------------------ style
    def _setup_style(self):
        fams = set(tkfont.families())

        def pick(*names):
            for n in names:
                if n in fams:
                    return n
            return names[-1]

        self.ui_font = pick("Segoe UI", "SF Pro Text", "Helvetica Neue", "Ubuntu", "DejaVu Sans", "Helvetica")
        self.mono_font = pick("Consolas", "Menlo", "DejaVu Sans Mono", "Courier")

        s = ttk.Style()
        s.theme_use("clam")
        base = (self.ui_font, 10)

        s.configure(".", font=base, background=BG, foreground=TEXT)
        s.configure("TFrame", background=BG)
        s.configure("Card.TFrame", background=CARD)
        s.configure("TLabel", background=BG, foreground=TEXT)
        s.configure("Card.TLabel", background=CARD, foreground=TEXT)
        s.configure("CardTitle.TLabel", background=CARD, foreground=MUTED, font=(self.ui_font, 9, "bold"))
        s.configure("Muted.TLabel", background=CARD, foreground=MUTED, font=(self.ui_font, 9))
        s.configure("Big.TLabel", background=CARD, foreground=TEXT, font=(self.ui_font, 18, "bold"))
        s.configure("Counter.TLabel", background=CARD, foreground=MUTED, font=(self.ui_font, 10))
        s.configure("Mono.TLabel", background=CARD, foreground=TEXT, font=(self.mono_font, 20, "bold"))
        s.configure("Status.TLabel", background="#e5e7eb", foreground=TEXT, padding=(12, 6))
        s.configure("Bar.TLabel", background=BG, foreground=TEXT)

        s.configure("TEntry", fieldbackground="#ffffff", padding=4, bordercolor=BORDER)
        s.configure("TCombobox", fieldbackground="#ffffff", padding=4, bordercolor=BORDER)
        s.configure("TCheckbutton", background=CARD)
        s.map("TCheckbutton", background=[("active", CARD)])

        s.configure("TButton", padding=(12, 6), background="#e5e7eb", foreground=TEXT,
                    bordercolor=BORDER, focuscolor="none")
        s.map("TButton", background=[("disabled", "#eef0f2"), ("pressed", "#c9ccd1"), ("active", "#dcdfe4")],
              foreground=[("disabled", GREY)])

        s.configure("Accent.TButton", background=ACCENT, foreground="#ffffff",
                    font=(self.ui_font, 12, "bold"), padding=(18, 10), bordercolor=ACCENT)
        s.map("Accent.TButton",
              background=[("disabled", "#bfd0f5"), ("pressed", "#1e40af"), ("active", ACCENT_DARK)],
              foreground=[("disabled", "#ffffff")])

        s.configure("Pad.TButton", font=(self.ui_font, 16), padding=(0, 6), background="#e8ebf0")
        s.map("Pad.TButton", background=[("disabled", "#f1f2f4"), ("pressed", ACCENT), ("active", "#d5dae3")],
              foreground=[("disabled", "#c4c7cc"), ("pressed", "#ffffff")])

        s.configure("Stop.TButton", font=(self.ui_font, 14), padding=(0, 6),
                    background="#fee2e2", foreground=RED, bordercolor="#fecaca")
        s.map("Stop.TButton", background=[("disabled", "#f5eeee"), ("pressed", "#fca5a5"), ("active", "#fecaca")],
              foreground=[("disabled", "#d4b5b5")])

        s.configure("Chip.TButton", padding=(8, 3), font=(self.ui_font, 9))

        s.configure("Treeview", rowheight=26, background="#ffffff", fieldbackground="#ffffff",
                    bordercolor=BORDER, font=(self.ui_font, 10))
        s.configure("Treeview.Heading", font=(self.ui_font, 9, "bold"), background="#eef0f3",
                    foreground=MUTED, padding=(6, 5))

        # tk 8.6 tag-colour bug workaround
        def fixed_map(opt):
            return [e for e in s.map("Treeview", query_opt=opt) if e[:2] != ("!disabled", "!selected")]

        s.map("Treeview", foreground=fixed_map("foreground"), background=fixed_map("background"))

        s.configure("Horizontal.TProgressbar", troughcolor="#e5e7eb", background=ACCENT, bordercolor="#e5e7eb",
                    lightcolor=ACCENT, darkcolor=ACCENT)

    # --------------------------------------------------------------------- UI
    def _card(self, parent, title):
        outer = tk.Frame(parent, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        ttk.Label(outer, text=title.upper(), style="CardTitle.TLabel").pack(anchor="w", padx=14, pady=(10, 0))
        inner = ttk.Frame(outer, style="Card.TFrame")
        inner.pack(fill="both", expand=True, padx=14, pady=(6, 12))
        return outer, inner

    def _build_ui(self):
        root = self.root
        root.columnconfigure(1, weight=1)
        root.rowconfigure(1, weight=1)

        # ---- top bar: connection + homing
        top_outer = tk.Frame(root, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        top_outer.grid(row=0, column=0, columnspan=2, sticky="ew", padx=14, pady=(14, 8))
        top = ttk.Frame(top_outer, style="Card.TFrame")
        top.pack(fill="x", padx=14, pady=10)

        ttk.Label(top, text="Port", style="Card.TLabel").grid(row=0, column=0, padx=(0, 6))
        self.port_cb = ttk.Combobox(top, textvariable=self.port_var, width=32)
        self.port_cb.grid(row=0, column=1, padx=(0, 4))
        ttk.Button(top, text="⟳", width=3, style="Chip.TButton", takefocus=False,
                   command=lambda: self._cmd(self.refresh_ports)).grid(row=0, column=2, padx=(0, 14))
        ttk.Label(top, text="Baud", style="Card.TLabel").grid(row=0, column=3, padx=(0, 6))
        self.baud_cb = ttk.Combobox(top, textvariable=self.baud_var, values=[str(b) for b in BAUD_RATES],
                                    width=9, state="readonly")
        self.baud_cb.grid(row=0, column=4, padx=(0, 14))
        self.connect_btn = ttk.Button(top, text="Connect", width=12, takefocus=False,
                                      command=lambda: self._cmd(self.toggle_connect))
        self.connect_btn.grid(row=0, column=5, padx=(0, 14))
        self.conn_label = ttk.Label(top, textvariable=self.conn_var, style="Card.TLabel",
                                    font=(self.ui_font, 10, "bold"))
        self.conn_label.grid(row=0, column=6, sticky="w")

        top.columnconfigure(7, weight=1)
        self.home_label = ttk.Label(top, textvariable=self.home_var, style="Card.TLabel",
                                    font=(self.ui_font, 10, "bold"))
        self.home_label.grid(row=0, column=8, padx=(0, 10))
        self.home_btn = ttk.Button(top, text="Home  ($H)", width=12, takefocus=False,
                                   command=lambda: self._cmd(self.home))
        self.home_btn.grid(row=0, column=9)

        for cb in (self.port_cb, self.baud_cb):
            cb.bind("<<ComboboxSelected>>", lambda e: self.root.focus_set())

        # ---- left column
        left = ttk.Frame(root)
        left.grid(row=1, column=0, sticky="ns", padx=(14, 7), pady=(0, 8))

        # position card
        pos_outer, pos = self._card(left, "Current position")
        pos_outer.pack(fill="x", pady=(0, 8))
        for i, (name, var) in enumerate((("t1", self.t1_var), ("t2", self.t2_var))):
            ttk.Label(pos, text=name, style="Muted.TLabel").grid(row=0, column=i, sticky="w", padx=(0, 28))
            ttk.Label(pos, textvariable=var, style="Mono.TLabel").grid(row=1, column=i, sticky="w", padx=(0, 28))
        ttk.Label(pos, text="State", style="Muted.TLabel").grid(row=0, column=2, sticky="w")
        self.mstate_label = ttk.Label(pos, textvariable=self.mstate_var, style="Card.TLabel",
                                      font=(self.ui_font, 14, "bold"))
        self.mstate_label.grid(row=1, column=2, sticky="w")

        # jog card
        jog_outer, jog = self._card(left, "Jog")
        jog_outer.pack(fill="x", pady=(0, 8))

        pad = ttk.Frame(jog, style="Card.TFrame")
        pad.pack(pady=(2, 8))

        # Pen controls sit to the left of the directional pad.
        self.pen_buttons = {}
        pen_up_btn = ttk.Button(
            pad, text="PEN UP", width=12, takefocus=False,
            command=lambda: self._cmd(self.pen_command, "M3 S0", "PEN UP"),
        )
        pen_up_btn.grid(row=0, column=0, padx=(0, 10), pady=3, ipady=8)
        self.pen_buttons["up"] = pen_up_btn

        pen_down_btn = ttk.Button(
            pad, text="PEN DOWN", width=12, takefocus=False,
            command=lambda: self._cmd(self.pen_command, "M3 S1", "PEN DOWN"),
        )
        pen_down_btn.grid(row=2, column=0, padx=(0, 10), pady=3, ipady=8)
        self.pen_buttons["down"] = pen_down_btn

        layout = [
            [("↖", -1, 1), ("↑", 0, 1), ("↗", 1, 1)],
            [("←", -1, 0), ("■", 0, 0), ("→", 1, 0)],
            [("↙", -1, -1), ("↓", 0, -1), ("↘", 1, -1)],
        ]
        for r, row in enumerate(layout):
            for c, (txt, dx, dy) in enumerate(row):
                if dx == 0 and dy == 0:
                    btn = ttk.Button(pad, text=txt, width=4, style="Stop.TButton", takefocus=False,
                                     command=lambda: self._cmd(self.stop))
                    self.stop_btn = btn
                else:
                    btn = ttk.Button(pad, text=txt, width=4, style="Pad.TButton", takefocus=False,
                                     command=lambda d=(dx, dy): self._cmd(self.jog, d[0], d[1], self._click_mult))
                    btn.bind("<ButtonPress-1>", self._note_click_mult, add="+")
                    self.pad_buttons[(dx, dy)] = btn
                btn.grid(row=r, column=c + 1, padx=3, pady=3, ipady=8)

        form = ttk.Frame(jog, style="Card.TFrame")
        form.pack(fill="x", pady=(4, 0))
        ttk.Label(form, text="Step size (°)", style="Card.TLabel").grid(row=0, column=0, sticky="w")
        step_entry = ttk.Entry(form, textvariable=self.step_var, width=9, justify="right")
        step_entry.grid(row=0, column=1, sticky="e", padx=(8, 0))
        chips = ttk.Frame(form, style="Card.TFrame")
        chips.grid(row=1, column=0, columnspan=2, sticky="w", pady=(6, 8))
        for v in STEP_PRESETS:
            ttk.Button(chips, text=v, style="Chip.TButton", width=4, takefocus=False,
                       command=lambda v=v: self._cmd(self.step_var.set, v)).pack(side="left", padx=(0, 4))
        ttk.Label(form, text="Feed (°/min)", style="Card.TLabel").grid(row=2, column=0, sticky="w")
        feed_entry = ttk.Entry(form, textvariable=self.feed_var, width=9, justify="right")
        feed_entry.grid(row=2, column=1, sticky="e", padx=(8, 0))
        form.columnconfigure(0, weight=1)
        for e in (step_entry, feed_entry):
            e.bind("<Return>", lambda ev: self.root.focus_set())

        ttk.Label(jog, text="Arrows / W A S D  jog    ·    Shift + jog  =  10× step\n"
                            "Space / Enter  assign    ·    Esc  stop\n"
                            "Ctrl+Z  undo last    ·    Double-click a row  go to it",
                  style="Muted.TLabel", justify="left").pack(anchor="w", pady=(10, 0))

        # grid card
        grid_outer, grid = self._card(left, "Target grid")
        grid_outer.pack(fill="x")
        fields = [("Xmax", self.xmax_var, 0, 0), ("Ymax", self.ymax_var, 0, 2),
                  ("Xstep", self.xstep_var, 1, 0), ("Ystep", self.ystep_var, 1, 2)]
        for label, var, r, c in fields:
            ttk.Label(grid, text=label, style="Card.TLabel").grid(row=r, column=c, sticky="w", pady=3)
            e = ttk.Entry(grid, textvariable=var, width=8, justify="right")
            e.grid(row=r, column=c + 1, padx=(6, 14), pady=3)
            e.bind("<Return>", lambda ev: self.root.focus_set())
        ttk.Checkbutton(grid, text="Serpentine order (shorter travel)", variable=self.serp_var,
                        takefocus=False).grid(row=2, column=0, columnspan=4, sticky="w", pady=(4, 6))
        ttk.Button(grid, text="Generate points", takefocus=False,
                   command=lambda: self._cmd(self.generate_grid)).grid(row=3, column=0, columnspan=4, sticky="ew")

        # ---- right column: points
        right_outer, right = self._card(root, "Calibration points")
        right_outer.grid(row=1, column=1, sticky="nsew", padx=(7, 14), pady=(0, 8))
        right.columnconfigure(0, weight=1)
        right.rowconfigure(3, weight=1)

        ttk.Label(right, textvariable=self.next_var, style="Big.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(right, textvariable=self.counter_var, style="Counter.TLabel").grid(row=1, column=0, sticky="w")
        pb_frame = ttk.Frame(right, style="Card.TFrame")
        pb_frame.grid(row=2, column=0, sticky="ew", pady=(8, 8))
        pb_frame.columnconfigure(0, weight=1)
        self.progress = ttk.Progressbar(pb_frame, maximum=100, mode="determinate")
        self.progress.grid(row=0, column=0, sticky="ew")

        tree_frame = ttk.Frame(right, style="Card.TFrame")
        tree_frame.grid(row=3, column=0, sticky="nsew")
        tree_frame.columnconfigure(0, weight=1)
        tree_frame.rowconfigure(0, weight=1)
        cols = ("n", "x", "y", "t1", "t2", "status")
        self.tree = ttk.Treeview(tree_frame, columns=cols, show="headings", selectmode="none", takefocus=False)
        heads = {"n": ("#", 50, "center"), "x": ("Target X", 100, "e"), "y": ("Target Y", 100, "e"),
                 "t1": ("t1 (°)", 100, "e"), "t2": ("t2 (°)", 100, "e"), "status": ("Status", 130, "w")}
        for c in cols:
            text, w, anchor = heads[c]
            self.tree.heading(c, text=text)
            self.tree.column(c, width=w, anchor=anchor, stretch=(c == "status"))
        sb = ttk.Scrollbar(tree_frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        sb.grid(row=0, column=1, sticky="ns")
        self.tree.tag_configure("done", foreground=GREEN)
        self.tree.tag_configure("current", background="#dbeafe", foreground="#1e3a8a",
                                font=(self.ui_font, 10, "bold"))
        self.tree.tag_configure("pending", foreground=MUTED)
        self.tree.tag_configure("editing", background="#ffedd5", foreground="#9a3412",
                                font=(self.ui_font, 10, "bold"))
        self.tree.bind("<FocusIn>", lambda e: self.root.focus_set())
        self.tree.bind("<Double-1>", self._on_tree_double)

        ttk.Label(right, textvariable=self.hint_var, style="Muted.TLabel").grid(row=4, column=0, sticky="w",
                                                                                pady=(8, 0))

        btns = ttk.Frame(right, style="Card.TFrame")
        btns.grid(row=5, column=0, sticky="ew", pady=(8, 0))
        btns.columnconfigure(0, weight=1)
        self.assign_btn = ttk.Button(btns, text="Assign point", style="Accent.TButton", takefocus=False,
                                     command=lambda: self._cmd(self.assign))
        self.assign_btn.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        self.cancel_btn = ttk.Button(btns, text="Cancel re-assign", takefocus=False,
                                     command=lambda: self._cmd(self.cancel_edit))
        self.cancel_btn.grid(row=0, column=1, padx=(0, 8), ipady=6)
        self.undo_btn = ttk.Button(btns, text="Undo last", takefocus=False,
                                   command=lambda: self._cmd(self.undo))
        self.undo_btn.grid(row=0, column=2, ipady=6)

        file_row = ttk.Frame(right, style="Card.TFrame")
        file_row.grid(row=6, column=0, sticky="ew", pady=(10, 0))
        file_row.columnconfigure(1, weight=1)
        ttk.Label(file_row, text="Save to", style="Card.TLabel").grid(row=0, column=0, padx=(0, 8))
        path_entry = ttk.Entry(file_row, textvariable=self.path_var)
        path_entry.grid(row=0, column=1, sticky="ew")
        path_entry.bind("<Return>", lambda ev: self.root.focus_set())
        ttk.Button(file_row, text="Browse…", takefocus=False,
                   command=lambda: self._cmd(self.browse_path)).grid(row=0, column=2, padx=(8, 0))
        ttk.Button(file_row, text="Load…", takefocus=False,
                   command=lambda: self._cmd(self.load_session)).grid(row=0, column=3, padx=(8, 0))

        # ---- status bar
        self.status_label = ttk.Label(root, textvariable=self.status_var, style="Status.TLabel", anchor="w")
        self.status_label.grid(row=2, column=0, columnspan=2, sticky="ew")

    def _bind_keys(self):
        self.root.bind_all("<KeyPress>", self._on_key)
        self.root.bind_all("<Control-z>", self._on_ctrl_z)
        self.root.bind_all("<Button-1>", self._on_click_anywhere, add="+")

    # -------------------------------------------------------------- utilities
    def _cmd(self, fn, *args):
        fn(*args)
        self.root.focus_set()

    def _say(self, msg, level="info"):
        self.status_var.set(msg)
        color = {"info": TEXT, "ok": GREEN, "error": RED, "warn": ORANGE}[level]
        self.status_label.configure(foreground=color)

    @staticmethod
    def _is_text_input(w):
        return isinstance(w, (ttk.Entry, tk.Entry, ttk.Combobox))

    def _on_click_anywhere(self, event):
        w = event.widget
        if isinstance(w, (tk.Frame, ttk.Frame, ttk.Label)):
            self.root.focus_set()

    def _on_key(self, event):
        if self._is_text_input(self.root.focus_get()):
            return
        k = event.keysym.lower()
        if k in JOG_KEYS:
            dx, dy = JOG_KEYS[k]
            btn = self.pad_buttons[(dx, dy)]
            self._flash(btn)
            self.jog(dx, dy, SHIFT_MULT if event.state & 0x1 else 1)
        elif k in ("space", "return", "kp_enter"):
            self._flash(self.assign_btn)
            self.assign()
        elif k == "escape":
            self.stop()

    def _on_ctrl_z(self, event):
        if not self._is_text_input(self.root.focus_get()):
            self.undo()

    def _note_click_mult(self, event):
        self._click_mult = SHIFT_MULT if event.state & 0x1 else 1

    def _flash(self, btn):
        btn.state(["pressed"])
        self.root.after(90, lambda: btn.state(["!pressed"]))

    def _float(self, var, name, positive=False, non_negative=False):
        raw = var.get().strip().replace(",", ".")
        try:
            v = float(raw)
        except ValueError:
            raise ValueError(f"{name} must be a number.")
        if not math.isfinite(v):
            raise ValueError(f"{name} must be a finite number.")
        if positive and v <= 0:
            raise ValueError(f"{name} must be greater than 0.")
        if non_negative and v < 0:
            raise ValueError(f"{name} must not be negative.")
        return v

    # ---------------------------------------------------------------- serial
    def refresh_ports(self):
        ports = [f"{p.device} - {p.description}" for p in sorted(list_ports.comports(), key=lambda p: p.device)]
        self.port_cb["values"] = ports
        current = self.port_var.get().split(" - ")[0].strip()
        match = next((p for p in ports if p.split(" - ")[0] == current), None)
        if match:
            self.port_var.set(match)
        elif ports:
            self.port_var.set(ports[0])
        else:
            self.port_var.set("")
        self._say(f"Found {len(ports)} serial port(s).")

    def toggle_connect(self):
        if self.conn == "disconnected":
            self._connect()
        else:
            self._disconnect("Disconnected.")

    def _connect(self):
        port = self.port_var.get().split(" - ")[0].strip()
        if not port:
            self._say("Select or type a COM port first.", "error")
            return
        try:
            baud = int(self.baud_var.get())
            ser = serial.Serial(port, baud, timeout=0.1, write_timeout=1)
        except (serial.SerialException, OSError, ValueError) as e:
            self._say(f"Could not open {port}: {e}", "error")
            return
        self.ser = ser
        self.stop_evt = threading.Event()
        threading.Thread(target=self._reader, args=(ser, self.stop_evt), daemon=True).start()
        self.conn = "connecting"
        self._update_conn_labels()
        self._update_ui_state()
        self._say(f"Opened {port} @ {baud}. Waiting for the controller…")
        self.root.after(CONNECT_SETTLE_MS, self._connected)

    def _connected(self):
        if self.conn != "connecting":
            return
        self.conn = "connected"
        self.jog_outstanding = 0
        self._write(b"?")
        self._update_conn_labels()
        self._update_ui_state()
        self._say("Connected. Home the robot to begin.", "ok")

    def _disconnect(self, msg, error=False):
        if self.stop_evt:
            self.stop_evt.set()
        if self.ser:
            try:
                self.ser.close()
            except Exception:
                pass
        self.ser = None
        self.stop_evt = None
        self.conn = "disconnected"
        self.homed = False
        self.homing = False
        self.assign_pending = False
        self.jog_outstanding = 0
        self.mstate = None
        self.t1 = self.t2 = None
        if self.assign_after_id:
            self.root.after_cancel(self.assign_after_id)
            self.assign_after_id = None
        try:
            while True:
                self.rxq.get_nowait()
        except queue.Empty:
            pass
        self._update_readout()
        self._update_conn_labels()
        self._update_ui_state()
        self._say(msg, "error" if error else "info")

    def _reader(self, ser, stop):
        buf = bytearray()
        while not stop.is_set():
            try:
                chunk = ser.read(ser.in_waiting or 1)
            except (serial.SerialException, OSError, TypeError, ValueError):
                if not stop.is_set():
                    self.rxq.put(("lost", None))
                return
            if not chunk:
                continue
            buf.extend(chunk)
            while True:
                i = buf.find(b"\n")
                if i < 0:
                    break
                line = bytes(buf[:i]).decode("ascii", "replace").strip()
                del buf[:i + 1]
                if line:
                    self.rxq.put(("line", line))

    def _write(self, data: bytes):
        if not self.ser:
            return False
        try:
            self.ser.write(data)
            return True
        except (serial.SerialException, OSError, serial.SerialTimeoutException):
            self._disconnect("Connection lost (write failed).", error=True)
            return False

    def _poll(self):
        if self.conn == "connected":
            self._write(b"?")
        self.root.after(POLL_MS, self._poll)

    def _pump(self):
        try:
            while True:
                kind, val = self.rxq.get_nowait()
                if kind == "line":
                    self._handle_line(val)
                elif kind == "lost":
                    self._disconnect("Connection lost.", error=True)
        except queue.Empty:
            pass
        if self.homing and time.time() > self.homing_deadline:
            self._homing_done(False, "Homing timed out.")
        self.root.after(20, self._pump)

    def _handle_line(self, line):
        m = STATUS_RE.match(line)
        if m:
            self._handle_status(m.group(1), float(m.group(2)), float(m.group(3)))
        elif line == "ok":
            if self.homing:
                self._homing_done(True)
            elif self.jog_outstanding > 0:
                self.jog_outstanding -= 1
        elif line.startswith("error:"):
            if self.homing:
                self._homing_done(False, f"Homing failed ({line}).")
            else:
                if self.jog_outstanding > 0:
                    self.jog_outstanding -= 1
                self._say(f"Controller reported {line}", "error")
        elif line.startswith("ALARM:"):
            if self.homed:
                self.homed = False
                self._update_conn_labels()
                self._update_ui_state()
            self._say(f"Controller alarm ({line}). Re-home before continuing.", "error")

    def _handle_status(self, state, a, b):
        self.mstate, self.t1, self.t2 = state, a, b
        if state == "Alarm" and self.homed and not self.homing:
            self.homed = False
            self._say("Controller is in ALARM. Re-home before continuing.", "error")
            self._update_conn_labels()
            self._update_ui_state()
        if self.assign_pending:
            self._finish_assign(state)
        self._update_readout()

    # --------------------------------------------------------------- homing
    def home(self):
        if self.conn != "connected" or self.homing:
            return
        if not messagebox.askokcancel("Home the robot",
                                      "The robot will now run its homing cycle ($H).\n"
                                      "Make sure the workspace is clear.", parent=self.root):
            return
        if not self._write(b"$H\n"):
            return
        self.homing = True
        self.homed = False
        self.jog_outstanding = 0
        self.homing_deadline = time.time() + HOMING_TIMEOUT_S
        self._update_conn_labels()
        self._update_ui_state()
        self._say("Homing…")

    def _homing_done(self, success, msg=""):
        self.homing = False
        self.homed = success
        self.jog_outstanding = 0
        self._update_conn_labels()
        self._update_ui_state()
        if success:
            self._say("Homed. Angles are now referenced to t1 = t2 = 0.", "ok")
        else:
            self._say(msg, "error")

    # ------------------------------------------------------------------ jog
    def _jog_enabled(self):
        return self.conn == "connected" and self.homed and not self.homing

    def jog(self, dx, dy, mult=1):
        if not self._jog_enabled():
            return
        try:
            step = self._float(self.step_var, "Step size", positive=True)
            feed = self._float(self.feed_var, "Feed", positive=True)
        except ValueError as e:
            self._say(str(e), "error")
            return
        if self.jog_outstanding >= MAX_JOGS_IN_FLIGHT:
            return
        step *= mult
        axes = ""
        if dx:
            axes += f"X{fmt_num(dx * step)}"
        if dy:
            axes += f"Y{fmt_num(dy * step)}"
        if self._write(f"$J=G21G91{axes}F{fmt_num(feed)}\n".encode("ascii")):
            self.jog_outstanding += 1

    def stop(self):
        """GRBL jog-cancel real-time command."""
        if self.conn == "connected":
            self._write(b"\x85")
            self.jog_outstanding = 0
            self._say("Jog cancelled.", "warn")

    def pen_command(self, command, label):
        """Send a pen servo command through the modified GRBL firmware."""
        if not self._jog_enabled():
            return
        if self._write((command + "\n").encode("ascii")):
            self._say(f"{label} command sent.", "ok")

    # --------------------------------------------------------------- grid
    def generate_grid(self):
        if self.results and not messagebox.askyesno(
                "Discard collected points?",
                f"{len(self.results)} point(s) are already assigned.\n"
                "Generating a new grid starts a new session and a new file. Continue?", parent=self.root):
            return
        try:
            xmax = self._float(self.xmax_var, "Xmax", non_negative=True)
            ymax = self._float(self.ymax_var, "Ymax", non_negative=True)
            xstep = self._float(self.xstep_var, "Xstep", positive=True)
            ystep = self._float(self.ystep_var, "Ystep", positive=True)
        except ValueError as e:
            messagebox.showerror("Invalid grid", str(e), parent=self.root)
            return
        if grid_point_count(xmax, ymax, xstep, ystep) > MAX_POINTS:
            messagebox.showerror("Invalid grid", "That grid would contain far too many points.", parent=self.root)
            return
        points, warnings = build_grid(xmax, ymax, xstep, ystep, self.serp_var.get())
        if warnings:
            messagebox.showwarning("Grid steps don't divide evenly", "\n\n".join(warnings), parent=self.root)

        meta = {"xmax": xmax, "ymax": ymax, "xstep": xstep, "ystep": ystep,
                "serpentine": bool(self.serp_var.get())}
        output_path = CONFIG["calibration"]["point_collector_output_file"]
        if not output_path:
            output_path = os.path.abspath(f"calibration_{datetime.now():%Y%m%d_%H%M%S}.json")
        if os.path.exists(output_path):
            if not messagebox.askyesno("Overwrite existing file?",
                                       f"The file {output_path} already exists and will be overwritten.\n"
                                       "Continue?", parent=self.root):
                return
            try:
                os.remove(output_path)
            except OSError as e:
                messagebox.showerror("Could not remove file", f"Could not remove {output_path}:\n{e}", parent=self.root)
                return
        self.path_var.set(output_path)
        self._install_grid(points, meta, [])
        self._say(f"Generated {len(points)} points.", "ok")

    def _install_grid(self, points, meta, results):
        """Make (points, results) the active session and rebuild the table."""
        self.targets = points
        self.results = results
        self.grid_meta = meta
        self.editing = None
        self.tree.delete(*self.tree.get_children())
        for i, (x, y) in enumerate(points):
            self.tree.insert("", "end", iid=str(i), values=(i + 1, f"{x:.3f}", f"{y:.3f}", "", "", ""))
            self._refresh_row(i)
        self._after_change()

    def load_session(self):
        """Load a previously saved JSON and carry on from the first unassigned point."""
        p = filedialog.askopenfilename(parent=self.root,
                                       filetypes=[("JSON", "*.json"), ("All files", "*.*")])
        if not p:
            return
        try:
            with open(p, encoding="utf-8") as f:
                data = json.load(f)
            g = data["grid"]
            xmax, ymax = float(g["xmax"]), float(g["ymax"])
            xstep, ystep = float(g["xstep"]), float(g["ystep"])
            serp = bool(g.get("serpentine", True))
            if not all(math.isfinite(v) for v in (xmax, ymax, xstep, ystep)):
                raise ValueError("grid values must be finite numbers")
            if xmax < 0 or ymax < 0 or xstep <= 0 or ystep <= 0:
                raise ValueError("invalid grid values in file")
            if grid_point_count(xmax, ymax, xstep, ystep) > MAX_POINTS:
                raise ValueError("the grid in the file is far too large")
            points, _ = build_grid(xmax, ymax, xstep, ystep, serp)
            raw = data["points"]
            if len(raw) > len(points):
                raise ValueError(f"the file has {len(raw)} points but its grid only has {len(points)}")
            results = []
            for i, r in enumerate(raw):
                t1, t2 = float(r["t1"]), float(r["t2"])
                if not (math.isfinite(t1) and math.isfinite(t2)):
                    raise ValueError(f"point {i + 1} has a non-finite angle")
                if abs(float(r["x"]) - points[i][0]) > 1e-6 or abs(float(r["y"]) - points[i][1]) > 1e-6:
                    raise ValueError(f"point {i + 1} in the file ({r['x']}, {r['y']}) does not match the "
                                     f"grid order ({points[i][0]:g}, {points[i][1]:g}). "
                                     "Was the serpentine setting changed?")
                results.append({"x": points[i][0], "y": points[i][1], "t1": t1, "t2": t2})
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            messagebox.showerror("Load failed", f"Could not load {p}:\n{e}", parent=self.root)
            return

        meta = {"xmax": xmax, "ymax": ymax, "xstep": xstep, "ystep": ystep, "serpentine": serp}
        for var, v in ((self.xmax_var, xmax), (self.ymax_var, ymax),
                       (self.xstep_var, xstep), (self.ystep_var, ystep)):
            var.set(f"{v:.10g}")
        self.serp_var.set(serp)
        self.path_var.set(os.path.abspath(p))
        self._install_grid(points, meta, results)
        left = len(points) - len(results)
        self._say(f"Loaded {os.path.basename(p)}: {len(results)} of {len(points)} assigned, {left} left.", "ok")

    def _refresh_row(self, i):
        if not (0 <= i < len(self.targets)):
            return
        x, y = self.targets[i]
        done = len(self.results)
        if i < done:
            r = self.results[i]
            if i == self.editing:
                status, tag = "✎  re-assign now", "editing"
            else:
                status, tag = "✓ assigned", "done"
            vals = (i + 1, f"{x:.3f}", f"{y:.3f}", f"{r['t1']:.3f}", f"{r['t2']:.3f}", status)
        elif i == done:
            vals = (i + 1, f"{x:.3f}", f"{y:.3f}", "", "", "▶  assign now")
            tag = "current"
        else:
            vals = (i + 1, f"{x:.3f}", f"{y:.3f}", "", "", "")
            tag = "pending"
        self.tree.item(str(i), values=vals, tags=(tag,))

    def _after_change(self):
        done = len(self.results)
        rows = {done - 2, done - 1, done, done + 1}
        if self.editing is not None:
            rows.add(self.editing)
        for i in rows:
            self._refresh_row(i)
        if done < len(self.targets):
            # keep the current row roughly centred
            self.tree.see(str(min(done + 3, len(self.targets) - 1)))
            self.tree.see(str(done))
        elif self.targets:
            self.tree.see(str(len(self.targets) - 1))
        self._update_progress()
        self._update_ui_state()

    # -------------------------------------------------------------- assign
    def _assign_enabled(self):
        return (self._jog_enabled() and bool(self.targets) and not self.assign_pending
                and (self.editing is not None or len(self.results) < len(self.targets)))

    def assign(self):
        if not self._assign_enabled():
            return
        self.assign_pending = True
        self._update_ui_state()
        if not self._write(b"?"):
            return
        self.assign_after_id = self.root.after(ASSIGN_TIMEOUT_MS, self._assign_timeout)

    def _assign_timeout(self):
        self.assign_after_id = None
        if self.assign_pending:
            self.assign_pending = False
            self._update_ui_state()
            self._say("No position report received. Nothing was assigned.", "error")

    def _finish_assign(self, state):
        self.assign_pending = False
        if self.assign_after_id:
            self.root.after_cancel(self.assign_after_id)
            self.assign_after_id = None
        if state != "Idle":
            self._update_ui_state()
            self._say(f"Machine is not idle ({state}). Wait for the move to finish, then assign again.", "warn")
            return
        redo = self.editing is not None
        idx = self.editing if redo else len(self.results)
        x, y = self.targets[idx]
        rec = {"x": x, "y": y, "t1": round(self.t1, 4), "t2": round(self.t2, 4)}
        if redo:
            self.results[idx] = rec
            self.editing = None
        else:
            self.results.append(rec)
        self._after_change()
        self._refresh_row(idx)
        saved = self._save()
        left = len(self.targets) - len(self.results)
        msg = (f"Point {idx + 1} {'re-assigned' if redo else 'assigned'}: "
               f"t1 = {self.t1:.3f}, t2 = {self.t2:.3f}.")
        if left == 0 and not redo:
            msg += "  All points collected."
        if saved:
            self._say(msg, "ok")

    def _set_editing(self, idx):
        old, self.editing = self.editing, idx
        self._refresh_row(old if old is not None else -1)
        self._after_change()
        if idx is not None:
            self.tree.see(str(idx))

    def cancel_edit(self):
        if self.editing is None:
            return
        n = self.editing + 1
        self._set_editing(None)
        self._say(f"Re-assign of point {n} cancelled. Back to the next unassigned point.")

    def _on_tree_double(self, event):
        row = self.tree.identify_row(event.y)
        self.root.focus_set()
        if row:
            self.goto_point(int(row))

    def goto_point(self, i):
        """Absolute jog to the stored angles of point i; Assign then re-assigns that point."""
        if not (0 <= i < len(self.targets)):
            return
        if i >= len(self.results):
            self._say(f"Point {i + 1} has no stored angles yet, so there is nowhere to go to.", "warn")
            return
        if not self._jog_enabled():
            self._say("Connect and home the robot before moving to a stored point.", "error")
            return
        try:
            feed = self._float(self.feed_var, "Feed", positive=True)
        except ValueError as e:
            self._say(str(e), "error")
            return
        if self.jog_outstanding >= MAX_JOGS_IN_FLIGHT:
            self._say("Controller is busy, try again in a moment.", "warn")
            return
        r = self.results[i]
        if self._write(f"$J=G21G90X{fmt_num(r['t1'])}Y{fmt_num(r['t2'])}F{fmt_num(feed)}\n".encode("ascii")):
            self.jog_outstanding += 1
            self._set_editing(i)
            self._say(f"Moving to point {i + 1}. Assign re-assigns it; Cancel re-assign leaves it as it was.")

    def undo(self):
        if not self.results:
            return
        if self.editing is not None:
            self._set_editing(None)
        idx = len(self.results) - 1
        self.results.pop()
        self._after_change()
        self._refresh_row(idx)
        self._save()
        self._say(f"Point {idx + 1} un-assigned. Jog to it again and re-assign.", "warn")

    # ---------------------------------------------------------------- save
    def browse_path(self):
        p = filedialog.asksaveasfilename(parent=self.root, defaultextension=".json",
                                         filetypes=[("JSON", "*.json"), ("All files", "*.*")],
                                         initialfile=os.path.basename(self.path_var.get() or "calibration.json"))
        if p:
            self.path_var.set(p)
            if self.results:
                self._save()

    def _save(self):
        path = self.path_var.get().strip()
        if not path:
            messagebox.showerror("Save failed", "No output file selected.", parent=self.root)
            return False
        data = {
            "created": datetime.now().isoformat(timespec="seconds"),
            "grid": self.grid_meta,
            "total_points": len(self.targets),
            "points": self.results,
        }
        try:
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
            os.replace(tmp, path)
            return True
        except OSError as e:
            messagebox.showerror("Save failed", f"Could not write {path}:\n{e}", parent=self.root)
            return False

    # ------------------------------------------------------------ UI updates
    def _update_conn_labels(self):
        colors = {"disconnected": GREY, "connecting": ORANGE, "connected": GREEN}
        if self.conn == "connected":
            txt = f"●  Connected  ({self.port_var.get().split(' - ')[0]} @ {self.baud_var.get()})"
        elif self.conn == "connecting":
            txt = "●  Connecting…"
        else:
            txt = "●  Disconnected"
        self.conn_var.set(txt)
        self.conn_label.configure(foreground=colors[self.conn])
        self.connect_btn.configure(text="Disconnect" if self.conn != "disconnected" else "Connect")

        if self.homing:
            self.home_var.set("●  Homing…")
            self.home_label.configure(foreground=BLUE)
        elif self.homed:
            self.home_var.set("●  Homed")
            self.home_label.configure(foreground=GREEN)
        else:
            self.home_var.set("●  Not homed")
            self.home_label.configure(foreground=ORANGE if self.conn == "connected" else GREY)

    def _update_readout(self):
        self.t1_var.set("—" if self.t1 is None else f"{self.t1:8.3f}°")
        self.t2_var.set("—" if self.t2 is None else f"{self.t2:8.3f}°")
        st = self.mstate or "—"
        self.mstate_var.set(st)
        color = {"Idle": GREEN, "Jog": BLUE, "Run": BLUE, "Home": ORANGE, "Alarm": RED,
                 "Hold": ORANGE}.get(st, MUTED)
        self.mstate_label.configure(foreground=color)

    def _update_progress(self):
        n, done = len(self.targets), len(self.results)
        if self.editing is not None and n:
            x, y = self.targets[self.editing]
            self.next_var.set(f"Re-assigning:  X = {x:.3f}    Y = {y:.3f}")
            self.counter_var.set(f"Point {self.editing + 1} of {n}  ·  {n - done} left to collect")
            self.progress.configure(value=done / n * 100)
        elif n == 0:
            self.next_var.set("No points yet")
            self.counter_var.set("Generate a grid to begin.")
            self.progress.configure(value=0)
        elif done >= n:
            self.next_var.set("All points collected  ✓")
            self.counter_var.set(f"{n} of {n} assigned  ·  0 left")
            self.progress.configure(value=100)
        else:
            x, y = self.targets[done]
            self.next_var.set(f"Next:  X = {x:.3f}    Y = {y:.3f}")
            self.counter_var.set(f"Point {done + 1} of {n}  ·  {n - done} left")
            self.progress.configure(value=done / n * 100)

    def _update_ui_state(self):
        jog_ok = self._jog_enabled()
        for b in self.pad_buttons.values():
            b.state(["!disabled"] if jog_ok else ["disabled"])
        for b in self.pen_buttons.values():
            b.state(["!disabled"] if jog_ok else ["disabled"])
        self.stop_btn.state(["!disabled"] if self.conn == "connected" else ["disabled"])
        self.assign_btn.state(["!disabled"] if self._assign_enabled() else ["disabled"])
        self.assign_btn.configure(text=f"Re-assign point {self.editing + 1}" if self.editing is not None
                                  else "Assign point")
        self.cancel_btn.state(["!disabled"] if self.editing is not None else ["disabled"])
        self.undo_btn.state(["!disabled"] if self.results else ["disabled"])
        self.home_btn.state(["!disabled"] if (self.conn == "connected" and not self.homing) else ["disabled"])
        self.connect_btn.state(["!disabled"] if True else [])

        if self.conn != "connected":
            hint = "Connect to the controller to begin."
        elif self.homing:
            hint = "Homing in progress…"
        elif not self.homed:
            hint = "Home the robot first: jogging and assigning are locked until homing succeeds."
        elif not self.targets:
            hint = "Generate a target grid to start collecting."
        elif self.editing is not None:
            hint = "Re-assigning: fine-tune the position, then press Re-assign (or Cancel re-assign)."
        elif len(self.results) >= len(self.targets):
            hint = "Done. The JSON file contains every point. Double-click a row to revisit it."
        else:
            hint = "Jog onto the highlighted target, then press Assign."
        self.hint_var.set(hint)

    # ----------------------------------------------------------------- exit
    def _on_close(self):
        self._disconnect("Closed.")
        self.root.destroy()


def main():
    try:  # crisp text on Windows high-DPI displays
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    root = tk.Tk()
    CalibrationApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
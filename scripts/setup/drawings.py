"""Top view of the five bar: X motor at the origin, Y motor to the right, arms above.
A positive angle is counter-clockwise, measured from the X-to-Y motor line."""

import math
import tkinter as tk

X_COLOR, Y_COLOR = "#2563eb", "#c2410c"
INK, MUTED, GOOD, BAD = "#111827", "#9ca3af", "#15803d", "#b91c1c"
COLORS = (X_COLOR, Y_COLOR)
NAMES = ("X", "Y")


def polar(origin, radius, degrees):
    a = math.radians(degrees)
    return origin[0] + radius * math.cos(a), origin[1] + radius * math.sin(a)


def pen_point(robot, angles):
    """Pen position (upper solution) for two motor angles, or None if the linkage cannot close."""
    d, main, fore = robot["motor_spacing"], robot["main_arm"], robot["forearm"]
    e1 = polar((0, 0), main, angles[0])
    e2 = polar((d, 0), main, angles[1])
    dx, dy = e2[0] - e1[0], e2[1] - e1[1]
    gap = math.hypot(dx, dy)
    if gap == 0 or gap > 2 * fore:
        return None
    h = math.sqrt(fore ** 2 - (gap / 2) ** 2)
    mx, my = (e1[0] + e2[0]) / 2, (e1[1] + e2[1]) / 2
    options = [(mx - s * h * dy / gap, my + s * h * dx / gap) for s in (1, -1)]
    return max(options, key=lambda p: p[1])


class RobotCanvas(tk.Canvas):
    def __init__(self, parent, robot, width=520, height=430):
        super().__init__(parent, width=width, height=height, bg="white",
                         highlightthickness=1, highlightbackground="#d9dce1")
        self.robot = robot
        self.view = (-250, 330, -90, 300)          # xmin, xmax, ymin, ymax in mm

    def fit_arms(self):
        d, reach = self.robot["motor_spacing"], self.robot["main_arm"]
        total = reach + self.robot["forearm"]
        self.view = (-reach - 35, d + reach + 35, -reach - 25, total + 15)

    def to_px(self, point):
        xmin, xmax, ymin, ymax = self.view
        w, h = int(self["width"]), int(self["height"])
        scale = min(w / (xmax - xmin), h / (ymax - ymin))
        ox = (w - scale * (xmax - xmin)) / 2
        oy = (h - scale * (ymax - ymin)) / 2
        return ox + (point[0] - xmin) * scale, h - oy - (point[1] - ymin) * scale

    def line(self, a, b, **kw):
        self.create_line(*self.to_px(a), *self.to_px(b), **kw)

    def dot(self, p, r=6, **kw):
        x, y = self.to_px(p)
        self.create_oval(x - r, y - r, x + r, y + r, **kw)

    def text(self, p, text, dx=0, dy=0, **kw):
        x, y = self.to_px(p)
        kw.setdefault("font", ("TkDefaultFont", 9))
        self.create_text(x + dx, y + dy, text=text, **kw)

    def arc_arrow(self, center, radius, start, end, color, label="", width=3, dash=None):
        steps = max(2, int(abs(end - start) / 4))
        points = []
        for i in range(steps + 1):
            points += self.to_px(polar(center, radius, start + (end - start) * i / steps))
        self.create_line(*points, fill=color, width=width, arrow="last", arrowshape=(11, 13, 5), dash=dash)
        if label:
            self.text(polar(center, radius + 17, end), label, fill=color, font=("TkDefaultFont", 10, "bold"))

    def base(self):
        d = self.robot["motor_spacing"]
        xmin, xmax = self.view[0], self.view[1]
        self.line((xmin + 10, 0), (xmax - 10, 0), fill="#e5e7eb", dash=(4, 4))
        for i, m in enumerate(((0, 0), (d, 0))):
            self.dot(m, 11, fill=COLORS[i], outline="")
            self.text(m, f"{NAMES[i]} motor", dy=24, fill=COLORS[i], font=("TkDefaultFont", 10, "bold"))

    def arms(self, angles, forearms=True, faded=False, highlight=None):
        d, main = self.robot["motor_spacing"], self.robot["main_arm"]
        motors = ((0, 0), (d, 0))
        elbows = [polar(motors[i], main, angles[i]) for i in range(2)]
        pen = pen_point(self.robot, angles) if forearms else None
        for i in range(2):
            color = MUTED if faded else COLORS[i]
            width = 8 if highlight == i else 5
            self.line(motors[i], elbows[i], fill=color, width=width, capstyle="round", dash=(6, 4) if faded else None)
            if pen:
                self.line(elbows[i], pen, fill=MUTED if faded else "#6b7280", width=3)
            self.dot(elbows[i], 5, fill="white", outline=color, width=2)
        if pen:
            self.dot(pen, 5, fill=INK, outline="")
            if not faded:
                self.text(pen, "pen", dy=-14)


class SwitchLamp(tk.Canvas):
    def __init__(self, parent, name, color):
        super().__init__(parent, width=150, height=58, highlightthickness=0, bg="white")
        self.name, self.color = name, color
        self.set(False)

    def set(self, pressed):
        self.delete("all")
        self.create_oval(8, 9, 48, 49, fill=GOOD if pressed else "#e5e7eb", outline=self.color, width=3)
        self.create_text(60, 20, anchor="w", text=f"{self.name} switch", fill=self.color,
                         font=("TkDefaultFont", 10, "bold"))
        self.create_text(60, 39, anchor="w", text="PRESSED" if pressed else "not pressed", fill=INK)


def draw_pen(canvas, up_s, down_s, current_s):
    """Side view of the pen: height follows the current servo value between the two saved ones."""
    canvas.delete("all")
    canvas.create_rectangle(20, 210, 300, 222, fill="#f3f4f6", outline=MUTED)
    canvas.create_text(160, 236, text="paper")
    fraction = 0.5
    if current_s is not None and up_s != down_s:
        fraction = min(1.3, max(-0.3, (current_s - down_s) / (up_s - down_s)))
    tip = 208 - 70 * max(0, fraction)
    canvas.create_rectangle(145, tip - 130, 175, tip - 22, fill=X_COLOR, outline="")
    canvas.create_polygon(145, tip - 22, 175, tip - 22, 160, tip, fill=INK)
    for value, label, y in ((up_s, "pen up", 138), (down_s, "pen down", 208)):
        canvas.create_line(190, y, 250, y, fill=MUTED, dash=(4, 3))
        canvas.create_text(254, y, anchor="w", text=f"{label}\nS{value}")


def draw_protractor(canvas, commanded):
    """What a test move should look like on the real arm."""
    canvas.delete("all")
    cx, cy, r = 165, 150, 110
    for a in range(0, 361, 15):
        inner = r - (10 if a % 90 == 0 else 5)
        canvas.create_line(*[v for p in (polar((0, 0), inner, a), polar((0, 0), r, a))
                             for v in (cx + p[0], cy - p[1])], fill=MUTED)
    for a, color, label, dash in ((0, MUTED, "start", (6, 4)), (commanded, X_COLOR, "should end here", None)):
        x, y = polar((0, 0), r - 14, a)
        canvas.create_line(cx, cy, cx + x, cy - y, fill=color, width=5, dash=dash)
        tx, ty = polar((0, 0), r + 20, a)
        canvas.create_text(cx + tx * 1.1, cy - ty, text=label, fill=color)
    canvas.create_oval(cx - 9, cy - 9, cx + 9, cy + 9, fill=INK)
    canvas.create_text(cx, 292, text=f"Commanded: {commanded:+g} degrees  (+ is counter-clockwise)")

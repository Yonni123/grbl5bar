import argparse
import json
import re
import sys
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np

PROJECT_ROOT = Path(__file__).parent.parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from scripts.config.config import CONFIG
from scripts.kinematics.fivebar import FIVEBAR_ROBOT


DEFAULT_INPUT = CONFIG["calibration"]["point_collector_output_file"]
OUTPUT_FILE_PATH = CONFIG["calibration"]["correction_term_output_file"]
OUTPUT_FILE = Path(OUTPUT_FILE_PATH).resolve()

MAX_DEGREE = CONFIG["c_fitting"]["max_degree"]  # automatic selection never goes above this
CV_FOLDS = CONFIG["c_fitting"]["cross_validation_folds"]  # number of folds for cross-validation
OUTLIER_SIGMA = CONFIG["c_fitting"]["outlier_threshold"]  # points further than this many sigma are dropped
MAX_OUTLIER_FRACTION = CONFIG["c_fitting"]["max_outlier_fraction"]  # more outliers than this -> stop, something is wrong
AUTO_TOLERANCE = CONFIG["c_fitting"]["auto_degree_tolerance"]


# ---------------------------------------------------------
# Arguments:  [calibration_data.json] [degree]
# ---------------------------------------------------------

parser = argparse.ArgumentParser(description="Fit the correction term C1(x, y), C2(x, y).")
parser.add_argument("data", nargs="?", type=Path, default=DEFAULT_INPUT,
                    help="calibration data JSON (default: %(default)s)")
parser.add_argument("degree", nargs="?", type=int, default=-1,
                    help=f"polynomial degree for both motors (0-{MAX_DEGREE}); "
                         "omit or -1 for automatic")
args = parser.parse_args()
if not -1 <= args.degree <= MAX_DEGREE:
    parser.error(f"degree must be -1 (automatic) or 0-{MAX_DEGREE}")


# ---------------------------------------------------------
# Correction term per point: C = actual angle - IK angle
# ---------------------------------------------------------

def wrap_deg(a):
    return (a + 180.0) % 360.0 - 180.0


# Make sure the file exists, otherwise prompt the user to run the point_collector.py script first.
if not args.data.exists() or not args.data.is_file() or args.data.stat().st_size < 10:
    sys.exit(f"ERROR: Not enough calibration points or file does not exist at {args.data}.\n"
             f"Run point_collector.py first to collect calibration data.\n"
             f"It saves the file to the path specified in config.json, which this scripts reads.\n"
             f"You can also specify a different input file with the first argument, e.g.:\n"
             f"python fit_c.py ../data/my_calibration_data.json")
with open(args.data, encoding="utf-8") as f:
    json_data = json.load(f)
    points = json_data["points"]
    count = json_data.get("total_points")
    if len(points) != count:
        sys.exit(f"WARNING: {count} points were collected, but only {len(points)} are in the file. "
              f"Maybe point collection was interrupted, load it in point_collector.py and resume collection to get the rest.")

rows = []
for p in points:
    ik1, ik2 = FIVEBAR_ROBOT.ik(p["x"], p["y"])
    rows.append((p["x"], p["y"], wrap_deg(p["t1"] - ik1), wrap_deg(p["t2"] - ik2)))
x, y, c1_raw, c2_raw = np.array(rows).T


def split_offset(c_raw):
    """Constant homing offset (circular median) and what is left after removing it."""
    ref = np.degrees(np.arctan2(np.mean(np.sin(np.radians(c_raw))),
                                np.mean(np.cos(np.radians(c_raw)))))
    d = wrap_deg(c_raw - ref)
    med = np.median(d)
    return ref + med, d - med


offset1, c1 = split_offset(c1_raw)
offset2, c2 = split_offset(c2_raw)


# ---------------------------------------------------------
# Polynomial in (x, y), both scaled to [-1, 1]
# ---------------------------------------------------------

CX, HX = (x.min() + x.max()) / 2, (x.max() - x.min()) / 2 or 1.0
CY, HY = (y.min() + y.max()) / 2, (y.max() - y.min()) / 2 or 1.0


def terms(deg):
    return [(i, j) for i in range(deg + 1) for j in range(deg + 1 - i)]


def features(xs, ys, deg):
    xn, yn = (xs - CX) / HX, (ys - CY) / HY
    return np.column_stack([xn**i * yn**j for i, j in terms(deg)])


# ---------------------------------------------------------
# Outliers: fit a smooth surface, drop points far from it.
# A point is dropped if it is bad for either motor.
# ---------------------------------------------------------

n_all = len(x)
keep = np.ones(n_all, bool)
A3 = features(x, y, 3)
for _ in range(5):
    bad = np.zeros(n_all, bool)
    for c in (c1, c2):
        coef, *_ = np.linalg.lstsq(A3[keep], c[keep], rcond=None)
        r = c - A3 @ coef
        mid = np.median(r[keep])
        sigma = 1.4826 * np.median(np.abs(r[keep] - mid)) or 1e-9
        bad |= np.abs(r - mid) > OUTLIER_SIGMA * sigma
    if (~bad == keep).all():
        break
    keep = ~bad

n_out = int((~keep).sum())
if n_out > MAX_OUTLIER_FRACTION * n_all:
    sys.exit(f"ERROR: {n_out} of {n_all} points ({n_out / n_all:.0%}) are outliers, "
             f"more than {MAX_OUTLIER_FRACTION:.0%}. Something is wrong with the "
             "calibration data or the robot. Nothing was plotted or saved.")
print(f"Dropped {n_out} of {n_all} points as outliers")

x_o, y_o, c1_o, c2_o = x[~keep], y[~keep], c1[~keep], c2[~keep]
x, y, c1, c2 = x[keep], y[keep], c1[keep], c2[keep]
n = len(x)


# ---------------------------------------------------------
# Degree selection (cross-validated error)
# ---------------------------------------------------------

order = np.random.default_rng(0).permutation(n)


def cv_rmse(A, c):
    if A.shape[1] > n * (CV_FOLDS - 1) / CV_FOLDS:
        return np.nan
    errs = []
    for k in range(CV_FOLDS):
        test = order[k::CV_FOLDS]
        train = np.setdiff1d(order, test)
        coef, *_ = np.linalg.lstsq(A[train], c[train], rcond=None)
        errs.append(A[test] @ coef - c[test])
    return float(np.sqrt(np.mean(np.concatenate(errs) ** 2)))


degrees = np.arange(MAX_DEGREE + 1)
cv = {k: np.array([cv_rmse(features(x, y, d), c) for d in degrees])
      for k, c in ((1, c1), (2, c2))}


def auto_degree(e):
    return int(next(d for d, v in zip(degrees, e) if v <= np.nanmin(e) * (1 + AUTO_TOLERANCE)))


manual = args.degree >= 0
deg = {k: args.degree if manual else auto_degree(cv[k]) for k in (1, 2)}
print(f"Degree used: C1 = {deg[1]}, C2 = {deg[2]} ({'manual' if manual else 'automatic'})")


# ---------------------------------------------------------
# Fit and save
# ---------------------------------------------------------

fit, output = {}, {
    "description": "Add C to the IK angle (degrees): theta = IK(x, y) + C(x, y). "
                   "C = sum(coefficients[k] * xn**i * yn**j for (i, j) = terms[k]), "
                   "xn = (x - x_center) / x_scale, yn = (y - y_center) / y_scale. "
                   "The constant homing offset is included in terms[0] = [0, 0]."
}
for k, c, offset in ((1, c1, offset1), (2, c2, offset2)):
    A = features(x, y, deg[k])
    coef, *_ = np.linalg.lstsq(A, c, rcond=None)
    fit[k] = A @ coef                       # surface without the constant offset
    coef[0] += offset                       # put the homing offset back
    output[f"C{k}"] = {
        "degree": deg[k],
        "x_center": float(CX), "x_scale": float(HX),
        "y_center": float(CY), "y_scale": float(HY),
        "terms": [list(t) for t in terms(deg[k])],
        "coefficients": [float(v) for v in coef],
    }

text = re.sub(r"\[\s*(\d+),\s*(\d+)\s*\]", r"[\1, \2]", json.dumps(output, indent=4))
OUTPUT_FILE.write_text(text, encoding="utf-8")
print(f"Saved {OUTPUT_FILE}")


# ---------------------------------------------------------
# Plot 1: degree selection
# ---------------------------------------------------------

fig1, axes = plt.subplots(1, 2, figsize=(12, 4.5))
for ax, k in zip(axes, (1, 2)):
    ax.plot(degrees, cv[k], "o-")
    ax.axvline(deg[k], color="gray", linestyle=":", label=f"degree used = {deg[k]}")
    ax.set_title(f"Motor {k}")
    ax.set_xlabel("Polynomial degree  (0 = constant offset only)")
    ax.set_ylabel("Cross-validated RMS error (deg)")
    ax.set_xticks(degrees)
    ax.grid(True, alpha=0.3)
    ax.legend()
fig1.tight_layout()


# ---------------------------------------------------------
# Plot 2: fitted surface (constant removed) vs. measured residuals
# ---------------------------------------------------------

fig2 = plt.figure(figsize=(13, 5.5))
for col, (k, c, c_o) in enumerate(((1, c1, c1_o), (2, c2, c2_o))):
    ax = fig2.add_subplot(1, 2, col + 1, projection="3d")
    ax.plot_trisurf(x, y, fit[k], cmap="coolwarm", alpha=0.65, linewidth=0)
    ax.scatter(x, y, c, color="k", s=6, label="measured")
    if n_out:
        ax.scatter(x_o, y_o, c_o, color="red", s=40, depthshade=False, label="outliers")
    ax.set_xlabel("X (mm)")
    ax.set_ylabel("Y (mm)")
    ax.set_zlabel("deg")
    ax.set_title(f"Motor {k}: C{k}(x, y) without constant offset")
    ax.legend()
fig2.tight_layout()

plt.show()
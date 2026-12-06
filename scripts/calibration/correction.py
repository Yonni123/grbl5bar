"""Polynomial corrections for the IK angles.

Usage:
    from correction import t1_correction, t2_correction

    theta1 = ik_theta1(x, y) + t1_correction(x, y)
    theta2 = ik_theta2(x, y) + t2_correction(x, y)

Corrections are in degrees. The constant homing offset is already
included in the (0, 0) term of each polynomial.

The JSON file is loaded at import time. By default it is expected to be
defined inside "config.json"; override with the IK_CORRECTION_JSON
environment variable or call load_corrections(path) to reload.

Each polynomial is compiled once into a plain Python function in nested
Horner form with the coefficients inlined as constants, so a call costs only
a few dozen arithmetic operations. The functions also accept NumPy arrays for
x and y, which corrects a whole path in one call.
"""

import json
import os
from pathlib import Path
import sys
PROJECT_ROOT = Path(__file__).parent.parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
from scripts.config.config import CONFIG

__all__ = ["t1_correction", "t2_correction", "load_corrections"]

_DEFAULT_PATH = CONFIG["calibration"]["correction_term_output_file"]


def _horner(powers):
    """Nested Horner expression for {power: expression-string}."""
    top = max(powers)
    expr = powers[top]
    for p in range(top - 1, -1, -1):
        expr = f"({expr})*{{v}}+{powers.get(p, '0.0')}"
    return expr


def _compile(model, name):
    """Build f(x, y) for one model dict; the source only contains float/int literals."""
    terms, coefs = model["terms"], model["coefficients"]
    if len(terms) != len(coefs):
        raise ValueError(f"{name}: {len(terms)} terms but {len(coefs)} coefficients")

    rows = {}  # rows[i][j] = coefficient of xn**i * yn**j
    for (i, j), c in zip(terms, coefs):
        rows.setdefault(int(i), {})[int(j)] = repr(float(c))

    in_y = {i: _horner(r).replace("{v}", "yn") for i, r in rows.items()}
    body = _horner({i: e for i, e in in_y.items()}).replace("{v}", "xn")

    source = (
        "def f(x, y):\n"
        f"    xn = (x - {float(model['x_center'])!r}) / {float(model['x_scale'])!r}\n"
        f"    yn = (y - {float(model['y_center'])!r}) / {float(model['y_scale'])!r}\n"
        f"    return {body}\n"
    )
    namespace = {}
    exec(source, namespace)
    return namespace["f"]


def load_corrections(path=None):
    """(Re)load the correction models from a JSON file."""
    global _f1, _f2
    path = Path(path or os.environ.get("IK_CORRECTION_JSON") or _DEFAULT_PATH)
    if not path.is_file():
        raise FileNotFoundError(f"correction file not found: {path}")
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    _f1 = _compile(data["C1"], "C1")
    _f2 = _compile(data["C2"], "C2")


def t1_correction(x, y):
    """Degrees to add to the IK theta1 at position (x, y)."""
    return _f1(x, y)


def t2_correction(x, y):
    """Degrees to add to the IK theta2 at position (x, y)."""
    return _f2(x, y)


load_corrections()


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("usage: python ik_correction.py X Y")
    px, py = float(sys.argv[1]), float(sys.argv[2])
    print(f"t1 correction: {t1_correction(px, py):.6f} deg")
    print(f"t2 correction: {t2_correction(px, py):.6f} deg")
    
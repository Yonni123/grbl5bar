import math
from dataclasses import dataclass

import matplotlib.pyplot as plt
import numpy as np


import sys
from pathlib import Path
PROJECT_ROOT = Path(__file__).parent.parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from scripts.config.config import CONFIG
from matplotlib.patches import Arc


# ===========================================================
# Coordinate transformations
# ===========================================================

def to_kinematics_coordinates(x, y):
    """
    Convert workspace coordinates to kinematics coordinates.
    """
    transform = CONFIG["kinematics"]["coordinate_transform"]
    zero_offset = transform["zero_offset"]

    xflip = -1 if transform["flipX"] else 1
    yflip = -1 if transform["flipY"] else 1

    x_k = x * xflip + zero_offset["x"]
    y_k = y * yflip + zero_offset["y"]

    return x_k, y_k

def to_workspace_coordinates(x_k, y_k):
    """
    Convert kinematics coordinates to workspace coordinates.
    """
    transform = CONFIG["kinematics"]["coordinate_transform"]
    zero_offset = transform["zero_offset"]

    xflip = -1 if transform["flipX"] else 1
    yflip = -1 if transform["flipY"] else 1

    x = (x_k - zero_offset["x"]) * xflip
    y = (y_k - zero_offset["y"]) * yflip

    return x, y


# ============================================================
# Robot geometry
# ============================================================

@dataclass
class FiveBar:
    motor_spacing: float
    main_arm: float
    forearm: float

    def fk(self, theta1: float, theta2: float):
        """
        Convert motor angles -> Cartesian position.

        Input:
            theta1, theta2 : motor angles in degrees

        Returns:
            x, y : Cartesian position
        """
        theta1_r = math.radians(theta1)
        theta2_r = math.radians(theta2)

        # This assumes that the left motor is at (0,0) and the right motor is at (d,0)
        d = self.motor_spacing

        # 1. Calculate elbow positions
        xl = self.main_arm * math.cos(theta1_r)      # Left elbow
        yl = self.main_arm * math.sin(theta1_r)
        x2 = d + self.main_arm * math.cos(theta2_r)  # Right elbow
        y2 = self.main_arm * math.sin(theta2_r)

        # 2. Straight-line distance between the two elbows
        dx = x2 - xl
        dy = y2 - yl
        line = math.sqrt(dx**2 + dy**2)
        if line > 2 * self.forearm:    # The other configuration is physically impossible
            raise ValueError("Target position is unreachable.")

        # 2.1 Both main arms must point "away" from each other.
        # So we analyze the direction between M1-E1 and M2-E2.
        left_direction  = (xl, yl)
        right_direction = (x2 - d, y2)
        # TODO: Make sure the angles are valid.

        # 3. Circle-Circle Intersection Geometry
        # If we draw two circles with the raduis 'forearm' around the elbows,
        # They will intersect at two points, those are the pen positions.
        # My robot is constraint in "elbows out" configuration, so one will be eliminated.
        # ||left_elbow - P|| = ||right_elbow - P|| = forearm

        # 3.1 Solve for M (point between the two elbows)
        mx = (xl + x2) / 2
        my = (yl + y2) / 2

        # 3.2 Calculate the distance from M to pen position using pythagorean theorem
        h = math.sqrt(self.forearm**2 - (line / 2)**2)

        # Either give X -h and Y +h or vise versa.
        # My robot is locked into the "elbows out" configuration
        # So I will always give the sign that results in bigger py
        py1 = my + h * (x2 - xl) / line
        py2 = my - h * (x2 - xl) / line
        if py1 > py2:   # We are applying the zero offset to the final result
            px1 = mx - h * (y2 - yl) / line
            return to_workspace_coordinates(px1, py1)
        else:
            px2 = mx + h * (y2 - yl) / line
            return to_workspace_coordinates(px2, py2)

    def _solve_single_ik_arm(self, x: float, y: float, motor_x: float):
        """
        Solve for the motor angle given a pen position and motor position.

        Input:
            x, y : Cartesian position of the pen
            motor_x : x position of the motor

        Returns:
            alpha : The absolute baseline angle (in radians) from the motor base 
                    directly to the target pen position.
            beta  : The interior swing angle (in radians) between the main arm 
                    and the baseline. Combined with alpha (alpha +/- beta), 
                    this determines the final elbow-in or elbow-out configuration.
        """

        # 1. calculate alpha, simple atan2 from motor to pen position
        alpha = math.atan2(y, x - motor_x)

        # 2. calculate the length of the line from the motor to the pen position
        line = math.sqrt((x - motor_x)**2 + y**2)

        # 3. Guard checks: Target must be within the maximum physical extension 
        # and outside the minimum physical folding limit.
        max_reach = self.main_arm + self.forearm
        min_reach = abs(self.main_arm - self.forearm)
        
        if line > max_reach or line < min_reach:
            raise ValueError("Target position is physically unreachable.")

        # 4. calculate beta using the law of cosines
        # Here, we have:
        # - side a = main_arm
        # - side b = line
        # - side c = forearm (opposite to angle beta)
        # We want to find angle beta (between main_arm and line)
        cos_beta = (self.main_arm**2 + line**2 - self.forearm**2) / (2 * self.main_arm * line)
        
        # Clamp to avoid floating point precision errors crashing math.acos
        cos_beta = max(-1.0, min(1.0, cos_beta))
        
        beta = math.acos(cos_beta)

        return alpha, beta

    def ik(self, x: float, y: float):
        """
        Convert Cartesian position -> motor angles.

        Input:
            x, y : Cartesian position

        Returns:
            theta1, theta2 : motor angles in degrees
        """
        # 0. Apply zero offset to the target position and flip axes
        x, y = to_kinematics_coordinates(x, y)

        # 1. Solve the geometry (alpha and beta) for both arms independently
        alpha_L, beta_L = self._solve_single_ik_arm(x, y, 0.0)
        alpha_R, beta_R = self._solve_single_ik_arm(x, y, self.motor_spacing)

        # 2. Combine alpha and beta to enforce an "Elbow-Out" configuration
        # Left elbow bends out to the left (+ beta)
        theta1_rad = alpha_L + beta_L
        
        # Right elbow bends out to the right (- beta)
        theta2_rad = alpha_R - beta_R

        # 3. Convert the resulting radians into degrees
        theta1 = math.degrees(theta1_rad)
        theta2 = math.degrees(theta2_rad)

        return theta1, theta2

    def draw_robot(self, val1, val2, mode="ik"):
        """
        Draw the robot using the logical Cartesian coordinate system.

        Coordinates are transformed to physical coordinates for the purpose of drawing.
        The transformation is based on the configuration in CONFIG["kinematics"]["coordinate_transform"].

        mode="ik":
            val1, val2 = logical Cartesian X, Y

        mode="fk":
            val1, val2 = motor angles theta1, theta2
        """

        # ---------------------------------------------------------
        # Determine pen position and motor angles
        # ---------------------------------------------------------

        if mode.lower() == "fk":
            theta1, theta2 = val1, val2

            # FK already returns LOGICAL coordinates
            pen_x, pen_y = self.fk(theta1, theta2)

        elif mode.lower() == "ik":
            # Input is already in LOGICAL coordinates
            pen_x, pen_y = val1, val2

            # IK also expects LOGICAL coordinates
            theta1, theta2 = self.ik(pen_x, pen_y)

        else:
            raise ValueError("mode must be either 'ik' or 'fk'")

        # ---------------------------------------------------------
        # Convert logical pen position to physical coordinates
        # for calculating the actual robot geometry
        # ---------------------------------------------------------

        physical_pen_x, physical_pen_y = to_kinematics_coordinates(pen_x, pen_y)

        # ---------------------------------------------------------
        # Physical motor positions
        # ---------------------------------------------------------

        left_motor_physical = (0.0, 0.0)
        right_motor_physical = (self.motor_spacing, 0.0)

        # ---------------------------------------------------------
        # Calculate elbow positions in PHYSICAL coordinates
        # ---------------------------------------------------------

        theta1_rad = np.radians(theta1)
        theta2_rad = np.radians(theta2)

        left_elbow_physical = (
            self.main_arm * np.cos(theta1_rad),
            self.main_arm * np.sin(theta1_rad)
        )

        right_elbow_physical = (
            self.motor_spacing + self.main_arm * np.cos(theta2_rad),
            self.main_arm * np.sin(theta2_rad)
        )

        pen_physical = (
            physical_pen_x,
            physical_pen_y
        )

        # ---------------------------------------------------------
        # Convert all physical points to LOGICAL/PLOT coordinates
        #
        # This makes the plot origin coincide with the physical
        # workspace origin.
        # ---------------------------------------------------------

        def to_plot(point):
            x, y = point

            transform = CONFIG["kinematics"]["coordinate_transform"]
            offset = transform["zero_offset"]

            sx = -1 if transform["flipX"] else 1
            sy = -1 if transform["flipY"] else 1

            return (
                (x - offset["x"]) * sx,
                (y - offset["y"]) * sy
            )

        left_motor = to_plot(left_motor_physical)
        right_motor = to_plot(right_motor_physical)
        left_elbow = to_plot(left_elbow_physical)
        right_elbow = to_plot(right_elbow_physical)
        pen = to_plot(pen_physical)

        # ---------------------------------------------------------
        # Plot
        # ---------------------------------------------------------

        fig, ax = plt.subplots()

        # Left motor -> left elbow
        ax.plot(
            [left_motor[0], left_elbow[0]],
            [left_motor[1], left_elbow[1]],
            'o-',
            linewidth=3,
            markersize=8,
            color="tab:blue"
        )

        # Left elbow -> pen
        ax.plot(
            [left_elbow[0], pen[0]],
            [left_elbow[1], pen[1]],
            'o-',
            linewidth=3,
            markersize=8,
            color="tab:orange"
        )

        # Right motor -> right elbow
        ax.plot(
            [right_motor[0], right_elbow[0]],
            [right_motor[1], right_elbow[1]],
            'o-',
            linewidth=3,
            markersize=8,
            color="tab:blue"
        )

        # Right elbow -> pen
        ax.plot(
            [right_elbow[0], pen[0]],
            [right_elbow[1], pen[1]],
            'o-',
            linewidth=3,
            markersize=8,
            color="tab:orange"
        )

        # ---------------------------------------------------------
        # Motor angle arcs
        # ---------------------------------------------------------
        transform = CONFIG["kinematics"]["coordinate_transform"]
        sx = -1 if transform["flipX"] else 1

        def draw_angle(motor, elbow, theta_deg, color):
            radius = 0.3 * self.main_arm

            # Reference direction (physical +X) as it appears in the plot
            ref_deg = 0.0 if sx > 0 else 180.0

            # Arm direction as it appears in the plot
            arm_deg = np.degrees(np.arctan2(elbow[1] - motor[1],
                                            elbow[0] - motor[0]))

            # Shortest signed sweep from reference to arm
            sweep = (arm_deg - ref_deg + 180.0) % 360.0 - 180.0

            # Arc always draws counter-clockwise from start to end
            start, end = (ref_deg, ref_deg + sweep) if sweep >= 0 \
                         else (ref_deg + sweep, ref_deg)

            # Dashed reference line
            ref_rad = np.radians(ref_deg)
            ax.plot(
                [motor[0], motor[0] + 1.3 * radius * np.cos(ref_rad)],
                [motor[1], motor[1] + 1.3 * radius * np.sin(ref_rad)],
                '--', linewidth=1, color=color, alpha=0.6
            )

            # Angle arc
            ax.add_patch(Arc(
                motor, 2 * radius, 2 * radius,
                theta1=start, theta2=end,
                color=color, linewidth=2
            ))

            # Label just outside the arc, at its midpoint
            mid = np.radians(ref_deg + sweep / 2.0)
            ax.text(
                motor[0] + 1.35 * radius * np.cos(mid),
                motor[1] + 1.35 * radius * np.sin(mid),
                f"{theta_deg:.2f}°",
                color=color, fontsize=10,
                ha="center", va="center"
            )

        draw_angle(left_motor, left_elbow, theta1, "tab:blue")
        draw_angle(right_motor, right_elbow, theta2, "tab:blue")

        # ---------------------------------------------------------
        # Workspace
        # ---------------------------------------------------------

        ax.set_aspect("equal", adjustable="box")

        ax.set_xlabel("X (mm)")
        ax.set_ylabel("Y (mm)")

        ax.set_title(
            f"Five-Bar Robot ({mode.upper()})\n"
            f"Pen = ({pen_x:.2f}, {pen_y:.2f}) mm"
        )

        ax.grid(True)

        plt.show()


ROBOT_CONFIG = CONFIG["robot"]
FIVEBAR_ROBOT = FiveBar(
    motor_spacing=ROBOT_CONFIG["motor_spacing"],
    main_arm=ROBOT_CONFIG["main_arm"],
    forearm=ROBOT_CONFIG["forearm"]
)

if __name__ == "__main__":
    # Inverse Kinematics (IK)
    x = 0       # Top-left corner of A5 paper in Cartesian space
    y = 148     # At least, in my robot :) otherwise depends on how you define config.json

    calc_theta1, calc_theta2 = FIVEBAR_ROBOT.ik(x, y)

    print("--- Inverse Kinematics (IK) Test ---")
    print(f"Input Pen    -> x: {x:.3f} mm, y: {y:.3f} mm")
    print(f"Output Angles -> theta1: {calc_theta1:.3f}°, theta2: {calc_theta2:.3f}°\n")

    FIVEBAR_ROBOT.draw_robot(mode="ik", val1=x, val2=y)

    # Forward Kinematics (FK)
    theta1 = calc_theta1    # Use the calculated theta1 from IK
    theta2 = calc_theta2    # To get back the same position.

    calc_x, calc_y = FIVEBAR_ROBOT.fk(theta1, theta2)

    print("\n--- Forward Kinematics (FK) Test ---")
    print(f"Input Angles -> theta1: {theta1:.3f}°, theta2: {theta2:.3f}°")
    print(f"Output Pen   -> x: {calc_x:.3f} mm, y: {calc_y:.3f} mm\n")

    FIVEBAR_ROBOT.draw_robot(mode="fk", val1=theta1, val2=theta2)

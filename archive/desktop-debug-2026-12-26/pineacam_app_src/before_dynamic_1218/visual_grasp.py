"""Closed-loop wrist refinement. --real or --capture-only starts the camera/arm workflow."""
from reset_guard import ROLL_RAW, roll_locked, HELD_THRESHOLD, RELEASE_RAW
import argparse
from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import ExitStack
import math
import json
from pathlib import Path
import subprocess
import sys
import time
from desk_coordinates import desk_to_model

HERE = Path(__file__).resolve().parent
IMAGE = HERE / "wrist_cam.jpg"
AUTHORIZED = Path(r"C:\Users\34542\PycharmProjects\PythonProject12\.venv\Scripts\python.exe")
PROJECT = HERE.parent / ".venv/Scripts/python.exe"
REQUEST = "CAPTURE_WRIST_NOW"
PREPARE = "PREPARE_WRIST_CAMERA"


# Cube teach from wrist_cam.jpg. Motion responses are roll-compensated estimates.
CALIBRATION_READY = True


USE_BLUEBERRY = False  # True selects the legacy detector and teach point.


class TargetMissing(ValueError):
    """Valid image with no candidate at any threshold."""


BerryMissing = TargetMissing  # Compatibility with legacy callers.


def _largest(mask, *, simple=False):
    import cv2
    method = cv2.CHAIN_APPROX_SIMPLE if simple else cv2.CHAIN_APPROX_NONE
    contours = cv2.findContours(mask, cv2.RETR_EXTERNAL, method)[0]
    return max(contours, key=cv2.contourArea, default=None)


def _red_range(hsv):
    import cv2
    return (cv2.inRange(hsv, (0, 90, 60), (10, 255, 255)) |
            cv2.inRange(hsv, (170, 90, 60), (179, 255, 255)))


def _red_mask(bgr):
    import cv2

    if bgr is None or bgr.shape != (1080, 1920, 3):
        raise ValueError("Expected 1920x1080 BGR wrist image")
    hsv = cv2.cvtColor(cv2.GaussianBlur(bgr, (9, 9), 0), cv2.COLOR_BGR2HSV)
    return hsv, _red_range(hsv)


def _classify_outline(contour, area):
    import cv2

    center, sides, _ = cv2.minAreaRect(contour)
    short, long = sorted(sides)
    if short < 12:
        return None
    perimeter = cv2.arcLength(contour, True)
    vertices = len(cv2.approxPolyDP(contour, .025 * perimeter, True))
    fill = area / (short * long)
    # A circle or ellipse occupies pi/4 of its oriented bounding box.
    if 4 <= vertices <= 6 and fill >= .87:
        return ("cube" if long / short <= 1.25 else "rectangle"), center
    if (vertices >= 6 and .70 <= fill <= .85 and long / short <= 1.6
            and 4 * math.pi * area / perimeter**2 >= .75):
        return "cylinder", cv2.fitEllipse(contour)[0]
    return None


def _occluded_red_cube(contour, mask, center, short):
    """Infer the face diagonal when a gripper hides one corner."""
    import cv2
    import numpy as np

    poly = cv2.approxPolyDP(contour, .025 * cv2.arcLength(contour, True), True)
    if len(poly) != 6 or cv2.isContourConvex(poly):
        return None
    points = poly.reshape(6, 2)
    notch = np.argmin(np.linalg.norm(points - center, axis=1))
    if not cv2.isContourConvex(np.delete(poly, notch, axis=0)):
        return None
    tip, left, a, corner, b, right = np.roll(points, -notch, axis=0)
    u, v = a - corner, b - corner
    small, large = sorted((np.linalg.norm(u), np.linalg.norm(v)))
    if small < .8 * short or large > 1.15 * small or abs(u @ v) > .15 * small * large:
        return None
    # Both partial edges must follow the inferred square up to the notch.
    face_center = (a + b) / 2
    if np.linalg.norm(tip - face_center) > .20 * small:
        return None
    for edge, direction in ((left - a, v), (right - b, u)):
        fraction = (edge @ direction) / (direction @ direction)
        if not .3 <= fraction <= .85 or np.linalg.norm(edge - fraction * direction) > .10 * small:
            return None
    x, y, w, h = cv2.boundingRect(contour)
    face = np.zeros((h, w), np.uint8)
    cv2.fillConvexPoly(face, np.array([a, corner, b, a + v]) - (x, y), 255)
    if cv2.countNonZero(cv2.bitwise_and(face, mask[y:y+h, x:x+w])) >= .75 * small * large:
        return "cube", face_center


def _reflective_black_face(bgr, contour, kernel):
    """Recover a lower face separated from a dark top by a specular band."""
    import cv2
    import numpy as np

    x, y, w, h = cv2.boundingRect(contour)
    gray = cv2.GaussianBlur(cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY), (5, 5), 0)
    gradient = cv2.magnitude(cv2.Sobel(gray, cv2.CV_32F, 1, 0),
                             cv2.Sobel(gray, cv2.CV_32F, 0, 1))
    high, _ = cv2.threshold(cv2.convertScaleAbs(gradient), 0, 255, cv2.THRESH_OTSU)
    edges = cv2.morphologyEx(cv2.Canny(gray, high / 2, high), cv2.MORPH_CLOSE, kernel)
    matches = []
    for lower in cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)[0]:
        u, v, a, b = cv2.boundingRect(lower)
        if not (y < v < y + h < v + b and u > 0 and u + a < gray.shape[1]
                and v + b < gray.shape[0]):
            continue
        overlap = min(x + w, u + a) - max(x, u)
        if overlap < .90 * max(w, a) or cv2.contourArea(lower) < .70 * a * b:
            continue
        # Require a saturated patch inside the gap, excluding isolated noise.
        hull = cv2.convexHull(np.vstack((contour, lower)))
        area = cv2.contourArea(hull)
        short, long = sorted(cv2.minAreaRect(hull)[1])
        if area > 900000 or short > 960 or long > 1.5 * short:
            continue
        gap = np.zeros_like(gray)
        cv2.drawContours(gap, [hull], 0, 255, -1)
        for part in (contour, lower):
            cv2.drawContours(gap, [part], 0, 0, -1)
        glare = cv2.bitwise_and(gap, cv2.inRange(gray, 255, 255))
        if not cv2.countNonZero(cv2.morphologyEx(glare, cv2.MORPH_OPEN, kernel)):
            continue
        result = _classify_outline(hull, area)
        if result and result[0] != "cylinder":
            matches.append(result)
    return matches[0] if len(matches) == 1 else None


def detect_objects(bgr, *, for_grasp=False, report=None):
    """Classify separated top-view silhouettes. Centers are raw (x, y) pixels."""
    import cv2
    import numpy as np

    if (not isinstance(bgr, np.ndarray) or bgr.dtype != np.uint8 or not bgr.size
            or bgr.ndim != 3 or bgr.shape[2] != 3):
        raise ValueError("Expected a nonempty uint8 BGR image")
    height, width = bgr.shape[:2]
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
    objects = []

    def collect(color, mask, *, perspective=False, value=None, reflective_shape=None):
        counts = {}
        if report is not None:
            report.setdefault("passes", []).append(dict(color=color, max_v=value, rejected=counts))
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
        for contour in cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
            area = cv2.contourArea(contour)
            if area < max(200, .001 * width * height):
                counts["small_area"] = counts.get("small_area", 0) + 1
                continue
            x, y, w, h = cv2.boundingRect(contour)
            if x == 0 or y == 0 or x + w == width or y + h == height:
                # A tilted red bar can lose just one corner at the lower edge.
                # Keep one lower corner visible so the length is constrained.
                if for_grasp and color == "red" and x > 0 and x+w < width and y > 0:
                    rect = cv2.minAreaRect(contour)
                    short, long = sorted(rect[1])
                    bottom = contour[contour[:, 0, 1] == height-1, 0, 0]
                    box = cv2.boxPoints(rect)
                    box = box[np.argsort(box[:, 1])]
                    corners = box[:, 1]
                    span = np.ptp(bottom)
                    slight = (span < .45*short and corners[-2] < height-.1*short
                              and corners[-1] < height+.15*short)
                    # At closer range the border crosses more of the short end.
                    # Require a solid ~2:1 bar and support away from the cut.
                    partial = False
                    if (100 <= short <= 400 and 1.8*short <= long <= 2.2*short
                            and span < .82*short and corners[-2] < height-.03*short
                            and height <= corners[-1] < height+.24*short
                            and area >= .85*short*long
                            and area >= .96*cv2.contourArea(cv2.convexHull(contour))):
                        visible = contour[contour[:, 0, 1] < height-.04*short, 0]
                        inside = np.zeros((h, w), np.uint8)
                        cv2.drawContours(inside, [contour], 0, 255, -1, offset=(-x, -y))
                        partial = (np.any(np.linalg.norm(visible-box[-2], axis=1) < .15*short)
                                   and np.mean(mask[y:y+h, x:x+w][inside != 0] != 0) >= .95)
                    if partial or (slight and 100 <= short <= 400 and 1.5*short <= long <= 2.5*short
                            and area >= .84*short*long
                            and area >= .95*cv2.contourArea(cv2.convexHull(contour))):
                        objects.append(dict(color=color, shape="rectangle",
                                            center_px=list(map(round, rect[0]))))
                        if report is not None:
                            report["recovery"] = "red_bottom_corner" if slight else "red_partial_end"
                        continue
                counts["clipped"] = counts.get("clipped", 0) + 1
                continue  # Ignore clipped objects and dark background.
            if for_grasp and (area > 900000 or not 40 <= min(cv2.minAreaRect(contour)[1]) <= 960):
                counts["grasp_size"] = counts.get("grasp_size", 0) + 1
                continue
            result = _classify_outline(contour, area)
            if reflective_shape:
                # Highlights can split the black face. Require a solid silhouette
                # and dark pixels inside it to exclude gray shadows.
                cube = reflective_shape == "cube"
                if (not result or result[0] != reflective_shape
                        or area < (.95 if cube else .97) * cv2.contourArea(cv2.convexHull(contour))):
                    continue
                if cube:
                    quad = cv2.approxPolyDP(contour, .025 * cv2.arcLength(contour, True), True)
                    if (len(quad) != 4 or not cv2.isContourConvex(quad)
                            or cv2.contourArea(quad) < .90 * area):
                        continue
                    # Small shadow protrusions can shift the enclosing rectangle.
                    result = "cube", quad.reshape(4, 2).mean(axis=0)
                inside = np.zeros((h, w), np.uint8)
                cv2.drawContours(inside, [contour], 0, 255, -1, offset=(-x, -y))
                pixels = brightness[y:y+h, x:x+w][inside != 0]
                if np.mean(pixels <= 59) < (.30 if cube else .20):
                    continue
                if report is not None:
                    report["recovery"] = "reflective_black_" + reflective_shape
            if result is None and for_grasp and (color != "black" or value == 59):
                # A jagged mask can inflate perimeter. Check the smooth hull
                # only for near-solid, compact silhouettes with ellipse-like fill.
                hull = cv2.convexHull(contour)
                hull_area = cv2.contourArea(hull)
                perimeter = cv2.arcLength(hull, True)
                center, sides, _ = cv2.minAreaRect(contour)
                short, long = sorted(sides)
                if (color in ("black", "blue", "red") and area >= .95 * hull_area and long <= 1.35 * short
                        and .75 <= hull_area / (short * long) <= .85
                        and 4 * math.pi * hull_area >= .915 * perimeter**2
                        and len(cv2.approxPolyDP(hull, .025 * perimeter, True)) >= 7):
                    # The orientation of a near-round bounding box is unstable.
                    result = "cylinder", center if color == "blue" else cv2.fitEllipse(hull)[0]
                    if report is not None:
                        report["recovery"] = color + "_rounded_hull"
                elif (color in ("black", "red") and long <= 1.8 * short
                      and area >= .82 * short * long and area >= .90 * hull_area
                      and hull_area >= .89 * short * long):
                    # Require rectangular support despite small gaps in the mask.
                    quad = cv2.approxPolyDP(hull, .045 * perimeter, True)
                    if len(quad) == 4 and cv2.contourArea(quad) >= .80 * hull_area:
                        result = ("cube" if long <= 1.25 * short else "rectangle"), center
                        if report is not None:
                            report["recovery"] = color + "_quad_hull"
                if (result is None and color == "red" and long <= 1.2 * short
                        and area >= .70 * short * long and hull_area >= .84 * short * long):
                    result = _occluded_red_cube(contour, mask, center, short)
                    if result and report is not None:
                        report["recovery"] = "red_occluded_cube"
            if result is None and perspective:
                # A tilted black face can lose corners to highlights and shadow.
                center, sides, _ = cv2.minAreaRect(contour)
                short, long = sorted(sides)
                quad = cv2.approxPolyDP(contour, .025 * cv2.arcLength(contour, True), True)
                if (len(quad) == 4 and cv2.isContourConvex(quad)
                        and long <= 1.5 * short and area >= .80 * short * long
                        and area >= .90 * cv2.contourArea(cv2.convexHull(contour))):
                    result = ("cube" if long <= 1.25 * short else "rectangle"), center
                if result is None:
                    result = _reflective_black_face(bgr, contour, kernel)
                    if report is not None and result:
                        report["recovery"] = "reflective_black_face"
                # Glare can cut into the face while leaving all four corners dark.
                # Require a nearly square hull and actual dark coverage inside it.
                if result is None and long <= 1.15 * short and area >= .60 * short * long:
                    hull = cv2.convexHull(contour)
                    hull_area = cv2.contourArea(hull)
                    corners = cv2.approxPolyDP(hull, .035 * cv2.arcLength(hull, True), True)
                    if (hull_area >= .93 * short * long and len(corners) == 4
                            and cv2.contourArea(corners) >= .90 * hull_area):
                        inside = np.zeros((h, w), np.uint8)
                        cv2.fillConvexPoly(inside, corners - (x, y), 255)
                        dark = brightness[y:y+h, x:x+w][inside != 0] <= value
                        if np.mean(dark) >= .60:
                            result = "cube", center
                            if report is not None:
                                report["recovery"] = "black_cube_corners"
            if result:
                shape, center = result
                objects.append(dict(color=color, shape=shape, center_px=list(map(round, center))))
            elif report is not None:
                short, long = sorted(cv2.minAreaRect(contour)[1])
                poly = cv2.approxPolyDP(contour, .025 * cv2.arcLength(contour, True), True)
                counts.setdefault("outline", []).append(dict(
                    bbox=[x, y, w, h], area=area, vertices=len(poly), convex=cv2.isContourConvex(poly),
                    aspect=long/short, fill=area/(short*long),
                    solidity=area/cv2.contourArea(cv2.convexHull(contour)),
                    circularity=4*math.pi*area/cv2.arcLength(contour, True)**2))
    # A cast shadow can merge with the black block in the wrist view.
    brightness = cv2.extractChannel(hsv, 2)
    for value in (59, 45):
        collect("black", cv2.compare(brightness, value, cv2.CMP_LE), value=value)
        if objects:
            break
    if for_grasp and not objects:
        collect("black", cv2.compare(brightness, 50, cv2.CMP_LE), perspective=True, value=50)
    collect("red", _red_range(hsv))
    collect("blue", cv2.inRange(hsv, (95, 90, 60), (135, 255, 255)))
    if for_grasp and not objects:
        smooth = cv2.GaussianBlur(brightness, (11, 11), 0)
        collect("black", cv2.compare(smooth, 100, cv2.CMP_LE), value=100, reflective_shape="cylinder")
        if not objects:
            collect("black", cv2.compare(smooth, 80, cv2.CMP_LE), value=80, reflective_shape="cube")
    return sorted(objects, key=lambda obj: tuple(reversed(obj["center_px"])))


def _grasp_center(bgr, report=None):
    if bgr is None or bgr.shape != (1080, 1920, 3):
        raise ValueError("Expected 1920x1080 BGR wrist image")
    objects = detect_objects(bgr, for_grasp=True, report=report)
    if report is not None:
        report["objects"] = objects
    if not objects:
        raise TargetMissing("No graspable object in wrist image")
    if len(objects) != 1:
        raise ValueError(f"Ambiguous grasp targets: {objects}")
    return tuple(objects[0]["center_px"])


def _red_disk(bgr):
    import cv2
    import numpy as np

    hsv, mask = _red_mask(bgr)
    largest = _largest(mask)
    if largest is None or cv2.contourArea(largest) < 5000:
        raise TargetMissing("No substantial red contour")
    # Keep full-frame target selection. Pad for the opening (up to 100 px)
    # and both passes of the face filter, clipping only at real image edges.
    x, y, w, h = cv2.boundingRect(largest)
    pad = 160
    left, top = max(0, x - pad), max(0, y - pad)
    roi = np.s_[top:y + h + pad, left:x + w + pad]
    hsv = hsv[roi]
    mask = np.zeros(mask[roi].shape, dtype=np.uint8)
    cv2.drawContours(mask, [largest], -1, 255, cv2.FILLED, offset=(-left, -top))
    distance = cv2.distanceTransform(mask, cv2.DIST_L2, 5)
    radius = distance.max()
    if not 35 <= radius <= 250:
        raise TargetMissing("Red region outside expected disk size")

    # Opening scaled to the inscribed radius removes the thin hook.
    outside = (distance < .4 * radius).astype(np.uint8)
    body = cv2.distanceTransform(outside, cv2.DIST_L2, 5) <= .4 * radius
    origin = np.array([left, top], dtype=np.int32)
    outline = _largest(body.astype(np.uint8)) + origin
    center, (width, height), _ = cv2.fitEllipse(outline)
    if width >= .75 * height:
        return center

    # In the oblique wrist view the bright sidewall biases the silhouette.
    # Accept a darker end face only if it spans most of the disk.
    value = hsv[:, :, 2]
    face = (body & (value <= np.percentile(value[body], 40))).astype(np.uint8)
    size = int(.2 * radius) | 1
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (size, size))
    candidate = _largest(cv2.morphologyEx(face, cv2.MORPH_OPEN, kernel))
    if candidate is not None and cv2.contourArea(candidate) > .15 * cv2.contourArea(outline):
        point, (minor, major), _ = cv2.fitEllipse(candidate + origin)
        if major >= .75 * height and minor < .65 * width:
            return point
    return center


def detect_raw(image, mid=False, *, cube=False, report=None):
    if cube:
        return _grasp_center(image, report)
    if not USE_BLUEBERRY:
        return _red_disk(image)
    gray = image
    import cv2

    if gray is None or gray.shape != (1080, 1920):
        raise ValueError("Expected 1920x1080 wrist image")
    blurred = cv2.GaussianBlur(gray, (11, 11), 0)
    # At 2 cm the cast shadow joins the fruit at the hover threshold.
    # Lower thresholds separate shadows, higher ones recover bright fruit.
    for threshold in ((80, 65, 50, 95) if mid else (120, 105, 90, 135)):
        candidates = _berry_candidates(blurred, threshold, mid)
        if len(candidates) > 1:
            raise ValueError(f"Expected one blueberry, found {len(candidates)}: {candidates}")
        if candidates:
            return candidates[0]
    raise BerryMissing("Expected one blueberry, found 0: []")


def _berry_candidates(blurred, threshold, mid):
    import cv2

    mask = cv2.threshold(blurred, threshold, 255, cv2.THRESH_BINARY_INV)[1]
    candidates = []
    for contour in cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
        x, y, w, h = cv2.boundingRect(contour)
        # Jaws touch the frame edge or fail the ellipse and fill checks below.
        if x == 0 or x + w >= blurred.shape[1] or y == 0 or y + h >= blurred.shape[0]:
            continue
        if not (80 <= min(w, h) and max(w, h) <= (300 if mid else 210) and len(contour) >= 5):
            continue
        (u, v), (minor, major), _ = cv2.fitEllipse(contour)
        area = cv2.contourArea(contour)
        if minor >= (.72 if mid else .78) * major and 5000 <= area <= (68000 if mid else 32000):
            # A jaw can hide part of the fruit. Relax fill only for
            # compact, near-round contours on darker retries.
            partial = (mid and threshold < 80 and minor >= .76 * major
                       and 100 <= min(w, h) and max(w, h) <= 220
                       and area >= .58 * w * h)
            if partial or area >= (.65 if mid else .70) * w * h:
                candidates.append((u, v))
    return candidates


HOVER_Z = 5
TARGET = (590, 585)  # Historical 9 cm replay only.
# Fixed target, moving wrist: J maps hover motion to pixel motion (px/cm).
# Rotate 2026-12-16 pixel responses by the physical roll change (raw + homing offset).
# R(-76 * 360/4095 deg) @ J, from 2146 + 634 to 1965 + 739.
INITIAL_J = ((-10.4019, 55.9551), (39.8358, 6.3952))
MAX_MOVES = 3
PIXEL_TOL = 25
GAIN = 1.0
MAX_STEP_CM = 1.0
HOVER_RADIUS_CM = 2.3
MAX_CM = 6.
MAX_J_UPDATE = 10.  # Frobenius norm, px/cm
LOG = HERE / "visual_grasp_log.jsonl"


TEACH = HERE / "calib_teach.json"
LOW_MAX_MOVES = 5
LOW_TOL = 40.
JUMP_PX = 80.
RECHECK_PX = 20.
VERIFY_TOL_PX = 50.
CONTACT_TOL_CM = .50
DRIFT_GAIN = 1.0
NEAR_GAIN = .80
CUBE_TOL_PX = 70.
CYLINDER_TOL_PX = 45.
LYING_TOL_PX = 60.
CUBE_FIRST_STEP = 4.0
CUBE_STEP = 3.0
CUBE_CONTACT_CM = 0.2
LYING_CYLINDER_CONTACT_CM = 0.0
# Command -> pixel fit from 14 alignment responses includes
# settling and tracking errors. Never apply this matrix to descent FK.
COMMAND_J = ((1.947, 83.9247), (99.7862, -9.6026))
LOW_J_UPDATE = 3.  # px/cm per observation
LOW_STEP = 3.0
# FK -> pixel at z=2, scaled from the z=5 cube probe.
LOW_J = ((-15.6029, 83.9332), (59.7532, 9.5938))


def pixel_scale(z):
    # The observed 9-to-2 cm magnification of ~1.5 implies a 12 cm offset.
    return 21. / (12. + z)


def initial_jacobian(z):
    import numpy as np
    return np.array(INITIAL_J) * pixel_scale(z)


def teach_calibration(cube=False):
    try:
        key = "cube_align_z2cm" if cube else (
            "blueberry_align_z2cm" if USE_BLUEBERRY else "align_z2cm")
        entry = json.loads(TEACH.read_text(encoding="utf-8-sig"))[key]
        point = entry["pixel_approx"]
        offset = entry.get("image_to_teach_offset_px", [0, 0])
        if (not isinstance(offset, list) or len(offset) != 2
                or any(type(v) not in (float, int) or not math.isfinite(v) for v in offset)):
            raise ValueError("Invalid image_to_teach_offset_px")
        if (not isinstance(point, list) or len(point) != 2 or any(type(v) not in (float, int) for v in point)
                or not (0 <= point[0] < 1920 and 0 <= point[1] < 1080)):
            raise ValueError("Invalid align_z2cm pixel")
        if not all(0 <= v-d < limit for v, d, limit in zip(point, offset, (1920, 1080))):
            raise ValueError("Alignment target outside camera frame")
        return tuple(point), tuple(offset)
    except (KeyError, TypeError, ValueError, OSError) as exc:
        raise ValueError(f"Cannot load {TEACH}: {exc}") from exc


def detect(image, mid=False, *, cube=False, report=None):
    """Hover uses image coordinates. At 2 cm report the taught coordinate system."""
    u, v = detect_raw(image, mid, cube=cube, report=report)
    if mid:
        _, (du, dv) = teach_calibration(cube=cube)
        return u + du, v + dv
    return u, v


def warn(log, reason, **values):
    event = dict(reason=reason, **values)
    log.setdefault("would_block", []).append(event)
    print("WARNING would_block", event, "continuing", flush=True)


def valid_jacobian(jac):
    import numpy as np
    if jac.shape != (2, 2) or not np.isfinite(jac).all():
        return False
    try:
        largest, smallest = np.linalg.svd(jac, compute_uv=False)
        return smallest >= 15 and largest <= 200
    except np.linalg.LinAlgError:
        return False


def limited_cube_command(jac, correction, limit):
    """Minimize image residual on the existing XY command ball."""
    import numpy as np

    # Trust-region solution (J.T J + lambda I) d = J.T e.
    # Its norm decreases with lambda. Keep the feasible end of the bracket.
    u, s, vt = np.linalg.svd(jac)
    rhs = s * (u.T @ correction)
    lo, hi = 0., np.linalg.norm(rhs) / limit
    for _ in range(24):
        mid = (lo + hi) / 2
        if np.linalg.norm(rhs / (s*s + mid)) > limit:
            lo = mid
        else:
            hi = mid
    return vt.T @ (rhs / (s*s + hi))


def cube_frame(xy):
    """Project table XY onto the radial and tangential axes at this pan."""
    import numpy as np
    x, y = xy
    radius = math.hypot(x, y)
    return np.array([[x, y], [-y, x]]) / radius if radius else np.eye(2)


def cube_command_jacobian(xy):
    """Initialize the command model in radial/tangential axes at low Z."""
    import numpy as np

    # First moves at r=20 measured ~95 px/cm, at r=14 ~110-126.
    # Bound the inverse-radius model outside the observed range.
    jac = np.array(COMMAND_J)
    radius = math.hypot(*xy)
    if radius > 0:
        jac[:, 1] *= np.clip(1900. / radius, COMMAND_J[0][1], 118.) / COMMAND_J[0][1]
    return jac


def planar_outline(detection, lying_cylinder):
    return not lying_cylinder and (detection or {}).get("shape") in ("cube", "rectangle")


def excess_pan_lag(command, fk_xy):
    """Signed tangential lag beyond the usual ~23 ticks (0.035 rad)."""
    bias = float(cube_frame(command)[1] @ (command - fk_xy))
    return math.copysign(max(0., abs(bias) - .035 * math.hypot(*command)), bias)


def alignment_step(pixel, target, hover_jac, history, hover_z=HOVER_Z, *, drift_cm=None,
                   cube=False, command_j=COMMAND_J, verify_only=False, frame=None, detection=None,
                   lying_cylinder=False, pan_lag_cm=0.):
    """Return a correction or None. Only an aligned sample permits contact."""
    import numpy as np

    p = np.asarray(pixel, dtype=float)
    if p.shape != (2,) or not np.all((p >= 0) & (p < [1920, 1080])):
        raise ValueError("Invalid alignment pixel")
    from grasp_path import XY_TOL
    jac = np.asarray(hover_jac) * (pixel_scale(2) / pixel_scale(hover_z))
    sample = {}
    if not valid_jacobian(jac):
        warn(sample, "jacobian", value=str(jac.tolist()))
        jac = np.asarray(LOW_J)
    if cube:
        frame = np.eye(2) if frame is None else frame
        jac = jac @ frame
        command_j = command_j @ frame
    if drift_cm is not None and (np.shape(drift_cm) != (2,) or
                                 not np.linalg.norm(drift_cm) <= LOW_STEP):
        warn(sample, "drift", value=str(drift_cm), limit_cm=LOW_STEP)
        drift_cm = None
    error = target - p
    # Leave room for measured descent motion without changing the taught pixel.
    try:
        required = np.linalg.solve(jac, error)
        if not np.isfinite(required).all():
            raise np.linalg.LinAlgError(f"Invalid prediction {required}")
    except np.linalg.LinAlgError as exc:
        warn(sample, "jacobian_solve", value=str(jac.tolist()), error=str(exc))
        jac = np.asarray(LOW_J) @ frame if cube else np.asarray(LOW_J)
        required = np.linalg.pinv(jac) @ error
    retry = drift_cm is not None
    if not retry:
        drift_cm = np.zeros(2)
    delta = required - drift_cm
    residual = float(np.linalg.norm(error - jac @ drift_cm))
    tolerance = CUBE_TOL_PX if cube else LOW_TOL
    if cube:
        # Horizontal cylinders can switch between square and rectangular outlines.
        if lying_cylinder:
            tolerance = LYING_TOL_PX
        elif detection and detection.get("shape") == "cylinder":
            tolerance = CYLINDER_TOL_PX
        if detection:
            sample["detection"] = detection.copy()
        sample["tolerance_px"] = tolerance
    if not cube and not 0 < tolerance < VERIFY_TOL_PX:
        warn(sample, "alignment_thresholds", limits=str((LOW_TOL, VERIFY_TOL_PX)))
        tolerance = 40.
    sample.update(pixel=p.tolist(), error_px=float(np.linalg.norm(error)),
                  jacobian_z2=jac.tolist(), predicted_error_cm=float(np.linalg.norm(delta)),
                  predicted_pixel=(p + jac @ drift_cm).tolist(),
                  required_cm=required.tolist(), predicted_drift_cm=list(drift_cm),
                  predicted_error_px=residual)
    history.append(sample)
    print(f"z=2 pixel={p.tolist()} target={target} predicted error={residual:.1f}px", flush=True)
    verify_cm = 99. if cube else max(XY_TOL, CONTACT_TOL_CM - .10)
    cm = sample["predicted_error_cm"]
    sample["aligned"] = residual < tolerance and cm <= verify_cm
    if not sample["aligned"]:
        warn(sample, "alignment", error_px=residual, error_cm=cm,
             limit_px=tolerance, limit_cm=verify_cm)
    else:
        return None
    if verify_only or moves_used(history) >= LOW_MAX_MOVES:
        sample["verify_at_limit"] = True
        warn(sample, "move_limit", moves=moves_used(history), error_px=residual,
             error_cm=cm, verify_px=VERIFY_TOL_PX)
        return None
    if cube:
        # Predict descent in FK space, then solve for the lateral command.
        correction = error - jac @ drift_cm
        command = np.linalg.solve(command_j, correction)
        prev = history[-2] if len(history) > 1 and "delta_cm" in history[-2] else None
        moves = moves_used(history)
        limit = CUBE_FIRST_STEP if moves == 0 else min(CUBE_STEP, LOW_STEP)
        planar = planar_outline(detection, lying_cylinder)
        recovery = prev is not None and residual >= prev["predicted_error_px"]
        if recovery:
            warn(sample, "no_alignment_progress", error_px=residual,
                 previous_px=prev["predicted_error_px"])
            # Require a verified crossing of the target and a reversal on
            # that axis. A large pan overshoot can mask radial undershoot.
            before = np.subtract(target, prev["predicted_pixel"])
            reverse = (frame @ command) * (frame @ prev["delta_cm"]) < 0
            if (moves != 1 or not planar or not np.any(
                    reverse[::-1] & (before * correction < 0) & (abs(correction) >= 30))):
                return None
            limit = min(limit, 1.5)  # Includes pan rebase travel.
            sample["reverse_recovery"] = True
        if moves >= 2:
            # One short follow-through only if a damped reversal barely
            # moved the image. Never authorize another change of direction.
            if (moves != 2 or prev is None or "delta_cm" not in history[-3]
                    or np.dot(prev["delta_cm"], history[-3]["delta_cm"]) >= 0
                    or not planar
                    or np.linalg.norm(p - prev["pixel"]) >= 30
                    or command @ prev["delta_cm"] <= 0):
                sample["verify_at_limit"] = True
                warn(sample, "move_limit", moves=moves, error_px=residual)
                return None
            limit = min(limit, 1.)
        sample["step_limit_cm"] = limit
        gain = .70
        radial, lateral = frame @ command
        if recovery:
            gain = .78
        elif prev is None and radial >= 1.0 and abs(lateral) <= .25 * radial:
            extra = min(.45 * radial, .82)
            command += extra * frame[0]
            sample["first_extra_radial_cm"] = float(extra)
            gain = 1.0
        elif prev is None or command @ prev["delta_cm"] > 0:
            gain = 1.0
            # Outward mixed moves lose radial travel on initial settling.
            if planar and prev is None and radial > 0:
                extra = min(.35, .40 * radial)
                command += extra * frame[0]
                sample["first_extra_radial_cm"] = float(extra)
            if np.isfinite(command).all() and np.linalg.norm(command) > limit:
                command = limited_cube_command(command_j, correction, limit)
        if planar and prev is None:
            # Keep at least half the pan request if the lag persists.
            lateral = float(frame[1] @ command)
            if lateral * pan_lag_cm > 0:
                credit = math.copysign(min(abs(pan_lag_cm), .5 * abs(lateral)), lateral)
                command -= credit * frame[1]
                sample["pan_credit_cm"] = float(credit)
        sample.update(command_jacobian=np.asarray(command_j).tolist(), command_gain=gain)
        step = bounded_step(command, history, gain, cap=limit)
        if step is not None:
            sample["expected_after_step_px"] = float(np.linalg.norm(correction - command_j @ step))
        return step
    if retry:
        # Solve in command space only after predicting contact in FK space.
        # Reduce gain near the target where reversals amplified small steps.
        gain = NEAR_GAIN if residual < 2 * tolerance else DRIFT_GAIN
        correction = error - jac @ drift_cm
        command = np.linalg.solve(COMMAND_J, correction)
        sample.update(command_jacobian=COMMAND_J, command_gain=gain)
        return bounded_step(command, history, gain)
    return bounded_step(delta, history, GAIN)


def moves_used(history):
    return sum("delta_cm" in row for row in history)


def bounded_step(delta, history, gain, *, cap=None):
    import numpy as np

    if moves_used(history) >= LOW_MAX_MOVES:
        warn(history[-1], "move_limit", moves=moves_used(history))
        return None
    length = np.linalg.norm(delta)
    if not np.isfinite(length) or length == 0:
        warn(history[-1], "correction", value=str(delta))
        return None
    limit = LOW_STEP if cap is None else cap
    delta = delta * min(gain, limit / length)
    history[-1]["delta_cm"] = delta.tolist()
    return delta


def read_pixel(image, mid=False, *, cube=False, archive=None, detection=None, quality=None):
    import cv2
    import numpy as np
    mode = cv2.IMREAD_GRAYSCALE if USE_BLUEBERRY and not cube else cv2.IMREAD_COLOR
    data = image.read_bytes()
    report = {} if detection is not None else None
    if archive is not None:
        archive.parent.mkdir(parents=True, exist_ok=True)
        report = dict(source=image.name, mid=mid, cube=cube)
        # Archive immutable bytes while OpenCV decodes/detects, including retries.
        writer = ThreadPoolExecutor(max_workers=1)
        saved = writer.submit(archive.with_suffix(image.suffix).write_bytes, data)
    try:
        frame = cv2.imdecode(np.frombuffer(data, np.uint8), mode)
        pixel = detect(frame, mid, cube=cube, report=report)
        if quality is not None:
            # Measure strong local edges, ignoring the background and distant jaws.
            u, v = np.subtract(pixel, teach_calibration(cube)[1] if mid else (0, 0)).round().astype(int)
            roi = frame[max(0, v-180):v+181, max(0, u-180):u+181]
            gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY) if roi.ndim == 3 else roi
            edges = cv2.magnitude(cv2.Sobel(gray, cv2.CV_32F, 1, 0),
                                  cv2.Sobel(gray, cv2.CV_32F, 0, 1))
            quality["edge_p995"] = float(np.percentile(edges, 99.5))
        if report is not None:
            report["pixel"] = pixel
            if detection is not None and len(report.get("objects", [])) == 1:
                detection.clear()
                detection.update(report["objects"][0])
        return pixel
    except Exception as exc:
        if report is not None:
            report["error"] = repr(exc)
        raise
    finally:
        if archive is not None:
            writer.shutdown(wait=True)
            saved.result()
            archive.with_suffix(".json").write_text(json.dumps(report, indent=2), encoding="utf-8")


def update_jacobian(jac, delta, pixel_delta, hover_z=9, *, low=False, log=None):
    import numpy as np

    distance_sq = delta @ delta
    # Ignore near-stationary samples that cannot identify a camera derivative.
    previous = jac
    min_motion = .15 if low else 1.
    if distance_sq >= min_motion**2 - 1e-9 and np.linalg.norm(pixel_delta) >= 30:
        update = np.outer(pixel_delta - jac @ delta, delta) / distance_sq
        limit = LOW_J_UPDATE if low else MAX_J_UPDATE
        jac = jac + update * (limit / max(limit, np.linalg.norm(update)))
    if valid_jacobian(jac):
        return jac
    if log is not None:
        warn(log, "jacobian_update", value=str(jac.tolist()))
    return previous if low else initial_jacobian(hover_z)


def refine(start, observe, move, history=None, target=TARGET, undo=None, hover_z=HOVER_Z):
    import numpy as np

    """Legacy hover replay for offline calibration tests only."""
    xy = np.array(start, dtype=float)
    jac = initial_jacobian(hover_z)
    previous = None
    retried = False
    for step in range(MAX_MOVES + 1):
        try:
            reading = observe()
        except TargetMissing:
            if previous is None or retried:
                raise
            retried = True
            if history is not None:
                history[-1]["lost_at_cm"] = xy.tolist()
            xy, _ = previous
            previous = None
            print("Target lost, retrying at", xy.tolist(), flush=True)
            if undo is None:
                move(*xy.tolist())
            else:
                undo()
            reading = observe()
        pixel = np.asarray(reading, dtype=float)
        u, v = pixel
        if not (0 <= u < 1920 and 0 <= v < 1080):
            raise ValueError(f"Invalid pixel {(u, v)}")
        if previous is not None:
            last_xy, last_pixel = previous
            jac = update_jacobian(jac, xy - last_xy, pixel - last_pixel, hover_z)

        hover = (*xy.tolist(), hover_z)
        sample = dict(hover_cm=hover, pixel=(float(u), float(v)), target=target,
                      moves=step, jacobian=jac.tolist())
        if history is not None:
            history.append(sample)
        print(f"step={step} hover={hover} pixel={pixel.tolist()} target={target} "
              f"J={jac.tolist()} px/cm", flush=True)
        # Solve for wrist motion. Excess v in the measured sweep needs Y-.
        error = target - pixel
        if np.max(np.abs(error)) <= PIXEL_TOL:
            grasp = xy
            return dict(sample, grasp_cm=(*grasp.tolist(), 0))
        if step == MAX_MOVES:
            warn(sample, "hover_limit", error_px=error.tolist())
            return dict(sample, grasp_cm=(*xy.tolist(), 0))
        correction = np.linalg.solve(jac, error)
        if np.max(np.abs(correction)) > MAX_CM:
            raise ValueError("Correction exceeds +/-4 cm")
        correction *= GAIN
        length = np.linalg.norm(correction)
        limit = MAX_STEP_CM / 2 if retried else MAX_STEP_CM
        if length > limit:
            correction *= limit / length
        offset = xy + correction - start
        radius = np.linalg.norm(offset)
        if radius > HOVER_RADIUS_CM:
            correction = start + offset * (HOVER_RADIUS_CM / radius) - xy
            if np.linalg.norm(correction) < 1e-6:
                raise ValueError("Hover radius reached")
        print(f"dX={correction[0]:+.3f} dY={correction[1]:+.3f} cm", flush=True)
        next_xy = xy + correction
        previous = xy, pixel
        xy = next_xy
        move(*xy.tolist())


def hover_segment(last, x, y, roll_raw=ROLL_RAW, hover_z=HOVER_Z):
    """Recompute the same LEVEL target with the latest locked roll."""
    import numpy as np
    from direct_frames import ws, _segment, hover_ik

    arm = ws.Workspace()
    if not roll_locked(roll_raw):
        raise ValueError(f"Unsafe wrist_roll: {roll_raw}")
    arm.home[4] = (roll_raw - arm.mid[4]) * ws.TICK
    end = hover_ik(arm, (x, y, hover_z), last)
    if np.max(np.abs(end - last)) > 45:
        raise ValueError("Hover posture discontinuity")
    return _segment(arm, np.asarray(last), end, 90).tolist()


def _release_camera():
    subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
         "$ErrorActionPreference='Stop'; $cam = Get-Process -Name WindowsCamera "
         "-ErrorAction SilentlyContinue; if ($cam) { $cam | Stop-Process -Force; "
         "$cam | Wait-Process -Timeout 2 }; exit 0"],
        check=True, timeout=10)


def capture(*, release_camera=True):
    # Run cap_wrist in the authorized top-level interpreter itself.
    import cap_wrist

    try:
        if release_camera:
            _release_camera()
        cap_wrist.main()  # atomically replaces IMAGE only after successful capture
    finally:
        preview()


def _camera_script(video, *, low_lag=False):
    import cap_wrist

    # Share the exact wrist filter, WinRT bridge, and ordinary single-shot JPEG path.
    setup, marker, tail = cap_wrist.SCRIPT.partition("    Write-Output 'CapturePhotoToStreamAsync'")
    shot, cleanup, rest = tail.partition("} catch {")
    if not marker or not cleanup:
        raise RuntimeError("Unsupported wrist capture script")
    from textwrap import indent
    # Still capture has no sensor timestamp. Bound it before JPEG file I/O.
    shot = shot.replace("    $mem.Seek(0)", "    Report-Midpoint $begin\n    $mem.Seek(0)", 1)
    shot = indent(shot.lstrip("\n"), "        ")
    if video:
        setup = setup.replace("$c = [Windows.Media.Capture.MediaCapture]::new()", """
$s.MemoryPreference = [Windows.Media.Capture.MediaCaptureMemoryPreference]::Cpu
$c = [Windows.Media.Capture.MediaCapture]::new()""")
    common = r"""
    function Clock-Seconds {
        return ([Diagnostics.Stopwatch]::GetTimestamp() / [double][Diagnostics.Stopwatch]::Frequency)
    }
    function Report-Midpoint($begin) {
        $end = Clock-Seconds
        [Console]::WriteLine("EXPOSURE " + ((($begin+$end)/2).ToString('R',[Globalization.CultureInfo]::InvariantCulture)))
    }
    function Report-Failure($stage, $err) {
        $ex = $err.Exception.GetBaseException()
        [Console]::WriteLine(("{0} HRESULT 0x{1:X8} {2}" -f $stage,$ex.HResult,$ex.Message))
    }
    function Get-Fps($fmt) {
        if ($fmt.FrameRate.Denominator -gt 0) {
            return $fmt.FrameRate.Numerator / $fmt.FrameRate.Denominator
        }
        return 0
    }
    # Only the first SHOT (private prime) may negotiate a mode.
    $commands = [IO.StreamReader]::new([Console]::OpenStandardInput())
    if ($commands.ReadLine() -ne 'SHOT') { throw 'Missing prime request' }
    $selected = $null
"""
    if low_lag:
        body = r"""
    Add-Type -AssemblyName System.Drawing
    [Windows.Media.Capture.LowLagPhotoCapture,Windows.Media.Capture,ContentType=WindowsRuntime] > $null
    [Windows.Media.Capture.CapturedPhoto,Windows.Media.Capture,ContentType=WindowsRuntime] > $null
    $jpeg = [Windows.Media.MediaProperties.ImageEncodingProperties]::CreateJpeg()
    $jpeg.Width = 1920
    $jpeg.Height = 1080
    $session = Wait-WinRT ($c.PrepareLowLagPhotoCaptureAsync($jpeg)) ([Windows.Media.Capture.LowLagPhotoCapture])
    function Take-Photo([bool]$save) {
        $begin = Clock-Seconds
        $photo = Wait-WinRT ($session.CaptureAsync()) ([Windows.Media.Capture.CapturedPhoto])
        if ($save) { Report-Midpoint $begin }
        $frame = $photo.Frame
        try {
            if (!$save) { return }
            $frame.Seek(0)
            $file = [IO.File]::Create($env:WRIST_TEMP)
            try { [IO.WindowsRuntimeStreamExtensions]::AsStreamForRead($frame).CopyTo($file) }
            finally { $file.Dispose() }
            $img = [Drawing.Image]::FromFile($env:WRIST_TEMP)
            try {
                if ($img.Width -ne 1920 -or $img.Height -ne 1080) {
                    throw "Uncalibrated photo $($img.Width)x$($img.Height)"
                }
            } finally { $img.Dispose() }
        } finally { $frame.Dispose() }
    }
    try {
        Take-Photo $false
        $watch = [Diagnostics.Stopwatch]::StartNew()
        Take-Photo $true
        $continuous = $watch.ElapsedMilliseconds -lt 90
        [Console]::WriteLine("Selected LowLag JPEG 1920x1080 repeat_ms=$($watch.ElapsedMilliseconds) continuous=$continuous")
        [Console]::WriteLine('FRAME_READY')
        while ($true) {
            # A still has no trustworthy exposure timestamp. Discard even a
            # capture that completed after SHOT if it began before the request.
            $pending = $commands.ReadLineAsync()
            while ($continuous -and !$pending.IsCompleted) {
                $watch.Restart()
                Take-Photo $false
                if ($watch.ElapsedMilliseconds -ge 90) { $continuous = $false }
            }
            if ($pending.GetAwaiter().GetResult() -ne 'SHOT') { break }
            Take-Photo $true
            [Console]::WriteLine('FRAME_READY')
        }
    } finally { Wait-WinRT ($session.FinishAsync()) }
"""
    elif not video:
        body = r"""
    Add-Type -AssemblyName System.Drawing
    function Save-Photo {
        # Each request gets a new empty stream, on the same initialized device.
        $mem = [Windows.Storage.Streams.InMemoryRandomAccessStream]::new()
        $begin = Clock-Seconds
        try {
""" + shot + r"""
            $img = [Drawing.Image]::FromFile($env:WRIST_TEMP)
            try {
                if ($img.Width -ne 1920 -or $img.Height -ne 1080) {
                    throw "Uncalibrated photo $($img.Width)x$($img.Height)"
                }
            } finally { $img.Dispose() }
        } finally { $mem.Dispose() }
    }
    $controller = $c.VideoDeviceController
    $kind = [Windows.Media.Capture.MediaStreamType]::Photo
    $formats = @()
    try {
        $formats = @($controller.GetAvailableMediaStreamProperties($kind) | Where-Object {
            $_.Width -eq 1920 -and $_.Height -eq 1080
        } | Sort-Object { $_.Subtype -eq 'JPEG' } -Descending)
    } catch { Report-Failure 'Photo formats' $_ }
    [Console]::WriteLine("Photo 1920x1080 candidates=$($formats.Count)")
    # Some UVC drivers expose only an automatic still source.
    foreach ($fmt in (@($null) + $formats)) {
        $label = 'Photo Auto'
        $stage = 'SetProperties'
        try {
            if ($null -ne $fmt) {
                $label = "Photo $($fmt.Subtype)"
                Wait-WinRT ($controller.SetMediaStreamPropertiesAsync($kind,$fmt))
            }
            $stage = 'CapturePhoto'
            Save-Photo
            $selected = "$label 1920x1080"
            break
        } catch { Report-Failure "$label $stage" $_ }
    }
    if (!$selected) { throw 'No working calibrated CapturePhoto format' }
    [Console]::WriteLine("Selected $selected")
    [Console]::WriteLine('FRAME_READY')
    while ($commands.ReadLine() -eq 'SHOT') {
        Save-Photo
        [Console]::WriteLine('FRAME_READY')
    }
"""
    else:
        body = r"""
    [Windows.Media.Capture.Frames.MediaFrameReader,Windows.Media.Capture,ContentType=WindowsRuntime] > $null
    [Windows.Graphics.Imaging.BitmapEncoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime] > $null
    function Save-Video {
        $after = [Diagnostics.Stopwatch]::GetTimestamp() / [double][Diagnostics.Stopwatch]::Frequency
        do {
            $ref = $reader.TryAcquireLatestFrame()
            $now = [Diagnostics.Stopwatch]::GetTimestamp() / [double][Diagnostics.Stopwatch]::Frequency
            if ($now - $after -gt 2) {
                if ($ref) { $ref.Dispose() }
                throw 'No fresh timestamped frame'
            }
            if ($ref) {
                $stamp = $ref.SystemRelativeTime
                if ($null -ne $stamp -and $stamp.TotalSeconds -gt $after -and $stamp.TotalSeconds -le $now) { break }
                $ref.Dispose()
            }
            [Threading.Thread]::Sleep(3)
        } while ($true)
        try {
            [Console]::WriteLine("EXPOSURE " + $stamp.TotalSeconds.ToString('R',[Globalization.CultureInfo]::InvariantCulture))
            $bitmap = $ref.VideoMediaFrame.SoftwareBitmap
            if ($bitmap.PixelWidth -ne 1920 -or $bitmap.PixelHeight -ne 1080) { throw 'Unexpected stream size' }
            if ($bitmap.BitmapPixelFormat -ne 'Bgra8') {
                $raw = $bitmap
                $bitmap = $null
                try {
                    $bitmap = [Windows.Graphics.Imaging.SoftwareBitmap]::Convert(
                        $raw, [Windows.Graphics.Imaging.BitmapPixelFormat]::Bgra8)
                } finally { $raw.Dispose() }
            }
            $mem.Size = [uint64]0
            $mem.Seek(0)
            $encoder = Wait-WinRT ([Windows.Graphics.Imaging.BitmapEncoder]::CreateAsync(
                [Windows.Graphics.Imaging.BitmapEncoder]::JpegEncoderId, $mem)) ([Windows.Graphics.Imaging.BitmapEncoder])
            $encoder.SetSoftwareBitmap($bitmap)
            Wait-WinRT ($encoder.FlushAsync())
            $mem.Seek(0)
            $file = [IO.File]::Create($env:WRIST_TEMP)
            try { [IO.WindowsRuntimeStreamExtensions]::AsStreamForRead($mem).CopyTo($file) }
            finally { $file.Dispose() }
        } finally {
            if ($bitmap) { $bitmap.Dispose(); $bitmap = $null }
            $ref.Dispose()
        }
    }
    $reader = $null
    try {
        :sources foreach ($src in $c.FrameSources.Values) {
            $kind = $src.Info.MediaStreamType
            [Console]::WriteLine("Source $($src.Info.SourceKind) $kind")
            if ($src.Info.SourceKind -ne 'Color' -or $kind -notin 'VideoRecord','VideoPreview') { continue }
            $current = $src.CurrentFormat
            $formats = @($src.SupportedFormats | Where-Object {
                $_.VideoFormat.Width -eq 1920 -and $_.VideoFormat.Height -eq 1080
            } | Sort-Object { Get-Fps $_ } -Descending)
            # Some drivers allow reading the active mode but reject SetFormat.
            if ($current.VideoFormat.Width -eq 1920 -and $current.VideoFormat.Height -eq 1080 -and
                $current -notin $formats) { $formats += $current }
            [Console]::WriteLine("$kind 1920x1080 candidates=$($formats.Count)")
            foreach ($fmt in $formats) {
                $label = "$kind $($fmt.Subtype) 1920x1080 $(Get-Fps $fmt)fps"
                try {
                    if ($src.CurrentFormat -ne $fmt) { Wait-WinRT ($src.SetFormatAsync($fmt)) }
                } catch { Report-Failure "$label SetFormat" $_; continue }
                foreach ($subtype in 'Bgra8','Nv12','native') {
                    try {
                        if ($subtype -eq 'native') { $op = $c.CreateFrameReaderAsync($src) }
                        else { $op = $c.CreateFrameReaderAsync($src,$subtype) }
                        $reader = Wait-WinRT $op ([Windows.Media.Capture.Frames.MediaFrameReader])
                        $status = Wait-WinRT ($reader.StartAsync()) ([Windows.Media.Capture.Frames.MediaFrameReaderStartStatus])
                        if ($status -ne 'Success') { throw "Reader start: $status" }
                        Save-Video
                        $selected = "$label -> $subtype"
                        break sources
                    } catch {
                        Report-Failure "$label -> $subtype" $_
                        if ($reader) { $reader.Dispose(); $reader = $null }
                    }
                }
            }
        }
        if (!$selected) { throw 'No working calibrated color record/preview reader' }
        [Console]::WriteLine("Selected $selected")
        [Console]::WriteLine('FRAME_READY')
        while ($commands.ReadLine() -eq 'SHOT') {
            Save-Video
            [Console]::WriteLine('FRAME_READY')
        }
    } finally { if ($reader) { $reader.Dispose() } }
"""
    return "$ProgressPreference = 'SilentlyContinue'\n" + setup + common + body + cleanup + rest


def _warm_camera(stack, *, video=True, low_lag=False):
    """Keep the same WinRT device open, discarding a private warmup exposure."""
    import base64
    import os
    import tempfile
    import threading

    script = _camera_script(video, low_lag=low_lag)
    folder = stack.enter_context(tempfile.TemporaryDirectory(dir=IMAGE.parent))
    path = Path(folder) / IMAGE.name
    proc = subprocess.Popen(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand",
         base64.b64encode(script.encode("utf-16le")).decode("ascii")],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, errors="replace", text=True,
        env=dict(os.environ, WRIST_TEMP=str(path)))

    def stop():
        try:
            proc.stdin.close()
            proc.wait(timeout=2)
        except (OSError, subprocess.TimeoutExpired):
            proc.kill()
            proc.wait()
        finally:
            proc.stdout.close()

    stack.callback(stop)

    def snap(*, prime=False):
        # Bound reader negotiation so a stalled reader leaves time for photo prep.
        timeout = 8 if (video or low_lag) and prime else 35
        timer = threading.Timer(timeout, proc.kill)
        timer.start()
        try:
            proc.stdin.write("SHOT\n")
            proc.stdin.flush()
            diagnostics = []
            exposure = None
            for line in proc.stdout:
                if line.startswith("EXPOSURE "):
                    exposure = float(line.split()[1])
                    continue
                if line.strip() == "FRAME_READY":
                    with path.open("rb") as jpeg:
                        if path.stat().st_size <= 10240 or jpeg.read(2) != b"\xff\xd8":
                            raise ValueError("Invalid wrist JPEG")
                    if prime:
                        path.unlink()
                    else:
                        path.replace(IMAGE)
                    return exposure
                if line.startswith("HRESULT"):
                    diagnostics.append(f"{line.strip()} {proc.stdout.readline().strip()}")
                    break
                print(f"Camera WinRT {line.strip()}", flush=True)
                if "HRESULT" in line or line.startswith("<Objs"):
                    diagnostics.append(line.strip()[:1000])
            if not timer.is_alive():
                diagnostics.append(f"Capture timed out after {timeout}s")
            raise RuntimeError(" | ".join(diagnostics) or "Wrist camera stopped before capture")
        finally:
            timer.cancel()

    # Nothing from initialization can satisfy a worker request.
    snap(prime=True)
    return snap


def _prepare_camera(camera):
    started = time.perf_counter()
    print("Camera prewarm_started=True", flush=True)
    failures = []
    _release_camera()
    for mode in ("video", "low_lag_photo", "photo"):
        try:
            snap = _warm_camera(camera, video=mode == "video", low_lag=mode == "low_lag_photo")
        except Exception as exc:
            camera.close()
            failures.append(f"{mode}: {exc}")
            print(f"Camera {mode} unavailable: {exc}", flush=True)
        else:
            print(f"Camera {mode} warmup_s={time.perf_counter()-started:.3f}", flush=True)
            return snap, mode, " | ".join(failures) or None
    raise RuntimeError(" | ".join(failures))


def supervise(x, y, confirmed, *, place=None, cube=False, capture_only=False, lying_cylinder=False):
    cmd = [str(PROJECT), "-X", "utf8", "-B", "-u", str(HERE / "visual_grasp.py"), str(x), str(y),
           "--real", "--worker"]
    if place is not None:
        cmd.extend(["--place", *map(str, place)])
    if lying_cylinder:
        cmd.append("--lying-cylinder")
    elif cube:
        cmd.append("--cube")
    if capture_only:
        cmd.append("--capture-only")
    if confirmed:
        cmd.append("--table-verified")
    preview()
    # One initializer per authorized worker. Join it before closing the camera.
    with ExitStack() as camera, ThreadPoolExecutor(max_workers=1) as pool, subprocess.Popen(
            cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace") as child:
        preparing = pool.submit(_prepare_camera, camera)
        failure = None
        shots = 0
        for line in child.stdout:
            if line.strip() == PREPARE:
                print(f"Camera entry prewarm_done={preparing.done()}", flush=True)
                continue
            if line.strip() != REQUEST:
                print(line, end="", flush=True)
                continue
            started = time.perf_counter()
            info = dict(prewarm_started=preparing.running() or preparing.done(),
                        stream_used=False, fallback_reason=None, camera_mode="unavailable",
                        session_shot=shots + 1)
            reply = "FAILED"
            try:
                # Future.result() returns the same primed session on every request.
                snap, mode, reason = preparing.result()
                ready = time.perf_counter()
                info.update(camera_mode=mode, fallback_reason=reason,
                            warmup_wait_s=ready-started)
                if failure:
                    raise RuntimeError(failure)
                exposure = snap()
                info.update(exposure_s=exposure, exposure_source="SystemRelativeTime" if mode == "video"
                            else "capture_midpoint_estimate")
                shots += 1
                info.update(stream_used=mode == "video", shot_s=time.perf_counter()-ready)
                reply = "OK"
            except (Exception, SystemExit) as exc:
                # Never reopen the camera at a settled pose or reuse a broken pipe.
                if failure is None:
                    failure = str(exc) or type(exc).__name__
                info["fallback_reason"] = " | ".join(filter(None, [info["fallback_reason"], failure]))
            metadata = json.dumps(info, ensure_ascii=True)
            print(f"Camera {reply} {metadata}", flush=True)
            child.stdin.write(f"{reply} {metadata}\n")
            child.stdin.flush()
        return child.wait()


def _request_image():
    before = IMAGE.stat().st_mtime_ns if IMAGE.exists() else None
    print(REQUEST, flush=True)
    return before


def _receive_image(before, record=None):
    status, _, metadata = sys.stdin.readline().strip().partition(" ")
    if metadata and record is not None:
        record.update(json.loads(metadata))
    if status != "OK" or IMAGE.stat().st_mtime_ns == before:
        raise RuntimeError("No fresh wrist image")
    return IMAGE


def fresh_image():
    return _receive_image(_request_image())


def fresh_pixel(mid=False, *, cube=False, archive=None, detection=None):
    return read_pixel(fresh_image(), mid, cube=cube, archive=archive, detection=detection)


def preview():
    return


def contact_height(cube, *, lying_cylinder=False):
    if lying_cylinder:
        return LYING_CYLINDER_CONTACT_CM
    if not cube:
        return 0
    from grasp_path import CUBE_Z, PITCH
    # The planner looks up pitch by height. Keep the original cube pitch.
    PITCH.setdefault(CUBE_CONTACT_CM, PITCH[CUBE_Z])
    return CUBE_CONTACT_CM


def recent_drift(hover, target, log=None, *, contact_z=0):
    """Seed the first descent from matching completed runs, never from commanded XY."""
    import numpy as np
    samples = []
    held_samples = []
    try:
        lines = LOG.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    for line in reversed(lines[-8:]):
        try:
            row = json.loads(line)
            if (not (row.get("returned") or row.get("held")) or row.get("hover_cm") != [*hover, HOVER_Z]
                    or row.get("align_target") != list(target)
                    or not roll_locked(row["roll_raw"])):
                continue
            for item in row["trace"]:
                if "drift_cm" in item and item.get("z", 0) == contact_z:
                    v = np.asarray(item["drift_cm"], dtype=float)
                    if v.shape == (2,) and np.linalg.norm(v) <= LOW_STEP:
                        samples.append(v)
                        if row.get("held") is True:
                            held_samples.append(v)
                    elif log is not None:
                        warn(log, "historical_drift", value=str(v.tolist()), limit_cm=LOW_STEP)
                    break
        except (KeyError, ValueError, TypeError, AttributeError):
            continue
    # A completed return can also follow an empty close.
    if contact_z == CUBE_CONTACT_CM and len(held_samples) >= 2:
        return np.median(held_samples, axis=0)
    if len(samples) >= 2:
        return np.median(samples, axis=0)
    # Keep the first correction seeded until two new descents are logged.
    if contact_z == CUBE_CONTACT_CM:
        from grasp_path import CUBE_Z
        if CUBE_Z != contact_z:
            return recent_drift(hover, target, log, contact_z=CUBE_Z)


def _recent_shot_s():
    # Seed the first entry from recent successful camera replies, excluding warmup.
    try:
        lines = LOG.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        return .75
    for line in reversed(lines[-8:]):
        try:
            for stage in reversed(json.loads(line).get("alignment_timing", [])):
                for frame in reversed(stage.get("frames", [])):
                    value = frame.get("shot_s")
                    if isinstance(value, (int, float)) and 0 < value < math.inf:
                        return value
        except (ValueError, AttributeError, TypeError):
            continue
    return .75


class _EarlyShot:
    """Count actual 90 Hz waits and sample only on the bus owner's thread."""

    def __init__(self, axes, lead, request, count=None):
        self.axes = (*axes, "wrist_roll")
        self.lead = min(lead, 1.2)
        self.request = request
        self.count = count
        self.index = 0
        self.entry_goal = None
        self.pending = None
        self.samples = []

    def sample(self, pos, stamp=None):
        if self.index == 0 and self.entry_goal is not None:
            self.origin = pos.copy()
        if self.pending is not None:
            self.samples.append((time.perf_counter() if stamp is None else stamp,
                                 tuple(pos[k] for k in self.axes)))

    def frame(self, driver, end):
        self.index += 1
        if self.index == 1:
            self.first = end
            if self.entry_goal is not None:
                # Mirror stream_frames' extra transition from the measured start.
                goal = self.entry_goal
                span = max(abs(v-self.origin[k]) for k, v in goal.items())
                step = driver.max_step_raw
                if tuple(goal.values()) in driver.measured_rows.values():
                    step = min(step, 4)
                if span > step:
                    self.count += math.ceil(math.pi*span/(2*step))-1
        if self.pending is None:
            # The driver shifts late deadlines forward. Estimate the remaining
            # time from the observed cadence, including the last pending write.
            period = max(1/90, (end-self.first)/max(1, self.index-1))
            remaining = (self.count-self.index)*period + max(0, end-time.monotonic())
            lateral = bool(driver._settle_axes)
            if lateral:
                # Four spaced settle samples take at least 105 ms at default settings.
                remaining += min(.105, driver.settle_time)
            if self.index <= self.count//2 or (remaining > self.lead and self.index < self.count):
                return
            pos = driver._positions()
            stamp = time.perf_counter()
            self.pending = self.request()
            self.sample(pos, stamp)
        else:
            driver._positions()  # CheckedDriver records this and all settle reads.

    def validate(self, read, settled, record, stage):
        # Drain exactly one reply before a possible retry overwrites IMAGE.
        # Include both endpoints and any excursions, even if the arm returns.
        future, _ = self.pending
        record["trigger_lead_s"] = stage["settled_s"]-record["request_s"]
        self.sample(settled)
        while not future.done():
            wait([future], timeout=.035)
            if not future.done():
                self.sample(read())
        image = future.result()
        self.sample(read())
        times, rows = zip(*self.samples)
        record["encoder_delta"] = max(max(values)-min(values) for values in zip(*rows))
        exposure = record.get("exposure_s")
        if exposure is None or not stage["start"] + record["request_s"] <= exposure <= times[-1]:
            raise RuntimeError("Missing or stale wrist exposure timestamp")
        import numpy as np
        record["capture_raw"] = {k: float(np.interp(exposure, times, values))
                                 for k, values in zip(self.axes, zip(*rows))}
        return image


def _compensate_pixel(plan, record, pixel, target, jac2, cube):
    """J maps TCP motion to image motion. Keep the object's table XY fixed."""
    import numpy as np
    from desk_coordinates import FRONT_RAD
    current = plan.trace[-1]
    try:
        capture = plan.fk_cm(record["capture_raw"]).copy()
    finally:
        plan.fk_cm(current["raw"])  # Restore the mutable FK workspace.
    settled = np.asarray(current["fk_cm"])
    now = settled[:2]
    if (not np.isfinite([capture, settled]).all() or min(capture[2], settled[2]) <= -12
            or not valid_jacobian(jac2)):
        raise ValueError("Invalid pose compensation")
    at_capture = jac2 * (pixel_scale(capture[2]) / pixel_scale(2))
    # Project between measured poses. A stationary camera must give zero
    # shift even when the servos missed the commanded pan or nominal Z.
    at_settle = jac2 * (pixel_scale(settled[2]) / pixel_scale(2))
    if cube:
        at_capture = at_capture @ cube_frame(capture[:2])
        at_settle = at_settle @ cube_frame(now)
    target = np.asarray(target)
    obj = capture[:2] + np.linalg.solve(at_capture, target - pixel)
    projected = target - at_settle @ (obj - now)
    desk = cube_frame((math.cos(FRONT_RAD), math.sin(FRONT_RAD))) @ obj
    record.update(pose_compensated=True, accepted_early=True, capture_fk_cm=capture.tolist(),
                  current_fk_xy_cm=now.tolist(), object_desk_xy_cm=desk.tolist(),
                  capture_pixel=list(pixel), projected_pixel=projected.tolist())
    return projected


def _alignment_positions(read, axes, *, timeout=.40):
    # The driver already settles after streaming and any trim. Check for
    # residual motion with consecutive encoder reads before accepting a frame.
    deadline = time.monotonic() + timeout
    first = read().copy()
    second = read().copy()
    while True:
        current = read().copy()
        if all(max(first[k], second[k], current[k]) -
               min(first[k], second[k], current[k]) <= 1 for k in axes):
            return current
        if time.monotonic() >= deadline:
            raise RuntimeError("Wrist still moving after alignment")
        first, second = second, current


# Desktop heights in cm for a 5 cm deep box.
PLACE_TRAVEL_Z = 9
PLACE_MIN_TRAVEL_Z = 7.5  # 6 cm box plus 1.5 cm clearance, in cm.
PLACE_RELEASE_Z = 7
# 9 cm opening and 3 cm cube give 3 cm per side. Reserve 2 cm for
# alignment, rotation and grasp offset at release.
PLACE_BOX_XY_TOL = 1.00
PLACE_Z_TOL = .60
PLACE_MAX_XY_TRIM = 2.0  # Limit both measured error and cumulative XY offset (cm).
PLACE_MAX_Z_TRIM = 2.0  # Bound cumulative command offset to the 7–9 cm travel span.


def _settled(read, axes, deadline, *, interval=.035, spread=2, ready=None, wait=None, prior=()):
    """Four spaced samples. Optional history is for unfiltered placement reads."""
    samples = []
    if prior and ready is None:
        # Count backwards from a mandatory fresh post-stream read. Discard
        # stale history and never count two reads from the same frame.
        latest = time.monotonic()
        cutoff = latest - interval
        for stamp, pos in reversed(prior):
            if latest - stamp > .20 or len(samples) == 3:
                break
            if stamp <= cutoff:
                samples.insert(0, pos)
                cutoff = stamp - interval
    while True:
        current = read()
        if current is None or (ready is not None and not ready(current)):
            samples.clear()
        else:
            samples = samples[-3:] + [current.copy()]
        if len(samples) == 4 and all(
                max(s[k] for s in samples) - min(s[k] for s in samples) <= spread
                for k in axes):
            return samples[-1]
        now = time.monotonic()
        if now >= deadline:
            return None
        if wait is None:
            time.sleep(min(interval, deadline - now))
        else:
            wait(min(deadline, now + interval))


def _join_place(plan, first, second, *, lifting=False, low=False, cap=None,
                clearance=PLACE_MIN_TRAVEL_Z):
    """Overlap checked ramps on vertical lifts or at travel height, without changing either endpoint."""
    import numpy as np
    from direct_frames import MAX_SPEED, RATE, UnsafePath, ws

    a, b = np.asarray(first), np.asarray(second)
    if not np.array_equal(a[-1], b[0]):
        raise UnsafePath("Disconnected placement legs")
    arm = plan.arm
    limit = min(round(.55 * RATE), (len(a)-1)//2, (len(b)-1)//2)
    if cap is not None:
        limit = min(limit, cap)
    for n in range(limit, 1, -2):
        blend = (a[-n-1:] + (b[:n+1] - b[0])).round(6)
        rows = np.vstack((a[:-n-1], blend, b[n+1:]))
        if (abs(np.diff(rows, axis=0)).max()*RATE > MAX_SPEED or
                abs(np.diff(rows, n=2, axis=0)).max()*RATE**2 > ws.ACCELERATION):
            continue
        if np.any((blend < np.rad2deg(arm.lower[:4])-1e-6) |
                  (blend > np.rad2deg(arm.upper[:4])+1e-6)):
            continue
        poses = np.column_stack((np.deg2rad(blend), np.full(len(blend), plan.roll)))
        try:
            for pose, next_pose in zip(poses, poses[1:]):
                plan.check_edge(pose, next_pose, low=low)
            # Only the pickup lift may blend below travel clearance.
            # Keep pan fixed and reject any dip at the rounded corner.
            if lifting and np.ptp(blend[:, 0]) > 1e-5:
                continue
            floor = -math.inf if lifting else clearance
            for pose in poses:
                arm.forward(pose)
                z = arm.tcp()[2]*100
                if not z >= floor:
                    break
                if lifting:
                    floor = z
            else:
                return rows.tolist()
        except ValueError:
            continue
    # Even a short or unblendable leg shares one frame and one driver stream.
    return first + second[1:]


def _release_position(bus):
    try:
        value = bus.read("Present_Position", "gripper", normalize=False)
    except RuntimeError as exc:
        if "Overload" not in str(exc):
            raise
        return None
    if type(value) is not int or not 563 <= value <= 2047:
        raise ValueError("Invalid gripper encoder feedback")
    return {"gripper": value}


def _place_leg(plan, start, end, *, low=False):
    import numpy as np
    from direct_frames import MAX_SPEED, RATE, UnsafePath, _minimum_jerk, _check_leg

    if np.max(abs(end - start)) > 45:
        raise UnsafePath("Discontinuous placement")
    plan.check_edge(np.r_[np.deg2rad(start), plan.roll],
                    np.r_[np.deg2rad(end), plan.roll], low=low)
    rows = _minimum_jerk(start, end, MAX_SPEED, RATE)
    _check_leg(plan.arm, rows, RATE)
    return rows.tolist()


def _pickup_lift(plan, pickup, start, z=PLACE_TRAVEL_Z):
    """Solve a carry waypoint at fixed XYZ, preferring a level wrist."""
    import numpy as np
    from grasp_path import LEVEL

    arm = plan.arm
    target = np.array([[*pickup, z]]) / 100
    geometry = arm.roll_geometry(plan.roll)
    # Allow up to 10 degrees of tilt from mid-height through transfer.
    for tilt in range(11):
        choices = [q for _, qs in arm.inverse(target, plan.roll, *geometry,
                                               np.deg2rad(LEVEL - tilt), 1) for q in qs]
        if choices:
            q = min(choices, key=lambda q: np.max(abs(np.rad2deg(q[:4]) - start)))
            arm.forward(q)
            if not np.linalg.norm(arm.tcp() - target[0]) <= 1e-5:
                raise ValueError("Pickup lift FK mismatch")
            return np.rad2deg(q[:4]), tilt
    raise ValueError(f"No safe lift IK at {pickup}, z={z}")


def _release_command_z(place, plan):
    # Ten loaded descents on 2026-12-17/18 missed low by 1.02-1.12 cm.
    # Apply partial feed-forward only at the calibrated box and wrist roll.
    roll_raw = round(plan.arm.mid[4] + plan.roll * 4095 / math.tau)
    if roll_raw == 1966 and math.dist(place, (16.98275, -10.56344)) < .01:
        return PLACE_RELEASE_Z + .9
    return PLACE_RELEASE_Z


def place_path(plan, pickup, place, contact, reset_frames):
    """Lift at the visually corrected pickup, then cross and descend at the box."""
    import numpy as np
    from direct_frames import (AXES, RATE, MAX_SPEED, blend_hover, hover_ik,
                               _minimum_jerk, _check_leg, UnsafePath, ws)

    arm = plan.arm
    arm.home[4] = plan.roll
    start = np.array([contact[k] for k in AXES])

    max_step_deg = 45

    def add_leg(end, low=False):
        nonlocal start
        rows = _place_leg(plan, start, end, low=low)
        start = end
        return rows

    lift_goal, tilt = _pickup_lift(plan, pickup, start)
    if tilt:
        from grasp_path import LOW_Z, MID_Z
        mid, mid_tilt = _pickup_lift(plan, pickup, start, MID_Z)
        if mid_tilt:
            # Retrace the level contact approach before changing pitch.
            lift = add_leg(hover_ik(arm, (*pickup, LOW_Z), start), low=True)
            lift = _join_place(plan, lift, add_leg(mid, low=True), lifting=True, low=True)
        else:
            lift = add_leg(mid, low=True)
        lift = _join_place(plan, lift, add_leg(lift_goal), lifting=True)
    else:
        lift = add_leg(lift_goal, low=True)
    lifted = start
    above_box = (*place, PLACE_TRAVEL_Z)
    across = hover_ik(arm, above_box, start)
    # Split on the same joint-space line. An XY midpoint can overshoot
    # elbow or wrist limits and force a reversal on the second half.
    count = max(1, math.ceil(np.max(abs(across - start)) / max_step_deg))
    waypoints = np.linspace(start, across, count + 1)[1:]
    # Keep the 45-degree geometric checks, but time the straight line once.
    for waypoint in waypoints:
        if np.max(abs(waypoint - start)) > max_step_deg:
            raise UnsafePath("Discontinuous placement")
        plan.check_edge(np.r_[np.deg2rad(start), plan.roll],
                        np.r_[np.deg2rad(waypoint), plan.roll])
        start = waypoint
    across = _minimum_jerk(lifted, start, MAX_SPEED, RATE).tolist()
    _check_leg(arm, np.asarray(across), RATE)
    for row in across:
        arm.forward(np.r_[np.deg2rad(row), plan.roll])
        if not arm.tcp()[2] * 100 >= PLACE_MIN_TRAVEL_Z:
            raise UnsafePath("Insufficient transfer clearance")
    down = add_leg(hover_ik(arm, (*place, _release_command_z(place, plan)), start))
    # Retrace the two box legs before rejoining the original reset path.
    start = lifted
    rejoin = add_leg(np.asarray(reset_frames[-1]))
    # Both corners must clear the rim, including when lift pitch changes.
    half_cross = (len(across)-1)//2
    # Reserve more than the observed 1.12 cm sag as pan begins.
    carry = _join_place(plan, lift, across, clearance=PLACE_MIN_TRAVEL_Z + 1.15)
    outbound = _join_place(plan, carry, down, cap=half_cross)
    # Preserve the exact measured folded rows and keep the rise vertical
    # until measured clearance permits the first sideways command.
    try:
        reset = blend_hover(plan, reset_frames, lifted)[::-1]
    except UnsafePath:
        reset = rejoin + reset_frames[-2::-1]
    paths = outbound, down[::-1], _join_place(plan, across[::-1], reset)
    # Include unblended waypoint seams in the acceleration check.
    for rows in paths:
        if np.any(abs(np.diff(rows, n=2, axis=0)) * RATE**2 > ws.ACCELERATION):
            raise UnsafePath("Placement acceleration too high")
    return paths


def _check_alignment_edge(plan, start, end, verified_contact):
    """Keep the table margin above the physically verified pickup pose."""
    import numpy as np
    from direct_frames import AXES, OPEN_RAW, CLOSED_RAW, ws
    from grasp_path import UnsafeIntermediatePath

    if verified_contact is None:
        return plan.check_edge(start, end)

    # Retain the vertical path's full non-jaw table and self-collision checks.
    # The LEVEL fingertips extend below the TCP. Only a jaw geom already
    # below the model floor at verified contact can use that relative datum.
    plan.check_edge(start, end, low=True)
    arm = plan.arm
    reference = np.r_[np.deg2rad([verified_contact[k] for k in AXES]), plan.roll]
    jaws = (arm.gripper, arm.model.body("moving_jaw_so101_v1").id)
    count = max(1, int(np.ceil(max(abs(end - start)) / ws.EDGE_STEP)))

    def jaw_gaps():
        for c in arm.data.contact:
            if arm.floor in (c.geom1, c.geom2):
                geom = c.geom2 if c.geom1 == arm.floor else c.geom1
                if arm.model.geom_bodyid[geom] in jaws:
                    yield geom, float(c.dist)

    try:
        for raw in (OPEN_RAW, CLOSED_RAW):
            arm.data.qpos[arm.qpos[-1]] = (raw - arm.mid[-1]) * ws.TICK
            floor = {}
            arm.forward(reference)
            for geom, gap in jaw_gaps():
                floor[geom] = min(floor.get(geom, 0.), gap)
            contact_z = arm.tcp()[2]
            for pose in np.linspace(start, end, count + 1):
                arm.forward(pose)
                for geom, gap in jaw_gaps():
                    if not gap - floor.get(geom, 0.) >= ws.TABLE_GAP:
                        raise UnsafeIntermediatePath("Insufficient jaw clearance during alignment")
                if not arm.tcp()[2] >= contact_z + ws.TABLE_GAP:
                    raise UnsafeIntermediatePath("Insufficient TCP clearance during alignment")
    finally:
        arm.data.qpos[arm.qpos[-1]] = arm.jaw


def _checked_correction(plan, command, low, base, delta, contact_z, place, frames,
                        *, measured=None, min_z=2, placements=None, table_verified=False):
    """Plan a complete move before leaving the current alignment height."""
    import numpy as np
    from direct_frames import AXES, UnsafePath
    from grasp_path import LOW_Z, CLEARANCE_Z, UnsafeIntermediatePath

    def pose(goal):
        return np.r_[np.deg2rad([goal[k] for k in AXES]), plan.roll]

    # The rebase is fixed. Both endpoints of the shortened travel must
    # respect the original cap, including when the correction opposes it.
    span = np.linalg.norm(base + delta - command)
    last_error = None
    seeds = {LOW_Z: low}
    # Exhaust safe shorter moves at this height before considering a lift.
    for z in (LOW_Z, CLEARANCE_Z, 4):
        if z < min_z:
            continue
        blocked = False
        for fraction in (1., .9, .8, .7, .6, .5, .4, .3, .2, .1, .05, .025):
            step = delta * fraction
            if fraction < .1 and np.linalg.norm(step) < .1:
                break  # Don't consume a visual iteration on a sub-millimetre retry.
            point = base + step
            if np.linalg.norm(point - command) > span + 1e-9:
                continue
            try:
                for height in range(LOW_Z + 1, z + 1):
                    if height not in seeds:
                        seeds[height] = plan.solve(command, height, seeds[height - 1])
                up = seeds[z]
                if z == 4:
                    # solve() needs a vertical seed above the lateral levels.
                    seed = plan.solve(point, CLEARANCE_Z, seeds[CLEARANCE_Z], lateral=True)
                    across = plan.solve(point, z, seed)
                else:
                    across = plan.solve(point, z, up, lateral=True)
                start, end = pose(up), pose(across)
                if np.max(abs(np.rad2deg(end - start))) > 45:
                    raise ValueError("Discontinuous alignment")
                adjusted = across if z == LOW_Z else plan.solve(point, LOW_Z, across)
                contact = plan.solve(point, contact_z, adjusted)
                reference = contact if table_verified else None
                _check_alignment_edge(plan, start, end, reference)
                if measured is not None and z == min_z:
                    _check_alignment_edge(plan, measured, end, reference)
            except UnsafeIntermediatePath as exc:
                blocked = True
                last_error = exc
                continue
            except (ValueError, UnsafePath) as exc:
                last_error = exc
                continue
            if place is not None:
                try:
                    # Only the nominal carry/reset path is invariant across
                    # raises. Always check the measured lateral edge above.
                    key = (tuple(point), tuple(contact[k] for k in AXES), plan.roll)
                    if placements is None or key not in placements:
                        paths = place_path(plan, point, place, contact, frames)
                        if placements is not None:
                            placements[key] = paths
                except (ValueError, UnsafePath) as exc:
                    last_error = exc
                    continue
            return step, seeds, z, across, adjusted, contact
        if not blocked:
            break
    raise ValueError("No safe correction through contact and return") from last_error


def _align_release(plan, place, rise, read, stream, result, *, prior=()):
    """Return the checked exit path only after measured XYZ passes both tolerances."""
    import numpy as np
    from direct_frames import hover_ik
    from grasp_path import MAX_CORRECTIONS

    result["place_stage"] = "release_check"
    raw = _place_feedback(read, prior, result)
    result["place_trace_cm"] = []
    result["place_checks"] = []
    target = np.array([*place, PLACE_RELEASE_Z], dtype=float)
    command = target.copy()
    command[2] = _release_command_z(place, plan)
    max_trims = min(2, MAX_CORRECTIONS)
    for attempt in range(max_trims + 1):
        actual = plan.fk_cm(raw)
        error = target - actual
        xy = float(np.linalg.norm(error[:2]))
        dz = float(error[2])
        result["place_trace_cm"].append(actual.tolist())
        result["place_checks"].append(dict(
            stage="down" if not attempt else "xyz_trim", attempt=attempt,
            expected_cm=target.tolist(), command_cm=command.tolist(),
            command_z_cm=float(command[2]),
            xy_error_cm=xy, xy_tol_cm=PLACE_BOX_XY_TOL,
            z_error_cm=abs(dz), error_cm=error.tolist(), raw=dict(raw)))
        if (not np.isfinite(error).all() or xy > PLACE_MAX_XY_TRIM or
                abs(dz) > PLACE_MAX_Z_TRIM):
            raise RuntimeError(f"Unsafe release position: {actual}, box={place}")
        if (xy <= PLACE_BOX_XY_TOL and
                PLACE_RELEASE_Z - PLACE_Z_TOL <= actual[2] <= PLACE_RELEASE_Z + PLACE_Z_TOL):
            return rise
        if attempt == max_trims:
            raise RuntimeError(f"Release correction limit reached: {actual}, box={place}")

        # Offset the previous command to cancel persistent loaded-arm bias.
        command += error
        offset = command - target
        if np.linalg.norm(offset[:2]) > PLACE_MAX_XY_TRIM:
            raise RuntimeError(f"Unsafe release XY correction: {command}, box={place}")
        if abs(offset[2]) > PLACE_MAX_Z_TRIM:
            raise RuntimeError(f"Unsafe release height: {actual}, box={place}")
        start = np.asarray(rise[0])
        # The outbound path was planned on a separate arm model.
        # Use the same locked roll for trim IK and measured FK.
        plan.arm.home[4] = plan.roll
        goal = hover_ik(plan.arm, tuple(command), start)
        trim = _place_leg(plan, start, goal)
        # Precheck the direct return so opening never retraces the trim.
        rise = _place_leg(plan, goal, np.asarray(rise[-1]))
        stream("release_xyz_trim", trim, raw)
        result["place_stage"] = "release_check"
        raw = _place_feedback(read, prior, result)


def _place_feedback(read, prior, result):
    from direct_frames import AXES

    started = time.monotonic()
    raw = _settled(read, AXES, started + .5, prior=prior)
    result.setdefault("place_settle", []).append(dict(
        stage=result["place_stage"], tail_samples=len(prior),
        seconds=time.monotonic()-started, settled=raw is not None))
    if raw is None:
        raise RuntimeError("Unstable placement feedback at " + result["place_stage"])
    return raw


def _clear_box(plan, place, reset, read, stream, result, *, prior=()):
    """After opening, allow sideways return only from settled, measured clearance."""
    import numpy as np
    from direct_frames import hover_ik, ws
    from grasp_path import MAX_CORRECTIONS

    plan.arm.home[4] = plan.roll
    command_z = PLACE_TRAVEL_Z
    limit = min(2, MAX_CORRECTIONS)
    for attempt in range(limit + 1):
        result["place_stage"] = "clear_box_check"
        raw = _place_feedback(read, prior, result)
        actual = plan.fk_cm(raw)
        result["place_trace_cm"].append(actual.tolist())
        result["place_checks"].append(dict(
            stage="clear_box", attempt=attempt, command_z_cm=command_z,
            min_z_cm=PLACE_MIN_TRAVEL_Z, actual_cm=actual.tolist(), raw=dict(raw)))
        if not np.isfinite(actual).all():
            raise RuntimeError(f"Invalid box clearance: {actual}")
        start = plan.joints(raw)
        if actual[2] >= PLACE_MIN_TRAVEL_Z:
            # The driver interpolates from feedback to the original first row.
            # Check that lead-in too, especially after an extra lift.
            end = np.r_[np.deg2rad(reset[0]), plan.roll]
            plan.check_edge(start, end)
            steps = max(1, math.ceil(np.max(abs(end - start)) / ws.EDGE_STEP))
            for pose in np.linspace(start, end, steps + 1):
                plan.arm.forward(pose)
                if not plan.arm.tcp()[2] * 100 >= PLACE_MIN_TRAVEL_Z:
                    raise RuntimeError("Insufficient reset lead-in clearance")
            return raw

        if (attempt == limit or np.linalg.norm(actual[:2] - place) > PLACE_BOX_XY_TOL
                or actual[2] < PLACE_RELEASE_Z - PLACE_Z_TOL):
            raise RuntimeError(f"Insufficient box clearance: {actual}")
        # Hold measured XY while below clearance. Bound the accumulated extra
        # height even if the arm does not respond to the first correction.
        # Aim just above the threshold to retain level-wrist IK headroom.
        command_z += min(.4, PLACE_MIN_TRAVEL_Z + .25 - actual[2])
        if command_z > PLACE_TRAVEL_Z + PLACE_MAX_Z_TRIM:
            raise RuntimeError("Box lift correction limit exceeded")
        measured = np.rad2deg(start[:4])
        goal = hover_ik(plan.arm, (*actual[:2], command_z), measured)
        plan.check_edge(start, np.r_[np.deg2rad(goal), plan.roll])
        stream("clear_box_trim", _place_leg(plan, measured, goal), raw)


def execute(d, frames, hover, table_verified=False, *, place=None, hover_z=HOVER_Z, low_j=None,
            cube=False, capture_only=False, lying_cylinder=False):
    import numpy as np
    if not capture_only and not CALIBRATION_READY:
        raise RuntimeError("Wrist calibration required before grasp")
    from grasp_path import (MID_Z, LOW_Z, CLEARANCE_Z, DescentPlan, corrected_command,
                            XY_TOL, XY_ABORT, MAX_CORRECTIONS)
    from grasp_calibration import VERSION
    from direct_frames import AXES, OPEN_RAW, CLOSED_RAW, blend_hover, UnsafePath

    cube = cube or lying_cylinder
    contact_z = contact_height(cube, lying_cylinder=lying_cylinder)
    route = []

    options = dict(duration=1.0, rate=90, tolerance=15, timeout=20)
    max_compensation_cm = 2.4
    lowered = []
    result = dict(would_block=[], version=VERSION, recovery=[], detection_retries=0, table_verified=table_verified)
    close_attempted = False
    placement_failed = False
    motion_attempted = False
    vision = ThreadPoolExecutor(max_workers=2)
    observation = None

    frame_dir = HERE / "alignment_frames" / str(time.time_ns())

    def next_frame(kind):
        frames_saved = result.setdefault("alignment_frames", [])
        stem = frame_dir / f"{len(frames_saved)+1:03d}_{kind}"
        frames_saved.append(str(stem.relative_to(HERE)))
        return stem

    detection = {}
    if cube:
        result["lying_cylinder"] = lying_cylinder

    clock = time.perf_counter
    timings = result["alignment_timing"] = []
    active = None
    placements = {}

    shot_s = _recent_shot_s()

    def request_frame(stage, *, early=False):
        record = dict(early=early, trigger_lead_s=0., encoder_delta=None, accepted_early=False,
                      pose_compensated=False)
        stage.setdefault("frames", []).append(record)

        # Keep the line protocol on the main thread, serialized with driver prints.
        started = clock()
        before = _request_image()
        record["request_s"] = started-stage["start"]

        def capture_requested():
            nonlocal shot_s
            try:
                image = _receive_image(before, record)
                duration = record.get("shot_s")
                if duration and 0 < duration < math.inf:
                    shot_s = duration
                return image
            finally:
                record["camera_s"] = clock()-started
        return vision.submit(capture_requested), record

    def detect_frame(image, record):
        archive = next_frame("align")
        started = clock()
        try:
            options = {"quality": record} if record["early"] else {}
            pixel = read_pixel(image, mid=True, cube=cube, detection=detection, archive=archive,
                               **options)
            if record["early"] and record["edge_p995"] < 45:
                record["retry_reason"] = "low_sharpness"
                raise TargetMissing("Low edge contrast in moving frame")
            return pixel
        except TargetMissing:
            record.setdefault("retry_reason", "target_missing")
            raise
        finally:
            record["detect_s"] = clock()-started

    def plan_entry(endpoint, raw):
        # Isolate the mutable FK workspace from bus reads and preflight.
        model = DescentPlan(endpoint, raw, LOW_Z)
        model.arm.forward(np.r_[np.deg2rad(endpoint), model.roll])
        nominal = model.arm.tcp()[:2].copy() * 100
        return model, nominal, model.solve(nominal, contact_z, model.hover)

    def begin_motion(kind, *, observe=False, count=None):
        nonlocal active
        active = dict(kind=kind, start=clock())
        timings.append(active)
        stage = active

        def tail():
            stage["tail_s"] = clock()-stage["start"]

        if hasattr(d, "tail_callback"):
            d.tail_callback = tail

        early = None
        if observe and kind in ("entry", "lateral") and hasattr(d, "early_shot"):
            early = d.early_shot = _EarlyShot(
                AXES, shot_s, lambda: request_frame(stage, early=True), count)
            if kind == "entry":
                early.entry_goal = d._frame_target(tuple(AXES), outbound[0])
            stage["target_lead_s"] = early.lead

        def finish(positions):
            nonlocal observation
            if hasattr(d, "tail_callback"):
                d.tail_callback = None
            stage["settled_s"] = clock()-stage["start"]
            stage["encoder_s"] = stage["settled_s"]-stage["driver_s"]
            if "tail_s" in stage:
                stage["driver_tail_s"] = stage["driver_s"]-stage["tail_s"]
            if early is not None:
                d.early_shot = None
            if observe:
                image = None
                if early is not None and early.pending is not None:
                    _, record = early.pending
                    image = early.validate(d._positions, positions, record, stage)
                if image is None:
                    future, record = request_frame(stage)
                    observation = vision.submit(lambda: detect_frame(future.result(), record))
                else:
                    observation = vision.submit(detect_frame, image, record)
        return finish

    def lower(goal, previous, z, target, command, attempt, *, lateral_contact=None):
        lateral = lateral_contact is not None
        result["pending"] = dict(z=z, goal_deg=goal, command_cm=list(command))
        # Check the measured start as well as the driver's nominal goal-to-goal path.
        start = plan.joints(d._positions())
        end = np.r_[np.deg2rad([goal[k] for k in AXES]), plan.roll]
        span_deg = np.max(abs(np.rad2deg(start-end)))
        if span_deg > 45:
            raise ValueError("Discontinuous measured descent")
        if lateral:
            _check_alignment_edge(plan, start, end, lateral_contact if table_verified else None)
        else:
            plan.check_edge(start, end, low=z < MID_Z)
        lowered.append((previous, z))
        # Bound both the measured displacement and the nominal streamed move.
        mid_trim = cube and z == MID_Z and attempt > 0 and not lateral
        travel = max(span_deg, max(abs(goal[k] - previous[k]) for k in AXES))
        # Blend into the default duration instead of jumping to 1 s just above 9 deg.
        if lateral:
            duration = .20 + .04 * travel
            if cube and travel < 6:
                # Match the linear duration and its slope at six degrees.
                duration = .32 + travel ** 2 / 300 - .06 * (1 - travel / 6) ** 2
            else:
                duration = max(.38, duration)
        else:
            floor = .55 if z == contact_z else (.40 if mid_trim else .48)
            duration = max(floor, .30 + .045 * travel)
        if travel > 9:
            duration += .04 * (travel - 9)
        # Shorten small alignment moves only, tapering back to full time at 9°.
        if lateral and travel < 9:
            duration *= 1 - .08 * (1 - (travel / 9) ** 2) ** 2
        timing = dict(options, duration=min(options["duration"], duration))
        if lateral and "first_lateral_s" not in result:
            result["first_lateral_s"] = clock()-timings[0]["start"]
            if "tail_s" in timings[0]:
                result["entry_tail_to_lateral_s"] = result["first_lateral_s"]-timings[0]["tail_s"]
        finish = begin_motion("lateral" if lateral else f"z={z}", observe=z == LOW_Z)
        active["nominal_s"] = timing["duration"]
        print("descent", z, d.smooth_move_joints_deg(goal, **timing), flush=True)
        active["driver_s"] = clock()-active["start"]
        if lateral and z == LOW_Z:
            positions = _alignment_positions(d._positions, AXES)
        else:
            positions = _alignment_positions(d._positions, AXES, timeout=.5)
        finish(positions)
        fk = plan.record(z, goal, positions, target_cm=list(target),
                         command_cm=list(command), attempt=attempt)
        del result["pending"]
        return feedback(z, target, command, attempt, fk)

    def feedback(z, target, command, attempt, fk):
        error = np.subtract(target, fk[:2])
        distance = float(np.linalg.norm(error))
        plan.trace[-1].update(error_xy_cm=error.tolist(), distance_cm=distance)
        print(f"z={z} attempt={attempt} FK={fk.round(3)} XY error={distance:.3f} cm",
              flush=True)

        if not np.isfinite(fk).all() or not np.isfinite(distance):
            raise ValueError(f"Unexpected TCP at z={z}: {fk}")
        if np.max(abs(fk[:2] - hover)) > MAX_CM:
            raise ValueError(f"Measured TCP outside grasp envelope: {fk[:2]}")
        if not z - 2.5 <= fk[2] <= z + 1.0:
            warn(result, "height", z=z, actual_cm=float(fk[2]))
        if z < MID_Z and np.linalg.norm(command - fk[:2]) > max_compensation_cm + XY_ABORT:
            warn(result, "xy_bias", z=z, bias_cm=float(np.linalg.norm(command-fk[:2])))
        return error, distance

    def release(*, placing=False):
        d.monitor_disk = False
        for step in (RELEASE_RAW, OPEN_RAW):
            started = time.monotonic()
            try:
                d._bus.write("Goal_Position", "gripper", step, normalize=False)
            except RuntimeError as exc:
                if "Overload" not in str(exc):
                    raise
                result.setdefault("release_overload_ignored", []).append(step)
            # A stall or an overload must never authorize an early exit.
            deadline = time.monotonic() + .7
            if placing:
                # Once the release gap is reached, let the jaws finish opening
                # during the rise. Still check load and confirm opening below.
                settled = None
                while time.monotonic() < deadline:
                    pos = _release_position(d._bus)
                    if pos and pos["gripper"] >= RELEASE_RAW - 15:
                        settled = pos
                        break
                    time.sleep(.01)
            else:
                settled = _settled(
                    lambda: _release_position(d._bus), ("gripper",), deadline,
                    ready=lambda p: abs(p["gripper"] - step) <= 15)
            result.setdefault("release_waits", []).append(dict(
                goal=step, settled=settled is not None, seconds=time.monotonic()-started))
            try:
                load = d._bus.read("Present_Load", "gripper", normalize=False)
            except RuntimeError as exc:
                if "Overload" not in str(exc):
                    raise
                load = None
            if type(load) is int and abs(load) > 3000:
                raise RuntimeError(f"Gripper load {load} while opening")
        final = _release_position(d._bus)
        if final is None:
            final = _settled(lambda: _release_position(d._bus), ("gripper",),
                             time.monotonic() + .5, ready=lambda p: p["gripper"] >= 850)
        actual = final["gripper"] if final else None
        result["release_gripper_actual"] = actual
        if type(actual) is not int or actual < 850:
            raise RuntimeError(f"Gripper did not open, actual={actual}")

    def place_held():
        from direct_frames import RATE

        outbound, rise, reset = placement
        prior = []

        def stream(stage, rows, raw, *, low=False):
            result["place_stage"] = stage
            plan.check_edge(plan.joints(raw), np.r_[np.deg2rad(rows[0]), plan.roll], low=low)
            prior.clear()
            started = time.monotonic()
            if stage != "reset" and hasattr(d, "place_tail"):
                d.place_tail = (d._frame_target(AXES, rows[-1]), prior)
            try:
                d.stream_frames(rows, AXES, rate=RATE)
            finally:
                if hasattr(d, "place_tail"):
                    d.place_tail = None
                result.setdefault("place_streams", []).append(dict(
                    stage=stage, frames=len(rows), seconds=time.monotonic()-started))

        stream("to_box", outbound, d._positions(), low=True)
        lowered.clear()
        rise = _align_release(plan, place, rise, d._positions, stream, result, prior=prior)
        result["place_stage"] = "release"
        release(placing=True)
        result["placed"] = True
        stream("clear_box", rise, d._positions())
        raw = _clear_box(plan, place, reset, d._positions, stream, result, prior=prior)
        stream("reset", reset, raw)
        route.clear()  # The continuous return already includes the folded path.

    def rise_direct():
        if not lowered:
            return
        high = lowered[0][0]
        result["pending_rise"] = high
        start = plan.joints(d._positions())
        end = np.r_[np.deg2rad([high[k] for k in AXES]), plan.roll]
        plan.check_edge(start, end, low=lowered[-1][1] < MID_Z)
        # Join only completed grasps. Retain independent recovery on abort.
        if ("held" in result and len(route) == 1 and
                np.allclose(route[0][-1], np.rad2deg(end[:4]), atol=1e-6, rtol=0)):
            try:
                joined = blend_hover(plan, route[0], np.rad2deg(start[:4]))
            except UnsafePath:
                pass
            else:
                route[0] = joined
                return
        print("rise-direct", d.smooth_move_joints_deg(high, **options), flush=True)
        lowered.clear()
        result["recovery"].append(result.pop("pending_rise"))

    def compensate(command, target, error):
        new = corrected_command(command, error)
        if np.linalg.norm(new-target) > max_compensation_cm + 1e-9 or np.max(abs(new-hover)) > MAX_CM:
            warn(result, "encoder_limit", proposed_cm=new.tolist())
            return command
        return new

    def settle_mid(target, command, goal, previous, at_hover=False):
        for attempt in range(MAX_CORRECTIONS+1):
            if at_hover and attempt == 0:
                # Reuse the last hover measurement without sending another goal.
                sample = plan.trace[-1]
                sample.update(target_cm=list(target), command_cm=list(command), attempt=0)
                error, distance = feedback(MID_Z, target, command, 0, np.array(sample["fk_cm"]))
            else:
                error, distance = lower(goal, previous, MID_Z, target, command, attempt)
            if distance <= XY_TOL or attempt == MAX_CORRECTIONS:
                if distance > XY_ABORT:
                    warn(result, "mid_residual", z=MID_Z, distance_cm=distance, limit_cm=XY_ABORT)
                return goal, command
            updated = compensate(command, target, error)
            if np.array_equal(updated, command):
                return goal, command
            command = updated
            previous = goal
            goal = plan.solve(command, MID_Z, previous)

    try:
        if not capture_only:
            target_pixel, offset = teach_calibration(cube=cube)
        outbound = frames
        direct = False
        drift = None
        drift_job = None
        open_duration = 1.0
        print(PREPARE, flush=True)
        if table_verified and not capture_only and hover_z == MID_Z:
            from direct_frames import direct_frames, measured_rows
            raw = d._positions()
            # Still stream the open goal and let the driver check completion.
            # Only shorten the lead-in when the jaws are already near open.
            gap = abs(raw["gripper"] - OPEN_RAW)
            # Reduce idle frames near open, retaining the original timing beyond 20 ticks.
            open_duration = min(1.0, .40 + .01 * gap - .30 * max(0, 1 - gap / 20) ** 2)
            high = dict(zip(AXES, frames[-1]))
            try:
                candidate = direct_frames(*hover, LOW_Z, rate=90, for_hardware=True,
                                          current_raw=raw)
            except (UnsafePath, ValueError) as exc:
                # Keep the checked transfer and append only its vertical descent.
                # No intermediate settle, encoder trim or second stream lead-in.
                from reset_guard import verify_pose
                verify_pose(raw)
                preview = DescentPlan(frames[-1], raw, MID_Z)
                low_goal = preview.solve(hover, LOW_Z, high)
                candidate = blend_hover(preview, frames, [low_goal[k] for k in AXES])
                print("Continuous approach via hover:", exc, flush=True)
            # Keep the original reverse transfer and its exact folded rows.
            preview_plan = DescentPlan(candidate[-1], raw, LOW_Z)
            preview_contact = preview_plan.solve(hover, contact_z, preview_plan.hover)
            if place is not None:
                place_path(preview_plan, hover, place, preview_contact, frames)
            if np.max(np.abs(np.subtract(candidate[-1], frames[-1]))) > 45:
                raise ValueError("Discontinuous return lift")
            preview_plan.check_edge(
                np.r_[np.deg2rad(candidate[-1]), preview_plan.roll],
                np.r_[np.deg2rad(frames[-1]), preview_plan.roll], low=True)
            d.measured_rows.update(measured_rows(d.arm, candidate))
            outbound = candidate
            direct = True
        # Only the main thread touches the bus. Read history while opening.
        if table_verified and not capture_only and low_j is not None and (cube or not USE_BLUEBERRY):
            drift_job = vision.submit(recent_drift, hover, target_pixel, result, contact_z=contact_z)
        if direct:
            entry_job = vision.submit(plan_entry, outbound[-1], raw.copy())
        motion_attempted = True
        d.smooth_move_joints_raw({"gripper": OPEN_RAW}, duration=open_duration,
                                 rate=90, correction_limit=0)
        finish = begin_motion("entry", observe=direct, count=len(outbound))
        stream_report = d.stream_frames(outbound, AXES, rate=90)
        active["nominal_s"] = len(outbound)/90
        print("align" if direct else "hover", stream_report, flush=True)
        active["driver_s"] = clock()-active["start"]
        route.append(outbound)
        positions = _alignment_positions(d._positions, AXES, timeout=1.0)
        try:
            pitch = sum(outbound[-1][1:4])
            roll = positions["wrist_roll"]
            if not roll_locked(roll):
                raise ValueError(f"Unsafe wrist_roll: {roll}")
            finish(positions)
            if not direct:
                segment = hover_segment(frames[-1], *hover, roll, hover_z)
            if not direct and not np.allclose(segment[-1], frames[-1], rtol=0, atol=1e-9):
                print("coarse XY", d.stream_frames(segment, AXES, rate=90), flush=True)
                route.append(segment)
                _alignment_positions(d._positions, AXES, timeout=1.0)
            xy = tuple(map(float, hover))
            if capture_only:
                result.update(capture_only=True, hover_cm=(*xy, hover_z))
                result["image"] = str(fresh_image())
                return 0
            jac = initial_jacobian(hover_z)
            if low_j is not None:
                low_j = np.asarray(low_j, dtype=float)
                if not valid_jacobian(low_j):
                    warn(result, "jacobian", value=str(low_j.tolist()))
                    low_j = np.array(LOW_J)
                jac = low_j * (pixel_scale(hover_z) / pixel_scale(2))
            result.update(roll_raw=roll, pitch=pitch, align_target=target_pixel,
                          image_to_teach_offset_px=offset, hover_cm=(*xy, hover_z),
                          grasp_cm=(*xy, contact_z), jacobian=jac.tolist())
            if direct and roll == raw["wrist_roll"]:
                plan, command, contact = entry_job.result()
                plan.trace.clear()
                plan.record(LOW_Z, plan.hover, positions)
            elif direct:
                plan = DescentPlan(outbound[-1], positions, LOW_Z)
            else:
                plan = DescentPlan(route[-1][-1], d._positions(), hover_z)
            result["trace"] = plan.trace
            if direct:
                lowered.append((high, LOW_Z))
                route[0] = frames
                result["direct_align"] = True
                low = plan.hover
                # The preflight verified this endpoint at the initial roll.
                # Recompute its nominal XY at the settled roll so contact stays
                # vertical. Encoder tracking error belongs only in feedback.
                if roll != raw["wrist_roll"]:
                    plan.arm.forward(np.r_[np.deg2rad(outbound[-1]), plan.roll])
                    command = plan.arm.tcp()[:2] * 100
                    contact = plan.solve(command, contact_z, low)
                sample = plan.trace[-1]
                sample.update(target_cm=list(xy), command_cm=list(command), attempt=0)
                _, distance = feedback(LOW_Z, xy, command, 0, np.array(sample["fk_cm"]))
            else:
                mid = plan.hover if hover_z == MID_Z else plan.solve(xy, MID_Z, plan.hover)
                if table_verified:
                    planned_mid = mid.copy()
                    approach = plan.approach(xy, mid, contact_z)
        except Exception as exc:
            result["error"] = str(exc)
            print("No grasp:", exc, flush=True)
            return 2

        if not direct:
            mid, command = settle_mid(xy, np.array(xy), mid, plan.hover, at_hover=hover_z == MID_Z)
        if not table_verified:
            result["error"] = "Stopped at intermediate height: verify table clearance"
            print(result["error"], flush=True)
            return 2
        alignment = result["alignment"] = []
        frame = None
        command_j = np.asarray(COMMAND_J)
        if not direct:
            if mid != planned_mid or not np.array_equal(command, xy):
                approach = plan.approach(command, mid, contact_z)
            low, contact = approach
            _, distance = lower(low, mid, LOW_Z, xy, command, 0)
        if drift_job is not None:
            drift = drift_job.result()
        if drift is not None:
            result["initial_drift_cm"] = drift.tolist()
            print("initial descent drift cm", drift, flush=True)
        while True:
            if distance > XY_ABORT:
                warn(result, "low_residual", z=LOW_Z, distance_cm=distance, limit_cm=XY_ABORT)
            record = active["frames"][-1]
            try:
                pixel = observation.result()
                if record["early"]:
                    pixel = _compensate_pixel(plan, record, pixel, target_pixel,
                                              jac * (pixel_scale(2)/pixel_scale(hover_z)), cube)
            except TargetMissing:
                if not record["early"] and result["detection_retries"]:
                    raise
                result["detection_retries"] += 1
                if record["early"]:
                    future, record = request_frame(active)
                    pixel = detect_frame(future.result(), record)
                else:
                    pixel = fresh_pixel(mid=True, cube=cube, detection=detection, archive=next_frame("retry"))
            active["pixel_ready_s"] = clock()-active["start"]
            if teach_calibration(cube=cube) != (target_pixel, offset):
                raise ValueError("Teach calibration changed during grasp")
            fk_xy = np.array(plan.trace[-1]["fk_cm"][:2])
            # Learn in the axes of the preceding move, then solve at the new pan.
            learn = False
            if low_j is not None and alignment:
                prev = alignment[-1]
                motion = fk_xy - prev["fk_xy"]
                if cube:
                    motion = frame @ motion
                expected = prev["pixel"] + np.asarray(low_j) @ motion
                jump = float(np.linalg.norm(pixel - expected))
                learn = jump <= JUMP_PX and np.linalg.norm(motion) > .2
                if jump > JUMP_PX:
                    print("Pixel jump", pixel, "expected", expected, flush=True)
                    event = dict(first=list(map(float, pixel)), expected=expected.tolist(), jump_px=jump)
                    result.setdefault("pixel_jumps", []).append(event)
                    warn(result, "pixel_jump", **event, limit_px=JUMP_PX)
                    try:
                        confirmed = fresh_pixel(mid=True, cube=cube, detection=detection, archive=next_frame("recheck"))
                    except TargetMissing:
                        # A valid observation is still available at this same pose.
                        warn(result, "jump_recheck_missing", pixel=event["first"])
                        confirmed = None
                    if teach_calibration(cube=cube) != (target_pixel, offset):
                        raise ValueError("Teach calibration changed during grasp")
                    if confirmed is not None:
                        gap = float(np.linalg.norm(np.subtract(confirmed, pixel)))
                        event.update(confirmed=list(map(float, confirmed)), gap_px=gap)
                        pixel = confirmed
                        record["replaced_by_recheck"] = True
                        if gap >= RECHECK_PX:
                            warn(result, "recheck_gap", **event, limit_px=RECHECK_PX)
                        else:
                            learn = True
                if learn:
                    pixel_delta = np.subtract(pixel, prev["pixel"])
                    low_j = update_jacobian(low_j, motion, pixel_delta, low=True, log=result)
                    if cube and np.linalg.norm(motion) > .2:
                        # Separate bounded Broyden update for command response.
                        # Pan rebase takes up slack and is not part of the visual step.
                        command_j = update_jacobian(command_j, frame @ prev["delta_cm"],
                                                    pixel_delta, low=True, log=result)
                    jac = low_j * (pixel_scale(hover_z) / pixel_scale(2))
            # A consistent observation is required for every follow-up.
            retry_cube = cube and learn and moves_used(alignment) in (1, 2)
            if cube:
                frame = cube_frame(command)
            pan_lag = 0.
            if cube and not alignment and planar_outline(detection, lying_cylinder):
                command_j = cube_command_jacobian(command)
                pan_lag = excess_pan_lag(command, fk_xy)
            delta = alignment_step(pixel, target_pixel, jac, alignment, hover_z,
                                   drift_cm=drift, cube=cube, command_j=command_j,
                                   verify_only=bool(alignment) and not retry_cube,
                                   frame=frame, detection=detection, lying_cylinder=lying_cylinder,
                                   pan_lag_cm=pan_lag)
            sample = alignment[-1]
            result["would_block"].extend(sample.get("would_block", []))
            contact_target = fk_xy + sample["required_cm"]
            if np.max(abs(contact_target - hover)) > MAX_CM:
                raise ValueError(f"Target outside grasp envelope: {contact_target}")
            sample["fk_xy"] = fk_xy.tolist()
            sample["pose_compensated"] = record["pose_compensated"] and not record.get("replaced_by_recheck")
            measured_pixel = record["capture_pixel"] if sample["pose_compensated"] else pixel
            sample["raw_pixel"] = np.subtract(measured_pixel, offset).tolist()
            if delta is None:
                if not sample["aligned"]:
                    raise ValueError("Alignment incomplete at correction limit or invalid step")
                start = plan.trace[-1]
                if place is not None:
                    # Check the corrected pickup through release and reset
                    # before descending to contact. Keep FK state isolated.
                    result["place_cm"] = (*place, PLACE_RELEASE_Z)
                    started = time.monotonic()
                    key = (tuple(command), tuple(contact[k] for k in AXES), plan.roll)
                    placement = placements.get(key)
                    if placement is None:
                        model = DescentPlan(frames[-1], plan.trace[0]["raw"], hover_z)
                        placement = place_path(model, command, place, contact, frames)
                    result["place_plan_wait_s"] = time.monotonic() - started
                residual, distance = lower(contact, low, contact_z, contact_target, command, 0)
                end = plan.trace[-1]
                # Same nominal XY and pitch. Differences cancel common bias
                # and include the TCP displacement from actual pitch changes.
                measured = np.subtract(end["fk_cm"][:2], start["fk_cm"][:2])
                end.update(drift_cm=measured.tolist(), estimated_drift_cm=measured.tolist(),
                           contact_error_cm=residual.tolist(),
                           pitch_change_deg=end["pitch_deg"] - start["pitch_deg"])
                if np.linalg.norm(measured) > LOW_STEP:
                    warn(result, "contact_drift", drift_cm=measured.tolist(), limit_cm=LOW_STEP)
                if distance > CONTACT_TOL_CM:
                    warn(result, "contact_residual", distance_cm=distance, limit_cm=CONTACT_TOL_CM)
                break

            # On pan reversal the hover bias consumes part of the first move.
            # Match measured pan while preserving the commanded radius.
            base = command
            attempt = moves_used(alignment)
            if cube and attempt in (1, 2):
                tangent = np.array([-command[1], command[0]], dtype=float)
                radius = np.linalg.norm(tangent)
                if radius > 0:
                    tangent /= radius
                    pan_bias_cm = float((fk_xy - command) @ tangent)
                    measured_radius = np.linalg.norm(fk_xy)
                    if measured_radius > 0 and pan_bias_cm * float(delta @ tangent) > 0:
                        base = fk_xy * (radius / measured_radius)
                        if (abs(pan_bias_cm) > LOW_STEP or
                                np.linalg.norm(base - command) > LOW_STEP or
                                np.linalg.norm(base - xy) > max_compensation_cm or
                                np.max(abs(base - hover)) > MAX_CM):
                            raise ValueError("Pan rebase outside alignment envelope")
                        sample["pan_rebase_cm"] = (base - command).tolist()
                        # Spend spare travel on the first inward move only.
                        radial, lateral = frame @ delta
                        if attempt == 1 and radial <= -1.0 and abs(lateral) <= -radial:
                            travel = frame @ (base + delta - command)
                            limit = sample["step_limit_cm"]
                            if np.linalg.norm(travel) < limit - 1e-9:
                                room = math.sqrt(limit**2 - travel[1]**2) + travel[0]
                                extra = min(-.40 * radial, .92, room - 1e-9)
                                delta = delta - extra * frame[0]
                                sample["first_extra_radial_cm"] = float(-extra)
            candidate = base + delta
            # Include the pan rebase in this move's travel limit.
            span = np.linalg.norm(candidate - command)
            if cube and (span > sample["step_limit_cm"] or "pan_rebase_cm" in sample):
                step_j = np.asarray(sample["command_jacobian"])
                correction = target_pixel - np.asarray(pixel) - np.asarray(
                    sample["jacobian_z2"]) @ sample["predicted_drift_cm"]
                limit = sample["step_limit_cm"]
                if span > limit:
                    # Only travel beyond the pan rebase moves the image.
                    if sample.get("reverse_recovery"):
                        # Preserve the damped direction after taking up slack.
                        room = limit - np.linalg.norm(base - command)
                        if room <= 0:
                            raise ValueError("Pan rebase consumes recovery step")
                        travel = base - command + delta * (room / np.linalg.norm(delta))
                    else:
                        travel = limited_cube_command(
                            step_j, correction + step_j @ (base - command), limit)
                    if np.linalg.norm(travel - (base - command)) > limit:
                        travel = (candidate - command) * (limit / span)
                    candidate = command + travel
                    delta = candidate - base
                sample["delta_cm"] = delta.tolist()
                sample["expected_after_step_px"] = float(np.linalg.norm(correction - step_j @ delta))
            target_xy = np.add(xy, delta)
            if np.max(abs(np.array([candidate, target_xy]) - hover)) > MAX_CM:
                raise ValueError("Alignment outside hover envelope")
            # Replan from settled feedback after raising. Never assume a
            # nominally clear lateral edge is clear from the measured pose.
            placements.clear()
            height, up = LOW_Z, low
            while True:
                measured = plan.joints(d._positions())
                started = clock()
                step, seeds, travel_z, across, adjusted, contact = _checked_correction(
                    plan, command, low, base, delta, contact_z, place, frames,
                    measured=measured, min_z=height, placements=placements,
                    table_verified=table_verified)
                active["correction_s"] = clock()-started
                if travel_z == height:
                    break
                if height == CLEARANCE_Z:
                    sample["blocked_clearance_fk_cm"] = plan.trace[-1]["fk_cm"]
                height += 1
                lower(seeds[height], up, height, xy, command, attempt)
                up = seeds[height]
            if not np.array_equal(step, delta):
                sample["requested_delta_cm"] = delta.tolist()
                sample["delta_cm"] = step.tolist()
                candidate, target_xy = base + step, xy + step
                if "expected_after_step_px" in sample:
                    correction = np.subtract(target_pixel, sample["predicted_pixel"])
                    sample["expected_after_step_px"] = float(np.linalg.norm(
                        correction - np.asarray(sample["command_jacobian"]) @ step))
            if travel_z != LOW_Z:
                sample["travel_z"] = travel_z
                lower(across, up, travel_z, target_xy, candidate, attempt, lateral_contact=contact)
                _, distance = lower(adjusted, across, LOW_Z, target_xy, candidate, attempt)
            else:
                _, distance = lower(adjusted, low, LOW_Z, target_xy, candidate, attempt, lateral_contact=contact)
            low, command, xy = adjusted, candidate, target_xy
            result["grasp_cm"] = (*xy.tolist(), contact_z)
        if place is not None:
            plan.arm.home[4] = plan.roll
        plan.joints(d._positions())
        result["preclose_voltage"] = min(d._read("Present_Voltage", 255).values()) / 10
        if result["preclose_voltage"] < 4.5:
            raise RuntimeError("Low voltage before closing")
        close_attempted = True
        d._bus.write("Goal_Position", "gripper", CLOSED_RAW, normalize=False)
        # Lift once the jaws settle, retaining the original wait for a slow close.
        deadline = time.monotonic() + 1.5
        # Collect the four stability samples during the minimum closing time.
        time.sleep(.60)
        samples = []
        while True:
            actual = d._bus.read("Present_Position", "gripper", normalize=False)
            if type(actual) is not int or not 563 <= actual <= 2047:
                raise ValueError("Invalid gripper encoder feedback")
            samples = samples[-3:] + [actual]
            remaining = deadline - time.monotonic()
            if remaining <= 0 or (remaining <= .75 and len(samples) == 4
                                  and max(samples) - min(samples) <= 1):
                break
            time.sleep(min(.05, remaining))
        print(f"gripper_actual={actual} held={actual > HELD_THRESHOLD}", flush=True)
        result.update(gripper_actual=actual, held=actual > HELD_THRESHOLD)
        d.monitor_disk = result["held"]
        if place is not None and result["held"]:
            placement_failed = True
            place_held()
            placement_failed = False
        return 0 if result["held"] else 3
    except Exception as exc:
        result["error"] = repr(exc)
        print("Grasp aborted:", exc, flush=True)
        if "pending_rise" in result:
            raise
        return 2
    finally:
        if hasattr(d, "tail_callback"):
            d.tail_callback = None
        if hasattr(d, "early_shot"):
            d.early_shot = None
        try:
            if placement_failed:
                # Last powered goals remain active. The reset route is unsafe
                # from an unknown transfer pose, even after a successful release.
                result.update(returned=False, recovery_error=result.get("error"),
                              manual_recovery_required=True)
                print("Placement stopped. Retaining last targets. Check arm and grip before recovery.", flush=True)
            elif "pending_rise" in result:
                # Preserve the original exception and do not retry a failed lift.
                result.update(returned=False, recovery_error=repr(sys.exc_info()[1]))
            else:
                if not result.get("placed"):
                    rise_direct()
                if route:
                    print("return", d.stream_frames(route[0][::-1], AXES, rate=90), flush=True)
                    if "pending_rise" in result:
                        lowered.clear()
                        result["recovery"].append(result.pop("pending_rise"))
                if motion_attempted and hasattr(d, "verify_return"):
                    d.verify_return()
                if close_attempted and not result.get("placed"):
                    release()
                result["returned"] = True
        except BaseException as exc:
            result["returned"] = False
            result.setdefault("recovery_error", repr(exc))
            raise
        finally:
            vision.shutdown(wait=True)
            with LOG.open("a", encoding="utf-8") as out:
                print(json.dumps(dict(result, timestamp=time.time())), file=out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("x", type=float, nargs="?", help="Desktop cm, positive forward")
    parser.add_argument("y", type=float, nargs="?", help="Desktop cm, negative right")
    parser.add_argument("--place", nargs=2, type=float, metavar=("X", "Y"),
                        help="Box center in desktop cm, transfer at z=9 and release at z=7")
    # A cylinder on its side can appear rectangular in the wrist image.
    parser.add_argument("--lying-cylinder", action="store_true",
                        help=f"Use cube alignment for a horizontal cylinder at z={LYING_CYLINDER_CONTACT_CM} cm")
    parser.add_argument("--cube", action="store_true",
                        help=f"Align one black/red/blue cube, rectangle or cylinder at z={CUBE_CONTACT_CM} cm")
    parser.add_argument("--capture-only", action="store_true",
                        help="Move to fixed model (23, 3, 5) cm, capture wrist_cam.jpg and return")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--detect", type=Path, metavar="IMAGE",
                      help="Offline JSON detections with color, shape and center_px [x, y]")
    mode.add_argument("--offline", help="Preview path and first correction from a z=2 JPEG", nargs="?", type=Path, const=IMAGE, metavar="JPEG")
    mode.add_argument("--real", action="store_true")
    mode.add_argument("--offline-z2", nargs="?", type=Path, const=IMAGE, metavar="JPEG",
                      help="Check a 2 cm frame without camera, IK or serial access")
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--table-verified", action="store_true",
                        help="Allow descent below z=5 only after verifying physical table clearance")
    args = parser.parse_args()
    if args.place is not None:
        if args.capture_only or not (args.real or args.offline):
            parser.error("--place requires grasp mode with --real or --offline")
        if not all(map(math.isfinite, args.place)):
            parser.error("Box coordinates must be finite")
    if args.detect is not None:
        if args.capture_only or args.worker:
            parser.error("--detect only accepts saved images")
        import cv2
        import numpy as np
        try:
            data = np.frombuffer(args.detect.read_bytes(), np.uint8)
            image = cv2.imdecode(data, cv2.IMREAD_COLOR) if data.size else None
            print(json.dumps(detect_objects(image)))
        except (OSError, ValueError, cv2.error) as exc:
            parser.error(str(exc))
        return
    cube = args.cube or args.lying_cylinder
    if args.capture_only:
        if args.offline or args.offline_z2:
            parser.error("--capture-only requires the authorized camera workflow")
        if (args.x, args.y) not in ((None, None), (23, 3)):
            parser.error("--capture-only uses fixed coordinates 23 3")
        args.real = True
        args.x, args.y = 23, 3
    elif not (args.real or args.offline or args.offline_z2) or None in (args.x, args.y):
        parser.error("Specify x y and --real, --offline or --offline-z2")
    if not all(map(math.isfinite, (args.x, args.y))):
        parser.error("Coordinates must be finite")
    if args.real and not args.capture_only and not CALIBRATION_READY:
        parser.error("Recalibrate teach pixels, LOW_J, COMMAND_J and level pitch first")
    if args.real and not args.worker:
        if Path(sys.executable) != AUTHORIZED:
            parser.error(f"Launch --real from PowerShell with {AUTHORIZED}")
        return supervise(args.x, args.y, args.table_verified, place=args.place, cube=cube, capture_only=args.capture_only, lying_cylinder=args.lying_cylinder)
    if args.worker and (not args.real or Path(sys.executable) != PROJECT or sys.stdin.isatty()):
        parser.error("Internal worker requires the supervisor")

    contact_z = contact_height(cube, lying_cylinder=args.lying_cylinder)
    # Supervisor forwards desktop inputs unchanged. Keep the fixed camera pose.
    hover = (args.x, args.y) if args.capture_only else desk_to_model(args.x, args.y)
    place = desk_to_model(*args.place) if args.place is not None else None
    if (args.offline or args.offline_z2) and not CALIBRATION_READY:
        print("Legacy calibration for offline replay only. Re-teach before motion.")
    detection = {}
    def preview_step(pixel, target, drift):
        return alignment_step(pixel, target, LOW_J, [], 2, drift_cm=drift, cube=cube,
                              command_j=(cube_command_jacobian(hover) if cube and
                                         planar_outline(detection, args.lying_cylinder) else COMMAND_J),
                              detection=detection, lying_cylinder=args.lying_cylinder,
                              frame=cube_frame(hover) if cube else None)

    if args.offline_z2:
        target, offset = teach_calibration(cube=cube)
        pixel = read_pixel(args.offline_z2, mid=True, cube=cube, detection=detection)
        print("raw_pixel", tuple(a-b for a,b in zip(pixel, offset)))
        drift = None if USE_BLUEBERRY and not cube else recent_drift(hover, target, contact_z=contact_z)
        delta = preview_step(pixel, target, drift)
        print("aligned" if delta is None else f"first correction (cm) {delta}")
        return 0

    from direct_frames import direct_frames

    print("hover_cm", (*hover, HOVER_Z), flush=True)
    if args.offline:
        raw = json.loads((HERE / "reset_pose.json").read_text())["position"]
        try:
            frames = direct_frames(*hover, HOVER_Z, rate=90, roll_raw=raw["wrist_roll"])
            from grasp_path import DescentPlan
            endpoint = frames[-1]
            print("hover at reset roll", endpoint)
            plan = DescentPlan(endpoint, raw)
            mid = plan.hover
            approach = plan.approach(hover, mid, contact_z)
            print("reset roll simulation", mid, *approach)
            if place is not None:
                legs = place_path(plan, hover, place, approach[-1], frames)
                print("place model cm", place, "travel/release z", PLACE_TRAVEL_Z,
                      PLACE_RELEASE_Z, "to_box/clear_box/reset frames", list(map(len, legs)))
            if not cube:
                print("WARNING: z=0 intersects simulated floor")
            target, _ = teach_calibration(cube=cube)
            pixel = read_pixel(args.offline, mid=True, cube=cube, detection=detection)
            drift = None if USE_BLUEBERRY and not cube else recent_drift(hover, target, contact_z=contact_z)
            delta = preview_step(pixel, target, drift)
            print("aligned" if delta is None else f"first correction (cm) {delta}")
        except Exception as exc:
            print("No grasp:", exc)
            return 2
        return 0

    if not args.capture_only:
        teach_calibration(cube=cube)  # Fail before connecting or enabling torque.
        if args.table_verified:
            import cv2  # Load the detector before motion, off the first frame's path.
    from real_driver import RealDriver

    class CheckedDriver(RealDriver):
        monitor_disk = False
        place_tail = None
        tail_callback = None
        early_shot = None
        _settle_axes = ()

        def smooth_move_joints_raw(self, targets, *, duration, rate=60, **options):
            # RealDriver marks every 90 Hz frame wait with frame90=True.
            # Only its post-stream / post-trim waits are unmarked here.
            if self.early_shot is not None and rate == 90:
                # Match RealDriver's half-cosine step bound.
                span = max(abs(v-self._goals[k]) for k, v in targets.items())
                self.early_shot.count = max(1, math.ceil(duration*rate),
                                            math.ceil(math.pi*span/(2*self.max_step_raw)))
            self._settle_axes = tuple(targets) if rate == 90 else ()
            try:
                return super().smooth_move_joints_raw(
                    targets, duration=duration, rate=rate, **options)
            finally:
                self._settle_axes = ()

        def _wait_until(self, end, *, frame90=False):
            wait = super()._wait_until
            if frame90 and self.place_tail is not None:
                # Same bus thread and motion lock. Leave due voltage polls
                # priority and let the driver shift late frames as usual.
                goal, history = self.place_tail
                now = time.monotonic()
                if (end-now >= .006 and end < self._next_poll
                        and (not history or now-history[-1][0] >= .035)
                        and all(abs(self._goals[k]-v) <= 2 for k, v in goal.items())):
                    self._check()
                    sample = self._positions()
                    history.append((time.monotonic(), sample))
            if frame90 and self.early_shot is not None:
                self._check()
                self.early_shot.frame(self, end)
            # Both 90 Hz paths use the first unmarked wait after the last write.
            if not frame90 and self.tail_callback is not None:
                callback, self.tail_callback = self.tail_callback, None
                callback()
                if not self._settle_axes:
                    # Use slack in the final frame, without shortening its deadline.
                    wait(time.monotonic())
                    if time.monotonic() < end:
                        self._positions()

            axes = self._settle_axes
            if frame90 or not axes:
                return wait(end, frame90=frame90)
            # Keep stop/deadline/voltage polling inside the driver's motion lock.
            # Fall back to the full settle budget for large static errors.
            wait(time.monotonic())
            _settled(self._positions, axes, end, spread=1, wait=wait,
                     ready=lambda p: all(abs(p[k]-self._goals[k]) <= 15 for k in axes))
            wait(time.monotonic())

        def _positions(self):
            pos = super()._positions()
            if not roll_locked(pos["wrist_roll"]):
                raise RuntimeError(f"Unsafe roll: {pos}")
            if self.monitor_disk and pos["gripper"] <= HELD_THRESHOLD:
                raise RuntimeError(f"Possible disk loss: {pos}")
            if self.early_shot is not None:
                self.early_shot.sample(pos)
            return pos

        def _voltage(self, threshold):
            super()._voltage(threshold)
            self._poll_interval = .10
            self._next_poll = min(self._next_poll, time.monotonic()+.10)
            if self._powered:
                self._positions()

        def _halt(self):
            # Stop streaming, retaining the last powered targets including grip.
            self._halted = True

        def verify_return(self):
            from direct_frames import AXES
            from reset_guard import verify_hold, verify_pose

            def at_reset(pos):
                try:
                    verify_pose(pos)
                except ValueError:
                    return False
                return True

            if _settled(self._positions, AXES, time.monotonic() + .6, ready=at_reset) is None:
                raise RuntimeError("Return encoders did not settle at reset")
            verify_hold(self._bus)

    d = CheckedDriver(port="COM7", enable_real=True, margin=5, start_voltage=5.0, stop_voltage=4.5)
    d.connect()
    try:
        from direct_frames import hardware_frames
        frames = hardware_frames(d, *hover, HOVER_Z)
        return execute(d, frames, hover, args.table_verified, place=place, low_j=LOW_J,
                       cube=cube, capture_only=args.capture_only, lying_cylinder=args.lying_cylinder)
    finally:
        d._bus.port_handler.closePort()


if __name__ == "__main__":
    sys.exit(main())

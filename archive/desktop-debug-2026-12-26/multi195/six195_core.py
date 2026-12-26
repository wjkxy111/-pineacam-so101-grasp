"""松果CAM全局视觉核心：纯Python，无numpy/Pillow依赖。

输入是MaixPy find_blobs得到的色块字典；输出候选物块和桌面坐标。
坐标约定与现有SO-101桌面坐标一致：x向前为正，y向左为正、向右为负，单位cm。
大模型只选择candidate_id，绝不生成坐标。
"""
import math

WORKSPACE = {"x_min": 8.0, "x_max": 28.0, "y_min": -16.0, "y_max": 16.0}


def solve_linear(a, b):
    """高斯消元，解小规模线性方程组。"""
    n = len(b)
    m = [row[:] + [b[i]] for i, row in enumerate(a)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(m[r][col]))
        if abs(m[pivot][col]) < 1e-12:
            raise ValueError("标定点退化：四点不能共线，机位也不能正对桌面边缘")
        m[col], m[pivot] = m[pivot], m[col]
        div = m[col][col]
        m[col] = [v / div for v in m[col]]
        for r in range(n):
            if r == col:
                continue
            factor = m[r][col]
            if factor:
                m[r] = [v - factor * pv for v, pv in zip(m[r], m[col])]
    return [m[i][-1] for i in range(n)]


def solve_homography(pixel_pts, desk_pts):
    """由至少4组像素点->桌面cm点求单应性矩阵；多于4点时用正规方程最小二乘。"""
    if len(pixel_pts) != len(desk_pts) or len(pixel_pts) < 4:
        raise ValueError("标定至少需要4组对应的像素点和桌面坐标")
    rows, vals = [], []
    for (u, v), (x, y) in zip(pixel_pts, desk_pts):
        rows.append([u, v, 1, 0, 0, 0, -x * u, -x * v])
        vals.append(x)
        rows.append([0, 0, 0, u, v, 1, -y * u, -y * v])
        vals.append(y)
    if len(rows) == 8:
        sol = solve_linear(rows, vals)
    else:
        ata = [[sum(rows[k][i] * rows[k][j] for k in range(len(rows)))
                for j in range(8)] for i in range(8)]
        atb = [sum(rows[k][i] * vals[k] for k in range(len(rows)))
               for i in range(8)]
        sol = solve_linear(ata, atb)
    return [sol[0:3], sol[3:6], [sol[6], sol[7], 1.0]]


def apply_homography(h, u, v):
    den = h[2][0] * u + h[2][1] * v + h[2][2]
    if abs(den) < 1e-12:
        raise ValueError("像素点落在标定平面之外")
    return ((h[0][0] * u + h[0][1] * v + h[0][2]) / den,
            (h[1][0] * u + h[1][1] * v + h[1][2]) / den)


def calibration_from_config(config):
    markers = config.get("calibration", {}).get("markers", [])
    if len(markers) < 4:
        return None, None
    pixel = [m["pixel"] for m in markers]
    desk = [m["desk_cm"] for m in markers]
    h = solve_homography(pixel, desk)
    errors = []
    for (u, v), (x, y) in zip(pixel, desk):
        px, py = apply_homography(h, u, v)
        errors.append(math.hypot(px - x, py - y))
    return h, max(errors)


def classify_shape(blob):
    """Use the rotated rectangle and contour statistics in sensor pixels."""
    if "circularity" in blob:
        if blob["aspect_ratio"] >= 1.245:
            return "cuboid"
        # The notch can clip a corner of a large square.
        if (blob["vertices"] >= 5 and blob["fill"] < .85 and
                blob["circularity"] >= .66 and blob["pixels"] < 885):
            return "cylinder"
        return "cube"
    # Compatibility for callers that supply only an axis-aligned blob.
    w = max(1.0, float(blob["w"]))
    h = max(1.0, float(blob["h"]))
    ratio = max(w, h) / min(w, h)
    fill = float(blob.get("pixels", w * h)) / (w * h)
    if ratio >= 1.22:
        return "cuboid"
    if fill <= 0.86:
        return "cylinder"
    return "cube"


def build_candidates(blobs, homography=None, workspace=None):
    """blobs: [{color,x,y,w,h,cx,cy,pixels}, ...]。返回稳定编号的候选列表。"""
    ws = workspace or WORKSPACE
    out = []
    for blob in blobs:
        cx, cy = float(blob["cx"]), float(blob["cy"])
        cand = {
            "candidate_id": None,
            "color": blob["color"],
            "shape": classify_shape(blob),
            "metrics": {k: blob[k] for k in ("aspect_ratio","fill","circularity","vertices")
                        if k in blob},
            "pixel_center": [round(cx, 1), round(cy, 1)],
            "bbox": [int(blob["x"]), int(blob["y"]),
                     int(blob["w"]), int(blob["h"])],
            "area_px": int(blob.get("pixels", 0)),
            "x_cm": None,
            "y_cm": None,
            "angle_deg": 0.0,
            "graspable": False,
            "reason": "尚未完成桌面坐标标定",
        }
        if homography is not None:
            x, y = apply_homography(homography, cx, cy)
            cand["x_cm"] = round(x, 2)
            cand["y_cm"] = round(y, 2)
            inside = (ws["x_min"] <= x <= ws["x_max"] and
                      ws["y_min"] <= y <= ws["y_max"])
            cand["graspable"] = bool(inside)
            cand["reason"] = "在可抓区域内" if inside else "超出已验证可抓区域"
        out.append(cand)
    out.sort(key=lambda c: (c["pixel_center"][1], c["pixel_center"][0]))
    for i, cand in enumerate(out, 1):
        cand["candidate_id"] = i
    return out

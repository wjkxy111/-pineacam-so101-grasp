"""Build the generic box-center software compensation variant locally.

Reads the board snapshots in latest_main.py / latest_config.json and writes
generic_main.py / generic_config.json. No SSH and no robot calls.
"""
from pathlib import Path
import json

LOCATE = '''def locate_boxes(boxes, h, settings=None, references=None, common_offset=None):
    def vector(value):
        try:
            if len(value) != 2:
                return None
            a, b = float(value[0]), float(value[1])
            return (a, b) if math.isfinite(a) and math.isfinite(b) else None
        except (TypeError, ValueError):
            return None

    common = None
    if common_offset is not None:
        common = vector(common_offset)
    for box in boxes:
        for key in ("x_cm", "y_cm", "radius_cm", "nominal_desk_cm", "reference_error",
                    "center_compensation_cm"):
            box.pop(key, None)
        if h is None:
            continue
        nominal = apply_homography(h, *box["pixel_center"])
        box["nominal_desk_cm"] = [round(n, 3) for n in nominal]
        if common_offset is not None and common is None:
            box["reference_error"] = "box_center_compensation_cm配置无效"
            continue
        delta = (settings or {}).get(box["color"])
        if delta is None:
            continue
        center = nominal[0] + delta[0], nominal[1] + delta[1]
        if not all(map(math.isfinite, center)):
            continue
        ref = (references or {}).get(box["color"])
        if ref:
            anchor = apply_homography(h, *ref["pixel"])
            center = tuple(t + (p - a) for t, p, a in zip(ref["desk_cm"], nominal, anchor))
            if math.dist(box["pixel_center"], ref["pixel"]) > ref["max_distance_px"]:
                box["reference_error"] = "超出盒子单点校正范围，坐标仅供参考"
        if not all(map(math.isfinite, center)):
            continue
        detected = center
        if common is not None:
            center = (center[0] + common[0], center[1] + common[1])
            box["center_compensation_cm"] = [round(common[0], 3), round(common[1], 3)]
        x, y, w, height = box["bbox"]
        corners = [apply_homography(h, u, v) for u in (x, x+w) for v in (y, y+height)]
        # Enclose the raw projection, the calibrated opening center and the
        # compensated drop target. A change of origin cannot change clearance.
        radius = max(math.dist(p, pt) for p in (nominal, detected, center) for pt in corners)
        box.update(x_cm=round(center[0], 2), y_cm=round(center[1], 2),
                   radius_cm=math.ceil(radius*10)/10)


'''

def main():
    src = Path("latest_main.py").read_text(encoding="utf-8")
    start = src.index("def locate_boxes")
    end = src.index("def box_error", start)
    new = src[:start] + LOCATE + src[end:]
    old_call = ('            locate_boxes(containers, homography, config.get("box_offsets_cm"),\n'
                '                         config.get("box_reference_cm"))')
    new_call = ('            locate_boxes(containers, homography, config.get("box_offsets_cm"),\n'
                '                         config.get("box_reference_cm"),\n'
                '                         config.get("box_center_compensation_cm"))')
    assert new.count(old_call) == 1
    new = new.replace(old_call, new_call)
    assert "config.get(\"box_center_compensation_cm\")" in new
    Path("generic_main.py").write_bytes(new.encode("utf-8"))

    cfg = json.loads(Path("latest_config.json").read_bytes())
    assert "box_center_compensation_cm" not in cfg
    cfg["box_center_compensation_cm"] = [-0.70, 1.71]
    Path("generic_config.json").write_bytes(
        (json.dumps(cfg, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    print("wrote generic_main.py and generic_config.json")


if __name__ == "__main__":
    main()

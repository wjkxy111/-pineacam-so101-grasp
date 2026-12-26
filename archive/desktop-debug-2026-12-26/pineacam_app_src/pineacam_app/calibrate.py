#!/usr/bin/env python3
"""检查config.json中的桌面标定点误差。

用法：python3 calibrate.py [config.json]
标定方法：固定俯视机位，在桌面已知坐标处放标记，记录其像素中心，
填入calibration.markers。建议6点覆盖x=10/20/25、y=-10/0/10。
最大误差应小于0.5cm；腕部视觉还会做最后对齐。
"""
import json
import sys
from pathlib import Path

from vision_core import apply_homography, calibration_from_config


def main():
    path = Path(sys.argv[1] if len(sys.argv) > 1 else "config.json")
    config = json.loads(path.read_text(encoding="utf-8"))
    h, max_error = calibration_from_config(config)
    if h is None:
        print("标定点不足4个，当前只能识别不能抓取")
        return 2
    for marker in config["calibration"]["markers"]:
        u, v = marker["pixel"]
        x, y = marker["desk_cm"]
        px, py = apply_homography(h, u, v)
        print("像素{} -> 计算({:.2f},{:.2f}) 实际({:.2f},{:.2f})".format(
            marker["pixel"], px, py, x, y))
    print("最大标定误差：{:.2f}cm".format(max_error))
    return 0 if max_error <= 0.5 else 1


if __name__ == "__main__":
    raise SystemExit(main())

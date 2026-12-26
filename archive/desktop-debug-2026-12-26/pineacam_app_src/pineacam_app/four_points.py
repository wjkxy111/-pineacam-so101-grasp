"""Run on board: python3 four_points.py [--write]. Use --pixels U1 V1 ... U4 V4 for manual records."""
import argparse
import json
import math
import os
from pathlib import Path
import shutil
import tempfile
import time
import urllib.request

from vision_core import calibration_from_config

POINTS = [(15, 10), (15, -10), (25, 10), (25, -10)]


def capture(port, point):
    while True:
        input("Place marker at {} cm, Enter to detect: ".format(point))
        url = "http://127.0.0.1:{}/tool/detect_blocks".format(port)
        with urllib.request.urlopen(url, b"{}", timeout=6) as response:
            rows = json.load(response)["candidates"]
        choices = {}
        for c in rows:
            key = str(c["candidate_id"])
            choices[key] = c["pixel_center"]
            print(key, c["color"], c["shape"], choices[key])
        key = input("Marker ID from this list, Enter to retry: ").strip()
        if key in choices:
            return choices[key]


def solve(cfg, pixels):
    cam = cfg["camera"]
    for u, v in pixels:
        if not (0 <= u < cam["width"] and 0 <= v < cam["height"]):
            raise ValueError("Pixel outside sensor")
    ring = [pixels[i] for i in (0, 1, 3, 2)]
    turns = []
    for i, (x, y) in enumerate(ring):
        a, b = ring[i-1]
        c, d = ring[i-2]
        turns.append((a-x)*(d-y)-(b-y)*(c-x))
    if not (min(turns) > 1 or max(turns) < -1):
        raise ValueError("Check point order, duplicate or collinear pixels")
    cal = cfg.setdefault("calibration", {})
    cal["markers"] = [dict(pixel=p, desk_cm=q) for p, q in zip(pixels, POINTS)]
    h, err = calibration_from_config(cfg)
    if not all(math.isfinite(x) for row in h for x in row) or not 0 <= err <= .5:
        raise ValueError("Invalid fit")
    cal["homography"] = h
    print(json.dumps(cal["markers"]), "H =", h, "fit error cm =", err)


def main():
    parser = argparse.ArgumentParser(description=__doc__ + " Order: " + str(POINTS))
    parser.add_argument("--config", type=Path, default=Path(__file__).with_name("config.json"))
    parser.add_argument("--pixels", type=float, nargs=8)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    path = args.config
    original = path.read_bytes()
    cfg = json.loads(original)
    v = args.pixels
    pixels = ([v[i:i+2] for i in range(0, 8, 2)] if v else
              [capture(cfg["tool_server"]["port"], q) for q in POINTS])
    solve(cfg, pixels)
    if not args.write or input("Check order. Type SAVE to write: ") != "SAVE":
        print("No changes")
        return
    if path.read_bytes() != original:
        raise RuntimeError("Config changed during capture")
    backup = str(path) + ".bak." + str(time.time_ns())
    shutil.copy2(path, backup)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=str(path.parent), delete=False) as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2, allow_nan=False)
    shutil.copymode(path, f.name)
    os.replace(f.name, path)
    print("Backup", backup, "Restart main.py and verify an independent point.")


if __name__ == "__main__":
    main()

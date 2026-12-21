import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from vision_core import (apply_homography, build_candidates,
                         calibration_from_config, classify_shape,
                         solve_homography)


class VisionCoreTest(unittest.TestCase):
    def test_homography_round_trip(self):
        pixel = [(80, 420), (560, 420), (500, 60), (140, 60)]
        desk = [(10, -15), (10, 15), (28, 15), (28, -15)]
        h = solve_homography(pixel, desk)
        x, y = apply_homography(h, 320, 240)
        self.assertAlmostEqual(x, 17.71, delta=0.05)
        self.assertAlmostEqual(y, 0.0, delta=0.01)

    def test_calibration_error(self):
        config = {"calibration": {"markers": [
            {"pixel": [80, 420], "desk_cm": [10, -15]},
            {"pixel": [560, 420], "desk_cm": [10, 15]},
            {"pixel": [500, 60], "desk_cm": [28, 15]},
            {"pixel": [140, 60], "desk_cm": [28, -15]},
        ]}}
        h, err = calibration_from_config(config)
        self.assertIsNotNone(h)
        self.assertLess(err, 1e-6)

    def test_shapes(self):
        self.assertEqual(classify_shape({"w": 40, "h": 40, "pixels": 1500}), "cube")
        self.assertEqual(classify_shape({"w": 55, "h": 38, "pixels": 1900}), "cuboid")
        self.assertEqual(classify_shape({"w": 40, "h": 40, "pixels": 1250}), "cylinder")

    def test_candidates_without_calibration_never_graspable(self):
        cands = build_candidates([
            {"color": "red", "x": 300, "y": 200, "w": 40, "h": 40,
             "cx": 320, "cy": 220, "pixels": 1250}])
        self.assertEqual(cands[0]["candidate_id"], 1)
        self.assertEqual(cands[0]["shape"], "cylinder")
        self.assertFalse(cands[0]["graspable"])


if __name__ == "__main__":
    unittest.main()

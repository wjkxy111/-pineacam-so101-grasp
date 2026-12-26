"""Offline command construction only. No server, action process or disk DB."""
import math
import os
from pathlib import Path
import runpy
import sqlite3
import sys
import unittest
from unittest.mock import Mock, patch


class CamApproachTest(unittest.TestCase):
    def setUp(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        script = Path(__file__).resolve().parents[1] / "pc_executor_server.py"
        with patch.dict(sys.modules, win32job=Mock()), patch("sqlite3.connect", return_value=db):
            self.executor = runpy.run_path(str(script))["EXECUTOR"]
        self.executor.run_action = Mock()

    def prepare(self, x, y, px=10, py=14):
        with patch.dict(os.environ, PINEA_BOX_HEIGHT="6"):
            return self.executor.pick_and_place(dict(
                x_cm=x, y_cm=y, place_x_cm=px, place_y_cm=py,
                target_color="blue", target_shape="cube", box_radius_cm=2, captured_at=1, candidate_id=1001, container_id=1500,
                box_observation=dict(container_id=1500, x_cm=px, y_cm=py, radius_cm=2)))

    def test_shared_approach(self):
        for x, y in [(10, 0), (20, 0), (16, 12), (16, -12), (23, 3), (28, -16), (17.2, -15.97)]:
            with self.subTest(x=x, y=y):
                self.executor.run_action.reset_mock()
                self.prepare(x, y)
                call = self.executor.run_action.call_args
                plan, _, vision = call.args[1]
                a, b, px, py = map(float, plan[-4:])
                self.assertEqual((px, py), (10, 14))
                self.assertEqual(vision[-8:-6], plan[-4:-2])
                self.assertEqual(vision[-3:-1], plan[-2:])
                self.assertAlmostEqual(math.hypot(a-x, b-y), 2)
                self.assertAlmostEqual(math.hypot(a, b), math.hypot(x, y)-2)
                self.assertAlmostEqual(a*y, b*x)
                scene = call.kwargs["scene"]
                self.assertEqual((scene["x_cm"], scene["y_cm"]), (x, y))
                self.assertEqual(scene["approach_xy_cm"], [a, b])

    def test_reject_before_dispatch(self):
        for args in [(0, 0), (9.9, 0), (20, 0, 15.5, 0), (20, 0, 23, 0)]:
            self.assertEqual(self.prepare(*args)["status"], "rejected")
        self.executor.run_action.assert_not_called()

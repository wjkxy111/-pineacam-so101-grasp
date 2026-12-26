"""No server, camera, controller, or persistent DB."""
from pathlib import Path
import runpy
import sqlite3
import sys
import time
import unittest
from unittest.mock import Mock, patch

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))
from main import ToolService, ExecutorClient


class OfflineExecutor(unittest.TestCase):
    def setUp(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        with patch.dict(sys.modules, win32job=Mock()), patch("sqlite3.connect", return_value=db):
            self.pc = runpy.run_path(str(APP / "pc_executor_server.py"))["EXECUTOR"]
        self.pc.run_action.__func__.__globals__["READ_ONLY"] = False
        self.pc.camera = Mock(endpoint="offline")
        self.pc._stage = Mock(return_value=(0, "after_release"))

    def test_busy_and_duplicate(self):
        def stage(*args):
            self.assertTrue(self.pc.status()["busy"])
            self.assertEqual(self.pc.run_action("b", [[]])["status"], "rejected")
            self.assertEqual(self.pc.run_action("a", [[]])["status"], "in_progress")
            return 0, "after_release"
        self.pc._stage.side_effect = stage
        self.assertEqual(self.pc.run_action("a", [[]], reset=True)["status"], "success")
        self.assertFalse(self.pc.busy)
        self.assertEqual(self.pc.run_action("a", [[]])["previous_status"], "success")

    def test_sequence(self):
        for i, status in enumerate(["success", "error", "success"]):
            self.pc._result_from_output = Mock(return_value=dict(status=status, returned=True))
            self.assertEqual(self.pc.run_action(str(i), [[]])["status"], status)
            self.assertFalse(self.pc.estopped)
            self.assertEqual(self.pc.db.execute("SELECT locked FROM latch").fetchone(), (0,))

    def test_restart(self):
        db = self.pc.db
        db.execute("INSERT INTO actions VALUES('pending',NULL)")
        with patch("sqlite3.connect", return_value=db):
            self.assertFalse(type(self.pc)().estopped)
            self.pc.stop()
            self.assertTrue(type(self.pc)().estopped)
        self.assertEqual(self.pc.run_action("blocked", [[]])["status"], "rejected")
        self.pc.run_action("reset", [[]], reset=True)
        self.assertFalse(self.pc.estopped)

    def test_timeout(self):
        self.pc._stage.side_effect = TimeoutError()
        self.assertEqual(self.pc.run_action("a", [[]])["status"], "unknown")
        self.assertFalse(self.pc.busy)
        self.assertFalse(self.pc.estopped)

    def test_storage_failure(self):
        self.pc.db.execute("CREATE TRIGGER fail BEFORE UPDATE ON actions BEGIN SELECT RAISE(ABORT,'full'); END")
        self.assertEqual(self.pc.run_action("a", [[]], reset=True)["status"], "unknown")
        self.assertFalse(self.pc.busy)
        self.assertFalse(self.pc.estopped)
        self.assertEqual(self.pc.run_action("b", [[]])["status"], "rejected")
        self.assertEqual(self.pc.run_action("a", [[]])["status"], "unknown")

    def test_stop_during_stage(self):
        def stop(*args):
            self.pc.stop()
            return 0, "after_release"
        self.pc._stage.side_effect = stop
        self.assertEqual(self.pc.run_action("a", [[]], reset=True)["status"], "unknown")
        self.assertFalse(self.pc.busy)
        self.assertTrue(self.pc.estopped)

    def test_status_messages(self):
        client = ExecutorClient("invalid")
        for key, message in [("busy", "忙碌"), ("estopped", "急停"), ("read_only", "只读")]:
            client.arm_status = Mock(return_value={"read_only": False, key: True})
            result = client.pick_and_place(0, 0, box={}, frame_at=0, request_id="a")
            self.assertIn(message, result["detail"])

    def test_route(self):
        client = ExecutorClient("invalid")
        client.arm_status = self.pc.status
        client._post = lambda tool, args: self.pc.pick_and_place(args)
        self.pc.run_action = Mock(return_value={"status": "mock"})
        state = Mock()
        state.snapshot_candidate.return_value = (
            dict(x_cm=16, y_cm=-8, color="blue", shape="cuboid"),
            dict(container_id=1500, color="red", x_cm=15, y_cm=13, radius_cm=3),
            time.monotonic(), "offline")
        result = ToolService(state, client).handle("pick_block", dict(candidate_id=1001, container_id=1500))[1]
        self.assertEqual(result["status"], "mock")
        env = self.pc.run_action.call_args.kwargs["env"]
        self.assertEqual((env["PINEA_TARGET_COLOR"], env["PINEA_TARGET_SHAPE"]), ("blue", "cuboid"))

    def test_missing_target_and_wrist_selection(self):
        import ast
        import os
        import math
        from types import SimpleNamespace

        client = ExecutorClient("invalid")
        client.arm_status = self.pc.status
        client._post = Mock()
        box = dict(container_id=1500, x_cm=15, y_cm=13, radius_cm=3)
        fields = dict(candidate_id=1001, box=box, frame_at=time.monotonic(), request_id="offline")
        self.pc.run_action = Mock()
        for color, shape in [(None, None), ("blue", None), (None, "cube"), ("blue", "cuboid")]:
            client.pick_and_place(16, -8, target_color=color, target_shape=shape, **fields)
        client._post.assert_called_once()
        payload = client._post.call_args.args[1]
        for color, shape in [(None, None), ("blue", None), (None, "cube")]:
            self.pc.pick_and_place(dict(payload, target_color=color, target_shape=shape))
        self.pc.run_action.assert_not_called()
        self.pc.pick_and_place(payload)
        env = self.pc.run_action.call_args.kwargs["env"]
        driver = APP.parents[1] / "so101/desktop_grasp_driver/visual_grasp.py"
        tree = ast.parse(driver.read_text(encoding="utf-8-sig"))
        tree.body = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_grasp_center"]
        objects = [dict(color=c, shape=s, center_px=(i, i)) for i, (c, s) in enumerate(
            [("red", "rectangle"), ("blue", "cube"), ("blue", "rectangle")])]
        scope = dict(os=os, math=math, detect_objects=lambda *a, **kw: objects,
                     teach_calibration=lambda **kw: ((0, 0), (0, 0)))
        exec(compile(tree, str(driver), "exec"), scope)
        with patch.dict(os.environ, env, clear=True):
            self.assertEqual(scope["_grasp_center"](SimpleNamespace(shape=(1080, 1920, 3))), (2, 2))

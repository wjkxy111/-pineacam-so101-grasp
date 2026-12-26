import json
import sys
import tempfile
import unittest
from http.client import HTTPConnection
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import main


class PreviewTests(unittest.TestCase):
    def test_preview_modes(self):
        for mode in ("disabled", "busy", "show_error", "normal"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmp:
                self.run_mode(mode, tmp)

    def run_mode(self, mode, tmp):
        config = json.loads(Path(main.BASE, "config.example.json").read_text("utf8"))
        config["tool_server"].update(host="127.0.0.1", port=0)
        if mode == "disabled":
            config["display"]["enabled"] = False
        elif mode == "busy":
            del config["display"]

        frames = [Mock(), Mock()]
        import numpy as np
        rgb = np.full((480,640,3), 190, np.uint8)
        rgb[153:193,202:242] = (210,45,60)
        rgb[175:275,55:155] = (210,45,60)
        for frame in frames:
            frame.to_bytes.return_value = rgb.tobytes()
        cam = Mock()
        cam.read.side_effect = [None] + frames
        screen = Mock()
        display = Mock()
        display.Display.return_value = screen
        if mode == "busy":
            display.Display.side_effect = RuntimeError("VO init failed")
        if mode == "show_error":
            screen.show.side_effect = RuntimeError("VO stopped")

        server_type = main.ThreadingHTTPServer
        def bind(*args):
            self.server = server_type(*args)
            return self.server

        def need_exit():
            if cam.read.call_count < 3:
                return False
            conn = HTTPConnection(*self.server.server_address, timeout=3)
            try:
                conn.request("POST", "/tool/detect_blocks", b"{}")
                result = json.loads(conn.getresponse().read())
                self.assertEqual(result["status"], "success")
                self.assertEqual(len(result["candidates"]),1)
                self.assertEqual(result["candidates"][0]["color"], "red")
                box, = result["containers"]
                self.assertFalse(box["graspable"])
                self.assertNotIn("candidate_id",box)
            finally:
                conn.close()
            return True

        maix = SimpleNamespace(app=SimpleNamespace(need_exit=need_exit),
                               camera=SimpleNamespace(Camera=Mock(return_value=cam)),
                               image=SimpleNamespace(COLOR_GREEN=(0,255,0)), display=display)
        busy = Path(tmp, "busy")
        with patch.dict(sys.modules, maix=maix), patch.multiple(
                main, load_config=lambda: config, BUSY_PATH=str(busy),
                ThreadingHTTPServer=bind, ExecutorClient=Mock()):
            main.main()
        maix.camera.Camera.assert_called_once_with(640, 480)
        cam.close.assert_called_once()
        self.assertFalse(busy.exists())
        self.assertEqual(display.Display.call_count, int(mode != "disabled"))
        expected = {"normal": 2, "show_error": 1}.get(mode, 0)
        self.assertEqual(screen.show.call_count, expected)
        for frame in frames[:expected]:
            frame.crop.assert_called_once_with(0, 54, 640, 362)
            self.assertEqual(frame.crop.return_value.draw_rect.call_args.args[:4], (202, 99, 40, 40))
        for frame in frames:
            frame.to_bytes.assert_called_once()

    def test_notch(self):
        import numpy as np
        from detector import Detector
        cfg = json.loads(Path(main.BASE, "config.example.json").read_bytes())["camera"]
        detector = Detector(cfg, main.detection_region(cfg))
        for x,y in [(260,70),(250,124),(328,143),(360,96),(266,142),(320,175)]:
            self.assertTrue(detector.mask[y-detector.y,x-detector.x])
        for x,y in [(261,70),(280,123),(328,142),(359,96)]:
            self.assertFalse(detector.mask[y-detector.y,x-detector.x])
        rgb = np.full((480,640,3),190,np.uint8)
        rgb[80:110,290:320] = (60,65,165)
        rgb[142:178,266:296] = (210,45,60)
        rgb[300:330,600:630] = 0
        blocks, boxes = detector.detect(rgb)
        self.assertFalse(boxes)
        block, = blocks
        self.assertEqual(block["color"], "red")
        self.assertEqual((block["x"],block["y"],block["w"],block["h"]), (266,142,30,36))

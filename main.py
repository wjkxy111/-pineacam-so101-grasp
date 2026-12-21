#!/usr/bin/env python3
"""松果CAM桌面抓取主程序（MaixPy）。

一个进程独占摄像头：主循环实时检测黑/红/蓝物块并在屏幕上框选编号，
后台线程提供CPM Harness自定义工具HTTP接口。Harness负责语音理解和
选择candidate_id；坐标只来自本机视觉标定，执行端负责SO-101抓放入盒。

运行前把config.example.json复制为config.json，填执行端IP和标定点。
"""
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from executor_client import ExecutorClient
from vision_core import build_candidates, calibration_from_config

BASE = os.path.dirname(os.path.abspath(__file__))
BUSY_PATH = "/maixapp/modelbest/run/busy"


def load_config():
    for name in ("config.json", "config.example.json"):
        path = os.path.join(BASE, name)
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                return json.load(f)
    raise RuntimeError("找不到config.json")


class SharedState:
    def __init__(self, ttl_s):
        self.lock = threading.Lock()
        self.candidates = []
        self.frame_at = 0.0
        self.fps = 0.0
        self.snapshot = []
        self.snapshot_at = 0.0
        self.ttl_s = ttl_s

    def update_frame(self, candidates, fps):
        with self.lock:
            self.candidates = candidates
            self.frame_at = time.monotonic()
            self.fps = fps

    def detect(self):
        with self.lock:
            if time.monotonic() - self.frame_at > 2.0:
                raise RuntimeError("摄像头画面已停止更新，先检查相机是否被其他程序占用")
            self.snapshot = [dict(c) for c in self.candidates]
            self.snapshot_at = time.monotonic()
            return [dict(c) for c in self.snapshot], self.fps

    def snapshot_candidate(self, candidate_id):
        with self.lock:
            if not self.snapshot:
                raise ValueError("还没有检测结果，先调用detect_blocks")
            if time.monotonic() - self.snapshot_at > self.ttl_s:
                raise ValueError("检测结果已过期，重新调用detect_blocks")
            for cand in self.snapshot:
                if cand["candidate_id"] == candidate_id:
                    return dict(cand)
        raise ValueError("候选编号{}不存在，重新检测".format(candidate_id))


class ToolService:
    def __init__(self, state, executor):
        self.state = state
        self.executor = executor
        self.last_pick_placed = False

    def handle(self, name, args):
        if not isinstance(args, dict):
            return 400, {"status": "rejected", "detail": "参数必须是JSON对象"}
        try:
            if name == "detect_blocks":
                candidates, fps = self.state.detect()
                public = [{
                    "candidate_id": c["candidate_id"],
                    "color": c["color"],
                    "shape": c["shape"],
                    "x_cm": c["x_cm"],
                    "y_cm": c["y_cm"],
                    "graspable": c["graspable"],
                    "reason": c["reason"],
                } for c in candidates]
                return 200, {
                    "status": "success",
                    "fps": round(fps, 1),
                    "candidates": public,
                    "detail": "按颜色、形状和位置选candidate_id；不要自己编坐标",
                }
            if name == "pick_block":
                cid = args.get("candidate_id")
                if not isinstance(cid, int) or isinstance(cid, bool):
                    return 200, {"status": "rejected",
                                 "detail": "candidate_id必须是detect_blocks返回的整数"}
                cand = self.state.snapshot_candidate(cid)
                if not cand["graspable"]:
                    return 200, {"status": "rejected", "detail": cand["reason"],
                                 "candidate": cand}
                result = self.executor.pick_and_place(
                    cand["x_cm"], cand["y_cm"], candidate_id=cid)
                self.last_pick_placed = result.get("status") == "success"
                result["candidate"] = cand
                return 200, result
            if name == "place_object":
                # 现有真机流程是抓取后直接放入(20,0)盒子并复位；此工具做结果确认，
                # 避免模型按“先抓后放”拆步时重复动作。
                if self.last_pick_placed:
                    return 200, {"status": "success",
                                 "detail": "物块已在抓取流程中放入盒子，机械臂已复位"}
                return 200, {"status": "rejected",
                             "detail": "当前没有已完成抓放的物块，先detect_blocks再pick_block"}
            if name == "arm_status":
                return 200, self.executor.arm_status()
            if name == "reset_home":
                return 200, self.executor.reset_home()
            if name == "stop_arm":
                return 200, self.executor.stop()
            return 404, {"status": "error", "detail": "未知工具{}".format(name)}
        except ValueError as exc:
            return 200, {"status": "rejected", "detail": str(exc)}
        except Exception as exc:
            return 200, {"status": "error", "detail": str(exc)}


def make_handler(service):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            if not self.path.startswith("/tool/"):
                return self._reply(404, {"status": "error", "detail": "not found"})
            try:
                length = int(self.headers.get("Content-Length", 0))
                args = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                return self._reply(400, {"status": "rejected",
                                         "detail": "请求体必须是JSON"})
            code, payload = service.handle(self.path[len("/tool/"):], args)
            self._reply(code, payload)

        def _reply(self, code, payload):
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt, *args):
            print("[tool]", fmt % args, flush=True)

    return Handler


def blob_value(blob, name, index):
    method = getattr(blob, name, None)
    if callable(method):
        return method()
    return blob[index]


def blobs_to_dicts(img, config):
    found = []
    cam_cfg = config.get("camera", {})
    for color, thresholds in config["thresholds_lab"].items():
        blobs = img.find_blobs(
            thresholds,
            pixels_threshold=int(cam_cfg.get("pixels_threshold", 300)),
            area_threshold=int(cam_cfg.get("area_threshold", 300)),
            merge=True,
        )
        for blob in blobs:
            found.append({
                "color": color,
                "x": blob_value(blob, "x", 0),
                "y": blob_value(blob, "y", 1),
                "w": blob_value(blob, "w", 2),
                "h": blob_value(blob, "h", 3),
                "pixels": blob_value(blob, "pixels", 4),
                "cx": blob_value(blob, "cx", 5),
                "cy": blob_value(blob, "cy", 6),
            })
    return found


def draw_candidates(img, candidates, image_module, fps):
    colors = {
        "red": getattr(image_module, "COLOR_RED", (255, 0, 0)),
        "blue": getattr(image_module, "COLOR_BLUE", (0, 0, 255)),
        "black": getattr(image_module, "COLOR_WHITE", (255, 255, 255)),
    }
    for cand in candidates:
        x, y, w, h = cand["bbox"]
        color = colors.get(cand["color"], (0, 255, 0))
        img.draw_rect(x, y, w, h, color, 2)
        label = "#{} {} {}".format(cand["candidate_id"], cand["color"], cand["shape"])
        if cand["x_cm"] is not None:
            label += " ({:.1f},{:.1f})".format(cand["x_cm"], cand["y_cm"])
        img.draw_string(max(0, x), max(0, y - 18), label, color, 1)
    img.draw_string(4, 4, "PineaCAM realtime {:.1f} FPS".format(fps),
                    getattr(image_module, "COLOR_GREEN", (0, 255, 0)), 1)


def write_busy():
    try:
        os.makedirs(os.path.dirname(BUSY_PATH), exist_ok=True)
        with open(BUSY_PATH, "w") as f:
            f.write(str(os.getpid()))
    except OSError:
        pass


def clear_busy():
    try:
        os.remove(BUSY_PATH)
    except OSError:
        pass


def main():
    from maix import app, camera, display, image

    config = load_config()
    homography, calib_error = calibration_from_config(config)
    if homography is None:
        print("警告：尚未标定，只显示像素候选，不允许抓取", flush=True)
    else:
        print("标定完成，最大重投影误差{:.2f}cm".format(calib_error), flush=True)

    executor_cfg = config["executor"]
    executor = ExecutorClient(executor_cfg["host"], int(executor_cfg.get("port", 8765)))
    tool_cfg = config.get("tool_server", {})
    state = SharedState(float(tool_cfg.get("candidate_ttl_s", 15)))
    service = ToolService(state, executor)
    server = ThreadingHTTPServer(
        (tool_cfg.get("host", "127.0.0.1"), int(tool_cfg.get("port", 8010))),
        make_handler(service),
    )
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print("工具服务已启动：http://{}:{}".format(
        tool_cfg.get("host", "127.0.0.1"), tool_cfg.get("port", 8010)), flush=True)

    cam_cfg = config.get("camera", {})
    cam = camera.Camera(int(cam_cfg.get("width", 640)),
                        int(cam_cfg.get("height", 480)))
    disp = display.Display()
    write_busy()
    frames = 0
    fps = 0.0
    fps_started = time.monotonic()
    try:
        while not app.need_exit():
            img = cam.read()
            blobs = blobs_to_dicts(img, config)
            candidates = build_candidates(
                blobs, homography, config.get("workspace_cm"))
            frames += 1
            now = time.monotonic()
            if now - fps_started >= 1.0:
                fps = frames / (now - fps_started)
                frames = 0
                fps_started = now
            state.update_frame(candidates, fps)
            draw_candidates(img, candidates, image, fps)
            disp.show(img)
    finally:
        clear_busy()
        server.shutdown()
        try:
            cam.close()
        except Exception:
            pass


if __name__ == "__main__":
    main()

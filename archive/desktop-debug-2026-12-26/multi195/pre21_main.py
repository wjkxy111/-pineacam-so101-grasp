#!/usr/bin/env python3
"""松果CAM桌面抓取主程序（MaixPy）。

一个进程独占摄像头：主循环实时检测黑/红/蓝物块并在屏幕上框选编号，
后台线程提供CPM Harness自定义工具HTTP接口。Harness负责语音理解和
选择同帧candidate_id和container_id；坐标只来自本机视觉标定，执行端负责SO-101抓放入盒。

运行前把config.example.json复制为config.json，填执行端IP和标定点。
"""
import json
import math
import uuid
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from executor_client import ExecutorClient
from vision_core import apply_homography, build_candidates, calibration_from_config

BASE = os.path.dirname(os.path.abspath(__file__))
BUSY_PATH = "/maixapp/modelbest/run/busy"


def load_config():
    for name in ("config.json", "config.example.json"):
        path = os.path.join(BASE, name)
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                return json.load(f)
    raise RuntimeError("找不到config.json")


def locate_boxes(boxes, h, settings=None, references=None):
    for box in boxes:
        for key in ("x_cm", "y_cm", "radius_cm", "nominal_desk_cm", "reference_error"):
            box.pop(key, None)
        if h is None:
            continue
        nominal = apply_homography(h, *box["pixel_center"])
        box["nominal_desk_cm"] = [round(n, 3) for n in nominal]
        delta = (settings or {}).get(box["color"])
        if delta is None:
            continue
        center = nominal[0] + delta[0], nominal[1] + delta[1]
        if center is None or not all(map(math.isfinite, center)):
            continue
        x, y, w, height = box["bbox"]
        corners = [apply_homography(h, u, v) for u in (x, x+w) for v in (y, y+height)]
        # Translate the whole box frame. A change of origin cannot change clearance.
        radius = max(math.dist(p, pt) for p in (nominal, center) for pt in corners)
        ref = (references or {}).get(box["color"])
        if ref:
            anchor = apply_homography(h, *ref["pixel"])
            center = tuple(t + (p - a) for t, p, a in zip(ref["desk_cm"], nominal, anchor))
            if math.dist(box["pixel_center"], ref["pixel"]) > ref["max_distance_px"]:
                box["reference_error"] = "超出盒子单点校正范围，坐标仅供参考"
        box.update(x_cm=round(center[0], 2), y_cm=round(center[1], 2),
                   radius_cm=math.ceil(radius*10)/10)


def box_error(boxes):
    if len(boxes) > 1:
        return None if any(not box_error([b]) for b in boxes) else "没有可用盒子"
    if not boxes:
        return "当前检测到{}个盒子".format(len(boxes))
    b = boxes[0]
    if b.get("reference_error"):
        return b["reference_error"]
    if "nominal_desk_cm" in b and "x_cm" not in b:
        return "Missing color offset in box_offsets_cm"
    if not (8 <= b.get("x_cm", -1) <= 28 and -16 <= b["y_cm"] <= 16):
        return "盒子未标定或超出工作区"
    return None


class SharedState:
    def __init__(self, ttl_s):
        self.lock = threading.Lock()
        self.candidates = []
        self.containers = []
        self.frame_at = 0.0
        self.fps = 0.0
        self.snapshot = []
        self.snapshot_at = 0.0
        self.ttl_s = min(ttl_s, 15)
        self.sequence = uuid.uuid4().int % 1000000

    def update_frame(self, candidates, fps, containers):
        with self.lock:
            self.candidates = candidates
            self.containers = containers
            self.frame_at = time.monotonic()
            self.fps = fps

    def detect(self):
        with self.lock:
            if not self.frame_at or time.monotonic() - self.frame_at > 2.0:
                raise RuntimeError("摄像头画面已停止更新，先检查相机是否被其他程序占用")
            self.snapshot = [dict(c) for c in self.candidates]
            # Keep screen numbers as display_id. Action tokens cannot alias
            # the same ordinal in a later detect response.
            self.sequence += 1
            for c in self.snapshot:
                c["display_id"] = c["candidate_id"]
                c["candidate_id"] += self.sequence * 1000
            self.snapshot_at = self.frame_at
            if len(self.snapshot) >= 500 or len(self.containers) >= 500:
                self.snapshot = []
                raise RuntimeError("检测数量超限")
            self.boxes = [dict(b, container_id=self.sequence * 1000 + 500 + i,
                               place_error=box_error([b]))
                          for i, b in enumerate(self.containers)]
            self.request_id = uuid.uuid4().hex
            return [dict(c) for c in self.snapshot], self.fps, [dict(b) for b in self.boxes]

    def snapshot_candidate(self, candidate_id, container_id=None):
        with self.lock:
            if not self.snapshot:
                raise ValueError("还没有检测结果，先调用detect_blocks")
            if time.monotonic() - self.snapshot_at > self.ttl_s:
                raise ValueError("检测结果已过期，重新调用detect_blocks")
            for cand in self.snapshot:
                if cand["candidate_id"] == candidate_id:
                    if container_id is None and len(self.boxes) == 1:
                        container_id = self.boxes[0]["container_id"]
                    targets = [b for b in self.boxes if b["container_id"] == container_id]
                    if type(container_id) is not int or len(targets) != 1:
                        raise ValueError("需指定本次检测的有效container_id")
                    box = targets[0]
                    error = box["place_error"]
                    if error:
                        raise ValueError(error)
                    if not cand["graspable"]:
                        raise ValueError(cand["reason"])
                    def near(a, b):
                        return math.dist(a["pixel_center"], b["pixel_center"]) <= 5
                    matches = [c for c in self.candidates if c["color"] == cand["color"]
                               and c["shape"] == cand["shape"] and c["graspable"] and near(c, cand)]
                    live = [b for b in self.containers
                            if b["color"] == box["color"] and near(b, box)]
                    if (time.monotonic() - self.frame_at > 1 or len(matches) != 1
                            or len(live) != 1 or box_error(live)
                            or abs(box["radius_cm"] - live[0]["radius_cm"]) > .5):
                        raise ValueError("画面过期或目标变化，请重新检测")
                    self.snapshot = []  # consume atomically, even on uncertain network outcome
                    stamp = self.snapshot_at
                    return dict(cand), box, stamp, self.request_id
        raise ValueError("候选编号{}不存在，重新检测".format(candidate_id))


from voice_route import VoiceRoute

class ToolService:
    def __init__(self, state, executor):
        self.state = state
        self.executor = executor
        self.voice = VoiceRoute()
        self.last_pick_placed = False

    def handle(self, name, args):
        if not isinstance(args, dict):
            return 400, {"status": "rejected", "detail": "参数必须是JSON对象"}
        try:
            if name == "voice_sort":
                return self.voice.handle(self,args)
            if name == "detect_blocks":
                candidates, fps, containers = self.state.detect()
                public = [{
                    "candidate_id": c["candidate_id"],
                    "display_id": c["display_id"],
                    "color": c["color"],
                    "shape": c["shape"],
                    "area_px": c["area_px"],
                    "metrics": c["metrics"],
                    "pixel_center": c["pixel_center"],
                    "cx": c["pixel_center"][0],
                    "cy": c["pixel_center"][1],
                    "bbox": c["bbox"],
                    "x_cm": c["x_cm"],
                    "y_cm": c["y_cm"],
                    "graspable": c["graspable"],
                    "reason": c["reason"],
                } for c in candidates]
                return 200, {
                    "status": "success",
                    "fps": round(fps, 1),
                    "candidates": public,
                    "containers": containers,
                    "place_error": box_error(containers),
                    "detail": "按物块和目标盒颜色、位置选同帧candidate_id和container_id，禁止编坐标",
                }
            if name == "pick_block":
                cid = args.get("candidate_id")
                if "container_id" in args and type(args["container_id"]) is not int:
                    raise ValueError("container_id必须是整数")
                if type(cid) is not int:
                    return 200, {"status": "rejected",
                                 "detail": "candidate_id必须是detect_blocks返回的整数"}
                self.last_pick_placed = False
                cand, box, stamp, rid = self.state.snapshot_candidate(cid, args.get("container_id"))
                result = self.executor.pick_and_place(
                    cand["x_cm"], cand["y_cm"], candidate_id=cid, box=box,
                    target_color=cand["color"], target_shape=cand["shape"],
                    frame_at=stamp, request_id=args.get("request_id", rid))
                result["place_target"] = box
                self.last_pick_placed = result.get("status") == "success"
                result["candidate"] = cand
                return 200, result
            if name == "place_object":
                # 现有真机流程是抓取后直接放入所选盒子并复位；此工具做结果确认，
                # 避免模型按“先抓后放”拆步时重复动作。
                if self.last_pick_placed:
                    return 200, {"status": "success",
                                 "detail": "物块已在抓取流程中放入盒子，机械臂已复位"}
                return 200, {"status": "rejected",
                             "detail": "当前没有已完成抓放的物块，先detect_blocks再pick_block"}
            if name == "arm_status":
                return 200, self.executor.arm_status()
            if name == "reset_home":
                return 200, self.executor.reset_home(args.get("request_id"))
            if name == "stop_arm":
                return 200, self.executor.stop()
            return 404, {"status": "error", "detail": "未知工具{}".format(name)}
        except ValueError as exc:
            return 200, {"status": "rejected", "detail": str(exc)}
        except Exception as exc:
            return 200, {"status": "error", "detail": str(exc)}


class Preview:
    """Encode once for all waiting readers. Never queue frames for slow clients."""
    def __init__(self):
        self.ready = threading.Condition()
        self.waiters = 0
        self.jpeg = None
        self.next_at = 0.0

    def read(self):
        with self.ready:
            previous = self.jpeg
            self.waiters += 1
            try:
                if self.ready.wait_for(lambda: self.jpeg is not previous, timeout=3):
                    return self.jpeg
            finally:
                self.waiters -= 1

    def due(self, now):
        if now < self.next_at:
            return False
        with self.ready:
            if not self.waiters:
                return False
        self.next_at = now + 0.1
        return True

    def publish(self, img):
        jpeg = img.to_jpeg(quality=75).to_bytes()
        with self.ready:
            self.jpeg = jpeg
            self.ready.notify_all()


def make_handler(service, preview=None):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            path = self.path.partition("?")[0]
            if preview is None or path not in ("/snapshot", "/stream"):
                return self.send_error(404)
            try:
                self.connection.settimeout(4)
                jpeg = preview.read()
                if jpeg is None:
                    return self.send_error(503, "Camera frame unavailable")
                self.send_response(200)
                self.send_header("Cache-Control", "no-store")
                if path == "/snapshot":
                    self.send_header("Content-Type", "image/jpeg")
                    self.send_header("Content-Length", str(len(jpeg)))
                    self.end_headers()
                    return self.wfile.write(jpeg)
                self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
                self.end_headers()
                while jpeg is not None:
                    self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\n"
                                     b"Content-Length: %d\r\n\r\n" % len(jpeg))
                    self.wfile.write(jpeg)
                    self.wfile.write(b"\r\n")
                    jpeg = preview.read()
                self.wfile.write(b"--frame--\r\n")
            except OSError:
                return  # Browser disconnected or stopped reading.

        def do_POST(self):
            if service is None:
                return self.send_error(405)
            if not self.path.startswith("/tool/"):
                return self._reply(404, {"status": "error", "detail": "not found"})
            try:
                length = int(self.headers.get("Content-Length", 0))
                args = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                return self._reply(400, {"status": "rejected",
                                         "detail": "请求体必须是JSON"})
            if self.path == "/tool/voice_sort" and self.client_address[0] not in ("127.0.0.1","::1"):
                return self.send_error(403)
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


def camera_roi(cam_cfg, key="roi"):
    """Full-frame pixel coordinates [left, top, width, height]."""
    roi = cam_cfg.get(key)
    if roi is None:
        return None
    if not isinstance(roi, list) or len(roi) != 4 or any(type(n) is not int for n in roi):
        raise ValueError(f"camera.{key} must be [x, y, width, height] or null")
    x, y, w, h = roi
    if (min(x, y) < 0 or min(w, h) <= 0 or
            x + w > int(cam_cfg.get("width", 640)) or
            y + h > int(cam_cfg.get("height", 480))):
        raise ValueError(f"camera.{key} outside camera frame")
    return roi


def detection_region(cam_cfg):
    polygon = cam_cfg.get("detect_polygon")
    if polygon is None:
        return camera_roi(cam_cfg), None
    width, height = int(cam_cfg.get("width", 640)), int(cam_cfg.get("height", 480))
    if not isinstance(polygon, list) or len(polygon) < 3 or any(
            not isinstance(pt, list) or len(pt) != 2 or
            any(type(v) is not int for v in pt) or
            not (0 <= pt[0] < width and 0 <= pt[1] < height) for pt in polygon):
        raise ValueError("camera.detect_polygon requires at least three in-frame pixel pairs")
    xs, ys = zip(*polygon)
    return [min(xs), min(ys), max(xs)-min(xs)+1, max(ys)-min(ys)+1], polygon


def draw_candidates(img, candidates, image_module, fps, offset=(0, 0), containers=()):
    colors = {
        "red": getattr(image_module, "COLOR_RED", (255, 0, 0)),
        "blue": getattr(image_module, "COLOR_BLUE", (0, 0, 255)),
        "black": getattr(image_module, "COLOR_WHITE", (255, 255, 255)),
    }
    for box in containers:
        x, y, w, h = box["bbox"]
        x, y = x-offset[0], y-offset[1]
        img.draw_rect(x, y, w, h, image_module.COLOR_GREEN, 2)
        label = box["color"] + " box"
        if "x_cm" in box:
            label += " ({:.1f},{:.1f})".format(box["x_cm"], box["y_cm"])
            if box_error([box]):
                label += " !"
        img.draw_string(max(0, min(x+3, img.width()-len(label)*10)), y+4, label, image_module.COLOR_GREEN, 1)
    for cand in candidates:
        x, y, w, h = cand["bbox"]
        x -= offset[0]
        y -= offset[1]
        color = colors.get(cand["color"], (0, 255, 0))
        img.draw_rect(x, y, w, h, color, 2)
        label = "#{} {} {}".format(cand["candidate_id"], cand["color"], cand["shape"])
        if cand["x_cm"] is not None:
            label += " ({:.1f},{:.1f})".format(cand["x_cm"], cand["y_cm"])
        # Keep long labels off the adjacent bins.
        tx = x+w-len(label)*9 if x > 350 else x
        ty = y+h+2 if y > 165 else y-16
        img.draw_string(max(0, tx), max(0, ty), label, color, 1)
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


def open_display(config):
    if not config.get("display", {}).get("enabled", True):
        print("已配置无头运行，跳过屏幕初始化", flush=True)
        return None
    try:
        from maix import display
        return display.Display()
    except Exception as exc:
        print("屏幕初始化失败，转为无头运行：{}".format(exc), flush=True)
        return None


def main():
    from maix import app, camera, image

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
    preview = Preview()
    server = ThreadingHTTPServer(
        (tool_cfg.get("host", "127.0.0.1"), int(tool_cfg.get("port", 8010))),
        make_handler(service, preview),
    )
    threading.Thread(target=server.serve_forever, daemon=True).start()
    preview_server = None
    if tool_cfg.get("preview_port"):
        try:
            preview_server = ThreadingHTTPServer(
                ("0.0.0.0", int(tool_cfg["preview_port"])), make_handler(None, preview))
            threading.Thread(target=preview_server.serve_forever, daemon=True).start()
        except OSError as exc:
            print("预览端口启动失败：{}".format(exc), flush=True)
    print("工具服务已启动：http://{}:{}".format(
        tool_cfg.get("host", "127.0.0.1"), tool_cfg.get("port", 8010)), flush=True)

    cam_cfg = config.get("camera", {})
    import numpy as np
    from detector import Detector
    detector = Detector(cam_cfg, detection_region(cam_cfg))
    crop = camera_roi(cam_cfg, "preview_roi")
    cam = None
    disp = None
    try:
        cam = camera.Camera(int(cam_cfg.get("width", 640)),
                            int(cam_cfg.get("height", 480)))
        write_busy()
        disp = open_display(config)
        frames = 0
        fps = 0.0
        fps_started = time.monotonic()
        while not app.need_exit():
            img = cam.read()
            if img is None:
                time.sleep(0.02)
                continue
            frame = np.frombuffer(img.to_bytes(), dtype=np.uint8).reshape(
                cam_cfg["height"], cam_cfg["width"], 3)
            blobs, containers = detector.detect(frame)
            locate_boxes(containers, homography, config.get("box_offsets_cm"),
                         config.get("box_reference_cm"))
            candidates = build_candidates(
                blobs, homography, config.get("workspace_cm"))
            frames += 1
            now = time.monotonic()
            if now - fps_started >= 1.0:
                fps = frames / (now - fps_started)
                frames = 0
                fps_started = now
            state.update_frame(candidates, fps, containers)
            send_frame = preview.due(now)
            if disp is not None or send_frame:
                try:
                    view = img.crop(*crop) if crop else img
                    draw_candidates(view, candidates, image, fps, crop or (0, 0), containers)
                except Exception as exc:
                    print("Preview rendering failed:", exc, flush=True)
                    continue
                try:
                    if disp is not None:
                        disp.show(view)
                except Exception as exc:
                    print("画面输出失败，转为无头运行：{}".format(exc), flush=True)
                    disp = None
            if send_frame:
                try:
                    preview.publish(view)
                except Exception as exc:
                    preview.next_at = time.monotonic() + 1
                    print("JPEG编码失败：{}".format(exc), flush=True)
    finally:
        if preview_server is not None:
            preview_server.shutdown()
            preview_server.server_close()
        server.shutdown()
        server.server_close()
        disp = None
        if cam is not None:
            try:
                cam.close()
            finally:
                clear_busy()


if __name__ == "__main__":
    main()

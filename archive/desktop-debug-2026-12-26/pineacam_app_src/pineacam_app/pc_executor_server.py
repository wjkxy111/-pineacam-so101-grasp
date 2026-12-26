#!/usr/bin/env python3
"""电脑执行端：接收松果CAM坐标，调用已验证的SO-101视觉抓放程序。

在Windows电脑上运行。默认项目目录C:\\Users\\34542\\Desktop\\so101，
盒子中心由同帧检测提供。一次pick_and_place完成抓取、放入盒子、复位。
同一request_id只执行一次。执行中的同号请求返回in_progress，其他新动作拒绝且不排队。
急停只终止当前控制进程，舵机保持最后目标力矩，不切力矩防掉臂。
"""
import json
import math
import sqlite3
import sys
import time
import win32job
import os
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SO101_DIR = Path(os.environ.get("SO101_DIR", r"C:\Users\34542\Desktop\so101"))
CAMERA_PYTHON = os.environ.get(
    "CAMERA_PYTHON",
    r"C:\Users\34542\PycharmProjects\PythonProject12\.venv\Scripts\python.exe")
HOST = os.environ.get("EXECUTOR_HOST", "0.0.0.0")
PORT = int(os.environ.get("EXECUTOR_PORT", "8765"))


READ_ONLY = os.environ.get("EXECUTOR_READ_ONLY", "1") != "0"
DRIVER = SO101_DIR / "desktop_grasp_driver"
LOG = DRIVER / "visual_grasp_log.jsonl"
PROJECT = str(SO101_DIR / ".venv" / "Scripts" / "python.exe")
SCENE_TTL = 60
CAM_LEFT_CM = 2.0  # Table +Y, initial viewpoint only.
CAM_INSET_CM = 4.0  # Radial observation inset (30 mm).


def rejected(detail):
    return dict(status="rejected", detail=detail)


class Executor:
    def __init__(self):
        self.camera = None
        self.lock = threading.Lock()
        self.busy = self.stopped = False
        self.active_id = None
        self.job = self.last_result = None
        self.db = sqlite3.connect(Path(__file__).with_suffix(".sqlite3"), check_same_thread=False)
        with self.db:
            self.db.execute("CREATE TABLE IF NOT EXISTS actions(id TEXT PRIMARY KEY, result TEXT)")
            self.db.execute("CREATE TABLE IF NOT EXISTS latch(locked INTEGER)")
            if not self.db.execute("SELECT 1 FROM latch").fetchone():
                self.db.execute("INSERT INTO latch VALUES(0)")
            if self.db.execute("SELECT 1 FROM actions WHERE result IS NULL").fetchone():
                self.db.execute("UPDATE actions SET result=? WHERE result IS NULL",
                                (json.dumps(dict(status="unknown", detail="执行中断，需人工检查")),))
            self.estopped = bool(self.db.execute("SELECT locked FROM latch").fetchone()[0])

    def run_action(self, rid, commands, *, env=None, reset=False, deadline=None, scene=None):
        if READ_ONLY:
            return rejected("read-only")
        if not isinstance(rid, str) or not rid.strip() or len(rid) > 128:
            return rejected("无效request_id")
        with self.lock:
            prior = self.db.execute("SELECT result FROM actions WHERE id=?", (rid,)).fetchone()
            if prior:
                if prior[0] is None and self.active_id != rid:
                    return dict(status="unknown", request_id=rid,
                                detail="上次结果未保存，请人工检查，未再次执行")
                return dict(status="rejected" if prior[0] else "in_progress",
                            detail="重复request_id，未再次执行", request_id=rid,
                            previous_status=json.loads(prior[0])["status"] if prior[0] else None)
            if self.busy:
                return rejected("机械臂忙，不排队")
            if self.db.execute("SELECT 1 FROM actions WHERE result IS NULL").fetchone():
                return rejected("有未保存的动作记录，请检查数据库")
            if self.estopped and not reset:
                return rejected("急停锁定，请先人工检查")
            if deadline is not None and not 0 < deadline - time.time() <= SCENE_TTL:
                return rejected("坐标已过期或时钟异常")
            with self.db:
                self.db.execute("INSERT INTO actions VALUES(?,NULL)", (rid,))
            self.busy, self.stopped = True, False
            self.active_id = rid
        result = dict(status="unknown", detail="动作中断")
        try:
            for index, command in enumerate(commands):
                if deadline and time.time() >= deadline:
                    result = rejected("检测坐标过期")
                    break
                if not reset:
                    endpoint = self.camera.endpoint if self.camera else None
                    if not endpoint or (index and endpoint != env["WRIST_ENDPOINT"]):
                        result = dict(status="error" if index > 1 else "rejected",
                                      detail="Wrist camera not ready or session changed")
                        break
                    if not index:
                        env = dict(env or os.environ, WRIST_ENDPOINT=endpoint)
                offset = LOG.stat().st_size if LOG.exists() else 0
                code, output = self._stage(command, env, DRIVER if reset else SO101_DIR, deadline)
                if reset:
                    ok = code == 0 and "ABORT" not in output and "after_release" in output
                    result = dict(status="success" if ok else "error", log_tail=output[-1000:])
                elif index == 0 and code:
                    result = rejected("路径预检失败 " + output[-700:])
                elif index == len(commands) - 1:
                    result = self._result_from_output(code, output, offset)
                elif code:
                    result = dict(status="error", detail=output[-700:])
                if code:
                    break
        except Exception as exc:
            result = dict(status="unknown", detail=str(exc))
        finally:
            with self.lock:
                # No other action can enter until finalization leaves this lock.
                self.busy = False
                self.active_id = None
                if self.stopped:
                    result = dict(status="unknown", detail="已急停，请人工检查")
                clear_stop = reset and result["status"] == "success" and self.estopped
                result["request_id"] = rid
                if scene is not None:
                    result["scene"] = scene
                try:
                    with self.db:
                        if clear_stop:
                            self.db.execute("UPDATE latch SET locked=0")
                        self.db.execute("UPDATE actions SET result=? WHERE id=?", (json.dumps(result), rid))
                    if clear_stop:
                        self.estopped = False
                except Exception as exc:
                    result = dict(status="unknown", request_id=rid,
                                  detail=f"动作结果保存失败，请人工检查：{exc}")
                self.last_result = result
        return result

    def _stage(self, command, env, cwd, deadline):
        # Wait for job assignment before launching any controller.
        gate = "import subprocess,sys; sys.exit(subprocess.call(sys.argv[1:]) if sys.stdin.buffer.read(1)==b'1' else 1)"
        job = win32job.CreateJobObject(None, "pc_executor_" + os.urandom(16).hex())
        kind = win32job.JobObjectExtendedLimitInformation
        info = win32job.QueryInformationJobObject(job, kind)
        info["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        win32job.SetInformationJobObject(job, kind, info)
        proc = None
        try:
            with self.lock:
                if deadline and time.time() >= deadline:
                    raise RuntimeError("expired scene")
                if self.stopped:
                    raise RuntimeError("stopped")
                proc = subprocess.Popen([sys.executable, "-c", gate, *command], cwd=cwd,
                                        env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.STDOUT)
                win32job.AssignProcessToJobObject(job, int(proc._handle))
                self.job = job
            output, _ = proc.communicate(b"1", timeout=120)
            return proc.returncode, output.decode("utf8", "replace")
        finally:
            with self.lock:
                self.job = None
                job.Close()
            if proc is not None and proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)

    def _result_from_output(self, returncode, output, offset):
        log_path = SO101_DIR / "desktop_grasp_driver" / "visual_grasp_log.jsonl"
        fields = {}
        try:
            with log_path.open("rb") as log:
                log.seek(offset)
                lines = log.read().splitlines()
            if lines:
                last = json.loads(lines[-1])
                fields = {k: last.get(k) for k in
                          ("held", "placed", "returned", "gripper_actual", "in_box_verified",
                           "release_fk_desk_cm", "release_delta_desk_cm", "place_cm")}
        except (OSError, ValueError):
            pass
        success = (returncode == 0 and fields.get("held") is True
                   and fields.get("placed") is True
                   and fields.get("returned") is True)
        return {
            "status": "success" if success else "error",
            "detail": "已执行抓取、松爪并复位，未验证是否入盒" if success else "抓放未完整成功，查看日志尾部",
            "returncode": returncode,
            **fields,
            "log_tail": output[-2000:],
        }

    def pick_and_place(self, args):
        cid, bid = args.get("candidate_id"), args.get("container_id")
        obs = args.get("box_observation")
        if (type(cid) is not int or type(bid) is not int or cid <= 0
                or cid // 1000 != bid // 1000 or not 0 < cid % 1000 < 500
                or not 500 <= bid % 1000 < 999 or not isinstance(obs, dict)
                or obs.get("container_id") != bid
                or any(obs.get(k) != args.get(v) for k, v in
                       (("x_cm", "place_x_cm"), ("y_cm", "place_y_cm"),
                        ("radius_cm", "box_radius_cm")))):
            return rejected("物块、盒子编号或目标观测不一致")
        keys = ("x_cm", "y_cm", "place_x_cm", "place_y_cm", "box_radius_cm", "captured_at")
        try:
            if any(type(args[k]) not in (int, float) or not math.isfinite(args[k]) for k in keys):
                raise ValueError
            x, y, px, py, radius, stamp = (float(args[k]) for k in keys)
            height = float(os.environ.get("PINEA_BOX_HEIGHT", "6"))
        except (KeyError, ValueError, OverflowError):
            return rejected("坐标、盒子参数或时间戳无效")
        if not (8 <= x <= 28 and -16 <= y <= 21 and 8 <= px <= 28 and -21 <= py <= 21):
            return rejected("抓取点或盒子超出工作区")
        if not (0 < height <= 6 and 0 < radius <= 20) or math.hypot(x-px, y-py) <= radius + 1.5:
            return rejected("盒高、尺寸或抓取净空不安全")
        # The workspace check guarantees r >= 8 cm. Only offset the initial
        # wrist viewpoint. The wrist loop measures the remaining correction.
        scale = 1 - CAM_INSET_CM / math.hypot(x, y)
        ax, ay = x * scale, y * scale + CAM_LEFT_CM
        if not (8 <= ax <= 28 and -16 <= ay <= 21):
            return rejected("缩近后的前往点超出工作区")
        if math.hypot(ax-px, ay-py) <= radius + 1.5:
            return rejected("缩近后的前往点距盒子过近")
        coords = list(map(str, (ax, ay, px, py)))
        opts = ["-X", "utf8", "-B", "-u"]
        deadline = stamp + SCENE_TTL
        env = dict(os.environ, PINEA_BOX_RADIUS=str(radius), PINEA_BOX_HEIGHT=str(height),
                   PINEA_DEADLINE=str(deadline))
        color, shape = args.get("target_color"), args.get("target_shape")
        for key in ("PINEA_TARGET_COLOR", "PINEA_TARGET_SHAPE"):
            env.pop(key, None)
        if color not in ("red", "blue", "black") or shape not in ("cube", "cuboid", "rectangle", "cylinder"):
            return rejected("目标颜色或形状无效")
        env.update(PINEA_BOX_COLOR="blue" if obs.get("color") == "blue" else "",
                   PINEA_TARGET_COLOR=color, PINEA_TARGET_SHAPE=shape)
        commands = [
            [PROJECT, *opts, str(DRIVER / "pinea_plan.py"), *coords],
            [PROJECT, *opts, str(DRIVER / "sync_goal.py")],
            [CAMERA_PYTHON, *opts, str(DRIVER / "visual_grasp.py"), *coords[:2],
             "--real", "--cube", "--place", *coords[2:], "--table-verified"],
        ]
        scene = {k: args.get(k) for k in (*keys, "candidate_id", "container_id", "box_observation",
                                          "target_color", "target_shape")}
        scene["approach_xy_cm"] = [ax, ay]
        scene["cam_left_cm"] = CAM_LEFT_CM
        scene["cam_inset_cm"] = CAM_INSET_CM
        return self.run_action(args.get("request_id"), commands, env=env, deadline=deadline, scene=scene)

    def reset_home(self, args):
        return self.run_action(args.get("request_id"),
                               [[PROJECT, "-X", "utf8", "-u", "recover_tmp.py"]], reset=True)

    def stop(self):
        with self.lock, self.db:
            self.estopped = self.stopped = True
            if self.job is not None:
                win32job.TerminateJobObject(self.job, 1)
            self.db.execute("UPDATE latch SET locked=1")
        return dict(status="success", detail="急停已锁定，需人工检查")

    def status(self):
        with self.lock:
            return dict(status="success", busy=self.busy, read_only=READ_ONLY, cam_inset_cm=CAM_INSET_CM, cam_left_cm=CAM_LEFT_CM,
                        wrist_camera=self.camera.status() if self.camera else dict(ready=False, state="off"),
                        server_time=time.time(), estopped=self.estopped, last_result=self.last_result)


EXECUTOR = Executor()


class Handler(BaseHTTPRequestHandler):
    def handle(self):
        peer = os.environ.get("EXECUTOR_PEER")
        self.local_status_only = bool(peer and self.client_address[0] != peer)
        if not self.local_status_only or self.client_address[0] == self.connection.getsockname()[0]:
            super().handle()

    def do_GET(self):
        if self.path == "/tool/arm_status":
            return self._reply(EXECUTOR.status())
        if self.path == "/health":
            return self._reply({"status": "success", "detail": "pc executor ready"})
        self._reply({"status": "error", "detail": "not found"}, 404)

    def do_POST(self):
        if self.local_status_only:
            return self._reply(rejected("peer denied"), 403)
        if READ_ONLY and self.path != "/tool/stop":
            return self._reply({"status": "rejected", "detail": "read-only"}, 403)
        try:
            length = int(self.headers.get("Content-Length", 0))
            args = json.loads(self.rfile.read(length) or b"{}")
        except (ValueError, json.JSONDecodeError):
            return self._reply({"status": "rejected", "detail": "请求体必须是JSON"}, 400)
        if not isinstance(args, dict):
            return self._reply(rejected("需要JSON对象"), 400)
        routes = {
            "/tool/pick_and_place": lambda: EXECUTOR.pick_and_place(args),
            "/tool/reset_home": lambda: EXECUTOR.reset_home(args),
            "/tool/stop": EXECUTOR.stop,
        }
        action = routes.get(self.path)
        if action is None:
            return self._reply({"status": "error", "detail": "未知工具"}, 404)
        rid = ascii(args.get("request_id"))[:100]
        print(time.strftime("%F %T"), "received", self.path, rid, flush=True)
        result = action()
        print(time.strftime("%F %T"), "finished", self.path, rid, result.get("status"),
              ascii(result.get("detail", ""))[-300:], flush=True)
        self._reply(result)

    def _reply(self, payload, code=200):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        print(time.strftime("%F %T"), "[executor]", fmt % args, flush=True)


if __name__ == "__main__":
    print("电脑执行端 http://{}:{}，项目目录{}".format(HOST, PORT, SO101_DIR), flush=True)
    sys.path.insert(0, str(DRIVER))
    from visual_grasp import _prepare_camera
    from wrist_resident import ResidentCamera
    with ThreadingHTTPServer((HOST, PORT), Handler) as server, ResidentCamera(_prepare_camera) as camera:
        EXECUTOR.camera = camera
        server.serve_forever()

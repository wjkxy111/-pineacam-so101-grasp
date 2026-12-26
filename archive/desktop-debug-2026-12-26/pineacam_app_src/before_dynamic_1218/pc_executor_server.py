#!/usr/bin/env python3
"""电脑执行端：接收松果CAM坐标，调用已验证的SO-101视觉抓放程序。

在Windows电脑上运行。默认项目目录C:\\Users\\34542\\Desktop\\so101，
盒子中心桌面坐标(20,0)。一次pick_and_place完成抓取、放入盒子、复位。
同一request_id只执行一次；忙碌时新动作返回in_progress，不排队。
急停只终止当前控制进程，舵机保持最后目标力矩，不切力矩防掉臂。
"""
import json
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


class Executor:
    def __init__(self):
        self.lock = threading.Lock()
        self.process = None
        self.busy = False
        self.estopped = False
        self.results = {}
        self.last_result = None

    def run_action(self, request_id, command):
        if not request_id:
            return {"status": "rejected", "detail": "缺少request_id"}
        with self.lock:
            if request_id in self.results:
                return self.results[request_id]
            if self.busy:
                return {"status": "in_progress", "detail": "机械臂正在执行上一动作"}
            if self.estopped:
                return {"status": "rejected", "detail": "急停未解除，先检查机械臂再reset_home"}
            self.busy = True
        try:
            self.process = subprocess.Popen(
                command, cwd=str(SO101_DIR),
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace")
            output, _ = self.process.communicate(timeout=120)
            result = self._result_from_output(self.process.returncode, output)
        except subprocess.TimeoutExpired:
            self.process.kill()
            output, _ = self.process.communicate()
            result = {"status": "unknown",
                      "detail": "执行超时已终止控制进程；机械臂保持力矩，先人工检查",
                      "log_tail": output[-2000:]}
        except Exception as exc:
            result = {"status": "error", "detail": str(exc)}
        finally:
            with self.lock:
                self.busy = False
                self.process = None
                self.results[request_id] = result
                self.last_result = result
        return result

    def _result_from_output(self, returncode, output):
        log_path = SO101_DIR / "desktop_grasp_driver" / "visual_grasp_log.jsonl"
        fields = {}
        try:
            lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
            if lines:
                last = json.loads(lines[-1])
                fields = {k: last.get(k) for k in
                          ("held", "placed", "returned", "gripper_actual")}
        except (OSError, ValueError):
            pass
        success = (returncode == 0 and fields.get("held") is True
                   and fields.get("placed") is True
                   and fields.get("returned") is True)
        return {
            "status": "success" if success else "error",
            "detail": "抓取、放入盒子并复位完成" if success else "抓放未完整成功，查看日志尾部",
            "returncode": returncode,
            **fields,
            "log_tail": output[-2000:],
        }

    def pick_and_place(self, args):
        try:
            x = float(args["x_cm"])
            y = float(args["y_cm"])
        except (KeyError, TypeError, ValueError):
            return {"status": "rejected", "detail": "x_cm/y_cm必须是数字"}
        if not (8.0 <= x <= 28.0 and -16.0 <= y <= 16.0):
            return {"status": "rejected",
                    "detail": "坐标超出已验证区域x=8..28,y=-16..16"}
        sync = SO101_DIR / ".venv" / "Scripts" / "python.exe"
        command = [
            "cmd", "/c",
            '"{}" -B desktop_grasp_driver\\sync_goal.py && '
            '"{}" -X utf8 -B -u desktop_grasp_driver\\visual_grasp.py '
            '{} {} --real --cube --place 20 0 --table-verified'.format(
                sync, CAMERA_PYTHON, x, y),
        ]
        return self.run_action(args.get("request_id"), command)

    def reset_home(self, args):
        with self.lock:
            self.estopped = False
        command = [
            str(SO101_DIR / ".venv" / "Scripts" / "python.exe"),
            "-X", "utf8", "-u", "desktop_grasp_driver\\recover_tmp.py",
        ]
        return self.run_action(args.get("request_id"), command)

    def stop(self):
        with self.lock:
            self.estopped = True
            process = self.process
        if process is not None and process.poll() is None:
            process.kill()
            return {"status": "success",
                    "detail": "已终止当前控制进程，舵机保持最后目标；人工确认后再复位"}
        return {"status": "success", "detail": "急停已锁定，当前无运行动作"}

    def status(self):
        with self.lock:
            return {"status": "success", "busy": self.busy,
                    "estopped": self.estopped, "last_result": self.last_result}


EXECUTOR = Executor()


class Handler(BaseHTTPRequestHandler):
    def handle(self):
        peer = os.environ.get("EXECUTOR_PEER")
        if not peer or self.client_address[0] == peer:
            super().handle()

    def do_GET(self):
        if self.path == "/tool/arm_status":
            return self._reply(EXECUTOR.status())
        if self.path == "/health":
            return self._reply({"status": "success", "detail": "pc executor ready"})
        self._reply({"status": "error", "detail": "not found"}, 404)

    def do_POST(self):
        if os.environ.get("EXECUTOR_READ_ONLY") == "1":
            return self._reply({"status": "rejected", "detail": "read-only"}, 403)
        try:
            length = int(self.headers.get("Content-Length", 0))
            args = json.loads(self.rfile.read(length) or b"{}")
        except (ValueError, json.JSONDecodeError):
            return self._reply({"status": "rejected", "detail": "请求体必须是JSON"}, 400)
        routes = {
            "/tool/pick_and_place": lambda: EXECUTOR.pick_and_place(args),
            "/tool/reset_home": lambda: EXECUTOR.reset_home(args),
            "/tool/stop": EXECUTOR.stop,
        }
        action = routes.get(self.path)
        if action is None:
            return self._reply({"status": "error", "detail": "未知工具"}, 404)
        self._reply(action())

    def _reply(self, payload, code=200):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        print("[executor]", fmt % args, flush=True)


if __name__ == "__main__":
    print("电脑执行端 http://{}:{}，项目目录{}".format(HOST, PORT, SO101_DIR), flush=True)
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()

"""松果CAM到执行端（电脑或香橙派）的HTTP客户端，零第三方依赖。

一次动作只生成一个request_id；超时重试沿用同一ID，执行端据此去重，
避免网络重试导致重复抓取。超时最终返回unknown，禁止换新指令重抓。
"""
import json
import time
import urllib.error
import urllib.request
import uuid


class ExecutorClient:
    def __init__(self, host, port=8765, timeout=90, retries=2):
        self.base = "http://{}:{}".format(host, port)
        self.timeout = timeout
        self.retries = retries

    def _post_once(self, tool, args, timeout):
        req = urllib.request.Request(
            "{}/tool/{}".format(self.base, tool),
            data=json.dumps(args).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _post(self, tool, args, timeout=None, retries=None):
        args = dict(args)
        args.setdefault("request_id", uuid.uuid4().hex)
        timeout = self.timeout if timeout is None else timeout
        retries = self.retries if retries is None else retries
        last_error = None
        for attempt in range(retries + 1):
            try:
                result = self._post_once(tool, args, timeout)
            except urllib.error.HTTPError as exc:
                return {"status": "rejected", "detail": "HTTP {}".format(exc.code)}
            except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
                last_error = exc
                if attempt < retries:
                    time.sleep(0.3 * (attempt + 1))
                    continue
                return {
                    "status": "unknown",
                    "detail": "执行端无响应，动作可能已经执行；先查状态，不要重复抓取：{}".format(exc),
                    "request_id": args["request_id"],
                }
            result.setdefault("request_id", args["request_id"])
            return result
        return {"status": "unknown", "detail": str(last_error),
                "request_id": args["request_id"]}

    def pick_and_place(self, x_cm, y_cm, *, box, frame_at, request_id, candidate_id=None,
                       target_color=None, target_shape=None):
        # Reference the PC clock. Subtract the entire status round trip as
        # well as the age of the frame, so network lag cannot renew a scene.
        try:
            status = self.arm_status()
            if not isinstance(status, dict) or status.get("status") != "success" or not isinstance(status.get("server_time"), (int, float)):
                raise ValueError("invalid status response")
        except (OSError, ValueError, urllib.error.URLError) as exc:
            print("arm_status failed", self.base, request_id, repr(exc), flush=True)
            return dict(status="rejected", request_id=request_id,
                        detail="执行端状态查询失败，本次未下发动作。请检查电脑执行服务和网络。")
        if status.get("estopped"):
            return {"status": "rejected", "detail": "执行端急停锁定，请人工检查"}
        if status.get("read_only", True):
            return {"status": "rejected", "detail": "执行端只读"}
        if status.get("busy"):
            return {"status": "rejected", "detail": "执行端忙碌，动作仍在执行"}
        captured_at = status["server_time"] - (time.monotonic() - frame_at)
        args = dict(x_cm=x_cm, y_cm=y_cm, place_x_cm=box["x_cm"],
                    place_y_cm=box["y_cm"], box_radius_cm=box["radius_cm"],
                    captured_at=captured_at, request_id=request_id,
                    container_id=box["container_id"],
                    box_observation={k: box.get(k) for k in
                                     ("container_id", "color", "x_cm", "y_cm", "radius_cm", "pixel_center", "bbox", "nominal_desk_cm")})
        if not target_color or not target_shape:
            return {"status": "rejected", "detail": "Missing target color or shape"}
        args.update(target_color=target_color, target_shape=target_shape)
        if candidate_id is not None:
            args["candidate_id"] = candidate_id
        print("pick_and_place submitting", request_id, flush=True)
        result = self._post("pick_and_place", args)
        print("pick_and_place result", request_id, result.get("status"), flush=True)
        detail = str(result.get("detail", ""))
        if (result.get("status") == "error" and "sync_goal.py" in detail
                and "RuntimeError: Unexpected reset pose:" in detail):
            return dict(status="rejected", request_id=request_id,
                        detail="机械臂复位姿态超限，抓取未启动。请先人工检查，勿重复下令。")
        return result

    def arm_status(self):
        with urllib.request.urlopen(self.base + "/tool/arm_status", timeout=5) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def reset_home(self, request_id=None):
        args = {} if request_id is None else {"request_id": request_id}
        return self._post("reset_home", args, timeout=30)

    def stop(self):
        """急停短超时、不排队；本地语音“停”应绕过大模型直接调用。"""
        return self._post("stop", {}, timeout=2, retries=1)

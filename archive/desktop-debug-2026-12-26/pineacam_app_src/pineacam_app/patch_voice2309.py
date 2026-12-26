from pathlib import Path
p=Path("executor_client.py")
s=p.read_text(encoding="utf8")
s=s.replace("        status = self.arm_status()",'''        try:
            status = self.arm_status()
            if not isinstance(status, dict) or status.get("status") != "success" or not isinstance(status.get("server_time"), (int, float)):
                raise ValueError("invalid status response")
        except (OSError, ValueError, urllib.error.URLError) as exc:
            print("arm_status failed", self.base, request_id, repr(exc), flush=True)
            return dict(status="rejected", request_id=request_id,
                        detail="执行端状态查询失败，本次未下发动作。请检查电脑执行服务和网络。")''')
s=s.replace('        return self._post("pick_and_place", args)','''        print("pick_and_place submitting", request_id, flush=True)
        result = self._post("pick_and_place", args)
        print("pick_and_place result", request_id, result.get("status"), flush=True)
        detail = str(result.get("detail", ""))
        if (result.get("status") == "error" and "sync_goal.py" in detail
                and "RuntimeError: Unexpected reset pose:" in detail):
            return dict(status="rejected", request_id=request_id,
                        detail="机械臂复位姿态超限，抓取未启动。请先人工检查，勿重复下令。")
        return result''')
assert "arm_status failed" in s and "submitting" in s
p.write_text(s,encoding="utf8")

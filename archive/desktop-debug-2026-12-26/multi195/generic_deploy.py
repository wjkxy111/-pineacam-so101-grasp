"""Deploy the generic box-center software compensation to 10.100.152.195.

Run from multi195 with the board password in PINEA_PW or on stdin.
Only status/detect/read commands are used; no pick, place, reset or motion.
"""
import json
import os
import sys
import time
from pathlib import Path

import paramiko

import generic_build

HOST = "10.100.152.195"
USER = "root"
BASE = "/root/pineacam_app/pineacam_app"
PW = os.environ.get("PINEA_PW") or sys.stdin.readline().strip()
COMP = [-0.70, 1.71]

generic_build.main()
new_main = Path("generic_main.py").read_bytes()
new_cfg = Path("generic_config.json").read_bytes()
compile(new_main, "generic_main.py", "exec")

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect(HOST, username=USER, password=PW, look_for_keys=False, allow_agent=False, timeout=8)
sftp = ssh.open_sftp()
sftp.chdir(BASE)


def run(cmd):
    _, out, err = ssh.exec_command("cd %s && %s" % (BASE, cmd), timeout=30)
    data = out.read()
    if out.channel.recv_exit_status() != 0:
        raise RuntimeError(err.read().decode("utf8", "replace"))
    return data


def readfile(name):
    with sftp.open(name, "rb") as fh:
        return fh.read()


def detect():
    return json.loads(run("curl -fsS -m 8 -d '{}' localhost:8010/tool/detect_blocks"))


def status():
    return json.loads(run("curl -fsS -m 8 -d '{}' localhost:8010/tool/arm_status"))


def wait(prev_main, prev_cfg, expect_main, expect_cfg, before=None):
    for _ in range(30):
        time.sleep(1)
        try:
            data = detect()
        except Exception:
            continue
        if data.get("status") == "success" and data.get("fps", 0) > 0:
            break
    else:
        raise RuntimeError("no live detector frames")
    if run("systemctl is-active pinea-detector").strip() != b"active":
        raise RuntimeError("pinea-detector not active")
    if readfile("main.py") != expect_main or readfile("config.json") != expect_cfg:
        raise RuntimeError("file readback mismatch")
    if before is not None:
        after = data.get("containers", [])
        if len(before) != len(after):
            raise RuntimeError("container count changed during rollout")
        for b0, b1 in zip(before, after):
            if b0.get("x_cm") is None or b1.get("x_cm") is None:
                continue
            dx = round((b1["x_cm"] - b0["x_cm"]) - COMP[0], 2)
            dy = round((b1["y_cm"] - b0["y_cm"]) - COMP[1], 2)
            if abs(dx) > 0.03 or abs(dy) > 0.03:
                raise RuntimeError("unexpected compensation shift: %s %s" % (b0, b1))
            if b1["radius_cm"] + 1e-9 < b0["radius_cm"]:
                raise RuntimeError("radius shrank after compensation")
    print(json.dumps({"fps": data.get("fps"),
                      "containers": [{k: b.get(k) for k in
                                      ("color", "x_cm", "y_cm", "radius_cm", "place_error",
                                       "center_compensation_cm")}
                                     for b in data.get("containers", [])]},
                     ensure_ascii=False), flush=True)
    return data


assert status().get("busy") is False, "executor busy"
prev_main = readfile("main.py")
prev_cfg = readfile("config.json")
expected = json.loads(prev_cfg)
expected["box_center_compensation_cm"] = COMP
if expected != json.loads(new_cfg):
    raise RuntimeError("local config differs from expected current-config update")
if prev_main != Path("latest_main.py").read_bytes():
    raise RuntimeError("board main.py differs from latest_main.py snapshot")
if prev_cfg != Path("latest_config.json").read_bytes():
    raise RuntimeError("board config.json differs from latest_config.json snapshot")
before = detect()
assert before.get("status") == "success"
base_centers = [dict(b) for b in before.get("containers", [])]

tag = ".beforeBoxComp%d" % int(time.time())
print("backup tag", tag, flush=True)
run("cp -p main.py main.py" + tag)
run("cp -p config.json config.json" + tag)
try:
    for name, data, mode in (("main.tmp", new_main, "main.py"),
                             ("config.tmp", new_cfg, "config.json")):
        with sftp.open(name, "wb") as fh:
            fh.write(data)
        sftp.chmod(name, sftp.stat(mode).st_mode & 0o777)
        if readfile(name) != data:
            raise RuntimeError("upload readback mismatch")
        if mode == "main.py":
            run("python3 -m py_compile " + name)
        sftp.posix_rename(name, mode)
    run("systemctl restart pinea-detector")
    wait(prev_main, prev_cfg, new_main, new_cfg, before=base_centers)
    if status().get("busy") is not False:
        raise RuntimeError("executor no longer idle")
except Exception:
    run("cp -p main.py%s main.py" % tag)
    run("cp -p config.json%s config.json" % tag)
    run("systemctl restart pinea-detector")
    wait(prev_main, prev_cfg, prev_main, prev_cfg)
    raise
finally:
    sftp.close()
    ssh.close()

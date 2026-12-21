import json
import os
import signal
import subprocess
import sys
import time
from http.client import HTTPConnection
from pathlib import Path
from threading import Event

CAM = Path('/root/pineacam_app/pineacam_app')
VOICE = Path('/root/pinea_voice_1.1.12')
CONFIG = '/root/o5_config.json'
stop = Event()


def ready():
    conn = HTTPConnection('127.0.0.1', 8010, timeout=2)
    try:
        conn.request('POST', '/tool/detect_blocks', b'{}',
                     {'Content-Type': 'application/json'})
        response = conn.getresponse()
        data = json.load(response)
        return response.status == 200 and data['status'] == 'success' and float(data['fps']) > 0
    except Exception:
        return False
    finally:
        conn.close()


def close(process, sig):
    if process is None or process.poll() is not None:
        return
    process.send_signal(sig)
    try:
        process.wait(timeout=8)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def main():
    cam = voice = None
    env = os.environ.copy()
    env.setdefault('LD_LIBRARY_PATH', '/usr/local/lib:/usr/lib:/opt/lib:/opt/usr/lib:/soc/lib')
    try:
        cam = subprocess.Popen([sys.executable, '-u', 'main.py'], cwd=str(CAM), env=env)
        print('Detector PID', cam.pid)
        deadline = time.monotonic() + 90
        while not stop.wait(1):
            if cam.poll() is not None or time.monotonic() >= deadline:
                raise RuntimeError('Detector unavailable')
            if ready() and cam.poll() is None:
                break
        if stop.is_set():
            return
        voice = subprocess.Popen(['./o5-harness-rs', '--config', CONFIG, '--headless'],
                                 cwd=str(VOICE), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        print('Camera ready, voice PID', voice.pid)
        while not stop.wait(1):
            if cam.poll() is not None or voice.poll() is not None:
                raise RuntimeError('Child exited, restarting app')
    finally:
        close(voice, signal.SIGTERM)
        close(cam, signal.SIGINT)


if __name__ == '__main__':
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    main()

import psutil,subprocess,urllib.request,json,time,shutil
from pathlib import Path
p=psutil.Process(30452)
root=Path(p.cwd())
assert root==Path('../pineacam_app_src/pineacam_app').resolve()
exe=p.exe()
env=p.environ()
env['PYTHONUTF8']='1'
def status():
 a=json.load(urllib.request.urlopen('http://127.0.0.1:8765/tool/arm_status',timeout=3))
 print({k:a[k] for k in ['busy','read_only','estopped']})
 return a
assert (root/'pc_executor_server.py').read_bytes()==Path('origPC.py').read_bytes()
backup=Path('pc_before')
backup.mkdir()
for i in Path('new').glob('*.*'):
 shutil.copy2(root/i.name,backup/i.name)
test=root/'tests/test_cam_approach.py'
shutil.copy2(test,backup/test.name)
assert not status()['busy'] and not p.children() and any(c.laddr.port==8765 and c.status=='LISTEN' for c in p.net_connections())
p.terminate()
p.wait(5)
for i in Path('new').glob('*.*'):
 shutil.copy2(i,root/i.name)
test.write_text(test.read_text().replace('box_radius_cm=2, captured_at=1','''box_radius_cm=2, captured_at=1, candidate_id=1001, container_id=1500,
                box_observation=dict(container_id=1500, x_cm=px, y_cm=py, radius_cm=2)'''))
q=subprocess.Popen([exe,'pc_executor_server.py'],cwd=root,env=env,creationflags=subprocess.CREATE_NO_WINDOW,stdin=subprocess.DEVNULL,stdout=open('pc.log','ab'),stderr=open('pc.err','ab'))
print(q.pid)
time.sleep(1)
assert q.poll() is None
status()

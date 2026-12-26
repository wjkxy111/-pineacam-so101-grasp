import json,psutil,subprocess,urllib.request,time,os
from pathlib import Path
def status():return json.load(urllib.request.urlopen("http://127.0.0.1:8765/tool/arm_status",timeout=2))
p=psutil.Process(43196)
assert Path(p.cwd()).samefile('.') and p.cmdline()[1]=='pc_executor_server.py'
env=p.environ()
cmd=p.cmdline()
pc=Path('pc_executor_server.py')
vg=Path('../../so101/desktop_grasp_driver/visual_grasp.py')
old=[pc.read_bytes(),vg.read_bytes()]
new=[old[0].replace(b'env.update(PINEA_TARGET_COLOR=color,',b'env.update(PINEA_BOX_COLOR="blue" if obs.get("color") == "blue" else "",\n                   PINEA_TARGET_COLOR=color,'),vg.with_name('blue.stage').read_bytes()]
for path,b,n in zip([pc,vg],old,new):
 assert n!=b
 compile(n,str(path),'exec')
 with open(str(path)+'.beforeBlueX1220','xb') as f:f.write(b)
last=status()
assert not last['busy'] and not last['estopped']
Path('blue287.json').write_text(json.dumps(last['last_result']['scene']))
children=p.children()
assert all(c.name()=='powershell.exe' for c in children)
assert not status()['busy']
p.terminate()
p.wait(5)
for c in psutil.wait_procs(children,timeout=2)[1]:c.terminate()
def start(data):
 for path,n in zip([pc,vg],data):
  path.write_bytes(n)
  assert path.read_bytes()==n
 with open('executor_blue1220.log','ab') as f:
  return subprocess.Popen(cmd,env=env,creationflags=subprocess.CREATE_NO_WINDOW|subprocess.CREATE_NEW_PROCESS_GROUP,stdin=subprocess.DEVNULL,stdout=f,stderr=f)
q=start(new)
for _ in range(25):
 time.sleep(1)
 if q.poll()!=None:break
 try:r=status()
 except Exception:continue
 if r['wrist_camera']['ready']:
  print(q.pid,r);break
else:print('timeout')
if q.poll()!=None:print('rollback',start(old).pid)

from link import *
from pathlib import Path
import time
root=Path('../pineacam_app_src/pineacam_app')
tag='.target'+time.strftime('%m%d%H%M%S')
print(tag)
names=['main.py','executor_client.py']
for n in names:
 old=f.open(n).read()
 for ext,b in [(tag,old),(tag+'.tmp',(root/n).read_bytes())]:
  with f.open(n+ext,'wx') as h:h.write(b)
  f.chmod(n+ext,f.stat(n).st_mode&511)
  assert f.open(n+ext).read()==b
def run(cmd):
 _,o,e=s.exec_command('cd '+base+' && '+cmd)
 print(o.read(),e.read())
 assert o.channel.recv_exit_status()==0
run('python3 -m py_compile '+' '.join(n+tag+'.tmp' for n in names))
import psutil,subprocess,urllib.request,json,time,shutil
from pathlib import Path
p=psutil.Process(16456)
root=Path(p.cwd())
assert root==Path('../pineacam_app_src/pineacam_app').resolve()
exe=p.exe()
env=p.environ()
env['PYTHONUTF8']='1'
def status():
 a=json.load(urllib.request.urlopen('http://127.0.0.1:8765/tool/arm_status',timeout=3))
 print({k:a[k] for k in ['busy','read_only','estopped']})
 return a
a=status()
assert a['estopped'] and not a['busy']
p.terminate()
p.wait(5)
time.sleep(1)
q=subprocess.Popen([exe,'pc_executor_server.py'],cwd=root,env=env,creationflags=subprocess.CREATE_NO_WINDOW,stdin=subprocess.DEVNULL,stdout=open('pc.log','ab'),stderr=open('pc.err','ab'))
print(q.pid)
time.sleep(1)
assert q.poll() is None
status()
assert status()['estopped']
for n in names:
 f.posix_rename(n+tag+'.tmp',n)
 assert f.open(n).read()==(root/n).read_bytes()
run('systemctl restart pinea-detector && systemctl show -p MainPID pinea-detector')

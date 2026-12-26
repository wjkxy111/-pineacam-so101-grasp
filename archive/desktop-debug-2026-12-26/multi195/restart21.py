import psutil,subprocess,http.client,json,time
from pathlib import Path
pc=Path('../pineacam_app_src/pineacam_app/pc_executor_server.py').resolve()
def status(host):
 c=http.client.HTTPConnection(host,8765,timeout=3)
 c.request('GET','/tool/arm_status')
 a=json.load(c.getresponse())
 assert not a['busy'] and not a['estopped'] and not a['read_only']
 print(host,a['wrist_camera'])
hosts=['10.100.152.153','127.0.0.1']
jobs=[]
for pid,host in zip([19384,25528],hosts):
 p=psutil.Process(pid)
 assert Path(p.cwd())==pc.parent and p.cmdline()[-1]==pc.name
 jobs.append((p,p.cmdline(),p.environ()))
 status(host)
assert pc.read_bytes()==Path('pre21_pc_executor_server.py').read_bytes()
pc.write_bytes(Path('pc21.py').read_bytes())
for p,cmd,env in jobs:
 p.terminate()
 p.wait(5)
for p,cmd,env in jobs:
 q=subprocess.Popen(cmd,cwd=pc.parent,env=env,creationflags=subprocess.CREATE_NO_WINDOW,stdout=open('range21_%d.log'%p.pid,'ab'),stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL)
 time.sleep(1)
 print(q.pid,q.poll())
for host in hosts:status(host)

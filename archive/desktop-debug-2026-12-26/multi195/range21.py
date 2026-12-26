from link import f,s,base
from pathlib import Path
import json,time
def run(cmd):
 _,o,e=s.exec_command('cd '+base+' && '+cmd)
 b=o.read()
 if o.channel.recv_exit_status():raise RuntimeError(e.read().decode())
 return b
def status():
 a=json.loads(run("curl -fsS -m 6 -d '{}' localhost:8010/tool/arm_status"))
 print(a['busy'],a['wrist_camera'])
 assert not a['busy']
def detect():
 return json.loads(run("curl -fsS -m 5 -d '{}' localhost:8010/tool/detect_blocks"))
def sample():
 rows=[]
 for i in range(10):
  a=detect()
  assert a['status']=='success'
  print(a['fps'],len(a['candidates']),[(b['pixel_center'],b.get('place_error')) for b in a['containers']])
  rows.append(a)
  time.sleep(.25)
 Path('range21_live.json').write_text(json.dumps(rows,indent=2))
 Path('range21.jpg').write_bytes(run('curl -fsS localhost:8011/snapshot'))
 status()
if __name__=='__main__':
 status()
 tag='.pre21.'+str(int(time.time()))
 print(tag)
 files={'main.py':'coord_main.py','config.json':'coord_config.json'}
 for n,p in files.items():
  assert f.open(n).read()==Path('pre21_main.py' if n=='main.py' else 'coord_config_30.bak').read_bytes()
  run('cp -p '+n+' '+n+tag)
  f.put(p,n+tag+'.new')
  f.chmod(n+tag+'.new',f.stat(n).st_mode&511)
  assert f.open(n+tag+'.new').read()==Path(p).read_bytes()
 status()
 try:
  for n in files:f.posix_rename(n+tag+'.new',n)
  run('systemctl restart pinea-detector')
  for i in range(25):
   time.sleep(1)
   try:
    if detect()['status']=='success':break
   except Exception:pass
  else:raise RuntimeError('no detect')
  print(run('systemctl is-active pinea-detector'))
  for n,p in files.items():assert f.open(n).read()==Path(p).read_bytes()
 except Exception:
  for n in files:run('cp -p '+n+tag+' '+n)
  run('systemctl restart pinea-detector')
  raise
 sample()

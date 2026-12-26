import ast,math,time,psutil,subprocess,json,urllib.request,os
from pathlib import Path
from link import f,s
pc=Path('../pineacam_app_src/pineacam_app/pc_executor_server.py').resolve()
vg=Path('../so101/desktop_grasp_driver/visual_grasp.py').resolve()
old=Path('ws_main.py').read_bytes()
def change(data,a,b):
 assert data.count(a)==1
 data=data.replace(a,b)
 compile(data,'test','exec')
 return data
board=change(old,b'-16 <= b["y_cm"]',b'-21 <= b["y_cm"]')
prev=[Path(str(t)+'.beforeNegY1797711499').read_bytes() for t in (pc,vg)]
new=[change(prev[0],b'all(8 <= a <= 28 and -16 <= b <= 21 for a, b in ((x, y), (px, py)))',b'(8 <= x <= 28 and -16 <= y <= 21 and 8 <= px <= 28 and -21 <= py <= 21)'),change(prev[1],b'-16 <= y <= 21 and abs(DROP_DX)',b'-21 <= y <= 21 and abs(DROP_DX)')]
ns=dict(DROP_DX=-4,desk_to_model=lambda x,y:(x,y))
for data,name in [(board,'box_error'),(new[1],'release_target')]:
 func=next(n for n in ast.walk(ast.parse(data)) if isinstance(n,ast.FunctionDef) and n.name==name)
 exec(compile(ast.Module([func],[]),'test','exec'),ns)
gate=next(n.test for n in ast.walk(ast.parse(new[0])) if isinstance(n,ast.If) and n.lineno==213)
for y in [-21.01,-21,-18,-16,0,21,21.01]:
 ok=-21<=y<=21
 assert (ns['box_error']([dict(x_cm=20,y_cm=y)]) is None)==ok
 assert eval(compile(ast.Expression(gate),'test','eval'),dict(x=20,y=0,px=20,py=y))!=ok
 assert eval(compile(ast.Expression(gate),'test','eval'),dict(x=20,y=y,px=20,py=0))!=(-16<=y<=21)
 ns['BOX_RADIUS']=9
 try:r=ns['release_target'](20,y)
 except ValueError:assert not ok
 else:assert ok and r==(16,y)
print('boundaries passed')
def run(cmd):
 _,o,e=s.exec_command(cmd)
 out=o.read()
 if o.channel.recv_exit_status():raise RuntimeError(e.read())
 return out
def status():
 for a in [json.load(urllib.request.urlopen('http://127.0.0.1:8765/tool/arm_status',timeout=4)),json.loads(run("curl -fsS -m 5 -d '{}' localhost:8010/tool/arm_status"))]:
  assert not a['busy'] and not a['estopped']
  assert a['wrist_camera']['ready']
def read(n):return f.open(n,'rb').read()
def save(n,data):
 with f.open(n,'wb') as h:h.write(data)
 f.chmod(n,f.stat('main.py').st_mode&511)
 assert read(n)==data
def verify(data):
 for i in range(30):
  time.sleep(1)
  try:
   status()
   a=json.loads(run("curl -fsS -m 5 -d '{}' localhost:8010/tool/detect_blocks"))
   assert a['fps']>0
   print(a['fps'],[(b['x_cm'],b['y_cm'],b['radius_cm'],b['place_error']) for b in a['containers']])
   break
  except Exception as exc:err=exc
 else:raise err
 assert read('main.py')==data
 print(run('systemctl is-active pinea-detector'))


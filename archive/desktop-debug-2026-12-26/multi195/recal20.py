from range21 import *
from statistics import median,mean
from five_old_vision_core import calibration_from_config,apply_homography
import math,sys
d=Path('cal20');d.mkdir(exist_ok=True)
targets={'blackcube':[15,-15],'redcube':[25,-15],'bluecuboid':[25,0],'redcuboid':[25,15],'bluecube':[15,15]}
def sample(name,count):
 rows=[]
 for i in range(count):
  a=detect();rows.append(a);time.sleep(.1)
 (d/(name+'.json')).write_text(json.dumps(rows))
 (d/(name+'.jpg')).write_bytes(run('curl -fsS localhost:8011/snapshot'))
 print(rows[0]['detail'],len(set(a['candidates'][0]['candidate_id'] for a in rows)))
 return rows
def get(a,k):
 c,=[c for c in a['candidates'] if c['color']+c['shape']==k]
 return c
n='config.json'
if len(sys.argv)==1:
 old=f.open(n).read();(d/'orig.json').write_bytes(old)
 cfg=json.loads(old)
 rows=sample('before',25)
 markers=[dict(pixel=list(map(median,zip(*(get(a,k)['pixel_center'] for a in rows)))),desk_cm=v) for k,v in targets.items()]
 cfg['calibration']['markers']=markers
 h,e=calibration_from_config(cfg)
 print(e)
 for m in markers:print(m,apply_homography(h,*m['pixel']))
 cfg['calibration']['homography']=h
 (d/n).write_bytes((json.dumps(cfg,ensure_ascii=False,indent=2)+'\n').encode())
else:
 old=(d/'orig.json').read_bytes();data=(d/n).read_bytes()
 tag=n+'.beforeRecal.'+str(int(time.time()))
 assert f.open(n).read()==old
 assert f.open('vision_core.py').read()==Path('five_old_vision_core.py').read_bytes()
 run('cp -p config.json '+tag)
 assert f.open(tag).read()==old
 (d/'backup.txt').write_text(tag)
 f.put(str(d/n),tag+'.tmp')
 f.chmod(tag+'.tmp',f.stat(n).st_mode&511)
 assert f.open(tag+'.tmp').read()==data and f.open(n).read()==old
 f.posix_rename(tag+'.tmp',n)
 try:
  run('systemctl restart pinea-detector')
  for i in range(25):
   time.sleep(1)
   try:
    if detect()['fps']>0:break
   except Exception:pass
  else:raise RuntimeError('camera')
  assert f.open(n).read()==data
  print(tag,run('systemctl is-active pinea-detector'),flush=True)
 except Exception:
  run('cp -p '+tag+' config.json && systemctl restart pinea-detector');raise
 rows=sample('after',30)
 print(set(len(a['candidates']) for a in rows),min(a['fps'] for a in rows),max(a['fps'] for a in rows))
 for k,v in targets.items():
  cs=[get(a,k) for a in rows]
  pts=[(c['x_cm'],c['y_cm']) for c in cs]
  print(k,list(map(mean,zip(*pts))),max(math.dist(p,v) for p in pts),sum(c['graspable'] for c in cs))
 print(run('systemctl is-active pinea-detector; date'))


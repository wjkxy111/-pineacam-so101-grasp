from range21 import *
p=Path('y15');p.mkdir(exist_ok=True)
from statistics import median,mean
def sample(name,count):
 rows=[]
 for i in range(count):
  a=detect();rows.append(a);time.sleep(.12)
 (p/(name+'.json')).write_text(json.dumps(rows))
 (p/(name+'.jpg')).write_bytes(run('curl -fsS localhost:8011/snapshot'))
 boxes=[r['containers'][0] for r in rows if len(r['containers'])==1 and r['containers'][0]['color']=='black']
 print(name,len(boxes),len(set(b['container_id'] for b in boxes)),boxes[0])
 assert len(boxes)==count
 for vals in [[b['y_cm'] for b in boxes],[b['x_cm'] for b in boxes],[b['nominal_desk_cm'][1] for b in boxes],[r['fps'] for r in rows]]:
  print(min(vals),mean(vals),median(vals),max(vals))
 return boxes
n='config.json'
old=(p/n).read_bytes()
assert f.open(n).read()==old
bs=sample('before',25)
assert all(abs(b['y_cm']-22)<.4 for b in bs)
offset=round(15-median(b['nominal_desk_cm'][1] for b in bs),3)
cfg=json.loads(old);cfg['box_offsets_cm']['black'][1]=offset
data=(json.dumps(cfg,ensure_ascii=False,indent=2)+'\n').encode()
(p/'new.json').write_bytes(data)
tag=n+'.beforeBlackY15.'+str(int(time.time()))
status()
run('cp -p config.json '+tag)
(p/'backup.txt').write_text(tag)
f.put(str(p/'new.json'),tag+'.tmp')
f.chmod(tag+'.tmp',f.stat(n).st_mode&511)
assert f.open(tag+'.tmp').read()==data and f.open(n).read()==f.open(tag).read()==old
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
 print(tag,offset,run('systemctl is-active pinea-detector'))
except Exception:
 run('cp -p '+tag+' config.json && systemctl restart pinea-detector');raise
bs=sample('after',40)
print(sum(not b.get('place_error') for b in bs),run('systemctl is-active pinea-detector'))
status()

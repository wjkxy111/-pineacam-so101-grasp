from link import *
def run(c):
 _,o,e=s.exec_command('cd '+base+' && '+c)
 print(o.read().decode(),e.read().decode())
 assert o.channel.recv_exit_status()==0
import time,statistics,math
from vision_core import calibration_from_config,apply_homography
cfg=json.loads(f.open('config.json').read())
h,err=calibration_from_config(cfg)
print('err',err,'same',json.loads(f.open('calibration_points.json').read())==cfg['calibration'])
def sample(name,n=10):
 rows=[]
 for i in range(n):
  _,o,e=s.exec_command("curl -fsS -d '{}' http://127.0.0.1:8010/tool/detect_blocks")
  a=json.load(o);rows.append(a)
  print([(b['color'],b['pixel_center'],b.get('x_cm'),b.get('y_cm'),b.get('radius_cm')) for b in a['containers']+a['candidates']])
  time.sleep(.15)
 json.dump(rows,open(name+'.json','w'),indent=2)
 return rows
sample('coord_check',3)
_,o,e=s.exec_command('curl -fsS http://127.0.0.1:8011/snapshot')
open('coord_check.jpg','wb').write(o.read())

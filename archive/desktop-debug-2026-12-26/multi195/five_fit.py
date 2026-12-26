from range21 import *
from statistics import median
from five_old_vision_core import calibration_from_config,apply_homography
cfg=json.loads(Path('five_old_config.json').read_bytes())
rows=[]
for i in range(20):
 rows.append(detect());time.sleep(.1)
Path('five_before.json').write_text(json.dumps(rows))
markers=[]
for color,shape,xy in [('black','cube',[15,15]),('blue','cuboid',[25,15]),('blue','cube',[25,0]),('red','cuboid',[25,-15]),('red','cube',[15,-15])]:
 pts=[c['pixel_center'] for a in rows for c in a['candidates'] if c['color']==color and c['shape']==shape and c['cy']>190]
 print(color,shape,len(pts),min(pts),max(pts))
 assert len(pts)==20
 markers.append(dict(pixel=list(map(median,zip(*pts))),desk_cm=xy))
cfg['calibration']['markers']=markers
h,err=calibration_from_config(cfg)
print(h,err)
for m in markers:print(m,apply_homography(h,*m['pixel']))
cfg['calibration']['homography']=h
cfg['camera']['detect_polygon']=[[20,70],[255,70],[255,193],[375,193],[410,150],[410,70],[590,70],[590,410],[20,410]]
Path('five_config.json').write_text(json.dumps(cfg,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
print(run('systemctl show pinea-detector -p ExecStart; grep -n mask detector.py'))

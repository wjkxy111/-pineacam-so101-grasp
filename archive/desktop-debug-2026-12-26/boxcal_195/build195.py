from pathlib import Path
import json,statistics,importlib.util
def load(p): return json.loads(Path(p).read_bytes())
old=Path('main.py').read_text(encoding='utf8')
src=Path('../pineacam_app_src/pineacam_app/main.py').read_text(encoding='utf8')
new=old[:old.index('def locate_boxes')]+src[src.index('def calibrated_box_center'):src.index('class SharedState')]+old[old.index('class SharedState'):]
new=new.replace('locate_boxes(containers, homography)','locate_boxes(containers, homography, config.get("box_centers"))')
Path('main195.py').write_bytes(new.encode())
import main195 as m
cfg=load('readback.json')
ds,h=load('three195.json')
assert h==cfg['calibration']['homography']
cfg.pop('box_centers_pending')
for color,delta in dict(red=(-1.54,-.96),blue=(-1.32,-.25),black=(-1.19,.41)).items():
 pts=[b['pixel_center'] for d in ds for b in d if b['color']==color]
 p=list(map(statistics.median,zip(*pts)))
 raw=m.apply_homography(h,*p)
 target=[round(a+b,3) for a,b in zip(raw,delta)]
 print(color,p,raw,target)
 cfg['box_centers'][color]=[dict(pixel=p,desk_cm=target,delta_cm=delta)]
for boxes in ds:
 m.locate_boxes(boxes,h,cfg['box_centers'])
 assert all('x_cm' in b for b in boxes)
 for b in boxes:b['pixel_center'][0]+=5
 m.locate_boxes(boxes,h,cfg['box_centers'])
 assert all('x_cm' not in b for b in boxes)
Path('active195.json').write_bytes(json.dumps(cfg,ensure_ascii=False,indent=2).encode())

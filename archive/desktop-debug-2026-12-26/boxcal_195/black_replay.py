from pathlib import Path
import json,math,sqlite3
import live_main as m
cfg=json.loads(Path('live_config.json').read_bytes())
h=cfg['calibration']['homography']
off=cfg['box_offsets_cm']
b=dict(color='black',bbox=[483,128,108,103],pixel_center=[538.6,178.8])
def xy(p):return m.apply_homography(h,p[0],p[1]+cfg['camera']['preview_roi'][1])
def sub(a,b):return [round(x-y,4) for x,y in zip(a,b)]
def detect():
 m.locate_boxes([b],h,off)
 assert m.box_error([b]) is None
 return [b['x_cm'],b['y_cm']]
assert detect()==[13.8,14.19]
# Opposite base corners estimated from now.jpg. Upper left partially hidden.
base=[xy(p) for p in [(483,100),(575,175)]]
center=[sum(v)/2 for v in zip(*base)]
print('estimated opening projected to desk',center,'nominal',b['nominal_desk_cm'])
print('sensitivity',xy((525,133)),xy((533,142)))
db=sqlite3.connect('file:../pineacam_app_src/pineacam_app/pc_executor_server.sqlite3?mode=ro',uri=True)
scenes=[d['scene'] for r, in db.execute('select result from actions order by rowid desc') if r and (d:=json.loads(r)).get('scene') and d['status']=='success']
logs=[json.loads(l) for l in Path('../so101/desktop_grasp_driver/visual_grasp_log.jsonl').read_bytes().splitlines() if b'release_fk_desk_cm' in l]
for d,s in zip(reversed(logs),scenes):
 target=[s['place_x_cm'],s['place_y_cm']]
 fk=d['release_fk_desk_cm']
 assert math.dist(sub(fk,target),d['release_delta_desk_cm'])<.001
 print(target,fk,sub(fk,target),math.dist(fk,target),d['place_trace_cm'][-1],d['in_box_verified'])
fk=logs[-1]['release_fk_desk_cm']
print('last bias',sub(fk,center),math.dist(fk,center))
old=off['black']
off['black']=[round(x,2) for x in sub(center,b['nominal_desk_cm'])]
print('old/new/change',old,off['black'],sub(off['black'],old),'replay',detect(),b)
Path('black_candidate.json').write_bytes(json.dumps(cfg,ensure_ascii=False,indent=2).encode())

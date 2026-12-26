import sys,json,math,pathlib
sys.path.insert(0,'../pineacam_app_src/pineacam_app')
from main import locate_boxes,apply_homography,box_error
from pathlib import Path
cfg=json.loads(Path('config.json').read_bytes())
h=cfg['calibration']['homography']
boxes=[next(x for x in d['containers'] if x['color']=='black') for d in json.load(open('samples.json'))]
p=[473.8,131.4]
rim=[[435,26],[524,30],[523,110],[433,105]]
q=[sum(x)/4+y for x,y in zip(zip(*rim),[0,54])]
a,b=[apply_homography(h,*pt) for pt in [p,q]]
for m,n in [(p,q),(a,b)]:
 print(m,n,[j-i for i,j in zip(m,n)],math.dist(m,n))
trial={'black':[dict(pixel=p,desk_cm=[round(x,3) for x in b])]}
locate_boxes(boxes,h,trial)
print(boxes[0],box_error(boxes[:1]))
assert all(x['x_cm']==round(b[0],2) and x['y_cm']==round(b[1],2) for x in boxes)
assert 'box_centers' not in cfg
cfg['box_centers']={'black':[]}
cfg['box_centers_pending']={'source':'image_only_table_plane_estimate_requires_independent_measurement','rim_preview_px':rim,'opening_full_px':q,'candidate':trial}
locate_boxes(boxes,h,cfg['box_centers'])
assert all('x_cm' not in x for x in boxes)
Path('checked.json').write_text(json.dumps(cfg,ensure_ascii=False,indent=2)+'\n',encoding='utf8')

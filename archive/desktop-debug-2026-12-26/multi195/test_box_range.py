from pathlib import Path
import json,math
from coord_main import locate_boxes, box_error, calibration_from_config
cfg=json.loads(Path('coord_config.json').read_bytes())
h,_=calibration_from_config(cfg)
refs=cfg['box_reference_cm']
def check(b,r):
    refs['red']['max_distance_px']=r
    locate_boxes([b],h,cfg['box_offsets_cm'],refs)
    return box_error([b]),b['x_cm'],b['y_cm'],b['radius_cm']
for case in ('before','after','moved','check'):
    data=json.loads(Path('coord_'+case+'.json').read_bytes())
    for row in data:
        b=row['containers'][0].copy()
        a=check(b,30)
        z=check(b,100)
        assert a[1:]==z[1:]
        assert not b.get('reference_error')
        if case in ('moved','check'):
            assert '校正' in a[0] and not z[0]
        elif case=="before": assert not z[0]
    print(case,len(data),a,z)
for dist in (30,31,95,100,100.1):
    b.update(pixel_center=[425-dist,149.9],bbox=[375-dist,100,100,100])
    a=check(b,30)
    z=check(b,100)
    print(dist,a,z)
    assert bool(b.get('reference_error'))==(dist>100)
    assert bool(z[0])==(dist>100)

for y in (-16.01,-16,21,21.01):
    assert bool(box_error([dict(x_cm=15,y_cm=y)]))==(y < -16 or y > 21)
print('Y bounds passed')

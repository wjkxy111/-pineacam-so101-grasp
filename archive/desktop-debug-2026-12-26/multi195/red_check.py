from pathlib import Path
import json, math, copy
from five_old_vision_core import calibration_from_config,apply_homography
src=Path("five_old_main.py").read_text(encoding="utf8")
exec(src[src.index("def locate_boxes"):src.index("class ",src.index("def box_error"))])
old=json.loads(Path("five_config.json").read_bytes())
cfg=copy.deepcopy(old)
del cfg["box_reference_cm"]["red"]
cfg["box_offsets_cm"]["red"]=[0,0]
h,_=calibration_from_config(cfg)
def calc(c,u,v):
 b=dict(color="red",pixel_center=[u,v],bbox=[u-55,v-53,110,106])
 locate_boxes([b],h,c["box_offsets_cm"],c["box_reference_cm"])
 return b["x_cm"],b["y_cm"],box_error([b])
for u,v in [(477.6,206.7),(425,149.9),(460,218),(460,300),(325,295),(195,295),(220,230),(540,290),(320,370),(140,270)]:
 print(u,v,calc(old,u,v),calc(cfg,u,v))
assert calc(old,477.6,206.7)[:2]==(21.53,20.93)
assert calc(cfg,477.6,206.7)==(13.79,17.34,None)
for u,v in [(460,300),(325,295),(195,295),(220,230)]:
 assert calc(old,u,v)[2] and not calc(cfg,u,v)[2]
for u,v in [(540,290),(320,370),(140,270),(425,149.9)]:assert calc(cfg,u,v)[2]
Path("red_config.json").write_bytes(json.dumps(cfg,ensure_ascii=False,indent=2).encode())

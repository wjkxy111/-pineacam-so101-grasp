from remote import s
import json,time
from pathlib import Path
ds=[]
for i in range(10):
 _,o,e=s.exec_command('curl -fsS --max-time 4 -d {} http://127.0.0.1:8010/tool/detect_blocks')
 d=json.load(o)
 ds.append(d)
 time.sleep(.18)
Path('detect195_after.json').write_bytes(json.dumps(ds,ensure_ascii=False,indent=2).encode())
print(d['status'],d['fps'],d['place_error'])
for color in ['red','blue','black']:
 bs=[b for d in ds for b in d['containers'] if b['color']==color]
 print(color,len(bs),set((b.get('x_cm'),b.get('y_cm')) for b in bs),[tuple(round(b[k]-a,3) for k,a in zip(['x_cm','y_cm'],b['nominal_desk_cm'])) for b in bs if 'x_cm' in b])

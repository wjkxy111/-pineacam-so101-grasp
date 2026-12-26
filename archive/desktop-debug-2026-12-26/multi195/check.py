from link import *
import time
for i in range(3):
 _,o,e=s.exec_command('curl -fsS -d {} http://127.0.0.1:8010/tool/detect_blocks')
 a=json.load(o)
 print(a['fps'],[(c['color'],c['pixel_center']) for c in a['candidates']],[(c['color'],c['container_id']) for c in a['containers']])
 json.dump(a,open('detect'+str(i)+'.json','w'),ensure_ascii=True,indent=2)
 time.sleep(.3)
_,o,e=s.exec_command('curl -fsS http://127.0.0.1:8011/snapshot')
open('current.jpg','wb').write(o.read())

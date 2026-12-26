from remote import *
import json,urllib.request
data=[]
for i in range(10):
 _,o,e=s.exec_command('curl -s -d {} http://127.0.0.1:8010/tool/detect_blocks')
 data.append(json.load(o))
 print(next(x['pixel_center'] for x in data[-1]['containers'] if x['color']=='black'))
 if i==4: urllib.request.urlretrieve('http://10.100.152.195:8011/snapshot','paired.jpg')
json.dump(data,open('samples.json','w'))

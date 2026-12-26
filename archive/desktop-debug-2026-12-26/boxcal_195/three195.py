from remote import *
import json,urllib.request
f=s.open_sftp()
cfg=json.load(f.open('/root/pineacam_app/pineacam_app/config.json'))
print(cfg['calibration']['homography'],cfg['camera']['preview_roi'])
ds=[]
for i in range(7):
 _,o,e=s.exec_command('curl -s -d {} http://127.0.0.1:8010/tool/detect_blocks')
 ds.append(json.load(o)['containers'])
 if i==3: urllib.request.urlretrieve('http://10.100.152.195:8011/snapshot','three195.jpg')
 print([(b['color'],b['pixel_center'],b['x_cm'],b['y_cm']) for b in ds[-1]])
json.dump([ds,cfg['calibration']['homography']],open('three195.json','w'))

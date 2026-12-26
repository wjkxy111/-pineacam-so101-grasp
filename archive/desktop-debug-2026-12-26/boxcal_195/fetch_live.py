from remote import *
import urllib.request,json
f=s.open_sftp()
for a in ['main.py','config.json','pc_executor_server.py','calibration_points.json']:
 f.get('/root/pineacam_app/pineacam_app/'+a,'live_'+a)
urllib.request.urlretrieve('http://10.100.152.195:8011/snapshot','now.jpg')

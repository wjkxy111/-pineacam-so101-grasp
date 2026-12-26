from remote import *
f=s.open_sftp()
f.chdir('/root/pineacam_app/pineacam_app')
for n in ['main.py','config.json','vision_core.py','detector.py','executor_client.py','calibration_points.json']: f.get(n,n)

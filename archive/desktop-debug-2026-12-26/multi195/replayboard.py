import cv2,numpy as np
from main import *
from detector import Detector
cfg=load_config()
cam=cfg['camera']
im=cv2.imread('/tmp/replay195.jpg')
print(im.shape)
frame=np.zeros((480,640,3),np.uint8)
frame[54:54+len(im)]=im[:,:,::-1]
blocks,boxes=Detector(cam,detection_region(cam)).detect(frame)
h,_=calibration_from_config(cfg)
locate_boxes(boxes,h,cfg['box_offsets_cm'])
state=SharedState(15)
state.update_frame(build_candidates(blocks,h,cfg['workspace_cm']),0,boxes)
a=ToolService(state,None).handle('detect_blocks',{})[1]
print([(b['color'],b['container_id'],b['place_error']) for b in a['containers']])
json.dump(a,open('/tmp/replay195.json','w'),indent=2)

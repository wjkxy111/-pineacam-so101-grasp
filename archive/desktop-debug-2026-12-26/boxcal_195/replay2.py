exec(open('verify.py').read().split("Path('checked.json')")[0])
d=json.loads(Path('readback.json').read_bytes())
assert d==cfg
locate_boxes(boxes,h,d['box_centers_pending']['candidate'])
assert all(box_error([x]) and x['x_cm']==7.7 for x in boxes)
print('10/10 outside')
import cv2
for name in ['scene.jpg','paired.jpg']:
 im=cv2.imread(name,0)
 print(name,[round(im[75:106,u:u+12].mean(),1) for u in [375,409,535]])

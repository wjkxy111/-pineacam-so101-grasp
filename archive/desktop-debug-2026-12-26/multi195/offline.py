import sys,json,time,sqlite3,runpy
from unittest.mock import Mock,patch
sys.path.insert(0,'new')
import main
from executor_client import ExecutorClient
with patch('sqlite3.connect',return_value=sqlite3.connect(':memory:')):
 pc=runpy.run_path('new/pc_executor_server.py')['EXECUTOR']
pc.run_action=Mock(return_value=dict(status='mock'))
client=ExecutorClient('invalid')
client.arm_status=lambda:dict(read_only=False,server_time=time.time())
client._post=lambda tool,args:pc.pick_and_place(args)
st=main.SharedState(15)
svc=main.ToolService(st,client)
c=json.load(open('fixture.json'))['candidates'][:2]
for i in c:i['candidate_id']=i['display_id']
b=json.load(open('../boxcal_195/three195.json'))[0][0]
cfg=json.load(open('config.json'))
main.locate_boxes(b,cfg['calibration']['homography'],cfg['box_offsets_cm'])
st.update_frame(c,30,b)
def detect():return svc.handle('detect_blocks',{})[1]
a=detect()
json.dump(a,open('replay.json','w'),indent=2)
print([(x['color'],x.get('x_cm'),x.get('y_cm'),x['place_error']) for x in a['containers']])
assert len(a['containers'])==3
b=[dict(b[0],x_cm=12,y_cm=12,radius_cm=3),dict(b[1],x_cm=22,y_cm=12,radius_cm=3)]
st.update_frame(c,30,b)
def pick(**kw):return svc.handle('pick_block',kw)[1]['status']
for i in range(2):
 for j in range(2):
  a=detect()
  x=a['candidates'][i]['candidate_id']
  y=a['containers'][j]['container_id']
  for args in [dict(candidate_id=x),dict(candidate_id=x,container_id=True),dict(candidate_id=x,container_id=y-1000),dict(candidate_id=x-1000,container_id=y)]:
   assert pick(**args)=='rejected'
  args=dict(candidate_id=x,container_id=y)
  st.update_frame(c,30,[dict(q,pixel_center=[0,0]) for q in b])
  assert pick(**args)=='rejected'
  st.update_frame(c,30,b[::-1])
  assert pick(**args)=='mock'
  assert pc.run_action.call_args.kwargs['scene']['place_x_cm']==b[j]['x_cm']
  assert pick(**args)=='rejected'
  st.update_frame(c,30,b)
st.update_frame(c,30,b[:1])
assert pick(candidate_id=detect()['candidates'][0]['candidate_id'])=='mock'
assert pc.run_action.call_count==5
assert pc.pick_and_place(dict(candidate_id=1001,container_id=2500))['status']=='rejected'
print('PASS')



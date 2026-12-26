import json,time,math
from pathlib import Path
from real_driver import _make_bus
reset=json.loads(Path('reset_pose.json').read_text())['position']
axes=('shoulder_pan','shoulder_lift','elbow_flex','wrist_flex')
b=_make_bus('COM7');b._connect(handshake=False);b.set_baudrate(1000000);time.sleep(.2)
start=b.sync_read('Present_Position',normalize=False)
print('start',start,flush=True)
# sync goals to current first, torque stays on
b.sync_write('Goal_Position',{a:start[a] for a in axes},normalize=False)
duration=6.0;rate=90;steps=int(duration*rate);t0=time.monotonic()
for i in range(1,steps+1):
    u=i/steps;s=.5-.5*math.cos(math.pi*u)
    cmd={a:round(start[a]+(reset[a]-start[a])*s) for a in axes}
    b.sync_write('Goal_Position',cmd,normalize=False)
    if i%90==0:
        pos=b.sync_read('Present_Position',normalize=False)
        err={a:pos[a]-cmd[a] for a in axes}
        print(i,pos,'err',err,flush=True)
        if max(abs(v) for v in err.values())>180:
            print('ABORT deviation',flush=True);break
    wait=t0+i/rate-time.monotonic()
    if wait>0:time.sleep(wait)
time.sleep(.8)
print('at_reset',b.sync_read('Present_Position',normalize=False),flush=True)
for step in (929,1129):
    try:b.write('Goal_Position','gripper',step,normalize=False,num_retry=1)
    except Exception as e:
        if 'Overload' not in str(e):raise
        print('overload ignored',step,flush=True)
    time.sleep(.7)
print('after_release',b.sync_read('Present_Position',normalize=False),flush=True)
b.port_handler.closePort()

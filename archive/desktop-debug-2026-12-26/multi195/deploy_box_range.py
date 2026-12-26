from link import f,s
import json,time
from pathlib import Path
def run(cmd):
    _,o,e=s.exec_command(cmd)
    result=o.read().decode()
    if o.channel.recv_exit_status(): raise RuntimeError(e.read().decode())
    return result
def read(name):
    with f.open(name,'rb') as fh:return fh.read()
def check():
    status=json.loads(run("curl -fsS --max-time 8 -d '{}' localhost:8010/tool/arm_status"))
    assert status['busy'] is False
def detect():
    data=json.loads(run("curl -fsS --max-time 5 -d '{}' localhost:8010/tool/detect_blocks"))
    assert data['status']=='success'
    print(data['fps'],[(b['color'],b['pixel_center'],b.get('x_cm'),b.get('y_cm'),b.get('place_error')) for b in data['containers']])
check()
detect()
name='config.json'
old=read(name)
new=Path('coord_config.json').read_bytes()
assert json.loads(old)==json.loads(Path('coord_config_30.bak').read_bytes())
expected=json.loads(old)
expected['box_reference_cm']['red']['max_distance_px']=100
assert expected==json.loads(new)
backup=name+'.range30.'+str(int(time.time()))
print(backup)
def save(path,data):
    with f.open(path,'wb') as fh:fh.write(data)
    f.chmod(path,f.stat(name).st_mode&511)
    assert read(path)==data
save(backup,old)
save(backup+'.tmp',new)
check()
assert read(name)==old
f.posix_rename(backup+'.tmp',name)
try:
    run('systemctl restart pinea-detector')
    for i in range(20):
        time.sleep(1)
        try:detect();break
        except Exception:pass
    else:raise RuntimeError('detector unavailable')
    assert read(name)==new
    print(run('systemctl is-active pinea-detector'))
except Exception:
    if read(name)==new:
        save(backup+'.restore',old)
        f.posix_rename(backup+'.restore',name)
        run('systemctl restart pinea-detector')
    raise
check()

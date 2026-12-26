from link import *
def run(cmd):
 _,o,e=s.exec_command(cmd)
 r=o.read()
 assert o.channel.recv_exit_status()==0,e.read()
 return r
def detect():return json.loads(run('curl -fsS -d {} http://127.0.0.1:8010/tool/detect_blocks'))
cfg=json.load(f.open('config.json'))
print([(c['color'],c['shape'],c['pixel_center']) for c in detect()['candidates']])
print(run("cd "+base+" && grep -n 'calib_error' main.py").decode())

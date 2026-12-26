from remote import s
from pathlib import Path
import time,json,math
base='/root/pineacam_app/pineacam_app'
f=s.open_sftp()
f.chdir(base)
def read(p):
 with f.open(p,'rb') as t:return t.read()
def cmd(c):
 _,o,e=s.exec_command('cd '+base+' && '+c)
 a=o.read().decode()
 assert o.channel.recv_exit_status()==0,e.read()
 return a
assert f.readlink('/proc/4393/cwd')==base
assert read('/maixapp/modelbest/run/busy')==b'4393'
cfg=json.loads(Path('active195.json').read_bytes())
boxes=json.loads(cmd('curl -fsS -d {} http://127.0.0.1:8010/tool/detect_blocks'))['containers']
assert len(boxes)==3 and all(math.dist(b['pixel_center'],cfg['box_centers'][b['color']][0]['pixel'])<=3 for b in boxes)
tag='.bak.rim'+time.strftime('%Y%m%d_%H%M%S')
print(tag)
files={'config.json':('readback.json','active195.json'),'main.py':('main.py','main195.py')}
for n,(old,new) in files.items():
 assert read(n)==Path(old).read_bytes()
 for suffix,src in [(tag,old),(tag+'.stage',new)]:
  data=Path(src).read_bytes()
  with f.open(n+suffix,'wx') as t:t.write(data)
  f.chmod(n+suffix,f.stat(n).st_mode&0o777)
  assert read(n+suffix)==data
cmd('python3 -m py_compile main.py'+tag+'.stage')
for n,(old,new) in files.items():
 assert read(n)==read(n+tag)
 f.posix_rename(n+tag+'.stage',n)
 assert read(n)==Path(new).read_bytes()
print(cmd('kill -INT 4393'))
for _ in range(40):
 if cmd('if test -d /proc/4393; then echo alive; fi')=='':break
 time.sleep(.2)
else:raise RuntimeError('still running')
print(cmd('nohup /usr/local/bin/python3 main.py </dev/null >/tmp/pineacam-rim.log 2>&1 & echo $!'))

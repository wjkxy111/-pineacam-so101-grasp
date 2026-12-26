from link import *
from pathlib import Path
def run(c):
 _,o,e=s.exec_command('cd '+base+' && '+c)
 print(o.read().decode(),e.read().decode())
 assert o.channel.recv_exit_status()==0
n='detector.py'
assert f.open(n).read()==Path(n).read_bytes()
for ext,src in [('.multi1219131616',n),('.stage','new/'+n)]:
 with f.open(n+ext,'wx') as t:t.write(Path(src).read_bytes())
 assert f.open(n+ext).read()==Path(src).read_bytes()
run('python3 -m py_compile detector.py.stage')
f.posix_rename(n+'.stage',n)
assert f.readlink('/proc/4272/cwd')==base and f.open('/maixapp/modelbest/run/busy').read()==b'4272'
run('kill -INT 4272')
import time
for _ in range(25):
 try:f.stat('/proc/4272')
 except IOError:break
 time.sleep(.25)
else:raise RuntimeError
run('systemd-run --collect --unit=pinea-detector --setenv=LD_LIBRARY_PATH=/usr/local/lib:/usr/lib:/opt/lib:/opt/usr/lib:/soc/lib --working-directory='+base+' /usr/local/bin/python3 -u main.py')

from link import *
from pathlib import Path
import time
def run(c):
 _,o,e=s.exec_command('cd '+base+' && '+c)
 print(o.read().decode(),e.read().decode())
 assert o.channel.recv_exit_status()==0
def data(n):return Path('new',n).read_bytes()
assert d['foreground']['taskPrompt'].strip()==Path('agent_prompt.md').read_text(encoding='utf8').strip()
assert d['tools']['custom']['http']==json.loads(Path('o5_tools.fragment.json').read_bytes())['tools']['custom']['http']
d['foreground']['taskPrompt']=data('agent_prompt.md').decode()
d['tools']['custom']['http']=json.loads(data('o5_tools.fragment.json'))['tools']['custom']['http']
for k,v in d['foreground'].items():
 if '单盒' in str(v) or '唯一盒' in str(v):print(k)
files={n:data(n) for n in ['main.py','executor_client.py','agent_prompt.md','o5_tools.fragment.json']}
files[config]=json.dumps(d,ensure_ascii=False,indent=2).encode()
tag='.multi'+time.strftime('%m%d%H%M%S')
print(tag)
for n,v in files.items():
 old=f.open(n).read()
 assert old==(raw if n==config else Path(n).read_bytes())
 for ext,buf in [(tag,old),(tag+'.tmp',v)]:
  with f.open(n+ext,'wx') as t:t.write(buf)
  f.chmod(n+ext,384 if n==config else f.stat(n).st_mode&511)
  assert f.open(n+ext).read()==buf
run('python3 -m py_compile main.py'+tag+'.tmp executor_client.py'+tag+'.tmp')
for n,v in files.items():
 f.posix_rename(n+tag+'.tmp',n)
 assert f.open(n).read()==v
run('systemctl stop launcher && systemd-run --collect --unit=pinea-detector --working-directory='+base+' /usr/local/bin/python3 -u main.py')

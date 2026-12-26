from link import *
from pathlib import Path
import time,shlex
tag='.speech'+time.strftime('%m%d%H%M%S')
print(tag,flush=True)
def run(cmd):
 _,o,e=s.exec_command('cd '+base+' && '+cmd)
 out=o.read().decode()
 err=e.read().decode()
 if o.channel.recv_exit_status(): raise RuntimeError(err[:400])
 return out
def put(path,data,mode=0o600):
 with f.open(path,'wx') as h:h.write(data)
 f.chmod(path,mode)
 assert f.open(path).read()==data
assert f.open('main.py').read()==Path('voice_main.py').read_bytes()
assert 'voice_route.py' not in f.listdir()
g=d['foreground']
g['taskPrompt']=Path('voice_prompt.txt').read_text(encoding='utf-8-sig').strip()
g['progressTimeoutSeconds']=120
d['audio']['residualEchoGuard']=True
http=d['tools']['custom']['http']
assert [x['name'] for x in http][:3]==['detect_blocks','pick_block','place_object']
http[0]['description']='仅供观察和询问。只返回当前画面，未移动物块。抓放指令直接用 voice_sort。'
d['tools']['custom']['http']=[json.loads(Path('voice_tool.json').read_text(encoding='utf8')),http[0]]+http[3:]
put(config+tag,raw)
put('main.py'+tag,Path('voice_main.py').read_bytes(),f.stat('main.py').st_mode&511)
put(config+tag+'.tmp',json.dumps(d,ensure_ascii=False,indent=2).encode())
put('main.py'+tag+'.tmp',Path('voice_next.py').read_bytes(),f.stat('main.py').st_mode&511)
put('voice_route.py',Path('voice_route.py').read_bytes())
run('python3 -m py_compile voice_route.py main.py'+tag+'.tmp')
def status():
 a=json.loads(run("curl -fsS --max-time 7 -d '{}' localhost:8010/tool/arm_status"))
 assert a['busy']==False
 print('idle',a['estopped'])
status()
assert f.open(config).read()==raw
run('systemctl stop pinea-voice')
status()
f.posix_rename('main.py'+tag+'.tmp','main.py')
f.posix_rename(config+tag+'.tmp',config)
run('systemctl restart pinea-detector')
for i in range(20):
 time.sleep(1)
 try:
  a=json.loads(run("curl -fsS -d '{}' localhost:8010/tool/detect_blocks"))
  if a['status']=='success':break
 except Exception:pass
else:raise RuntimeError('camera')
print(a['fps'])
status()
run('cd /root/pinea_voice_1.1.12 && systemd-run --collect --unit=pinea-voice --working-directory="$PWD" -p UMask=0077 -p StandardOutput=null -p StandardError=null "$PWD/o5-harness-rs" --config /root/o5_config.json --headless')

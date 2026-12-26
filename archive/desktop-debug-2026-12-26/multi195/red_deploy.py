"""Run from multi195 with py -X utf8 red_deploy.py. No motion calls."""
import getpass,io,sys
sys.stdin=io.StringIO(getpass.getpass("Board root password: ")+"\n")
from range21 import f,run,detect,Path,time,json
import urllib.request
def idle():
 with urllib.request.urlopen("http://127.0.0.1:8765/tool/arm_status",timeout=4) as r:
  a=json.load(r)
  if a.get("status")!="success" or a.get("busy") is not False:raise RuntimeError("executor not idle")
def verify(data):
 for _ in range(25):
  time.sleep(1)
  try:a=detect()
  except Exception:continue
  if a.get("status")=="success" and a.get("fps",0)>0:break
 else:raise RuntimeError("no live frames")
 if f.open(n).read()!=data or run("systemctl is-active pinea-detector").strip()!=b"active":raise RuntimeError("verification failed")
 print(a["containers"])
idle()
n="config.json"
prev=f.open(n).read()
cfg=json.loads(prev)
old=json.loads(Path("five_config.json").read_bytes())
for k in ("calibration","workspace_cm","box_reference_cm","box_offsets_cm"):
 if cfg[k]!=old[k]:raise RuntimeError("changed "+k)
if f.open("main.py").read()!=Path("five_old_main.py").read_bytes():raise RuntimeError("main changed")
cfg["box_reference_cm"].pop("red")
cfg["box_offsets_cm"]["red"]=[0,0]
data=json.dumps(cfg,ensure_ascii=False,indent=2).encode()
bak=n+".beforeRed"+str(int(time.time()))
print(bak,flush=True)
run("cp -p config.json "+bak)
tmp=bak+".tmp"
with f.open(tmp,"wb") as t:t.write(data)
f.chmod(tmp,f.stat(n).st_mode&511)
idle()
if f.open(tmp).read()!=data or f.open(n).read()!=prev:raise RuntimeError("config mismatch")
f.posix_rename(tmp,n)
try:
 run("systemctl restart pinea-detector")
 verify(data)
except Exception:
 run("cp -p "+bak+" config.json && systemctl restart pinea-detector")
 verify(prev)
 raise

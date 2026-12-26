from remote import s
from pathlib import Path
import time,json,hashlib
f=s.open_sftp()
f.chdir('/root/pineacam_app/pineacam_app')
n='config.json'
old=Path(n).read_bytes()
new=Path('checked.json').read_bytes()
def read(p):
 with f.open(p,'rb') as t: return t.read()
def save(p,data):
 with f.open(p,'wx') as t:t.write(data)
 f.chmod(p,f.stat(n).st_mode&0o777)
 assert read(p)==data
assert read(n)==old
bak=n+'.bak.boxcal.'+time.strftime('%Y%m%d_%H%M%S')
save(bak,old)
print(bak)
tmp=bak+'.stage'
save(tmp,new)
assert read(n)==old
f.posix_rename(tmp,n)
result=read(n)
assert result==new
d=json.loads(result)
del d['box_centers'],d['box_centers_pending']
assert d==json.loads(old)
Path('readback.json').write_bytes(result)
print(hashlib.sha256(result).hexdigest())

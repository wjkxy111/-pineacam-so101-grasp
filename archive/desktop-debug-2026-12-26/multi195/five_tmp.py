from range21 import *
n='config.json'
tag=n+'.before5.'+str(int(time.time()))
assert f.open(n).read()==Path('five_old_config.json').read_bytes()
run('cp -p config.json '+tag)
print(tag)
f.put('five_config.json',tag+'.new')
f.chmod(tag+'.new',f.stat(n).st_mode&511)
assert f.open(tag+'.new').read()==Path('five_config.json').read_bytes()
f.posix_rename(tag+'.new',n)
run('systemctl restart pinea-detector')
for i in range(25):
 time.sleep(1)
 try:
  if len(detect()['candidates'])>=5:break
 except Exception:pass
print(run('systemctl is-active pinea-detector'))
assert f.open(n).read()==Path('five_config.json').read_bytes()
rows=[]
for i in range(30):
 rows.append(detect());time.sleep(.12)
Path('five_after.json').write_text(json.dumps(rows))
Path('five_after.jpg').write_bytes(run('curl -fsS localhost:8011/snapshot'))
print(set(len(a['candidates']) for a in rows),rows[-1]['fps'])
print([(c['color'],c['shape'],c['x_cm'],c['y_cm'],c['graspable']) for c in rows[-1]['candidates']])

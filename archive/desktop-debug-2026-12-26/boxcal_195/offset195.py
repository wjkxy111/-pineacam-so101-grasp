exec(open('deploy195.py',encoding='utf-8-sig').read().split('assert f.readlink')[0])
import hashlib
x=read('config.json')
assert hashlib.md5(x).hexdigest()=='8b7d1328f011e2e5474f5b496fee7dfa'
d=json.loads(x)
d['box_offsets_cm']['black']=[1.33,-.8]
a,b=x.split(b'"box_offsets_cm"')
y=a+b'"box_offsets_cm"'+b.replace(b'-1.19',b'1.33').replace(b'0.41',b'-0.80')
assert json.loads(y)==d and read('/maixapp/modelbest/run/busy')==b'13364'
Path('offset195.json').write_bytes(y)
cmd('cp -p config.json config.json.bak.offset'+str(int(time.time())))
with f.open('config.offset.tmp','wb') as t:t.write(y)
assert read('config.offset.tmp')==y
f.posix_rename('config.offset.tmp','config.json')
cmd('kill -INT 13364')
for i in range(50):
 if not cmd('if test -d /proc/13364; then echo yes; fi'):break
 time.sleep(.2)
else:raise Exception()
print(cmd('nohup /usr/local/bin/python3 main.py </dev/null >/tmp/pineacam-offset.log 2>&1 & echo $!'))

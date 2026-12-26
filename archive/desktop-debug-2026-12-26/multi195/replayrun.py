from link import *
f.put('../boxcal_195/three195.jpg','/tmp/replay195.jpg')
f.put('replayboard.py','/tmp/replay195.py')
_,o,e=s.exec_command('cd '+base+' && PYTHONPATH=. /usr/local/bin/python3 /tmp/replay195.py')
print(o.read(),e.read())
f.get('/tmp/replay195.json','board_replay.json')

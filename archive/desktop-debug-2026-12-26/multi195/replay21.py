from range21 import *
f.put('coord_check.jpg','/tmp/range21_check.jpg')
code=Path('replayboard.py').read_text().replace('replay195.jpg','range21_check.jpg').replace("cfg['box_offsets_cm'])","cfg['box_offsets_cm'],cfg['box_reference_cm'])").replace("print(im.shape)","").replace("print([(b", "print(err if False else _,[(b").replace("json.dump(a,open('/tmp/replay195.json','w'),indent=2)","print(json.dumps(a))")
print(run("python3 - <<'PY'\n"+code+"\nPY").decode())
f.remove('/tmp/range21_check.jpg')

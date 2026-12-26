from link import *
def run(c):
 _,o,e=s.exec_command(c);print(o.read().decode(errors='replace'),e.read().decode(errors='replace'))
from pathlib import Path
import shutil
root=Path('../pineacam_app_src/pineacam_app')
before=Path('before_voice195');before.mkdir(exist_ok=True)
assert not (root/'voice_route.py').exists()
assert (root/'main.py').read_bytes()==Path('voice_main.py').read_bytes()
for n in ['main.py','agent_prompt.md','o5_tools.fragment.json']:
 shutil.copy2(root/n,before/n)
frag=json.loads((root/'o5_tools.fragment.json').read_bytes())
frag['tools']['custom']['http']=d['tools']['custom']['http']
(root/'o5_tools.fragment.json').write_text(json.dumps(frag,ensure_ascii=False,indent=2),encoding='utf8')
(root/'agent_prompt.md').write_text(d['foreground']['taskPrompt']+'\n',encoding='utf8')
shutil.copy2('voice_route.py',root/'voice_route.py')
shutil.copy2('voice_next.py',root/'main.py')
run("journalctl -u pinea-detector --since '14:43:37' --no-pager | grep '\\[tool\\]' | tail -10")

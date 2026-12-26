import sys,json
sys.path.insert(0,'../boxcal_195')
from remote import s
f=s.open_sftp()
base='/root/pineacam_app/pineacam_app'
f.chdir(base)
config='/root/o5_config.json'
raw=f.open(config).read()
d=json.loads(raw)
if __name__=='__main__':
 print(d['foreground'].keys(), d['foreground'].get('taskPrompt','').strip()==open('agent_prompt.md',encoding='utf8').read().strip())
 print(d['tools']['custom']['http']==json.load(open('o5_tools.fragment.json',encoding='utf8'))['tools']['custom']['http'])
 print([i['name'] for i in d['tools']['custom']['http']])

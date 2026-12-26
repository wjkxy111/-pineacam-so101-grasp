from pathlib import Path
import json
from voice_route import FIELDS
p=Path('voice_main.py').read_text(encoding='utf8')
p=p.replace('class ToolService:', 'from voice_route import VoiceRoute\n\nclass ToolService:').replace('self.executor = executor','self.executor = executor\n        self.voice = VoiceRoute()').replace('            if name == "detect_blocks":','''            if name == "voice_sort":
                return self.voice.handle(self,args)
            if name == "detect_blocks":''').replace('            code, payload = service.handle','''            if self.path == "/tool/voice_sort" and self.client_address[0] not in ("127.0.0.1","::1"):
                return self.send_error(403)
            code, payload = service.handle''')
Path('voice_next.py').write_text(p,encoding='utf8')
tool=dict(name='voice_sort',foreground=True,background=False,timeoutSeconds=100,url='http://127.0.0.1:8010/tool/voice_sort',
description='明确要求移动物块时直接静默调用一次，内部自动检测、匹配、抓放和复位。蓝长方体进红盒传 color=blue,shape=cuboid,box_color=red。不传未提到的字段。等待结果，不说过渡语。',
parameters=dict(type='object',additionalProperties=False,properties={k:dict(type='string',enum=list(v),description=t) for (k,v),t in zip(FIELDS.items(),['物块颜色','物块形状，长方体 cuboid，正方体 cube，圆柱 cylinder','目标盒颜色','同类物块左右位置','同色盒左右位置'])}))
Path('voice_tool.json').write_text(json.dumps(tool,ensure_ascii=False,indent=2),encoding='utf8')

from pathlib import Path
import json
out=Path('new')
out.mkdir(exist_ok=True)
def read(n):return Path(n).read_text(encoding='utf8')
def write(n,t):(out/n).write_bytes(t.encode())
s=read('main.py').replace('选择candidate_id','选择同帧candidate_id和container_id').replace('唯一检测盒子','所选盒子')
s=s.replace('if len(boxes) != 1:', '''if len(boxes) > 1:
        return None if any(not box_error([b]) for b in boxes) else "没有可用盒子"
    if not boxes:''').replace('需唯一盒子，当前检测到{}个','当前检测到{}个盒子')
s=s.replace('self.boxes = [dict(b) for b in self.containers]', '''if len(self.snapshot) >= 500 or len(self.containers) >= 500:
                self.snapshot = []
                raise RuntimeError("检测数量超限")
            self.boxes = [dict(b, container_id=self.sequence * 1000 + 500 + i,
                               place_error=box_error([b]))
                          for i, b in enumerate(self.containers)]''').replace('self.fps, list(self.containers)','self.fps, [dict(b) for b in self.boxes]')
s=s.replace('snapshot_candidate(self, candidate_id):','snapshot_candidate(self, candidate_id, container_id=None):')
s=s.replace('error = box_error(self.boxes) or box_error(self.containers)','''if container_id is None and len(self.boxes) == 1:
                        container_id = self.boxes[0]["container_id"]
                    targets = [b for b in self.boxes if b["container_id"] == container_id]
                    if type(container_id) is not int or len(targets) != 1:
                        raise ValueError("需指定本次检测的有效container_id")
                    box = targets[0]
                    error = box["place_error"]''')
s=s.replace('and c["graspable"] and near(c, cand)', 'and c["shape"] == cand["shape"] and c["graspable"] and near(c, cand)')
a=s.index('                    box = self.boxes[0]')
b=s.index('                        raise ValueError("画面',a)
s=s[:a]+'''                    live = [b for b in self.containers
                            if b["color"] == box["color"] and near(b, box)]
                    if (time.monotonic() - self.frame_at > 1 or len(matches) != 1
                            or len(live) != 1 or box_error(live)
                            or abs(box["radius_cm"] - live[0]["radius_cm"]) > .5):
'''+s[b:]
s=s.replace('按颜色、形状和位置选candidate_id；不要自己编坐标','按物块和目标盒颜色、位置选同帧candidate_id和container_id，禁止编坐标').replace('self.state.snapshot_candidate(cid)','self.state.snapshot_candidate(cid, args.get("container_id"))')
s=s.replace('if not isinstance(cid, int) or isinstance(cid, bool):','''if "container_id" in args and type(args["container_id"]) is not int:
                    raise ValueError("container_id必须是整数")
                if type(cid) is not int:''')
write('main.py',s)
s=read('../pineacam_app_src/pineacam_app/executor_client.py').replace('box_observation={','container_id=box["container_id"],\n                    box_observation={').replace('("color", "pixel_center"', '("container_id", "color", "x_cm", "y_cm", "radius_cm", "pixel_center"')
write('executor_client.py',s)
s=read('origPC.py').replace('        keys = ("x_cm"', '''        cid, bid = args.get("candidate_id"), args.get("container_id")
        obs = args.get("box_observation")
        if (type(cid) is not int or type(bid) is not int or cid <= 0
                or cid // 1000 != bid // 1000 or not 0 < cid % 1000 < 500
                or not 500 <= bid % 1000 < 999 or not isinstance(obs, dict)
                or obs.get("container_id") != bid
                or any(obs.get(k) != args.get(v) for k, v in
                       (("x_cm", "place_x_cm"), ("y_cm", "place_y_cm"),
                        ("radius_cm", "box_radius_cm")))):
            return rejected("物块、盒子编号或目标观测不一致")
        keys = ("x_cm"''').replace('"candidate_id", "box_observation"', '"candidate_id", "container_id", "box_observation"')
write('pc_executor_server.py',s)
p=read('agent_prompt.md').splitlines()
p[3]='2. 从同一次最新检测中分别选择唯一匹配且 graspable=true 的物块和唯一匹配且 place_error 为空的目标盒。全局 place_error 也须为空。将 candidate_id 和 container_id 一起传给 pick_block 一次。例如“蓝色圆柱放红盒”选蓝色 cylinder 的 candidate_id 和 red 盒的 container_id，其他盒不影响选择。禁止猜编号、坐标或混用两次检测。'
p[4]='3. 未指定盒色且只有一个盒时默认该盒。多个盒时按用户指定颜色或位置选；仍有多个匹配时只问缺少的颜色或位置。同色多盒或同类多物块可按左右位置区分。单件目标不唯一时先澄清。目标缺失、不可抓或指定盒不可用时只报原因，禁止换盒。补充后重新检测。'
write('agent_prompt.md','\n'.join(p)+'\n')
d=json.loads(read('o5_tools.fragment.json'))
a,b=d['tools']['custom']['http'][:2]
a['description']='静默检测多个物块和盒子。分别按颜色、形状、位置匹配 candidates 和按盒色、位置匹配 containers，使用本次返回的两个编号。'
b['description']='用同一次最新检测的物块和目标盒编号抓放并复位。按指定盒色选择，未指定且多盒时澄清。目标唯一且可抓可放时只调用一次，拒绝即停。'
b['parameters']['properties']['container_id']=dict(type='integer',description='同帧 containers 中匹配的目标盒编号')
b['parameters']['required'].append('container_id')
write('o5_tools.fragment.json',json.dumps(d,ensure_ascii=False,indent=2)+'\n')

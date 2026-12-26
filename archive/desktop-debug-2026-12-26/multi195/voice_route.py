import threading
import time

COLORS = {"blue":"蓝", "red":"红", "black":"黑"}
SHAPES = {"cuboid":"长方体", "cube":"正方体", "cylinder":"圆柱"}
SIDES = {"left":"左", "right":"右"}
FIELDS = dict(color=COLORS, shape=SHAPES, box_color=COLORS, side=SIDES, box_side=SIDES)

def select(rows, color, shape, side, label):
    found = [r for r in rows if (not color or r["color"] == color)
             and (not shape or r["shape"] == shape)]
    if not found:
        raise ValueError("没看到指定的" + label + "。")
    if side:
        # Only resolve relative positions when a distinct extreme exists.
        found.sort(key=lambda r:r["pixel_center"][0], reverse=side=="right")
        if len(found)<2 or abs(found[0]["pixel_center"][0]-found[1]["pixel_center"][0])<12:
            raise ValueError("分不清左右，请再说一下"+label+"的颜色。")
    elif len(found)>1:
        raise ValueError("有好几个"+label+"，你指的是哪一个？")
    return found[0]

def match(scene, args):
    if not args or any(k not in FIELDS or not isinstance(v,str) or v not in FIELDS[k] for k,v in args.items()):
        raise ValueError("请说清物块和目标盒。")
    if not any(k in args for k in ("color","shape","side")):
        raise ValueError("要放哪个物块？")
    c = select(scene["candidates"],args.get("color"),args.get("shape"),args.get("side"),"物块")
    b = select(scene["containers"],args.get("box_color"),None,args.get("box_side"),"盒子")
    if not c["graspable"]:
        raise ValueError(c["reason"])
    if b["place_error"] or scene["place_error"]:
        raise ValueError(b["place_error"] or scene["place_error"])
    return c,b

class VoiceRoute:
    def __init__(self):
        self.lock = threading.Lock()
        self.recent = {}

    def handle(self, service, args):
        if not self.lock.acquire(False):
            return 200, dict(status="busy",detail="上一次操作还没结束，请勿重复调用。")
        try:
            _, scene = service.handle("detect_blocks", {})
            if scene["status"]!="success":
                return 200, scene
            c,b = match(scene,args)
            key = (c["color"],c["shape"],b["color"])
            now = time.monotonic()
            self.recent = {k:t for k,t in self.recent.items() if t>now}
            if key in self.recent:
                return 200, dict(status="duplicate",detail="重复请求，未再次执行，保持静默。")
            try:
                _, result = service.handle("pick_block",dict(candidate_id=c["candidate_id"],container_id=b["container_id"]))
            finally:
                self.recent[key] = time.monotonic()+8
            status = result["status"]
            if status=="success":
                detail = "抓放动作已完成，尚未确认是否入盒。" if not result.get("in_box_verified") else "已确认放进盒子了。"
            else:
                detail = result.get("detail","结果未确认。")
            return 200,dict(status=status,detail=detail)
        finally:
            self.lock.release()

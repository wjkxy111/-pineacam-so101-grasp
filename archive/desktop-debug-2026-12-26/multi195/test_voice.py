import json, time
from voice_next import SharedState, ToolService
class Fake:
    calls=[]
    def pick_and_place(self,x,y,**kw):
        self.calls.append(kw)
        return dict(status="success",in_box_verified=False)
state=SharedState(60)
svc=ToolService(state,Fake())
data=json.load(open("voice_frame.json"))
cs=[dict(c,candidate_id=c["display_id"]) for c in data["candidates"]]
bs=data["containers"]
args=dict(color="blue",shape="cuboid",box_color="red")
def ask(a=args):
    return svc.handle("voice_sort",a)[1]
state.update_frame(cs,30,bs)
state.detect()
state.snapshot_at-=52
try: state.snapshot_candidate(state.snapshot[0]["candidate_id"])
except ValueError as e: assert "过期" in str(e)
else: raise AssertionError
r=ask()
print(r)
assert r["status"]=="success" and "尚未确认" in r["detail"]
k=Fake.calls[0]
assert (k["target_color"],k["target_shape"],k["box"]["color"])==("blue","cuboid","red")
assert k["candidate_id"]//1000==k["box"]["container_id"]//1000
assert ask()["status"]=="duplicate"
svc.voice.recent.clear()
for a in [dict(color="blue"),dict(args,box_color="blue"),dict(args,color="red"),dict(args,shape="cube"),dict(args,candidate_id=1),{}]:
    assert ask(a)["status"]=="rejected",a
red=next(b for b in bs if b["color"]=="red")
for boxes in [[red,red],[dict(red,x_cm=40)],[]]:
    state.update_frame(cs,30,boxes)
    assert ask()["status"]=="rejected"
state.update_frame(cs,30,bs)
state.frame_at-=5
assert ask()["status"]!="success"
assert len(Fake.calls)==1
print("PASS simulated only")

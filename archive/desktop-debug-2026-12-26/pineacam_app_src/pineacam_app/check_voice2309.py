from unittest.mock import Mock
from executor_client import ExecutorClient
c=ExecutorClient("invalid")
c._post=Mock()
c.arm_status=Mock(side_effect=TimeoutError())
def run():
    return c.pick_and_place(1,2,box=dict(x_cm=5,y_cm=6,radius_cm=2,container_id=1),frame_at=0,request_id="offline",target_color="red",target_shape="cube")
assert run()["status"]=="rejected"
c.arm_status.side_effect=None
for status in ({},dict(status="success",server_time=1,read_only=True),dict(status="success",server_time=1,busy=True,read_only=False),dict(status="success",server_time=1,estopped=True)):
    c.arm_status.return_value=status
    assert run()["status"]=="rejected"
c._post.assert_not_called()
c.arm_status.return_value=dict(status="success",server_time=1,read_only=False)
for state,msg,expected in [("error","sync_goal.py RuntimeError: Unexpected reset pose: {}","rejected"),("error","other","error"),("unknown","","unknown"),("success","","success")]:
    c._post.return_value=dict(status=state,detail=msg)
    assert run()["status"]==expected
print("9 passed")

import time,sys
sys.path.insert(0,r"C:\Users\34542\Desktop\so101\desktop_grasp_driver")
from real_driver import _make_bus
b=_make_bus("COM7");b._connect(handshake=False);b.set_baudrate(1000000);time.sleep(.2)
pos=b.sync_read("Present_Position",normalize=False)
for a in pos:
    try:b.write("Goal_Position",a,pos[a],normalize=False,num_retry=3)
    except Exception as e:print(a,e)
for a in pos:b.write("Torque_Enable",a,0,normalize=False,num_retry=3)
print(b.sync_read("Torque_Enable",normalize=False),pos)
b.port_handler.closePort()

import cv2,numpy as np
a=cv2.imread('paired.jpg',0)
for y in range(0,161,3):
 print('%3d'%y,''.join(' .:-=*#%@ABCDE'[min(13,int(x)//10)] for x in a[y,390:560:2]))
for y in range(40,141,10):
 print(y, [int(a[y:y+4,x:x+4].mean()) for x in range(370,425,5)],int(a[y:y+4,535:545].mean()))
for x in range(440,521,10):
 print(x,a[20:32,x].tolist(),100+np.argmax(a[100:113,x]))

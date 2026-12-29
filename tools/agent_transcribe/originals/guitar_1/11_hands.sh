cd work; cat > hands.py <<'PY'
import cv2,numpy as np
cap=cv2.VideoCapture('../clip.mp4')
P=[]
for i in range(300):
 _,f=cap.read()
 a=f[370:550,747:907].copy()
 b=f[386:566,342:502].copy()
 cv2.putText(b,str(i),(4,20),0,0.6,(0,255,255),2)
 P.append(np.hstack([b,a]))
def show(fn,seq,cols=4):
 cv2.imwrite(fn+'.jpg',np.vstack([np.hstack([P[j] for j in seq[i:i+cols]]) for i in range(0,len(seq),cols)]),[cv2.IMWRITE_JPEG_QUALITY,96])
show('h1',range(42,74))
show('h2',range(76,116))
show('h3',range(193,225))
show('h4',range(249,281))
show('h0',range(40))
PY
python3 hands.py

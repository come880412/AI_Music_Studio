cd work; cat > hands.py <<'PY'
import cv2,numpy as np
c=cv2.VideoCapture('../clip.mp4')
imgs=[]
while 1:
 b,fr=c.read()
 if not b: break
 # straighten the strings
 r=cv2.warpAffine(fr,cv2.getRotationMatrix2D((640,440),-10.5,1),(1000,600))
 imgs.append(np.hstack([r[385:535,345:515],r[385:535,735:915]]))
np.save('hands',imgs)
PY
python3 hands.py
cat > sheet.py <<'PY'
import cv2,numpy as np,sys
imgs=np.load('hands.npy')
def sheet(name,ns,col=2,scale=1.75,side='both'):
 out=[]
 for n in ns:
  v=imgs[n].copy()
  if side=='L':v=v[:,170:]
  if side=='R':v=v[:,:170]
  cv2.putText(v,'%04d'%round(n*1000/30),(3,140),0,.55,(0,240,255),2)
  out.append(v)
 a=np.vstack([np.hstack(out[i:i+col]) for i in range(0,len(out),col)])
 cv2.imwrite(name+'.jpg',cv2.resize(a,None,fx=scale,fy=scale,interpolation=cv2.INTER_CUBIC))
if __name__=='__main__':
 sheet('a1',[0,3,12,15,18,28,30,32,43,45,48,52])
 sheet('a2',[54,56,58,60,61,62,63,67,72,76,77,79])
 sheet('a3',[90,93,96,104,106,108,110,111,113,116,130,150])
PY
python3 sheet.py

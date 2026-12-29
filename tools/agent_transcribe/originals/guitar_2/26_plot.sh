cd work; cat > plot.py <<'PY'
from spec import *
import cv2
def figure(t1,t2,d=1,w=92,maxf=1200,step=1):
 ts=np.arange(t1,t2,d)
 freqs=np.arange(maxf,0,-step)
 data=[]
 for t in ts:
  v=db(spec(t,w,n=8192))
  data.append(np.interp(freqs,np.arange(len(v))*fs/8192,v))
 img=cv2.applyColorMap(np.clip((np.array(data).T+72)*4.8,0,255).astype(np.uint8),cv2.COLORMAP_INFERNO)
 for f in [147,185,220,276,294,329,370,415,440,551,657,740,827,878,985,1097,1112,1245,1319,1655,1932,1973,2303]:
  if f>=maxf:continue
  y=(maxf-f)//step
  img[y]=img[y]*.7+70
  cv2.putText(img,str(f),(2,y),0,.42,(255,255,255),1,cv2.LINE_AA)
 for t in range(t1,t2,50):
  x0=(t-t1)//d
  img[:,x0]=img[:,x0]*.7+65
  cv2.putText(img,str(t),(x0,16),0,.38,(255,255,255),1,cv2.LINE_AA)
 return img
cv2.imwrite('e.png',np.hstack([figure(1650,2400,w=78,maxf=1350,step=2),figure(8500,9250,w=78,maxf=1350,step=2)]))
PY
python3 plot.py

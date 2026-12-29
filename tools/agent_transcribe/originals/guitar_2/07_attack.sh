cd work; cat > attack.py <<'PY'
from spec import *
def track():
 ts=np.arange(0,10000,2)
 s=np.array([np.abs(spec(t,18,1024)) for t in ts]); f=np.arange(s.shape[1])*fs/1024
 bands=np.array([db(np.linalg.norm(s[:,(f>l)&(f<h)],axis=1)) for l,h in zip([0,600,2000,4000,8000,12000],[600,2000,4000,8000,12000,16000])]).T
 d=s[6:]-s[:-6]
 flux=np.vstack([np.zeros((6,3)),np.stack([np.maximum(d[:,f>l],0).sum(1) for l in [0,2000,6000]],1)])
 for i,t in enumerate(ts):
  l=max(0,i-17);r=i+18
  if (np.any((flux[i]>=np.max(flux[l:r],axis=0))&(flux[i]>[.21,.045,.008])) or np.any((bands[i,3:]>=np.max(bands[l:r,3:],axis=0))&(bands[i,3:]>[-59,-73,-80]))):
   print('%4d'%t,' '.join('%2d'%-v for v in bands[i]),'  ',' '.join('%4d'%(v*1000) for v in flux[i]))
if __name__=='__main__': track()
PY
python3 attack.py

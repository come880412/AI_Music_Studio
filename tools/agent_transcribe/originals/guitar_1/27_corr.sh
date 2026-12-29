cd work; cat > corr.py <<'PY'
from look import *
Y=np.fft.rfft(x); f=np.fft.rfftfreq(len(x),1/sr)
Y*=np.clip((f-2600)/1200,0,1)*np.clip((16500-f)/2000,0,1)
y=np.fft.irfft(Y)
def sample(t,w=25):
 i=round(t*sr/1000)
 return y[i:i+round(w*sr/1000)]
for ref,ts in [(6660,[500,1494,2565,3686,7569,8430,9383]),(6872,[989,7992]),(3084,[5,989,2042,7122,7992,8909,9893]),(0,[7122]),(2037,[8909]),(495,[1494,7569,8430]),(2559,[9383])]:
 print('ref',ref)
 for t in ts:
  a=sample(ref,15)
  b=sample(max(0,t-25),60)
  r=np.correlate(b,a)/np.sqrt(np.correlate(b*b,np.ones(len(a)))*np.sum(a*a)+1e-14)
  print(t,' '.join('%7.2f:%.2f'%(max(0,t-25)+i/sr*1000,r[i]) for i in np.argsort(-abs(r))[:4]))
for t,tags in events:
 print(t,tags,' '.join('%d'%k for k in np.round([20*np.log10(sample(j,.95).std()+1e-8) for j in range(max(0,t-17),t+6)])))
PY
python3 corr.py

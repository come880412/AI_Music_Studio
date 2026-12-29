cd work; cat > edges.py <<'PY'
from spec import *
pairs=[(0,54,69),(505,57,68),(990,61,69),(1490,57,68),(2040,50,69),(2560,57,64),(3085,69,0),(3685,57,62),(6660,57,0),(6875,61,0),(7118,54,69),(7563,57,68),(7990,61,69),(8425,57,68),(8903,50,69),(9372,57,64),(9888,69,0)]
def energy(t):
 i=int(round(t*fs/1000));z=x[max(0,i-44):i+44]
 return [db(np.sqrt(np.mean(v*v))) for v in (z,np.diff(z,n=2)/3)]
def waterfall(t0):
 vs=np.array([energy(t) for t in range(t0,t0+45)])
 for c in range(2): print(' '.join('%2d'%-v for v in vs[:,c]))
if __name__=='__main__':
 for t,p,q in pairs:
  print(t,p,q,'   ',max(0,t-20));waterfall(max(0,t-20))
PY
python3 edges.py

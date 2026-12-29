cd work; cat > fine.py <<'PY'
from edges import *
# Compare rms of stable pitch-specific partials in 11ms intervals
patterns={54:[556,927,1485,1671,1859,2046,2233,2800,2989],69:[880,1320,1760,2639,3520,4405,5289,7067],68:[830,1245,1660,2075,2488,2905,3320,3737,5410],57:[657,1097,1536,1975,2416,2857,4636,7578],61:[552,827,1378,1933,2210,3045,4141],50:[735,1179,1475,1776,2229,2689],64:[985,1645,1973,2303,2965],62:[585,1170,1463,2048,2340,2925]}
def onset(t,note,wd=14):
 tms=np.arange(t-15,t+28,2) if t else np.arange(0,43,2)
 print(t,note,*(('%4d'%i) for i in tms))
 freq=np.array(patterns[note])
 m=int(fs*wd/2000)
 bank=np.exp(2j*np.pi*np.outer(freq,np.arange(-m,m))/fs)*np.hanning(2*m)*2/m
 v=db(bank@np.stack([np.pad(x,[m,0])[int(i*44.1):int(i*44.1)+2*m] for i in tms],1))
 for f,y in zip(freq,v):
  if y.min()+9<y.max() and y.max()>-52:
   print('%7d'%f,*(('%4.0f'%-z) for z in y))
if __name__=='__main__':
 for t,n,p in pairs:
  onset(t,n)
  if p: onset(t,p)
PY
sed -i '' 's/if y.min()+9<y.max() and y.max()>-52:/if y.min()+10<y.max() and y.max()>-50 and (f==freq[1] or f==freq[-1] or f==freq[3]):/' fine.py
python3 fine.py

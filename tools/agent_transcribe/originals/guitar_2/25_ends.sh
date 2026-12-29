cd work; cat > ends.py <<'PY'
from fine import *
def trace(t1,t2,freqs,w,inc):
 def trans(t):
  v=spec(t,w)
  return ' '.join('%2d'%-j for j in db(v[np.round(np.array(freqs)*16384/fs).astype(int)]))
 print('    ',*freqs)
 for t in range(t1,t2,inc):print(t,trans(t))
if __name__=='__main__':
 for t in (0,7117):
  trace(t+368,t+505 if not t else t+450,[440,880,1320,2639,4405,7508],42,10)
 for t in (980,1490,7990,8425):
  trace(t-100,t,[415,1245,2489,3320,440,1320,1760,2639,3520,220,2416,1933],46,10)
 trace(3630,3721,[293,585,1170,1463,220,1097,7578],32,5)
PY
python3 ends.py

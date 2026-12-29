cd work; cat > partial.py <<'PY'
from spec import *
def part(ts,freqs,w=95,ph=[]):
 print('  ms',''.join('%5d'%i for i in freqs),' '.join(' phase '+str(i) for i in ph))
 for t in ts:
  m=int(w*fs/2000)
  i=int(round(t*fs/1000))
  v=x[i-m:i+m]*np.hanning(m*2)/m*2
  o=np.exp(-2j*np.pi*np.outer(freqs,np.arange(i-m,i+m))/fs)@v
  print('%4d'%t,''.join('%5.0f'%-i if i>-66 else '    -' for i in db(o)),''.join('%8.2f'%np.angle(o[freqs.index(i)]) for i in ph))
PY
OPENBLAS_NUM_THREADS=1 python3 - <<'PY'
from partial import *
for base in [0,7115]:
 part(range(base+100,base+1520,100),[92,183,370.7,556,927,1112,1298,1671,1859,2046,2233,329,415,440],115,[370.7,183])
 part(range(base+1520,base+2600,30),[183,370.7,556,740,927,1112,1298,1859,2046,329,657,985,415,1245,440],85,[370.7,183,329])
PY

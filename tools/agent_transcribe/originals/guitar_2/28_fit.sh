cd work; cat > fit.py <<'PY'
from spec import *
def local(t,fr,w):
 i=round(t*44.1); m=round(w*22.05)
 A=np.exp(2j*np.pi*np.outer(np.arange(i-m,i+m)/fs,fr))
 A=np.column_stack([A.real,-A.imag])
 wt=np.hanning(m*2)
 r=np.linalg.lstsq(A*wt[:,None],x[i-m:i+m]*wt,rcond=1e-7)[0]
 return r[:len(fr)]+1j*r[len(fr):]
def change(ts,w=44):
 fr=[55,108,147,184,199,220,250,276,294,328.5,370,415,440,475,552,587,657,736,827,878,925,985,1097,1112,1178,1245,1298,1318,1485,1655,1671,1759,1859,1932,1974,2046,2303]
 j=[fr.index(z) for z in [220,276,294,328.5,370,415,657,736,985,1112,1485,1974,2303]]
 print('ms     ','  '.join('%5d'%fr[i] for i in j))
 for t in ts:
  r=local(t,fr,w)[j]
  print(t,' '.join(('%2d%+4.1f'%(-db(v),np.angle(v))) if db(v)>-61 else '  .   ' for v in r))
if __name__=='__main__':
 for t in [1800,8650]:
  change(range(t-40,t+310,15),62)
PY
python3 fit.py

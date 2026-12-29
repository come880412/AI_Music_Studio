cd work; cat > fine.py <<'PY'
from tones import *
def fit(t,w,fr):
 j0=round(t*sr/1000)
 k=int(w*sr/2000)
 i=np.arange(max(0,j0-k),min(j0+k,len(x)))
 weig=np.hanning(len(i))
 mat=np.exp(2j*np.pi/sr*(i[:,None]*fr))
 tr=np.column_stack((mat.real,mat.imag))
 c=np.linalg.lstsq(tr*weig[:,None],x[i]*weig,rcond=.00001)[0]
 return (c[:len(fr)]-1j*c[len(fr):])*1000
def track(t1,t2,step,w,fr,cols):
 print('     '+' '.join('%9.1f'%ff for ff in cols))
 for t in range(t1,t2,step):
  y=fit(t,w,fr)
  print('%4d '%t+' '.join('%5.1f%4d'%(abs(z),np.angle(z,True)) if abs(z)>.5 else '        .' for z in [y[fr.index(j)] for j in cols]))
if __name__=='__main__':
 fr=[108,146.7,164,183,198,220,275.8,294,328.3,370.5,415,440,493,552,587,657,735.6,828,878,985,1097,1112,1179,1245,1298,1319,1477,1536,1643,1658,1759,1858,1932,1973,2046,2196,2223,2303,2416,2595,2640,2965]
 for a,b in [(1580,2220),(8420,9040)]:
  track(a,b,20,85,fr,[164,183,275.8,328.3,370.5,415,493,735.6,985,1112,1477,1858,2223,2303,2595,2965])
PY
python3 fine.py

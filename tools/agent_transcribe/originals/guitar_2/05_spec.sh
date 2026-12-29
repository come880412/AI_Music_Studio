cd work; cat > spec.py <<'PY'
import numpy as np
fs=44100
a=np.fromfile('a',np.float32).reshape(-1,2).astype(float)
x=a.mean(1)
def spec(t,w=110,n=16384,y=x):
 i=int(round(t*fs/1000)); m=int(w*fs/2000); win=np.hanning(m*2)
 z=np.zeros(m*2); z[max(0,m-i):min(2*m,len(y)-i+m)]=y[max(0,i-m):i+m]
 return np.fft.rfft(z*win,n)*2/win.sum()
def db(v): return 20*np.log10(abs(v)+1e-10)
def peaks(t,w=110,n=16384,y=x):
 v=db(spec(t,w,n,y))
 js=np.where((v[1:-1]>v[2:])&(v[1:-1]>=v[:-2]))[0]+1
 d0=v[js]-v[js-1];d1=v[js]-v[js+1]
 d=0.5*(d0-d1)/(d0+d1)
 return (js+d)*fs/n,v[js]+d*(d0-d1)/4
def show(t,w=110,num=10,y=x,hi=3000):
 f,p=peaks(t,w,y=y); j=np.where(f<hi)[0]; j=j[np.argsort(-p[j])[:num]]
 print('%4d'%t,' '.join('%4.0f:%02d'%(f[i],-p[i]) for i in j if p[i]>-70))
if __name__=='__main__':
 print(a.shape,a.std(0),np.corrcoef(a.T))
 for t in range(0,10000,80): show(t)
PY
python3 spec.py

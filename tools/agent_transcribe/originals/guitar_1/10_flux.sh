cd work; cat > flux.py <<'PY'
from tones import *
def mat(w=25,hop=1,n=2048):
 win=int(sr*w/1000)
 y=np.pad(x,(win//2,win//2))
 t=np.arange(0,10000,hop)
 a=np.lib.stride_tricks.sliding_window_view(y,win)[np.rint(t*sr/1000).astype(int)]*np.hanning(win)
 s=abs(np.fft.rfft(a,n))*4/win
 return t,np.fft.rfftfreq(n,1/sr),s
if __name__=='__main__':
 t,f,s=mat(16,1,1024)
 b=[0,500,2000,4000,8000,14000,19000]
 y=np.array([np.linalg.norm(s[:,(f>=l)&(f<h)],axis=1) for l,h in zip(b,b[1:])]).T
 d=10
 for i in [0,1,2]:
  z=s[:,(f>=b[i])&(f<16000)]
  flux=np.maximum(z-np.roll(z,d,axis=0),0).sum(axis=1)
  ii=np.where(flux==np.lib.stride_tricks.sliding_window_view(np.pad(flux,42),85).max(axis=1))[0]
  print(' '.join('%d=%.1f'%(j,flux[j]*100) for j in ii if flux[j]>.002))
 np.savetxt('energy.txt',np.column_stack((t,20*np.log10(y+1e-10))),fmt='%4d'+' %4.0f'*6)
PY
python3 flux.py; head -30 energy.txt

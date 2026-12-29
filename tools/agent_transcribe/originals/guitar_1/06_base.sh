mkdir work; ffmpeg -loglevel error -i clip.mp4 -f f32le work/a.raw; cd work; cat > base.py <<'PY'
import numpy as np,cv2
sr=44100
a=np.fromfile("a.raw",np.float32).reshape(-1,2).astype(float)
x=a.mean(1)
def hz(m):return 440*2**((m-69)/12)
def mid(f):return 69+12*np.log2(f/440)
def name(m):return 'C C# D D# E F F# G G# A A# B'.split()[int(round(m))%12]+str(int(round(m))//12-1)
def spec(t,w=100,n=32768,x=x):
 i=round((t-w/2)*sr/1000);y=x[max(0,i):i+round(w*sr/1000)];return abs(np.fft.rfft(y*np.hanning(len(y)),n))*4/len(y)
def peaks(t,w=100,n=32768,lo=75,hi=3000,x=x):
 s=spec(t,w,n,x);ii=np.where((s[1:-1]>s[:-2])&(s[1:-1]>s[2:]))[0]+1
 ii=ii[(ii*sr/n>=lo)&(ii*sr/n<=hi)];ii=ii[np.argsort(-s[ii])]
 d=(s[ii-1]-s[ii+1])/(s[ii-1]+s[ii+1]-2*s[ii])/2
 return np.array([(ii+d)*sr/n,s[ii]]).T
if __name__=='__main__':
 print(a.shape,a.std(0),np.corrcoef(a.T))
 v=cv2.VideoCapture('../clip.mp4')
 pics=[]
 for i in range(300):
  r,f=v.read()
  if i%30==5:pics.append(cv2.resize(f,(480,270)))
  if i==10:cv2.imwrite('one.jpg',f)
 cv2.imwrite('all.jpg',np.vstack([np.hstack(pics[i:i+2]) for i in range(0,10,2)]))
 for t in range(50,10000,100):
  print('%4d'%t,' '.join('%d%s:%d'%(round(f),name(mid(f)),round(1000*s)) for f,s in peaks(t,115)[:8]))
PY
python3 base.py

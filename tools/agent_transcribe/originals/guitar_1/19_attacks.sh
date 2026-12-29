cd work; cat > attacks.py <<'PY'
from look import *
from flux import mat
fr={'a':[220,1097,1535,2196,2416,9439],'c':[276,552,1933,4143,3046],'A':[440,880,1320,2640,3520,5289],'g':[415,1245,1660,3322,5407],'d':[147,294,735,1179,1476,2229],'e':[329,986,2304,2966,3632],'F':[185,371,1113,1858,2046,2235],'D':[293,585,1170,7578]}
t,f,s=mat(15,1,1024)
y=np.loadtxt('energy.txt')
for m,tags in events[1:]:
 ff=sum([fr[tag] for tag in tags],[])
 amp=s[:,np.rint(np.array(ff)/f[1]).astype(int)]*1000
 print(' ms   8k-14k',' '.join('%5d'%k for k in ff))
 for j in range(m-21,m+16,3):
  print('%4d %4d   '%(j,y[j,-2]),' '.join('%5.1f'%b if b>=1 else '    .' for b in amp[j]))
PY
python3 attacks.py

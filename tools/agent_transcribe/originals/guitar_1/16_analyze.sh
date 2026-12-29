cd work; cat > analyze.py <<'PY'
from tones import *
def show(a,b,step,fr,w=70):
 print('  ms '+' '.join('%4d'%f for f in fr))
 for t in range(a,b,step):
  n=8192
  s=spec(t,w,n)
  v=np.interp(np.array(fr)*n/sr,np.arange(len(s)),s)*1000
  print('%4d '%t+' '.join('%4.0f'%z if z>=0.8 else '   .' for z in v))
if __name__=='__main__':
 f=[147,164,185,220,276,294,329,370,415,440,494,552,658,740,828,880,986,1112,1245,1320,1482,1857,2222,2640]
 show(1600,2650,25,f,85)
 show(8525,9500,25,f,85)
 show(3450,3800,15,[147,164,220,276,294,329,370,440,494,585,658,735,880,985,1096,1170,1319,1758,1973,2303,2640],70)
PY
python3 analyze.py

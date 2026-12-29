cd work; cat > look.py <<'PY'
from tones import *
events=[(0,'FA'),(500,'ag'),(989,'cA'),(1494,'ag'),(2042,'dA'),(2565,'ae'),(3089,'A'),(3686,'aD'),(6665,'a'),(6877,'c'),(7122,'FA'),(7569,'ag'),(7992,'cA'),(8430,'ag'),(8909,'dA'),(9383,'ae'),(9893,'A')]
freq=dict(F=185.4,A=440,a=219.4,g=415,c=275.8,d=147.1,e=328.5,D=292.5)
if __name__=='__main__':
 for t,tags in events:
  v=peaks(t+53,90,16384,400,11500)
  print(t,end='  ')
  for tag in tags:
   print(tag,' '.join('%d/%.1f'%(round(f),s*1000) for f,s in v[:55] if abs(f/freq[tag]-round(f/freq[tag]))<.13 and s>.002 and f>900)[:120],end='  ')
  print()
PY
python3 look.py

import sys, numpy as np, random, multiprocessing as mp, itertools
sys.path.insert(0,'../local_test'); import bot_safe as v2  # for evaluate7
combos=list(itertools.combinations(range(52),2))
cls=np.array([ (lambda a,b: (a>>2)*13+(b>>2) if (a&3)==(b&3) and a>>2!=b>>2 else -1)(0,0) for _ in [0]])
def hclass(a,b):
    ra,rb=a>>2,b>>2
    hi,lo=max(ra,rb),min(ra,rb)
    if ra==rb: return hi*13+hi
    return hi*13+lo if (a&3)==(b&3) else lo*13+hi
C=np.array([hclass(a,b) for a,b in combos])
M=np.zeros((1326,52),bool)
for i,(a,b) in enumerate(combos): M[i,a]=M[i,b]=True
def work(seed):
    rng=random.Random(seed)
    sums=np.zeros((3,169)); cnt=np.zeros(169)
    for _ in range(120):
        board=rng.sample(range(52),5)
        ok=~M[:,board].any(1)
        idx=np.nonzero(ok)[0]
        vals=np.array([v2.evaluate7([combos[i][0],combos[i][1]]+board) for i in idx])
        s=np.sort(vals); n=len(s)
        pct=(np.searchsorted(s,vals,'left')+np.searchsorted(s,vals,'right'))/(2*n)
        disj=~(M[idx][:,None,:]&M[idx][None,:,:]).any(2)
        gt=(vals[:,None]>vals[None,:]).astype(float)+0.5*(vals[:,None]==vals[None,:])
        hi=pct>0.5
        # standard
        std=(gt*disj).sum(1)/disj.sum(1)
        # rational both
        HH=hi[:,None]&hi[None,:]; LL=(~hi[:,None])&(~hi[None,:])
        res=np.where(HH,gt,np.where(LL,1-gt,0.5))
        rat=(res*disj).sum(1)/disj.sum(1)
        # me rational, opp always high
        res2=np.where(hi[:,None],gt,0.5)
        ah=(res2*disj).sum(1)/disj.sum(1)
        c=C[idx]
        for k,a in enumerate((std,rat,ah)): np.add.at(sums[k],c,a)
        np.add.at(cnt,c,1)
    return sums,cnt
if __name__=="__main__":
    with mp.Pool(4) as p: rs=p.map(work,range(16))
    S=sum(r[0] for r in rs); N=sum(r[1] for r in rs)
    T=S/N; np.save('pre_table.npy',T)
    o=np.argsort(T[0])
    for i in o[::12]: print(i, np.round(T[:,i],3))
    print('corr fit rat vs std', np.polyfit(T[0]-.5,T[1]-.5,1), 'ah', np.polyfit(T[0]-.5,T[2]-.5,1))

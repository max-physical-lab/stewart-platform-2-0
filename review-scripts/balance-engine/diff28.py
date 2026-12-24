import sys; S=sys.argv[1]; sys.path.insert(0,S); sys.argv=[S,S,"0"]
import pure
from multiprocessing import Pool
seeds=[s for s in range(200,296) if s//4%4 in (1,2)]
def go(a): return pure.go(a)
if __name__=="__main__":
    with Pool(4) as p: A=p.map(go,[("tip",s) for s in seeds]+[("m28",s) for s in seeds],chunksize=2)
    n=len(seeds); same=sum({k:v for k,v in a.items() if k!="engine"}=={k:v for k,v in b.items() if k!="engine"} for a,b in zip(A[:n],A[n:]))
    print("identical outcomes",same,"of",n,"exits",sum(a["exits"] for a in A[:n]),sum(a["exits"] for a in A[n:]),"max read",max(a["read"] for a in A[:n]),max(a["read"] for a in A[n:]))

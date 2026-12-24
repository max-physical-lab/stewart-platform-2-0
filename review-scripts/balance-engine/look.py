import sys; S=sys.argv[1]; src=open(S+"/fuzz.py").read(); sys.argv=[S,S,"0"]
# print around the first event of a kind for one seed
src=src.replace("        if not math.isnan(g):\n","        LOG.append((round(t,4),op,1e3*g,o['exits'],o['mode'],round(dt*1e3,2),[round(float(z),2) for z in (*p[:5],)],[round(float(z),2) for z in pose[:5]]))\n        if not math.isnan(g):\n")
src=src.split("if __name__")[0]
LOG=[]; ns=dict(LOG=LOG,__name__="x"); exec(src,ns)
for eng,seed,what in (("tip",32,"back"),("tip",40,"back")):
    LOG.clear(); o=ns["go"]((eng,seed)); print("==",eng,seed,what)
    said=None; words=[(l[0],l[1]) for l in LOG if l[1]&~1]
    if what=="back":
        i=next(i for i in range(1,len(LOG)) if LOG[i][2]==LOG[i][2] and LOG[i-1][2]==LOG[i-1][2] and LOG[i][2]-LOG[i-1][2]>LOG[i][5]+.01)
    elif what=="exits": i=next(i for i,l in enumerate(LOG) if l[3]>0)
    else: i=len(LOG)-1
    print(" words before:",[w for w in words if w[0]<=LOG[i][0]][-5:])
    for l in LOG[max(0,i-4):i+2]: print("  ",l)

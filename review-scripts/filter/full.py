import json,sys
O={"bias_max":1e9}; J=[]
for s in range(10):
    for n,kf in (("old",O),("new",{})):
        b=dict(seed=s,late=.04,kf=kf,name=n)
        J+= [dict(b,case="M",dv=0.,tag="M0"), dict(b,case="H",dv=200.,tag="H200"), dict(b,case="R",n=2,lev=1.8,truth="tennis:roll_s=2.93e-3",tag="R5"), dict(b,case="R",n=2,truth="rand:{seed}",tag="Rrand")]
json.dump(J,open(sys.argv[1],"w")); print(len(J))

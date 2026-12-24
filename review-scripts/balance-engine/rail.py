import json,sys; S=sys.argv[1]; sys.path.insert(0,S)
r=[json.loads(l) for l in open(S+"/new.jsonl")]; b=[x for x in r if x["rail"]>0 and x["set"]!="stop"]; print([(x["set"],x["test"],x["seed"],x["host"],x["end_r"]) for x in b])
import joint as J
for x in b:
    for e in ("tip","base","main"): o=J.run(e,x["test"],seed=x["seed"],spacing="late1",host=x["host"],gap=.1,gaps=1 if x["host"]=="gap" else 0); print(e,x["test"],x["seed"],"rail",o["rail"],"end",o["end_r"],"read",o["read"])
r=max(r,key=lambda x:x["read"]); print("max read",r["test"],r["seed"],r["read"])

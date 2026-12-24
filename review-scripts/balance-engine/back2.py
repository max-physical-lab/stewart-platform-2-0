import sys; S=sys.argv[1]; sys.path.insert(0,S); sys.argv=[S,S,"0"]
import fuzz
for e in ("base","tip"): print(e,[(s,fuzz.go((e,s))["back"]) for s in (32,40)])

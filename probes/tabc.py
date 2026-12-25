import sys,re,collections
o=collections.OrderedDict()
for l in sys.stdin:
    m=re.match(r"(\S+)\s+load\s+(-?\d+) roll\s+(\d+) hold (\S+): max out\s+\S+ past\s+(\S+) mm",l)
    if not m: print(l.rstrip()); continue
    o.setdefault((m[1]),collections.OrderedDict()).setdefault((m[3],m[2]),[]).append(round(float(m[5])))
print("past the centre, mm, held 0 .1 .2 .4 .6 1 1.5 3 s")
for v,d in o.items():
    for r in dict.fromkeys(k[0] for k in d): print(f"{v:10} roll {r:>3} | "+" | ".join(f"{k[1]:>3}: "+" ".join("%3d"%x for x in d[k]) for k in d if k[0]==r))

import re, sys, os
S=os.path.dirname(os.path.abspath(__file__))+"/nc-%s.txt"
T=sys.argv[1:]; R={}
for t in T:
    for l in open(S%t):
        m=re.match(r"(?:new |main)\s*(.{34,46}?)\s*tennis: rail runs (\d+)/\d+, worst\s+([\d.]+), median\s+([\d.]+).*?rail runs (\d+)/\d+, worst\s+([\d.]+), median\s+([\d.]+).*?rail runs (\d+)/\d+, worst\s+([\d.]+), median\s+([\d.]+)",l)
        if m: g=m.groups(); R.setdefault(g[0].strip(),{})[t]=f"{g[1]}/{g[4]}/{g[7]} {float(g[3]):.0f}/{float(g[6]):.0f}/{float(g[9]):.0f}"
        elif "Error" in l: print(t,l.strip()[:200])
print("rail runs tennis/golf,pp/rand  median mm"); print(" "*42+"".join(f"{t.replace('held',''):>21s}" for t in T))
for k,v in R.items(): print(f"{k:42s}"+"".join(f"{v.get(t,'-'):>21s}" for t in T))

import sys,json,dataclasses,importlib.util,math,time,numpy as np; sys.path.insert(0,'.')
from control.reference import *
from control.reference import Change,Kick
s=importlib.util.spec_from_file_location('oldref',sys.argv[1]); old=importlib.util.module_from_spec(s); sys.modules['oldref']=old; s.loader.exec_module(old)
CAP,WC,DW=2289,4699,2*18.6*4699
def verdict(f):
    try: r=f(); return 'PASS' if r is None else f'made {type(r).__name__}'
    except Exception as e: return f'{type(e).__name__}: {str(e)[:110]}'
def true(p):
    t=np.unique(np.concatenate([np.linspace(0,min(.1,p.duration),200001),np.linspace(0,p.duration,400001)])); return float(np.hypot(*p.at(t)[2].T).max())
print('RAMP (circle 40 mm, 2.5 s, 9 s)')
for r in (1e-6,1e-3,2e-3,5e-3,.01,.02,.04,.08,.2,.4,1):
    p=path('circle',40,2.5,r,9.); o=old.path('circle',40,2.5,r,9.)
    print(r,'new:',verdict(lambda:check(p,CAP,100)),'| old:',verdict(lambda:old.check(o,CAP,WC,DW,100)),'| check saw %.0f true %.0f'%(asks(p)['accel'],true(p)))
base=path('circle',40,2.5,2.5,9.)
print('OTHERS')
inf,nan=math.inf,math.nan
T={'lap 0 change':lambda:check(base.change(4,1,((1,3.,0.),),0.),CAP,100),
'lap 0 change, turnless':lambda:check(base.change(4,1,((0,3.,0.),),0.),CAP,100),
'negative lap change':lambda:check(base.change(4,1,((1,3.,0.),),-2.),CAP,100),
'no terms change':lambda:base.change(4,1,(),2.),
'inf kick':lambda:check(base.kick(4,1,inf,0),CAP,100),
'over inf change':lambda:check(base.change(4,inf,base.terms,2.),CAP,100),
'over inf kick':lambda:check(base.kick(4,inf,50,0),CAP,100),
'huge lap':lambda:check(Path(base.terms,1e300,2.5,9.),CAP,100),
'inf ramp':lambda:Path(base.terms,2.,inf,inf),
'beating 1/GRID pair':lambda:check(Path(((1,40.,0.),(-1,-40.,0.)),.004,2.5,9.),CAP,100),
'old same':lambda:old.check(old.Path(((1,40.,0.),(-1,-40.,0.)),.004,2.5,9.),CAP,WC,DW,100)}
for k,f in T.items():
    with np.errstate(all='ignore'): print(k,'->',verdict(f))
print('TAPES'); d=json.loads(json.dumps(dataclasses.asdict(base.stop(4,5,.8).kick(6,1,50,0))))
def tape(**kw): return lambda: check(Path.from_dict({**d,**kw}),CAP,100)
for k,kw in {'as is':{}, 'changes None':{'changes':None},'lap str':{'lap':'2.5'},'lap nan':{'lap':nan},'duration nan':{'duration':nan},'ramp nan':{'ramp':nan},'terms str':{'terms':'abc'},'terms xy str':{'terms':[[1,'a',0]]},'terms empty':{'terms':[]},'kick v str':{'kicks':[{'at':6,'over':1,'vx':'5','vy':0}]},'kick nan':{'kicks':[{'at':6,'over':1,'vx':nan,'vy':0}]},'kick None':{'kicks':[{'at':6,'over':1,'vx':None,'vy':0}]},'kick short':{'kicks':[{'at':6,'over':.01,'vx':5,'vy':0}]},'kick lacks vy':{'kicks':[{'at':6,'over':1,'vx':5}]},'k 1.5':{'terms':[[1.5,40,0]]},'k nan':{'terms':[[nan,40,0]]},'unknown':{'foo':1},'true lap':{'lap':True}}.items(): print(k,'->',verdict(tape(**kw)))
x=np.linspace(0,1,1000001); print('S1max',(140*x**3*(1-x)**3).max(),'S2max',abs(420*x*x*(1-x)**2*(1-2*x)).max(),'kick a',abs(x*x*(-60+180*x-120*x*x)).max(),'kick reach',abs(x**4*(-5+9*x-4*x*x)).max())

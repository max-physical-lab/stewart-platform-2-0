import time,json,sys
sys.path.insert(0,'lab'); import tilt
for l in ('today','step1'):
    law,_=tilt.made(l); L=law.limits; print(l,'omega %.1f rate %.0f..%.0f mm/s3 = %.0f..%.0f deg/s, v_peak %.0f, K'%(L.omega,L.rate[0],L.rate[-1],L.rate[0]/tilt.D,L.rate[-1]/tilt.D,L.v_peak),law.K.round(3))
for te in sys.argv[1].split(','):
    for l in ('today','step1'):
        t=time.time(); v=tilt.fly(l,te,0,sys.argv[2]); print(round(time.time()-t,1),json.dumps(v)[:900])

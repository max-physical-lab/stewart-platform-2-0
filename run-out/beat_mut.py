import inspect,textwrap
from host.served.orders import Orders as cls
code=textwrap.dedent(inspect.getsource(cls.step))
assert code.count('mode.pose(r.clock.now(), r.host)')==1, (code,'mode.pose(r.clock.now(), r.host)')
ns={}
exec('from __future__ import annotations\n'+code.replace('mode.pose(r.clock.now(), r.host)','mode.pose(r.host.t, r.host)'),cls.step.__globals__,ns)
cls.step=ns['step']
print('MUTANT sbf1b5',flush=True)

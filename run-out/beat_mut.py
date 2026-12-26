import inspect,textwrap
from host.served.rtrun import RtRunner as cls
code=textwrap.dedent(inspect.getsource(cls._loop))
assert code.count('/ period + 0.5')==1, (code,'/ period + 0.5')
ns={}
exec('from __future__ import annotations\n'+code.replace('/ period + 0.5','/ period'),cls._loop.__globals__,ns)
cls._loop=ns['_loop']
print('MUTANT sbf1a3',flush=True)

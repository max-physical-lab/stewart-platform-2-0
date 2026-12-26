import inspect,textwrap
from host.served.rtrun import RtRunner as cls
code=textwrap.dedent(inspect.getsource(cls._loop))
assert code.count('    due = None')==1, (code,'    due = None')
ns={}
exec('from __future__ import annotations\n'+code.replace('    due = None','    pass'),cls._loop.__globals__,ns)
cls._loop=ns['_loop']
print('MUTANT sbf1a5',flush=True)

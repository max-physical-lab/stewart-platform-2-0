import inspect,textwrap
from host.served.rtrun import RtRunner as cls
code=textwrap.dedent(inspect.getsource(cls._loop))
assert code.count('if due is None or now >= due:')==1, (code,'if due is None or now >= due:')
ns={}
exec('from __future__ import annotations\n'+code.replace('if due is None or now >= due:','if True:'),cls._loop.__globals__,ns)
cls._loop=ns['_loop']
print('MUTANT sbf1a4',flush=True)

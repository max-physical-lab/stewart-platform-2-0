import inspect,textwrap
from host.served.rtrun import RtRunner as cls
code=textwrap.dedent(inspect.getsource(cls._loop))
assert code.count('self._stop.wait(wait)')==1, (code,'self._stop.wait(wait)')
ns={}
exec('from __future__ import annotations\n'+code.replace('self._stop.wait(wait)','with self.lock: self._stop.wait(wait)'),cls._loop.__globals__,ns)
cls._loop=ns['_loop']
print('MUTANT sbf1a8',flush=True)

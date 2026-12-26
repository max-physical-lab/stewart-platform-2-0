import inspect,textwrap
from host.session.modes import Balance as cls
code=textwrap.dedent(inspect.getsource(cls.pose))
assert code.count('if self.on_pose is not None:')==1, (code,'if self.on_pose is not None:')
ns={}
exec('from __future__ import annotations\n'+code.replace('if self.on_pose is not None:','if self.on_pose is not None and self.seen is not None and self.seen.ready > t - dt:'),cls.pose.__globals__,ns)
cls.pose=ns['pose']
print('MUTANT sbf1b8',flush=True)

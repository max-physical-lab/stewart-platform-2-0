import pytest, numpy as np
from inspect import getclosurevars

@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_call(item):
    mod=item.module
    until=mod.until
    async def watch(pred,*args,**kwargs):
        try:
            return await until(pred,*args,**kwargs)
        finally:
            vals=getclosurevars(pred).nonlocals
            if 'mode' in vals and 's' in vals and 'abs' in pred.__code__.co_names:
                s,mode=vals['s'],vals['mode']
                print("REST", np.round(s.host.setpoint-mode.base,6).tolist(), bool(mode.levelled), s.status().state, s.runner.tripped, s.runner.jitter(), flush=True)
    mod.until=watch
    try:
        yield
    finally:
        mod.until=until

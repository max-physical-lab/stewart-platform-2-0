"""Routines: a motion planned before it is run. A generator (host/routines/generators) and its parameters are compiled (compile.py) into a
Routine (model.py): an immutable table of 6-DoF offsets about home at an even spacing, with an id that is the hash of its numbers. A Routine
is saved (store.py) under a name, run by the hub's script path (name "routine") and every run is recorded under it (the run's manifest names
the routine's id), so a recording knows which planned motion it was and a planned motion that was never run is still in the catalogue.

The core here is pure: no worker and no served module; it may use the session's pure script functions (the layer contract in pyproject.toml puts it above
the session and below the served machine). The checks that need the machine (the cranks' speed and acceleration, the motion space) are the served layer's."""

"""Host-side physical constants: one definition, shared by the host modules that need them.

G_MM must equal the G_MM of balance/estimator.py and balance/ctlkernel.py (closure files, not editable here);
tests/test_units.py parses those definitions and fails on drift.
"""

G_MM = 9810.0  # mm/s²
G_M = 9.81  # m/s²

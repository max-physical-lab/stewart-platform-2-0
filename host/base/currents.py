"""The drives' working-current bounds: the one source (linkvocab re-exports them; the verb table's `calrun.current` row and the playground
read them through hello.verbs). Pure numbers, no import: host/contract/verbtable.py must stay light.

CURRENT_DEFAULT is the firmware's flash value (42D max 3000: servo42d/04 0x83); CURRENT_PAGE_DEFAULT is the value a page pre-fills
(1000 mA: the bench's working current, docs/hardware/servo42d-model.md; the Calibrate and Legs cards used 800 and 1000 before #3)."""

CURRENT_MIN, CURRENT_MAX, CURRENT_DEFAULT = 100, 3000, 3000  # mA
CURRENT_PAGE_DEFAULT = 1000  # mA: what the Calibrate card pre-fills (hello.verbs defaults)

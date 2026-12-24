#!/bin/sh
# age.sh: the "no command reaches the plate" emulator test, three times alone and twice beside the other emulator files
export SP2_NO_JOBDESK='cloud session: no jobdesk'
for i in 1 2 3; do echo "alone $i"; uv run pytest -q -p no:cacheprovider tests/test_command_age_emu.py 2>&1 | grep -v "^warning" | tail -40 > "$OUT/alone$i.txt"; tail -2 "$OUT/alone$i.txt"; done
for i in 1 2; do echo "beside $i"; uv run pytest -q -n 4 --dist loadfile -p no:cacheprovider tests/test_command_age_emu.py tests/test_stop_rests.py tests/test_balance_ending_emu.py tests/test_real_camera_fault_emu.py 2>&1 | grep -v "^warning" | tail -90 > "$OUT/beside$i.txt"; tail -3 "$OUT/beside$i.txt"; done

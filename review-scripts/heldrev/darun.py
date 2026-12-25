"""darun.py OUT WHAT N: review-scripts/heldrev/darace.py as a test of this checkout."""
import os, shutil, subprocess, sys
shutil.copy("review-scripts/heldrev/darace.py", "tests/test_darace_emu.py")
try:
    rc = subprocess.run(["uv", "run", "python", "-m", "pytest", "-q", "-s", "-p", "no:cacheprovider", "--timeout=0", "tests/test_darace_emu.py"] if "--timeout" in open("pyproject.toml").read() else
                        ["uv", "run", "python", "-m", "pytest", "-q", "-s", "-p", "no:cacheprovider", "tests/test_darace_emu.py"],
                        env={**os.environ, "SP2_NO_JOBDESK": "cloud", "DARACE_OUT": sys.argv[1], "DARACE": sys.argv[2], "DARACE_N": sys.argv[3]}).returncode
finally:
    os.remove("tests/test_darace_emu.py")
sys.exit(rc)

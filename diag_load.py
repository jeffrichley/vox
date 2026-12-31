"""TEMPORARY (issue #153): keep the disk busy with synced writes until killed."""
import os, sys, tempfile, subprocess
if len(sys.argv) > 1:
    with tempfile.NamedTemporaryFile() as f:
        while True:
            f.seek(0); f.write(os.urandom(4 << 20)); f.flush(); os.fsync(f.fileno())
else:
    ps = [subprocess.Popen([sys.executable, __file__, "x"]) for _ in range(12)]
    try:
        r = subprocess.run([sys.executable, "diag_bench.py"]).returncode
        r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-n", "4", "-p", "diag_plugin",
            "tests/test_mcp.py", "tests/test_routing_keys.py", "--tb=no"]).returncode
    finally:
        [p.kill() for p in ps]
    sys.exit(r)

"""TEMPORARY (issue #153): first-use cost of the agents file, four processes at once."""
import subprocess, sys, tempfile, time
from pathlib import Path
from vox.agents import AgentStore

if len(sys.argv) > 1:
    times = []
    for _ in range(25):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            s = AgentStore(Path(d) / "a.sqlite3")
            t = time.perf_counter(); s.pending_questions(); a = time.perf_counter()
            s.register(harness="", session=None, folder="/w/x", tty=None, env={}); b = time.perf_counter()
            s.close()
            times.append((a - t, b - a))
    for n, col in zip(("open", "register"), zip(*times)):
        col = sorted(col); print(f"{n}: median {col[12]*1000:.0f} ms, max {col[-1]*1000:.0f} ms")
else:
    ps = [subprocess.Popen([sys.executable, __file__, "x"]) for _ in range(4)]
    [p.wait() for p in ps]

"""TEMPORARY (issue #153): what the Daemon is doing when a client times out."""
import faulthandler
import os
import sqlite3
import time
from pathlib import Path

from vox import client

OUT = Path("diag")
OUT.mkdir(exist_ok=True)
LOG = OUT / f"{os.getpid()}.txt"


def note(text):
    with LOG.open("a") as f:
        f.write(f"{time.time():.2f} {text}\n")


def timed(name, fn):
    def inner(*a, **k):
        t = time.perf_counter()
        try:
            return fn(*a, **k)
        finally:
            took = time.perf_counter() - t
            if took > 0.2:
                sql = str(a[1])[:50].replace("\n", " ") if len(a) > 1 else ""
                note(f"SLOW {name} {took:.2f}s {sql}")

    return inner


class Timed(sqlite3.Connection):
    executescript = timed("executescript", sqlite3.Connection.executescript)
    execute = timed("execute", sqlite3.Connection.execute)
    __exit__ = timed("commit", sqlite3.Connection.__exit__)


real_connect = sqlite3.connect
sqlite3.connect = lambda *a, **k: real_connect(*a, **{"factory": Timed, **k})
real_call = client.call


def call(op, args=None):
    t = time.perf_counter()
    try:
        return real_call(op, args)
    except TimeoutError:
        note(f"TIMEOUT {op} after {time.perf_counter() - t:.2f}s")
        with LOG.open("a") as f:
            faulthandler.dump_traceback(f, all_threads=True)
        raise


client.call = call

"""仅演示命令接口，使用独立内存 SQLite 合成只读数据，不读取任何外部数据库。"""
import math
import sqlite3
import sys
import time
from contextlib import closing

from protocol import PLAN, decode, dump

plan = decode(sys.stdin.read().split("\n输入数据\n")[-1], PLAN)
if plan["scenario"] != "只读基线":
    sys.exit(1)
samples = []
with closing(sqlite3.connect(":memory:")) as db:
    db.execute("CREATE TABLE sample (n INTEGER)")
    db.executemany("INSERT INTO sample VALUES (?)", [(n,) for n in range(100)])
    deadline = time.monotonic() + plan["seconds"]
    for i in range(min(10, plan["seconds"] * plan["qps"])):
        if time.monotonic() >= deadline:
            break
        start = time.perf_counter()
        if db.execute("SELECT sum(n) FROM sample").fetchone()[0] != 4950:
            sys.exit(1)
        samples.append(math.ceil((time.perf_counter() - start) * 1000))
        time.sleep(1 / plan["qps"])
print(dump(dict(signal="正常", operations=len(samples), errors=0,
                p95_ms=sorted(samples)[math.ceil(len(samples)*0.95)-1])))

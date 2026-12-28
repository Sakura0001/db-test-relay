"""调用本地固定命令。远程数据只走标准输入，不参与命令拼接。"""
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import time

from protocol import PLAN, RESULT, ROOT, Reject, decode, dump, prompt, schema

STOP = ROOT / ".relay" / "STOP"


def check_stop():
    if STOP.exists():
        raise KeyboardInterrupt


def invoke(command, message, timeout, cwd):
    check_stop()
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("GITHUB_", "GH_")) and k != "CODEX_THREAD_ID"}
    with tempfile.TemporaryFile() as incoming, tempfile.TemporaryFile() as outgoing:
        incoming.write(message.encode())
        incoming.seek(0)
        proc = subprocess.Popen(command, stdin=incoming, stdout=outgoing,
                                stderr=subprocess.DEVNULL, env=env, cwd=cwd,
                                start_new_session=True)
        try:
            deadline = time.monotonic() + timeout
            while proc.poll() is None:
                check_stop()
                if time.monotonic() >= deadline or os.fstat(outgoing.fileno()).st_size > 4096:
                    raise Reject("本地命令超时或输出过长。")
                time.sleep(0.25)
            if proc.returncode:
                raise Reject("本地命令失败，已丢弃诊断原文。")
            outgoing.seek(0)
            return outgoing.read(4097).decode()
        finally:
            if proc.poll() is None:
                for sig in [signal.SIGTERM, signal.SIGKILL]:
                    try:
                        os.killpg(proc.pid, sig)
                    except ProcessLookupError:
                        break
                    time.sleep(0.5)
                proc.wait()


def propose(history):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "plan.json"
        path.write_text(dump(schema(PLAN)), encoding="utf-8")
        cmd = ["codex", "exec", "--ephemeral", "--ignore-user-config",
               "--sandbox", "read-only", "--skip-git-repo-check",
               "--output-schema", str(path), "-"]
        return decode(invoke(cmd, prompt("planner", history), 180, tmp), PLAN)


def execute(command, plan):
    output = invoke(command, prompt("worker", plan), plan["seconds"] + 60, Path.cwd())
    return decode(output, RESULT, plan)

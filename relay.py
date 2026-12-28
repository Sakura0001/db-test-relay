#!/usr/bin/env python3
"""GitHub Issues 串行调度。只运行一个规划端和一个执行端。"""
import argparse
import fcntl
import re
import signal
import sys
import time

from agents import STOP, check_stop, execute, propose
from github_board import Board, DEFAULT_REPO
from protocol import FAIL, HALT, Reject, dump, require


def tick(board, role, limit, agent=None, allow_write=False):
    rows = board.issues()
    states = [board.state(r) for r in rows]
    if "changing" in states:
        return "wait", "正在切换状态，若持续出现请检查重复标签"
    if "paused" in states or "failed" in states:
        return "halt", "有暂停、关闭或失败的任务"
    require(len(rows) <= limit and all(s == "reviewed" for s in states[:-1]))
    state = states[-1] if rows else None
    if role == "work":
        if state == "reviewed" and len(rows) == limit:
            return "halt", "已到轮次上限"
        if state != "pending":
            return "wait", "等待计划"
        row = rows[-1]
        plan = board.plan(row)
        if plan["scenario"] in ("事务回滚", "并发更新") and not allow_write:
            return "halt", "待执行计划涉及写入，需在内网确认临时库后开启 --allow-write"
        check_stop()
        board.change(row, "pending", "running")
        print(f'#{row["number"]} 开始执行', flush=True)
        try:
            summary = execute(agent, plan)
        except (Reject, OSError, UnicodeError):
            print("命令失败、超时或脱敏检查未通过，只回传固定失败状态。", flush=True)
            summary = FAIL.copy()
        check_stop()
        board.report(row, summary)
        return ("halt" if summary["signal"] in HALT else "done",
                f'#{row["number"]} 已提交脱敏结果 {summary["signal"]}')

    if state in ("pending", "running"):
        return "wait", "等待执行结果"
    history = []
    for row in rows:
        result = board.result(row)
        if result["signal"] in HALT:
            return "halt", "发现严重异常，请在内网复核"
        history.append({"plan": board.plan(row), "result": result})
    if state == "completed":
        board.change(rows[-1], "completed", "reviewed")
    if len(rows) == limit:
        return "halt", "已到轮次上限"
    check_stop()
    plan = propose(history)
    check_stop()
    # 生成可能耗时，写入前重新确认没有新增任务或暂停。
    latest = board.issues()
    require([r["number"] for r in rows] == [r["number"] for r in latest])
    require(all(board.state(r) == "reviewed" for r in latest))
    check_stop()
    row = board.create(len(rows) + 1, plan)
    return "done", f'已发布 https://github.com/{board.repo}/issues/{row["number"]}'


def status(board):
    records = []
    for row in board.issues():
        state = board.state(row)
        record = dict(url=f'https://github.com/{board.repo}/issues/{row["number"]}',
                      state=state, plan=board.plan(row))
        if state in ("completed", "reviewed", "failed"):
            record["result"] = board.result(row)
        records.append(record)
    return records


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("role", choices=["init", "status", "plan", "work"])
    parser.add_argument("--repo", default=DEFAULT_REPO)
    parser.add_argument("--run", default="pilot", help="两端一致的非敏感实验编号")
    parser.add_argument("--worker", help="内网 GitHub 用户名，默认仓库所有者")
    parser.add_argument("--rounds", type=int, default=3, help="总轮数上限 1~20")
    parser.add_argument("--watch", action="store_true", help="持续轮询，否则只检查一次")
    parser.add_argument("--interval", type=int, default=60)
    parser.add_argument("--hours", type=int, default=8, help="最长调度时间 1~24 小时")
    parser.add_argument("--allow-write", action="store_true", help="允许领取临时写入场景")
    parser.add_argument("--agent", nargs=argparse.REMAINDER, help="本地内网 AI 命令，必须放在最后")
    args = parser.parse_args()
    require(re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9_][A-Za-z0-9_.-]*", args.repo))
    require(re.fullmatch(r"[a-z0-9][a-z0-9-]{0,23}", args.run))
    require(1 <= args.rounds <= 20 and 1 <= args.hours <= 24 and 15 <= args.interval <= 3600)
    if args.role == "work" and not args.agent:
        parser.error("执行端需要 --agent 本地命令 [参数...]")
    if args.role != "work" and args.agent is not None:
        parser.error("--agent 仅供执行端使用")
    board = Board(args.repo, args.run, args.worker)
    if args.role == "status":
        print(dump(status(board)))
        return
    if args.role == "init":
        board.init()
        print("仓库和标签就绪")
        return
    STOP.parent.mkdir(mode=0o700, exist_ok=True)
    with (STOP.parent / (args.role + ".lock")).open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Reject("同一目录已有相同角色在运行。")
        board.identity(args.role)
        end = time.monotonic() + (args.hours * 3600 if args.watch else 1)
        while time.monotonic() < end:
            check_stop()
            action, text = tick(board, args.role, args.rounds, args.agent, args.allow_write)
            print(time.strftime("%F %T"), text, flush=True)
            if not args.watch or action == "halt":
                return
            for _ in range(args.interval):
                check_stop()
                time.sleep(1)


def interrupt(*_):
    raise KeyboardInterrupt


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, interrupt)
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("已停止。若任务仍为 running，请先核对内网执行状态。")
    except Reject as exc:
        sys.exit(str(exc))
    except (OSError, KeyError, ValueError, TypeError):
        sys.exit("本地命令、环境或 API 数据异常，已停止。")

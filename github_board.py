"""只访问指定的 GitHub 仓库。一个实验用一个固定的 run 标识。"""
import json
import os
import subprocess
import time

from protocol import PLAN, RESULT, Reject, checked, dump, fence, read_fence, require

DEFAULT_REPO = "Sakura0001/db-test-relay"
PUBLIC_REPO_ID = 1515039094

LABELS = {
    "pending": ("fbca04", "待执行"),
    "running": ("0969da", "内网执行中"),
    "completed": ("1a7f37", "已有脱敏结果"),
    "reviewed": ("8250df", "规划端已处理"),
    "failed": ("cf222e", "执行失败，人工检查"),
    "paused": ("d4d4d4", "暂停后续调度"),
}


class Board:
    def __init__(self, repo, run, worker):
        self.repo = repo
        self.owner = repo.split('/')[0].lower()
        self.worker = (worker or self.owner).lower()
        self.prefix = f"[db-relay/{run}] "

    def api(self, path="", method="GET", **fields):
        try:
            return self._request(path, method, fields)
        except Reject:
            if method != "GET":
                raise
            time.sleep(2)
            return self._request(path, method, fields)

    def _request(self, path, method, fields):
        cmd = ["gh", "api", "--hostname", "github.com", "-X", method,
               "user" if path == "@user" else "repos/" + self.repo + path]
        if fields:
            cmd += ["--input", "-"]
        try:
            proc = subprocess.run(cmd, input=dump(fields).encode(), capture_output=True,
                                  env=dict(os.environ, GH_PROMPT_DISABLED="1"), timeout=30)
            if proc.returncode:
                raise Reject("GitHub 请求失败，请检查 gh 登录、仓库权限和网络。")
            return json.loads(proc.stdout)
        except (OSError, subprocess.TimeoutExpired, ValueError):
            raise Reject("gh 调用超时或返回无效，未重放写请求。") from None

    def identity(self, role):
        expected = self.worker if role == "work" else self.owner
        require(self.api("@user")["login"].lower() == expected)

    def verify_repo(self):
        repo = self.api()
        require(repo["has_issues"] and repo["full_name"].lower() == self.repo.lower())
        if self.repo.lower() == DEFAULT_REPO.lower():
            require(repo.get("id") == PUBLIC_REPO_ID)
        else:
            require(repo["private"] is True)

    def init(self):
        self.verify_repo()
        labels = {item["name"] for item in self.api("/labels?per_page=100")}
        for label, (color, description) in LABELS.items():
            if label not in labels:
                self.api("/labels", "POST", name=label, color=color, description=description)

    def title(self, n):
        return self.prefix + f"Round-{n:03}"

    def issues(self):
        self.verify_repo()
        rows = {}
        for page in range(1, 11):
            batch = self.api(f"/issues?state=all&per_page=100&page={page}&creator={self.owner}")
            for row in batch:
                if ("pull_request" in row or row["user"]["login"].lower() != self.owner
                        or not row["title"].startswith(self.prefix)):
                    continue
                suffix = row["title"][len(self.prefix):]
                require(suffix.startswith("Round-") and suffix[6:].isdigit())
                n = int(suffix[6:])
                require(n not in rows and row["title"] == self.title(n))
                rows[n] = row
            if len(batch) < 100:
                break
        else:
            raise Reject("仓库历史超出读取上限，已停止。")
        require(sorted(rows) == list(range(1, len(rows) + 1)))
        return [rows[n] for n in sorted(rows)]

    def state(self, row):
        require(row["user"]["login"].lower() == self.owner)
        labels = {item["name"] for item in row["labels"]}
        if "paused" in labels or row["state"] == "closed":
            return "paused"
        states = labels.intersection(LABELS)
        if states in ({"pending", "running"}, {"running", "completed"},
                      {"running", "failed"}, {"completed", "reviewed"}):
            return "changing"
        require(len(states) == 1)
        return states.pop()

    def plan(self, row):
        return read_fence(row["body"], PLAN)

    def worker_comments(self, row):
        # 公开讨论不参与状态机。限制分页，超限时停止而不截断结果。
        if row["comments"] == 0:
            return []
        trusted = []
        for page in range(1, 11):
            batch = self.api(f'/issues/{row["number"]}/comments?per_page=100&page={page}')
            trusted.extend(c for c in batch if c["user"]["login"].lower() == self.worker)
            if len(batch) < 100:
                return trusted
        raise Reject("评论超出读取上限，已停止。")

    def result(self, row):
        comments = self.worker_comments(row)
        require(len(comments) == 1)
        return read_fence(comments[0]["body"], RESULT, self.plan(row))

    def current(self, row, expected):
        self.verify_repo()
        fresh = self.api(f'/issues/{row["number"]}')
        require(self.state(fresh) == expected and fresh["body"] == row["body"]
                and fresh["title"] == row["title"])
        return fresh

    def create(self, n, plan):
        self.verify_repo()
        row = self.api("/issues", "POST", title=self.title(n),
                       body=fence(checked(plan, PLAN)), labels=["pending"])
        require(self.state(row) == "pending")
        return row

    def change(self, row, old, new):
        fresh = self.current(row, old)
        if new in ("reviewed", "completed", "failed"):
            self.result(fresh)
        else:
            require(not self.worker_comments(fresh))
        # 只替换本项目状态，保留用户手动添加的暂停标签。
        path = f'/issues/{row["number"]}/labels'
        self.api(path, "POST", labels=[new])
        self.api(path + "/" + old, "DELETE")
        return self.current(row, new)

    def report(self, row, result):
        clean = checked(result, RESULT, self.plan(row))
        require(not self.worker_comments(self.current(row, "running")))
        self.api(f'/issues/{row["number"]}/comments', "POST", body=fence(clean))
        self.change(row, "running", "failed" if clean["signal"] == "执行失败" else "completed")

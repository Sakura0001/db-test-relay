import io
import os
import sys
import unittest
from unittest.mock import patch

from agents import execute
from github_board import Board
from protocol import FAIL, PLAN, RESULT, Reject, decode, dump, fence, read_fence
from relay import tick

P = dict(scenario="只读基线", focus="延迟", seconds=30, concurrency=1, qps=2)
R = dict(signal="正常", operations=20, errors=0, p95_ms=2)


class MockBoard(Board):
    def __init__(self):
        super().__init__("owner/sample", "demo", "operator")
        self.rows = []
        self.comments = {}
        self.is_private = True

    def api(self, path="", method="GET", **fields):
        if not path:
            return dict(private=self.is_private, has_issues=True, full_name=self.repo)
        if "state=all" in path:
            return self.rows.copy()
        if path == "/issues" and method == "POST":
            n = len(self.rows) + 1
            obj = dict(title=fields["title"], number=n, user=dict(login=self.owner),
                       labels=[dict(name="pending")], body=fields["body"], comments=0, state="open")
            self.rows.append(obj)
            self.comments[n] = []
            return obj
        parts = path.split("/")
        n = int(parts[2])
        row = self.rows[n - 1]
        if len(parts) == 3:
            return row
        if parts[3].startswith("comments"):
            if method == "POST":
                self.comments[n].append(dict(user=dict(login=self.worker), **fields))
                row["comments"] += 1
            return self.comments[n]
        if method == "DELETE":
            row["labels"].remove(dict(name=parts[4]))
        elif method == "POST":
            row["labels"].append(dict(name=fields["labels"][0]))
        else:
            raise AssertionError(path)


class RelayTests(unittest.TestCase):
    def setUp(self):
        self.board = MockBoard()
        self.row = self.board.create(1, P)

    @patch("relay.propose", return_value=P)
    @patch("relay.execute", return_value=R)
    def test_next_round(self, execute_mock, propose_mock):
        b = self.board
        for n in (1, 2):
            self.assertEqual(tick(b, "plan", 2)[0], "wait")
            tick(b, "work", 2)
            self.assertEqual(tick(b, "work", 2)[0], "wait")
            tick(b, "plan", 2)
        propose_mock.assert_called_once_with([{"plan": P, "result": R}])
        self.assertEqual(len(b.rows), 2)
        self.assertEqual(execute_mock.call_count, 2)
        self.assertEqual(tick(b, "plan", 2)[0], "halt")
        self.assertEqual(tick(b, "work", 2)[0], "halt")

    def test_reject_extras_and_bad_metrics(self):
        for obj in (dict(R, sql="private"), dict(R, errors=False), dict(R, errors=2),
                    dict(R, operations=61), dict(R, p95_ms=-1), dict(R, signal="127.0.0.1"),
                    dict(R, p95_ms=1.2), dict(R, errors=30), dict(R, operations=0)):
            with self.assertRaises(Reject):
                read_fence(fence(obj), RESULT, P)
        with self.assertRaises(Reject):
            decode('{"signal":"secret",' + dump(R)[1:], RESULT, P)

    def test_reject_plan(self):
        for obj in (dict(P, command="private"), dict(P, scenario="other"),
                    dict(P, scenario='并发只读'), dict(P, qps=100), dict(P, concurrency=True), dict(P, seconds=121)):
            with self.assertRaises(Reject):
                decode(dump(obj), PLAN)

    def test_bad_output_only_posts_fixed_failure(self):
        with patch("sys.stdout", new_callable=io.StringIO) as log:
            tick(self.board, "work", 2, [sys.executable, "-c", "print('sensitive_test')"])
        self.assertNotIn("sensitive_test", log.getvalue())
        self.assertEqual(self.board.result(self.row), FAIL)
        self.assertEqual(tick(self.board, "plan", 2)[0], "halt")

    def test_no_token_in_agent_env(self):
        with patch.dict(os.environ, GH_TOKEN="dummy", GITHUB_TOKEN="dummy"):
            cmd = [sys.executable, "-c", "import os; assert not any(k in os.environ for k in "
                   "('GH_TOKEN','GITHUB_TOKEN')); print(" + repr(dump(R)) + ")"]
            self.assertEqual(execute(cmd, P), R)

    def test_pause_and_privacy(self):
        self.row["labels"].append(dict(name="paused"))
        self.assertEqual(tick(self.board, "work", 1)[0], "halt")
        self.board.is_private = False
        with self.assertRaises(Reject):
            tick(self.board, "plan", 1)

    def test_untrusted_authors(self):
        self.row["user"]["login"] = "unknown"
        with self.assertRaises(Reject):
            tick(self.board, "work", 1)
        self.row["user"]["login"] = "owner"
        with patch("relay.execute", return_value=R):
            tick(self.board, "work", 1)
        self.board.comments[1][0]["user"]["login"] = "unknown"
        with self.assertRaises(Reject):
            tick(self.board, "plan", 1)

    def test_critical_signal_stops(self):
        with patch("relay.execute", return_value=dict(R, signal="一致性异常")):
            self.assertEqual(tick(self.board, "work", 2)[0], "halt")
        self.assertEqual(tick(self.board, "plan", 2)[0], "halt")

    def test_local_write_gate(self):
        self.row["body"] = fence(dict(P, scenario="事务回滚"))
        self.assertEqual(tick(self.board, "work", 1)[0], "halt")
        self.assertEqual(self.board.state(self.row), "pending")

    def test_transient_label(self):
        self.row["labels"].append(dict(name="running"))
        self.assertEqual(tick(self.board, "work", 2)[0], "wait")
        self.assertEqual(tick(self.board, "plan", 2)[0], "wait")


if __name__ == "__main__":
    unittest.main()

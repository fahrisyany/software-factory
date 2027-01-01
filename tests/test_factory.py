"""Tests the loop with fake workers, so it uses no Claude usage.
Run: python3 tests/test_factory.py"""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
TASK = "# Task {0}\n\nDo it.\n\n## Done when\n- It works.\n"


class FactoryTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.app = self.base / "app"
        self.env = {**os.environ, "HOME": str(self.base)}
        for who in ("AUTHOR", "COMMITTER"):
            self.env[f"GIT_{who}_NAME"] = "Test"
            self.env[f"GIT_{who}_EMAIL"] = "test@example.com"
        self.sh(str(HERE / "new-project.sh"), str(self.app), cwd=self.base)

    def sh(self, *argv, cwd=None):
        return subprocess.run(argv, cwd=cwd or self.app, env=self.env, text=True,
                              check=True, capture_output=True).stdout.strip()

    def prepare(self, worker, tasks=1, check="test -f good", review="echo PASS", settings=None,
                **limits):
        for n in range(1, tasks + 1):
            (self.app / f"tasks/{n:03}-t.md").write_text(TASK.format(n))
        config = self.app / "factory/config.json"
        config.write_text(json.dumps({**json.loads(config.read_text()),
                                      "worker": ["bash", "-c", worker, "{usd}"],
                                      "reviewer": ["bash", "-c", review, "{usd}"],
                                      **limits, **(settings or {})}))
        if check:
            (self.app / "factory/check.sh").write_text(check)
        self.sh("git", "add", "-A")
        self.sh("git", "commit", "-qm", "setup")

    def factory(self, *args):
        done = subprocess.run([sys.executable, "factory/factory.py", *args], cwd=self.app,
                              env=self.env, text=True, capture_output=True, timeout=60)
        return done.returncode, done.stdout + done.stderr

    def history(self):
        return [json.loads(x) for x in (self.app / ".factory/history.jsonl").read_text().splitlines()]

    def branches(self):
        return self.sh("git", "branch", "--list", "factory/*").split()

    def assertClean(self):
        self.assertEqual(self.sh("git", "status", "--porcelain"), "")
        self.assertEqual(len(self.sh("git", "worktree", "list").splitlines()), 1)

    def test_pass_is_merged(self):
        self.prepare("cat > seen; touch good")
        code, out = self.factory("run", "001")
        self.assertEqual(code, 0, out)
        self.assertTrue((self.app / "good").exists())
        self.assertIn("It works.", (self.app / "seen").read_text())
        self.assertEqual(self.sh("git", "log", "-1", "--format=%s"), "Task 001: Task 1")
        self.assertEqual(self.branches(), [])
        self.assertClean()
        self.assertEqual(self.factory("run", "001")[0], 1)
        self.assertIn("done", self.factory("status")[1])

    def test_retry_gets_the_failure(self):
        self.prepare("cat > seen; if grep -q SPECIFIC seen; then touch good; fi",
                     check="echo SPECIFIC error; test -f good")
        code, out = self.factory("run")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.history()[0]["tries"], 2)

    def test_second_failure_asks_keeps_work_and_stops_the_loop(self):
        self.prepare("date > bad", tasks=2)
        code, out = self.factory("run")
        self.assertEqual(code, 1)
        self.assertIn("needs you", out)
        self.assertEqual([h["task"] for h in self.history()], ["001"])
        self.assertEqual(self.history()[0]["tries"], 2)
        self.assertFalse((self.app / "bad").exists())
        self.sh("git", "show", f"{self.branches()[0]}:bad")
        self.assertClean()
        self.assertEqual(self.factory("run")[0], 1)  # doesn't silently try again
        self.assertEqual(len(self.history()), 1)
        self.factory("run", "001")  # but does when told to
        self.assertEqual(len(self.history()), 2)
        self.assertIn("used all 4", self.factory("run", "001")[1])  # four tries in total
        self.assertEqual(len(self.history()), 2)

    def test_loop_respects_the_limit_per_run(self):
        self.prepare("touch good; echo $RANDOM$RANDOM >> log", tasks=3, tasks_per_run=2)
        code, out = self.factory("run")
        self.assertEqual(code, 0, out)
        self.assertIn("1 left", out)
        self.assertIn("Every task is done", self.factory("run")[1])
        self.assertEqual([h["task"] for h in self.history()], ["001", "002", "003"])

    def test_timeout_stops_children_and_asks(self):
        late = self.base / "late"
        self.prepare(f"(sleep 4; touch {late}) & wait", worker_minutes=0.02)
        code, out = self.factory("run")
        self.assertEqual(code, 1)
        self.assertIn("limit", out)
        self.assertEqual(self.history()[0]["tries"], 1)
        time.sleep(4)
        self.assertFalse(late.exists())
        self.assertClean()

    def test_question_is_shown(self):
        self.prepare("echo 'Which color?' > QUESTION.md")
        code, out = self.factory("run")
        self.assertEqual(code, 1)
        self.assertIn("Which color?", out)
        self.assertIn("Which color?", self.factory("status")[1])
        self.assertClean()

    def test_worker_cannot_change_its_checks(self):
        self.prepare("echo 'exit 0' > factory/check.sh; git mv tasks/001-t.md moved.md")
        code, out = self.factory("run")
        self.assertEqual(code, 1)
        self.assertIn("factory/check.sh", out)
        self.assertIn("tasks/001-t.md", out)

    def test_no_changes_and_worker_errors(self):
        self.prepare("true")
        self.assertIn("changed no files", self.factory("run")[1])

    def test_outage_pauses_without_using_a_try(self):
        down = self.base / "down"
        down.touch()
        self.prepare(f"test -f {down} && {{ echo usage limit; exit 3; }}; touch good")
        code, out = self.factory("run")
        self.assertEqual(code, 1)
        self.assertIn("usage limit", out)
        self.assertEqual((self.history()[0]["result"], self.history()[0]["tries"]), ("paused", 0))
        self.assertIn("is paused", self.factory("status")[1])
        self.assertClean()
        down.unlink()
        self.assertEqual(self.factory("run")[0], 0)  # continues without being told which task

    def test_outage_during_review_pauses(self):
        self.prepare("touch good package.json", review="echo PASS; exit 1")
        self.assertIn("paused", self.factory("run")[1])
        self.assertEqual(self.history()[0]["tries"], 0)
        self.assertFalse((self.app / "good").exists())

    def test_reaching_a_cap_uses_a_try(self):
        said = json.dumps({"subtype": "error_max_budget_usd", "errors": ["max"], "total_cost_usd": 2})
        self.prepare(f"echo '{said}'; exit 1")
        self.assertIn("reached a cap", self.factory("run")[1])
        self.assertEqual((self.history()[0]["result"], self.history()[0]["tries"]), ("needs you", 1))

    def test_checks_ignore_leftover_files(self):
        self.prepare("mkdir -p dist; touch dist/good; date > x", check="test -f dist/good")
        code, out = self.factory("run")
        self.assertEqual(code, 1)
        self.assertIn("clean copy", out)
        self.assertClean()

    def test_skipping_tests_is_reviewed(self):
        for line in ("test.only('a')", "it.skip('a')", "test('a', { skip: true })", "xit('a')",
                     "@pytest.mark.skip"):
            with self.subTest(line):
                self.setUp()
                (self.app / "a.test.js").write_text("one\n")
                self.prepare(f'touch good; echo "{line}" >> a.test.js', review="echo FAIL", tries=1)
                self.assertIn("may switch tests off", self.factory("run")[1])
                self.assertFalse((self.app / "good").exists())

    def test_final_review(self):
        self.prepare("touch good", review="cat > seen; grep -q 'Final reviewer' seen && echo PASS")
        self.assertIn("Not done: 001", self.factory("final-review")[1])
        self.factory("run")
        code, out = self.factory("final-review")
        self.assertEqual(code, 0, out)
        self.assertIn("PASS", (self.app / ".factory/final-review.md").read_text())
        self.assertClean()
        self.assertIn("already reviewed", self.factory("final-review")[1])
        for n, expected in ((1, 0), (2, 1)):  # two a day, then stop
            self.sh("git", "commit", "--allow-empty", "-qm", str(n))
            code, out = self.factory("final-review")
            self.assertEqual(code, expected, out)
        self.assertIn("cap of 2", out)

    def test_final_review_fail_outage_and_broken_checks(self):
        self.prepare("touch good", review="echo FAIL; echo bad save")
        self.factory("run")
        config = self.app / "factory/config.json"
        original = config.read_text()
        config.write_text(original.replace("echo FAIL; echo bad save", "exit 1"))
        self.sh("git", "commit", "-qam", "outage")
        self.assertIn("doesn't count", self.factory("final-review")[1])
        self.assertFalse((self.app / ".factory/final-reviews.jsonl").exists())
        config.write_text(original)
        self.sh("git", "commit", "-qam", "back")
        code, out = self.factory("final-review")
        self.assertEqual(code, 1)
        self.assertIn("bad save", out)
        (self.app / "good").unlink()
        self.sh("git", "commit", "-qam", "broken")
        self.assertIn("No review yet", self.factory("final-review")[1])
        self.assertClean()

    def test_template_fails_until_checks_are_set(self):
        self.prepare("touch good", check=None)
        self.assertIn("No checks are set up yet", self.factory("run")[1])

    def test_user_changes_are_never_overwritten(self):
        self.prepare(f"touch good; echo mine > {self.app}/notes")
        code, out = self.factory("run")
        self.assertEqual(code, 1)
        self.assertIn("not merged", out)
        self.assertEqual((self.app / "notes").read_text(), "mine\n")
        self.assertEqual(len(self.branches()), 1)
        self.assertIn("Commit your changes first", self.factory("run", "001")[1])

    def reviewed(self):
        return list((self.app / ".factory/logs").glob("*.review.log"))

    def test_ordinary_change_is_not_reviewed(self):
        self.prepare("touch good; echo 1 > a.test.js", review="echo FAIL")
        self.assertEqual(self.factory("run")[0], 0)
        self.assertEqual(self.reviewed(), [])

    def test_risky_changes_are_reviewed(self):
        for change in ("echo {} > sub/package.json", "echo 1 > sub/old.test.js",
                       "rm -f sub/old.test.js"):
            with self.subTest(change):
                self.setUp()
                (self.app / "sub").mkdir()
                (self.app / "sub/old.test.js").write_text("one\ntwo\n")
                self.prepare(f"touch good; {change}", review="cat > /dev/null; echo FAIL; echo no")
                code, out = self.factory("run")
                self.assertEqual(code, 1, out)
                self.assertEqual(len(self.reviewed()), 2)  # never more reviews than tries
                self.assertFalse((self.app / "good").exists())

    def test_review_failure_reaches_the_worker(self):
        self.prepare("grep -q FIXME && touch fixed; touch good",
                     review="test -f fixed && echo PASS || { echo FAIL; echo FIXME; }")
        task = self.app / "tasks/001-t.md"
        task.write_text(task.read_text() + "\nReview: yes\n")
        self.sh("git", "commit", "-qam", "review")
        code, out = self.factory("run")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.history()[0]["tries"], 2)

    def test_unclear_review_blocks(self):
        for answer in ("echo looks good", "true", "echo PASS or FAIL"):
            with self.subTest(answer):
                self.setUp()
                self.prepare("touch good package.json", review=answer)
                code, out = self.factory("run")
                self.assertEqual(code, 1, out)
                self.assertIn("no clear PASS", out)
                self.assertFalse((self.app / "good").exists())

    def test_daily_spending_cap(self):
        self.prepare("touch good; echo $RANDOM$RANDOM > n", tasks=3, worker_usd=2, usd_per_day=5)
        code, out = self.factory("run")  # unknown cost counts as the full cap: 2 + 2
        self.assertEqual(code, 1)
        self.assertIn("spending cap", out)
        self.assertEqual(len(self.history()), 2)
        self.assertClean()

    def test_real_cost_is_used_when_known(self):
        cost = json.dumps({"total_cost_usd": 0.25, "result": "ok"})
        self.prepare(f"touch good; echo $RANDOM$RANDOM > n; echo '{cost}'", tasks=3,
                     worker_usd=2, usd_per_day=5)
        self.assertEqual(self.factory("run")[0], 0)
        self.assertIn("Spent today: $0.75 of $5.00", self.factory("status")[1])

    def test_missing_or_extreme_caps_are_refused(self):
        for bad in ({"tries": 100}, {"usd_per_day": None}, {"worker_minutes": 0},
                    {"total_tries": True}, {"worker": ["true"]}, {"review": "never"},
                    {"worker": ["no-such-program", "{usd}"]}):
            with self.subTest(bad):
                self.setUp()
                self.prepare("touch good", settings=bad)
                code, out = self.factory("run")
                self.assertEqual(code, 1)
                self.assertIn("config.json", out)
                self.assertFalse((self.app / ".factory/history.jsonl").exists())

    def test_bad_task_is_refused(self):
        self.prepare("touch good")
        (self.app / "tasks/002-vague.md").write_text("# Make it nice\n")
        self.assertIn("Done when", self.factory("run")[1])

    def test_new_project_refuses_an_existing_folder(self):
        done = subprocess.run([str(HERE / "new-project.sh"), str(self.app)], env=self.env,
                              capture_output=True)
        self.assertEqual(done.returncode, 1)


if __name__ == "__main__":
    unittest.main()

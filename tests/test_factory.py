"""Tests the loop with fake workers, so it uses no Claude usage.
Run: python3 tests/test_factory.py"""
import json
import os
import shutil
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
        self.sh(str(HERE / "new-project.sh"), "--manual", str(self.app), cwd=self.base)

    def sh(self, *argv, cwd=None):
        return subprocess.run(argv, cwd=cwd or self.app, env=self.env, text=True,
                              check=True, capture_output=True).stdout.strip()

    def prepare(self, worker, tasks=1, check="test -f good", review="echo PASS", settings=None,
                **limits):
        for n in range(1, tasks + 1):
            (self.app / f"tasks/{n:03}-t.md").write_text(TASK.format(n))
        config = self.app / "factory/config.json"
        config.write_text(json.dumps({**json.loads(config.read_text()),
                                      "usd_per_day": 30,
                                      "worker": ["bash", "-c", worker, "{usd}", "{model}"],
                                      "reviewer": ["bash", "-c", review, "{usd}", "{model}"],
                                      **limits, **(settings or {})}))
        if check:
            (self.app / "factory/check.sh").write_text(check)
        self.sh("git", "add", "-A")
        self.sh("git", "commit", "-qm", "setup")

    def factory(self, *args, typed=""):
        done = subprocess.run([sys.executable, "factory/factory.py", *args], cwd=self.app,
                              env=self.env, text=True, capture_output=True, timeout=60, input=typed)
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

    def test_lock_files_are_not_sent_to_the_reviewer(self):
        names = "package-lock.json yarn.lock pnpm-lock.yaml Cargo.lock uv.lock poetry.lock"
        seen = self.base / "seen"
        self.prepare(f"touch good; echo APP > package.json; mkdir sub; for f in {names}; do "
                     "yes LOCKED | head -40000 | tee $f > sub/$f; done", review=f"cat > {seen}; echo PASS")
        code, out = self.factory("run")
        self.assertEqual(code, 0, out)
        self.assertIn("+APP", seen.read_text())
        self.assertNotIn("LOCKED", seen.read_text())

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
        self.prepare("touch good; echo $RANDOM$RANDOM > n", tasks=3, worker_usd=2, usd_per_day=7)
        code, out = self.factory("run")  # unknown cost counts as the full cap: 2 + 2, and 4.50 is kept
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
                    {"worker": ["no-such-program", "{usd}", "{model}"]},
                    {"worker": ["true", "{usd}"]}, {"budget": "huge"}, {"usd_per_day": 4},
                    {"security_review": "no"}, {"retry_model": ""}):
            with self.subTest(bad):
                self.setUp()
                self.prepare("touch good", settings=bad)
                code, out = self.factory("run")
                self.assertEqual(code, 1)
                self.assertIn("config.json", out)
                self.assertFalse((self.app / ".factory/history.jsonl").exists())

    def test_budgets_choose_models_and_reviews(self):
        models = {"lean": ("sonnet", "sonnet", "sonnet", None, "sonnet", 1),
                  "standard": ("sonnet", "opus", "sonnet", None, "opus", 1),
                  "strict": ("sonnet", "opus", "opus", "opus", "opus", 2)}
        for budget, (first, retry, risky, review, final, parts) in models.items():
            with self.subTest(budget):
                self.setUp()
                seen = self.base / "seen"
                self.prepare(f'echo "worker $1" >> {seen}; date >> n; echo $RANDOM >> n; '
                             f'test -f {self.base}/tried && touch good; touch {self.base}/tried',
                             review=f'echo "reviewer $1" >> {seen}; echo PASS',
                             tasks=2, budget=budget)
                task = self.app / "tasks/002-t.md"
                task.write_text(task.read_text() + "\nReview: yes\n")
                self.sh("git", "commit", "-qam", "risky")
                code, out = self.factory("run")
                self.assertEqual(code, 0, out)
                expected = [f"worker {first}", f"worker {retry}"]
                expected += [f"reviewer {review}"] if review else []
                expected += [f"worker {risky}", f"reviewer {review or 'sonnet'}"]
                self.assertEqual(seen.read_text().splitlines(), expected)
                seen.unlink()
                self.assertEqual(self.factory("final-review")[0], 0)
                self.assertEqual(seen.read_text().splitlines(), [f"reviewer {final}"] * parts)

    def test_security_review_can_fail_the_final_review(self):
        self.prepare("touch good", budget="strict", review=
                     "if grep -q '^# Security reviewer'; then echo FAIL; echo hole; else echo PASS; fi")
        self.assertEqual(self.factory("run")[0], 0)
        code, out = self.factory("final-review")
        self.assertEqual(code, 1)
        self.assertIn("hole", (self.app / ".factory/final-review.md").read_text())

    def test_money_is_kept_for_the_final_review(self):
        for budget in ("lean", "standard", "strict"):
            with self.subTest(budget):
                self.setUp()
                config = json.loads((self.app / "factory/config.json").read_text())
                self.prepare("touch good; echo $RANDOM$RANDOM >> n", review="echo PASS", tasks=9,
                             budget=budget, tasks_per_run=9,
                             usd_per_day=config["budgets"][budget]["usd_per_day"])
                code, out = self.factory("run")
                self.assertIn("kept for the final review", out)
                spent = sum(json.loads(x)["usd"] for x in
                            (self.app / ".factory/spending.jsonl").read_text().splitlines())
                level = config["budgets"][budget]
                final = level["final_review_usd"] * (2 if level["security_review"] else 1)
                self.assertLessEqual(spent + final, level["usd_per_day"])

    def test_estimate(self):
        cost = json.dumps({"total_cost_usd": 0.25, "result": "ok"})
        self.prepare(f"touch good; echo $RANDOM$RANDOM > n; echo '{cost}'", tasks=3, budget="lean")
        self.assertIn("3 x $0.41 per task (a first guess) + $0.19 final review = about $1.42",
                      self.factory("estimate")[1])
        self.factory("run", "001")
        self.assertIn("2 x $0.25 per task (based on 1 finished here)", self.factory("estimate")[1])
        self.assertIn("$0.25", self.factory("status")[1])

    def test_keys_are_refused_without_showing_them(self):
        key = "ghp_" + "a1B2" * 9
        self.prepare(f"cat > /dev/null; touch good; echo 'x = {key}' > app.js; echo A=1 > .env.local")
        code, out = self.factory("run")
        self.assertEqual(code, 1)
        self.assertIn("app.js line 1", out)
        self.assertIn(".env.local", out)
        self.assertNotIn(key, out)
        self.assertFalse((self.app / "good").exists())

    def test_possible_password_is_reviewed(self):
        self.prepare("""touch good; echo 'const password = "hunter2hunter2"' > app.js""",
                     review="echo FAIL", tries=1)
        self.assertIn("app.js may hold a password", self.factory("run")[1])

    def test_ordinary_files_are_not_mistaken_for_secrets(self):
        self.prepare("""touch good .env.example; echo '"integrity": "sha512-AKIAabc+/=="' > a.json
                     echo 'const label = "Password must have 12 characters"' > app.js""",
                     review="echo FAIL", review_paths=[])
        code, out = self.factory("run")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.reviewed(), [])

    def answer(self, tasks=1, **extra):
        item = {"title": "Do a thing", "description": "Do it.", "done_when": ["1 gives 2"],
                "not_included": "", "review": False}
        plan = {"questions": [], "assumptions": ["One user"], "left_out": ["Accounts"], "name": "My App",
                "product": "It helps.", "tasks": [dict(item, title=f"Thing {n}") for n in range(tasks)]}
        return json.dumps({"total_cost_usd": 0.01, "structured_output": {**plan, **extra}})

    def planned(self, *answers, **settings):
        """Set up a fake planner that gives these answers in turn, and a fake worker."""
        for n, text in enumerate(answers, 1):
            (self.base / f"answer{n}").write_text(text)
        count = self.base / "count"
        script = (f"echo x >> {count}; n=$(wc -l < {count} | tr -d ' '); cat > {self.base}/prompt$n; "
                  f"cat {self.base}/answer$n")
        nvm = self.base / ".nvm/versions/node/v22.14.0/bin"
        nvm.mkdir(parents=True, exist_ok=True)
        (nvm / "node").write_text("#!/bin/sh\necho v22.14.0\n")
        (nvm / "node").chmod(0o755)
        self.prepare("cat > seen; node -v > node; echo $RANDOM$RANDOM > n", tasks=0, check=None, settings={
            "planner": ["bash", "-c", script, "{usd}", "{model}", "{schema}"], **settings})
        for kind in ("web", "cli"):
            (self.app / f"factory/presets/{kind}/check.sh").write_text("test -f seen")
            (self.app / f"factory/presets/{kind}/try.sh").write_text("echo TRYING")
        self.sh("git", "commit", "--allow-empty", "-qam", "fake checks")

    def test_guided_setup_from_idea_to_final_review(self):
        self.planned(self.answer(2))
        code, out = self.factory("plan", typed="A tip app\n1\n1\nv\na\nt\nc\nf\n")
        self.assertEqual(code, 0, out)
        for text in ("001  Set up the project", "003  Thing 1", "lean budget: 3 x", "One user", "Accounts",
                     "--- 002-thing-0.md ---", "TRYING", "# Final review"):
            self.assertIn(text, out)
        self.assertEqual([h["result"] for h in self.history()], ["done"] * 3)
        self.assertIn('heading "My App"', (self.app / "tasks/001-set-up-the-project.md").read_text())
        agents = (self.app / "AGENTS.md").read_text()
        self.assertIn("It helps.", agents)
        self.assertIn("Node 22", agents)
        self.assertEqual((self.app / "node").read_text(), "v22.14.0\n")  # workers get the right Node
        self.assertIn("A tip app", (self.base / "prompt1").read_text())
        self.assertFalse((self.app / ".factory/plan.json").exists())
        self.assertClean()

    def test_nothing_is_built_without_approval_and_the_plan_is_kept(self):
        self.planned(self.answer(), self.answer(name="Second"))
        before = self.sh("git", "rev-parse", "HEAD")
        code, out = self.factory("plan", typed="An app\n2\n2\nq\n")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.sh("git", "rev-parse", "HEAD"), before)
        self.assertFalse((self.app / ".factory/history.jsonl").exists())
        code, out = self.factory("plan", typed="y\nc\nCall it Second\na\nq\n")  # no questions again
        self.assertEqual(code, 0, out)
        self.assertIn("Call it Second", (self.base / "prompt2").read_text())
        self.assertEqual(len(self.history()), 1)  # stops after the first task
        self.assertIn("# Second", (self.app / "AGENTS.md").read_text())

    def test_closing_the_terminal_builds_nothing(self):
        self.planned(self.answer())
        code, out = self.factory("plan", typed="An app\n1\n1\n")
        self.assertEqual(code, 1)
        self.assertIn("Continue with", out)
        self.assertFalse((self.app / ".factory/history.jsonl").exists())

    def test_planner_questions_are_asked_once(self):
        question = self.answer(0, questions=[{"question": "Which money?", "options": ["Rupiah", "Euro"]}])
        self.planned(question, self.answer())
        code, out = self.factory("plan", typed="An app\n1\n1\n1\nq\n")
        self.assertEqual(code, 0, out)
        prompt = (self.base / "prompt2").read_text()
        self.assertIn("Which money? Rupiah", prompt)
        self.assertIn("Don't ask questions now", prompt)

    def test_something_else_uses_approved_checks_and_programs(self):
        tools = {"stack": "Python", "commands": "- python3 app.py", "check_script": "set -euo pipefail\ntest -f seen",
                 "try_script": "echo HI", "worker_programs": ["python3"], "git_ignore": ["*.pyc"]}
        bad = self.answer(tools={**tools, "worker_programs": ["bash"]})
        self.planned(bad, self.answer(tools=tools), worker=["bash", "-c", "cat > seen; exit 0", "{usd}", "{model}",
                                                            "Bash(npm *)", "Bash(bash factory/check.sh)"])
        code, out = self.factory("plan", typed="A script\n3\n1\na\nq\n")
        self.assertEqual(code, 0, out)
        self.assertIn("may not contain bash", out)
        self.assertIn("    test -f seen", out)  # the checks are shown before approval
        config = (self.app / "factory/config.json").read_text()
        self.assertIn("Bash(python3 *)", config)
        self.assertNotIn("Bash(npm *)", config)
        self.assertIn("*.pyc", (self.app / ".gitignore").read_text())
        self.assertIn("Report what you ran", (self.app / "AGENTS.md").read_text())

    def test_planner_is_capped(self):
        self.planned(*[self.answer(0)] * 4, planner_calls=3)
        code, out = self.factory("plan", typed="An app\n1\n1\n")
        self.assertEqual(code, 1)
        self.assertIn("used all 3", out)
        self.assertEqual(len((self.base / "count").read_text().split()), 3)
        self.planned(self.answer(), planner_usd=3, usd_per_day=3.51)
        self.assertIn("spending cap", self.factory("plan", typed="n\nAn app\n1\n1\n")[1])

    def test_planning_more_later(self):
        self.planned(self.answer(), self.answer(tasks=2))
        self.factory("plan", typed="An app\n1\n1\na\nc\nq\n")
        code, out = self.factory("plan", typed="Add export\na\nq\n")
        self.assertEqual(code, 0, out)
        self.assertIn("003  Thing 0", out)
        self.assertIn("001: # Set up the project", (self.base / "prompt2").read_text())
        self.assertEqual(len(self.history()), 4)

    def test_missing_node_is_explained(self):
        self.planned(self.answer())
        (self.base / ".nvm/versions/node/v22.14.0").rename(self.base / ".nvm/versions/node/v21.0.0")
        self.env["PATH"] = f"{self.base}/.nvm/versions/node/v21.0.0/bin:" + self.env["PATH"]
        (self.base / ".nvm/versions/node/v21.0.0/bin/node").write_text("#!/bin/sh\necho v21.0.0\n")
        self.assertIn("needs Node 22.13", self.factory("plan", typed="An app\n1\n")[1])

    def asking(self, then="touch good"):
        """A worker that writes half the work, asks, and needs both the answer and that half."""
        return ("cat > seen; if grep -q 'Answer: blue' seen; then test -f half && " + then +
                "; else echo half > half; printf '# Which color?\\n1. blue\\n## Done when\\n- x\\n' > QUESTION.md; fi")

    def test_answer_continues_the_earlier_work_and_the_rest(self):
        self.prepare(self.asking(), tasks=2, check="test -f good && test -f half")
        code, out = self.factory("run")
        self.assertEqual(code, 1)
        self.assertIn("factory.py answer", out)
        self.assertIn("has a question", self.factory("run")[1])  # asks for the answer, doesn't run
        self.assertEqual([(h["result"], h["tries"]) for h in self.history()], [("needs you", 0)])
        code, out = self.factory("answer", typed="blue\na\nblue\n")
        self.assertEqual(code, 0, out)
        self.assertIn("Which color?", out)
        self.assertIn("Answer: blue", (self.app / "tasks/001-t.md").read_text())
        self.assertFalse((self.app / "QUESTION.md").exists())
        self.assertEqual(self.history()[1]["result"], "done")
        self.assertEqual(self.branches(), [])
        self.assertClean()
        self.assertIn("No worker is waiting", self.factory("answer")[1])

    def test_answer_given_as_text(self):
        self.prepare(self.asking(then="echo $RANDOM$RANDOM > good; rm half"), tasks=3)
        self.factory("run")
        code, out = self.factory("answer", "blue")
        self.assertEqual(code, 0, out)
        self.assertIn("Try the app", out)  # the first task stops, so the user can try the app
        self.assertEqual([h["result"] for h in self.history()], ["needs you", "done"])
        self.factory("run")
        code, out = self.factory("answer", "blue")  # the third task asks too, and isn't answered for the user
        self.assertEqual(code, 1)
        self.assertNotIn("[a]nswer now", out)
        self.assertEqual([h["result"] for h in self.history()][2:], ["needs you", "done", "needs you"])

    def test_answer_waits_for_a_reply_and_survives_an_interruption(self):
        self.prepare(self.asking())
        self.factory("run")
        code, out = self.factory("answer", typed="")
        self.assertEqual(code, 1)
        self.assertClean()
        self.assertEqual(len(self.history()), 1)
        config = self.app / "factory/config.json"  # out of budget just after answering
        original = config.read_text()
        config.write_text(original.replace('"usd_per_day": 30', '"usd_per_day": 4.5'))
        self.sh("git", "commit", "-qam", "less")
        self.assertIn("spending cap", self.factory("answer", typed="blue\n")[1])
        config.write_text(original)
        self.sh("git", "commit", "-qam", "more")
        code, out = self.factory("answer")  # doesn't ask again
        self.assertEqual(code, 0, out)

    def test_answer_can_include_a_change_to_the_checks(self):
        self.prepare(self.asking())
        self.factory("run")
        check = self.app / "factory/check.sh"
        check.write_text("test -f good # changed")
        code, out = self.factory("answer", typed="blue\nn\n")
        self.assertIn("Nothing was saved", out)
        (self.app / "other").touch()
        self.assertIn("Commit your other changes", self.factory("answer", typed="blue\n")[1])
        (self.app / "other").unlink()
        code, out = self.factory("answer", typed="blue\ny\n")
        self.assertEqual(code, 0, out)
        self.assertIn("+test -f good # changed", out)
        self.assertClean()

    def test_answer_starts_over_if_the_earlier_work_no_longer_fits(self):
        self.prepare(self.asking(then="true; cat half > good"))
        self.factory("run")
        (self.app / "half").write_text("mine")
        self.sh("git", "add", "-A")
        self.sh("git", "commit", "-qm", "my own half")
        code, out = self.factory("answer", typed="blue\n")
        self.assertEqual(code, 0, out)
        self.assertEqual((self.app / "good").read_text(), "mine")
        self.assertEqual(len(self.branches()), 1)  # the earlier work isn't thrown away

    def test_guided_setup_asks_worker_questions(self):
        self.planned(self.answer(), worker=["bash", "-c", self.asking(), "{usd}", "{model}"])
        code, out = self.factory("plan", typed="An app\n1\n1\na\na\nblue\nq\n")
        self.assertEqual(code, 0, out)
        self.assertEqual([h["result"] for h in self.history()], ["needs you", "done"])
        self.assertIn("Try the app before the rest", out)

    def test_setup_without_questions(self):
        self.planned(self.answer())
        for bad in (("web", "huge", "X", "Y"), ("java", "lean", "X", "Y"), ("web", "lean", " ", "Y"), ("web", "lean", "X", "")):
            self.assertIn("Usage", self.factory("setup", *bad)[1])
        self.assertClean()
        code, out = self.factory("setup", "cli", "strict", "Word Counter", "It counts words.")
        self.assertEqual(code, 0, out)
        agents = (self.app / "AGENTS.md").read_text()
        self.assertIn("# Word Counter", agents)
        self.assertIn("It counts words.", agents)
        self.assertIn("Node 22", agents)
        self.assertEqual((self.app / ".nvmrc").read_text(), "22\n")
        self.assertIn('"Word Counter"', (self.app / "tasks/001-set-up-the-project.md").read_text())
        self.assertIn("strict budget", self.factory("estimate")[1])
        self.assertIn("already has tasks", self.factory("setup", "cli", "lean", "X", "Y")[1])
        self.assertIn("Commit your changes", self.factory("run")[1])  # the plan isn't approved yet

    def fake_copilot(self, body):
        """Switch the app to the Copilot setup, with a fake `copilot` on PATH."""
        bin_ = self.base / "bin"
        bin_.mkdir(exist_ok=True)
        (bin_ / "copilot").write_text(
            "#!/usr/bin/env python3\nimport json, sys\nfrom pathlib import Path\nargs = sys.argv[1:]\n"
            "prompt = sys.stdin.read()\n"
            f"with open({str(self.base / 'calls')!r}, 'a') as log: log.write(json.dumps(args) + '\\n')\n"
            "def used(credits):\n"
            "    path = args[args.index('--usage-output-file') + 1]\n"
            "    Path(path).write_text(json.dumps({'totalNanoAiu': int(credits * 1e9)}))\n" + body)
        (bin_ / "copilot").chmod(0o755)
        self.env["PATH"] = f"{bin_}:{self.env['PATH']}"
        shutil.copy(HERE / "template/factory/config.copilot.json", self.app / "factory/config.json")
        shutil.copy(HERE / "template/factory/copilot.py", self.app / "factory")
        for n in (self.app / "tasks").glob("[0-9]*.md"):
            n.unlink()
        (self.app / "factory/check.sh").write_text("test -f good")
        self.sh("git", "add", "-A")
        self.sh("git", "commit", "-qm", "copilot")

    def calls(self):
        return [json.loads(x) for x in (self.base / "calls").read_text().splitlines()]

    def write_task(self):
        (self.app / "tasks/001-t.md").write_text(TASK.format(1))
        self.sh("git", "add", "-A")
        self.sh("git", "commit", "-qm", "task")

    def test_copilot_cost_counts_in_credits(self):
        self.fake_copilot("Path('good').touch()\nused(42)\nprint('done')\n")
        self.write_task()
        code, out = self.factory("run")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.history()[0]["usd"], 0.42)
        call = self.calls()[0]
        self.assertEqual(call[call.index("--max-ai-credits") + 1], "150")
        self.assertIn("--allow-tool=write", call)
        self.assertIn("42 AI credits", self.factory("status")[1])

    def test_copilot_cap_uses_a_try_and_outage_pauses(self):
        for credits, result, tries in ((149, "needs you", 1), (0, "paused", 0)):
            with self.subTest(result):
                self.setUp()
                self.fake_copilot(f"used({credits})\nsys.exit(1)\n")
                self.write_task()
                self.factory("run")
                self.assertEqual((self.history()[0]["result"], self.history()[0]["tries"]), (result, tries))

    def test_monthly_cap_covers_every_project(self):
        self.fake_copilot("Path('good').touch()\nused(42)\n")
        self.write_task()
        ledger = self.base / ".cache/software-factory/spending.jsonl"
        ledger.parent.mkdir(parents=True, exist_ok=True)
        ledger.write_text(json.dumps({"month": time.strftime("%Y-%m", time.gmtime()), "usd": 59}) + "\n")
        code, out = self.factory("run")
        self.assertEqual(code, 1)
        self.assertIn("month's spending cap", out)
        self.assertFalse((self.base / "calls").exists())

    def test_copilot_planner_reads_wrapped_json(self):
        item = {"title": "Thing", "description": "Do.", "done_when": ["1 gives 2"],
                "not_included": "", "review": False}
        plan = json.dumps({"questions": [], "assumptions": [], "left_out": [], "tasks": [item]})
        self.fake_copilot(f"used(10)\nprint('Here: ```json\\n' + {plan!r} + '\\n```')\n")
        self.write_task()
        code, out = self.factory("plan", typed="More\nq\n")
        self.assertEqual(code, 0, out)
        self.assertIn("002  Thing", out)
        self.assertIn("--deny-tool=shell", self.calls()[0])

    def test_copilot_workers_get_the_approved_programs(self):
        tools = {"stack": "Rust", "commands": "- cargo run", "check_script": "set -euo pipefail\ntest -f good",
                 "try_script": "echo HI", "worker_programs": ["cargo", "rustc"], "git_ignore": ["target/"]}
        plan = json.dumps(json.loads(self.answer(tools=tools))["structured_output"])
        self.fake_copilot(f"used(10)\nPath('good').touch() if '--allow-tool=write' in args else print({plan!r})\n")
        code, out = self.factory("plan", typed="A tool\n3\n1\na\nq\n")
        self.assertEqual(code, 0, out)
        worker = self.calls()[1]
        self.assertIn("--allow-tool=shell(cargo:*)", worker)
        self.assertIn("--allow-tool=shell(rustc:*)", worker)
        self.assertNotIn("--allow-tool=shell(npm:*)", worker)

    def test_claude_projects_have_no_copilot_files(self):
        self.assertEqual(list((self.app / "factory").glob("*copilot*")), [])

    def test_herdr_agents_get_their_rules_and_the_right_node(self):
        for version in ("v22.14.0", "v21.0.0"):
            bin_ = self.base / f".nvm/versions/node/{version}/bin"
            bin_.mkdir(parents=True)
            (bin_ / "node").write_text(f"#!/bin/sh\necho {version}\n")
            (bin_ / "node").chmod(0o755)
        (bin_ / "claude").write_text('#!/bin/sh\nnode -v\nprintf "%s\\n" "$@"\n')
        (bin_ / "claude").chmod(0o755)
        self.env["PATH"] = f"{bin_}:{self.env['PATH']}"
        for wanted in ("22", "v22.14.0"):
            (self.app / ".nvmrc").write_text(wanted + "\n")
            out = self.sh(str(HERE / "herdr/factory-space"), "agent", "builder")
            self.assertTrue(out.startswith("v22.14.0\n"), out)
        self.assertIn("You are the Builder", out)
        self.assertIn("Rules for every worker", out)
        self.assertNotIn("Rules for every worker", self.sh(str(HERE / "herdr/factory-space"), "agent", "orchestrator"))
        (self.app / ".nvmrc").write_text("99\n")  # not installed, so the agent keeps the default
        self.assertTrue(self.sh(str(HERE / "herdr/factory-space"), "agent", "builder").startswith("v21.0.0\n"))

    def remote(self):
        self.sh("git", "init", "-q", "--bare", str(self.base / "remote.git"), cwd=self.base)
        self.sh("git", "remote", "add", "origin", str(self.base / "remote.git"))

    def pushed(self):
        return self.sh("git", "ls-remote", "--heads", "origin")

    def test_tickets_are_pushed_on_their_own_branches(self):
        self.prepare("echo $RANDOM$RANDOM > good", tasks=0)
        self.remote()
        before = self.sh("git", "rev-parse", "main")
        for key in ("ABC-1", "ABC-2"):
            file = self.base / f"{key}.md"
            file.write_text("Add a thing\n\nDetails.\n\nAcceptance Criteria:\n\n* It works\n* It saves\n")
            code, out = self.factory("ticket", str(file))
            self.assertEqual(code, 0, out)
        self.assertEqual(self.sh("git", "branch", "--show-current"), "main")
        self.assertEqual(self.sh("git", "rev-parse", "main"), before)  # never merged into main
        self.assertIn("ticket/abc-1", self.pushed())
        self.assertIn("ticket/abc-2", self.pushed())
        self.assertEqual([h["task"] for h in self.history()], ["001", "002"])
        self.assertIn("- It saves", self.sh("git", "show", "ticket/abc-2:tasks/002-abc-2.md"))
        self.assertClean()

    def test_failed_ticket_is_not_pushed_and_can_run_again(self):
        self.prepare("cat > seen; if grep -q BETTER seen; then touch good; else date > n; fi", tasks=0)
        self.remote()
        file = self.base / "ABC-3.md"
        file.write_text("# Thing\n\n## Done when\n- It works\n")
        self.assertEqual(self.factory("ticket", str(file))[0], 1)
        self.assertEqual(self.pushed(), "")
        file.write_text("# Thing\n\nBETTER\n\n## Done when\n- It works\n")
        code, out = self.factory("ticket", str(file))
        self.assertEqual(code, 0, out)
        self.assertIn("ticket/abc-3", self.pushed())

    def test_ticket_without_criteria_costs_nothing(self):
        self.prepare("touch good", tasks=0)
        file = self.base / "ABC-4.md"
        file.write_text("Make it nicer")
        self.assertIn("Acceptance criteria", self.factory("ticket", str(file))[1])
        self.assertFalse((self.app / ".factory/spending.jsonl").exists())

    def test_adding_to_an_existing_repository(self):
        repo = self.base / "repo"
        repo.mkdir()
        self.sh("git", "init", "-q", cwd=repo)
        (repo / "AGENTS.md").write_text("mine")
        (repo / ".gitignore").write_text("build")
        (self.base / "bin").mkdir()
        (self.base / "bin/copilot").write_text("#!/bin/sh\n")
        (self.base / "bin/copilot").chmod(0o755)
        self.env["PATH"] = f"{self.base}/bin:{self.env['PATH']}"
        self.sh(str(HERE / "new-project.sh"), "--copilot", "--existing", str(repo), cwd=self.base)
        self.assertEqual((repo / "AGENTS.md").read_text(), "mine")
        self.assertEqual((repo / ".gitignore").read_text().splitlines(), ["build", ".factory/", "__pycache__/"])
        self.assertIn("copilot.py", (repo / "factory/config.json").read_text())
        self.assertTrue((repo / "factory/copilot.py").exists())
        self.assertFalse((repo / "factory/config.copilot.json").exists())
        done = subprocess.run([str(HERE / "new-project.sh"), "--existing", str(repo)], env=self.env,
                              capture_output=True)
        self.assertEqual(done.returncode, 1)

    def test_bad_task_is_refused(self):
        self.prepare("touch good")
        (self.app / "tasks/002-vague.md").write_text("# Make it nice\n")
        self.assertIn("Done when", self.factory("run")[1])

    def test_new_project_refuses_an_existing_folder(self):
        done = subprocess.run([str(HERE / "new-project.sh"), "--manual", str(self.app)], env=self.env,
                              capture_output=True)
        self.assertEqual(done.returncode, 1)


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""The factory loop: task -> worker -> checks -> review if risky -> merge, all capped.

  python3 factory/factory.py run 001     run one task (stage 1)
  python3 factory/factory.py run         run the next tasks in order (stage 2)
  python3 factory/factory.py final-review     review the whole app once every task is done
  python3 factory/factory.py status      show every task, its time and its tries

It never pushes. Work that doesn't pass is kept on its own git branch.
"""
import contextlib
import fcntl
import fnmatch
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / ".factory"  # ignored by git: logs and history
HISTORY = DATA / "history.jsonl"
SPENDING = DATA / "spending.jsonl"
FINAL_REVIEWS = DATA / "final-reviews.jsonl"
PROTECTED = ("factory/", "tasks/")  # workers may not change their own rules
TEST_FILE = re.compile(r"(^|/)(tests?|e2e|__tests__)/|\.(test|spec)\.|(^|/)test_", re.I)
# Added lines in a test file that may switch tests off
SKIPS = re.compile(r"\.(only|skip|todo|fixme|failing)\b|\b(only|skip|todo)\s*:"
                   r"|\b(xit|xtest|xdescribe|fit|fdescribe)\s*\("
                   r"|@(pytest\.mark|unittest)\.\w|@skip|pytest\.skip|skipTest|\.Skip\w*\(", re.I)
MAX_DIFF = 200_000  # characters; a bigger change is too big to review well
# The highest value config.json may set. Without one of these, the factory won't start.
CEILINGS = {"worker_minutes": 30, "reviewer_minutes": 15, "check_minutes": 15,
            "tries": 3, "total_tries": 6, "tasks_per_run": 10,
            "worker_usd": 5, "reviewer_usd": 2, "usd_per_day": 30,
            "final_review_minutes": 20, "final_review_usd": 5, "final_reviews_per_day": 3}


class Stop(Exception):
    """The factory can't continue and needs the user."""


def git(*args, cwd=ROOT):
    done = subprocess.run(["git", *args], cwd=cwd, text=True, capture_output=True)
    if done.returncode:
        raise Stop(f"git {args[0]} failed: {(done.stderr or done.stdout).strip()}")
    return done.stdout.strip()


def load_tasks():
    tasks = {}
    for path in sorted((ROOT / "tasks").glob("[0-9][0-9][0-9]-*.md")):
        number = path.name[:3]
        if number in tasks:
            raise Stop(f"Two tasks are numbered {number}. Renumber one of them.")
        text = path.read_text()
        title = re.search(r"^# (.+)$", text, re.M)
        done_when = re.search(r"^## Done when\s*\n(.*?)(?=^## |\Z)", text, re.M | re.S)
        if not title or not done_when or not re.search(r"^- \S", done_when[1], re.M):
            raise Stop(f"{path.name} needs a '# Title' and a '## Done when' list.")
        tasks[number] = {"number": number, "title": title[1].strip(), "text": text}
    return tasks


def read_lines(path):
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line]


def load_history():
    return read_lines(HISTORY)


def load_config():
    config = json.loads((ROOT / "factory/config.json").read_text())
    for name, highest in CEILINGS.items():
        value = config.get(name)
        if type(value) not in (int, float) or not 0 < value <= highest:
            raise Stop(f"config.json: {name} must be above 0 and at most {highest}.")
    for name in ("tries", "total_tries", "tasks_per_run", "final_reviews_per_day"):
        if type(config[name]) is not int:
            raise Stop(f"config.json: {name} must be a whole number.")
    for name in ("worker", "reviewer"):
        if "{usd}" not in config.get(name, []):
            raise Stop(f"config.json: {name} needs a spending cap: --max-budget-usd {{usd}}")
        if not shutil.which(config[name][0]):
            raise Stop(f"config.json: {name} uses '{config[name][0]}', which isn't installed.")
    if config.get("review") not in ("risky", "always"):
        raise Stop('config.json: review must be "risky" or "always".')
    return config


def record_spending(usd):
    with open(SPENDING, "a") as out:
        out.write(json.dumps({"day": time.strftime("%Y-%m-%d"), "usd": usd}) + "\n")


def spent_today():
    return sum(e["usd"] for e in read_lines(SPENDING) if e["day"] == time.strftime("%Y-%m-%d"))


def over_budget(kind, config):
    """Why the next worker or reviewer can't start today, or an empty string."""
    if spent_today() + config[f"{kind}_usd"] <= config["usd_per_day"]:
        return ""
    return (f"Today's spending cap would be passed: ${spent_today():.2f} of "
            f"${config['usd_per_day']:.2f} used, and a {kind.replace('_', ' ')} may use up to "
            f"${config[f'{kind}_usd']:.2f}.")


def latest_results():
    return {entry["task"]: entry for entry in load_history()}


def run_limited(argv, cwd, minutes, log, stdin=""):
    """Run a command, write its output to log, and stop it and its children on time.

    Returns the exit code, or None if it ran out of time.
    """
    with open(log, "w") as out:
        process = subprocess.Popen(argv, cwd=cwd, text=True, stdin=subprocess.PIPE,
                                   stdout=out, stderr=subprocess.STDOUT,
                                   start_new_session=True)
        try:
            process.communicate(stdin, timeout=minutes * 60)
            return process.returncode
        except subprocess.TimeoutExpired:
            return None
        finally:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass  # everything has already ended
            process.wait()


def tail(log, lines=60):
    return "\n".join(log.read_text(errors="replace").splitlines()[-lines:])


def run_agent(kind, work, log, prompt, config):
    """Run a worker or reviewer under its caps. Returns (exit code, what it said, outage).

    An outage is Claude failing to run, such as a usage limit or a lost connection.
    Reaching a cap is not an outage.
    """
    cap = config[f"{kind}_usd"]
    record_spending(cap)  # count the whole cap first, in case this is interrupted
    argv = [str(cap) if part == "{usd}" else part for part in config["worker" if kind == "worker" else "reviewer"]]
    code = run_limited(argv, work, config[f"{kind}_minutes"], log, prompt)
    said = log.read_text(errors="replace")
    outage = code not in (None, 0)
    for line in said.splitlines():
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if isinstance(data, dict) and "total_cost_usd" in data:
            record_spending(data["total_cost_usd"] - cap)  # now the real cost is known
            outage = outage and not str(data.get("subtype")).startswith("error_max")
            said = data.get("result") or f"{data.get('subtype')}: {data.get('errors')}"
            log.write_text(f"{said}\n\n[${data['total_cost_usd']:.2f}]\n")
    return code, said.strip(), outage


def verdict(said):
    """PASS, FAIL, or None if the first line is anything else."""
    first = said.splitlines()[0].strip("*# .") if said else ""
    return first if first in ("PASS", "FAIL") else None


def copies_folder():
    # Outside the project, so its tools don't pick up two copies of the code.
    project = f"{ROOT.name}-{hashlib.sha256(str(ROOT).encode()).hexdigest()[:8]}"
    folder = Path.home() / ".cache/software-factory" / project
    folder.mkdir(parents=True, exist_ok=True)
    return folder


@contextlib.contextmanager
def clean_copy(name, commit):
    """A temporary copy holding only what git has in that commit."""
    copy = copies_folder() / f"{name}-clean"
    git("worktree", "add", "-q", "--detach", str(copy), commit)
    try:
        yield copy
    finally:
        git("worktree", "remove", "--force", str(copy))


def run_checks(copy, log, config):
    """Run check.sh in a clean copy. Returns the problem, or an empty string."""
    code = run_limited(["bash", str(ROOT / "factory/check.sh")], copy,
                       config["check_minutes"], log)
    if code == 0:
        return ""
    reason = (f"The checks failed (exit {code})" if code is not None
              else f"The checks passed the {config['check_minutes']}-minute limit")
    return (f"{reason}. They ran in a clean copy, without files that git ignores:\n"
            + tail(log).replace(str(copy), "."))


def review_reasons(task, changed, work, base, config):
    """Why this change needs a review. An empty list means it doesn't."""
    reasons = []
    if config["review"] == "always":
        reasons.append("every task is reviewed")
    if re.search(r"^Review: *yes\b", task["text"], re.M | re.I):
        reasons.append("the task asks for it")
    for name in changed:
        if any(fnmatch.fnmatch(name.lower(), p) or fnmatch.fnmatch(name.lower(), "*/" + p)
               for p in config.get("review_paths", [])):
            reasons.append(f"{name} is on the review list")
        elif TEST_FILE.search(name):
            counts = git("diff", "--cached", "--no-renames", "--numstat", base, "--",
                         f":(literal){name}", cwd=work).split()
            if counts[1] != "0":
                reasons.append(f"lines were removed from the test file {name}")
            lines = git("diff", "--cached", "--no-renames", "-U0", base, "--",
                        f":(literal){name}", cwd=work).splitlines()
            if any(SKIPS.search(x) for x in lines if x.startswith("+") and not x.startswith("+++")):
                reasons.append(f"{name} may switch tests off")
    return reasons


def review(task, reasons, name, work, base, config):
    """One review of a change that passed its checks. Anything but a clear PASS blocks it."""
    diff = git("diff", "--cached", "--no-renames", base, "--", ".",
               ":(exclude,glob)**/package-lock.json", cwd=work)
    if len(diff) > MAX_DIFF:
        return "ask", "The change is too big to review. Split the task into smaller ones."
    problem = over_budget("reviewer", config)
    if problem:
        return "ask", problem
    print("  review running: " + "; ".join(reasons), flush=True)
    prompt = ((ROOT / "factory/reviewer.md").read_text()
              + "\n\n# Why this needs a review\n\n- " + "\n- ".join(reasons)
              + "\n\n# The task\n\n" + task["text"] + "\n\n# The change\n\n" + diff)
    code, said, outage = run_agent("reviewer", work, DATA / "logs" / f"{name}.review.log",
                                   prompt, config)
    if outage:
        return "paused", said[-1500:]
    if code is None:
        return "ask", f"The reviewer passed the {config['reviewer_minutes']}-minute limit."
    if code or verdict(said) is None:
        return "ask", f"The reviewer gave no clear PASS or FAIL (exit {code}):\n{said[-1500:]}"
    if verdict(said) == "FAIL":
        return "failed", "The reviewer refused it:\n" + said
    return "passed", ""


def attempt(task, number, work, base, config, feedback):
    """One try. Returns (result, explanation): passed, failed (may retry),
    ask (needs the user) or paused (an outage, which doesn't count)."""
    log = DATA / "logs" / f"{work.name}-try{number}.log"
    prompt = (ROOT / "factory/worker.md").read_text() + "\n\n# Your task\n\n" + task["text"]
    if feedback:
        prompt += ("\n\n# Your last try failed\n\nYour earlier changes are still in this "
                   "folder. Fix the cause:\n\n" + feedback)
    print(f"  try {number}: worker running (log: {log})", flush=True)
    code, said, outage = run_agent("worker", work, log, prompt, config)
    if outage:
        return "paused", said[-1500:]

    question = work / "QUESTION.md"
    if question.exists():
        text = question.read_text().strip()
        question.unlink()
        return "ask", "The worker has a question:\n" + text
    if code is None:
        return "ask", f"The worker passed the {config['worker_minutes']}-minute limit."
    if code:
        return "ask", f"The worker reached a cap:\n{said[-1500:]}"

    git("add", "-A", cwd=work)
    changed = git("diff", "--cached", "--no-renames", "--name-only", "-z", base, cwd=work)
    changed = [name for name in changed.split("\0") if name]
    if not changed:
        return "failed", "You changed no files."
    blocked = [name for name in changed if name.lower().startswith(PROTECTED)]
    if blocked:
        return "failed", "Undo your changes to these protected files: " + ", ".join(blocked)

    print("  checks running", flush=True)
    staged = git("commit-tree", git("write-tree", cwd=work), "-p", base, "-m", "To check")
    with clean_copy(log.stem, staged) as copy:
        problem = run_checks(copy, log.with_suffix(".checks.log"), config)
    if problem:
        return "failed", problem

    reasons = review_reasons(task, changed, work, base, config)
    if reasons:
        return review(task, reasons, log.stem, work, base, config)
    return "passed", ""


def run_task(task, config):
    """Run one task in its own worktree. Returns True if it was merged."""
    used = sum(r["tries"] for r in load_history() if r["task"] == task["number"])
    allowed = min(config["tries"], config["total_tries"] - used)
    if allowed <= 0:
        raise Stop(f"Task {task['number']} has used all {config['total_tries']} of its tries. "
                   "Replace it with smaller, clearer tasks.")
    if over_budget("worker", config):
        raise Stop(over_budget("worker", config))
    started = time.time()
    base = git("rev-parse", "HEAD")
    name = f"{task['number']}-{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}"
    branch = f"factory/{name}"
    work = copies_folder() / name
    git("worktree", "add", "-q", "-b", branch, str(work), base)

    print(f"Task {task['number']}: {task['title']}", flush=True)
    result, why, tries = "failed", "", 0
    try:
        while result == "failed" and tries < allowed:
            if over_budget("worker", config):
                result, why = "ask", why + "\n" + over_budget("worker", config)
                break
            tries += 1
            result, why = attempt(task, tries, work, base, config, why)
            if result == "failed":
                print("  failed: " + why.splitlines()[0], flush=True)
    except KeyboardInterrupt:
        result, why = "ask", "You stopped it."
    if result == "paused":
        tries -= 1  # an outage is not the task's fault

    if result != "passed":
        git("add", "-A", cwd=work)
    if git("diff", "--cached", "--name-only", cwd=work):
        label = "" if result == "passed" else "Unfinished: "
        git("commit", "-q", "-m", f"{label}Task {task['number']}: {task['title']}", cwd=work)

    if result == "passed":
        if git("rev-parse", "HEAD") != base or git("status", "--porcelain"):
            result = "ask"
            why = "It passed, but the project changed meanwhile, so it was not merged."
        else:
            git("merge", "-q", "--ff-only", branch)

    git("worktree", "remove", "--force", str(work))  # the work is on the branch
    if git("rev-parse", branch) == base or result == "passed":
        git("branch", "-q", "-D", branch)
        branch = None

    state = {"passed": "done", "paused": "paused"}.get(result, "needs you")
    entry = {"task": task["number"], "result": state,
             "tries": tries, "seconds": round(time.time() - started), "branch": branch,
             "why": why, "finished": time.strftime("%Y-%m-%d %H:%M")}
    with open(HISTORY, "a") as out:
        out.write(json.dumps(entry) + "\n")
    if result == "passed":
        print(f"  done and merged in {entry['seconds']}s", flush=True)
        return True
    if result == "paused":
        print(f"  paused, and this try doesn't count. Claude couldn't run:\n{why}\n"
              "  Once that is solved, start the factory again.")
    else:
        print(f"  needs you: {why}")
    if branch:
        print(f"  unfinished work: git diff {base[:8]} {branch}")
    return False


def start():
    """Shared start of every run. Returns (lock, config, tasks); keep the lock."""
    config = load_config()
    (DATA / "logs").mkdir(parents=True, exist_ok=True)
    lock = open(DATA / "lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise Stop("The factory is already running in this project.")
    tasks = load_tasks()
    if git("status", "--porcelain"):
        raise Stop("Commit your changes first. Workers only see committed files.")
    return lock, config, tasks


def final_review():
    """One review of the whole app, after every task is done. Returns True for PASS."""
    lock, config, tasks = start()
    results = latest_results()
    left = [n for n in tasks if results.get(n, {}).get("result") != "done"]
    if left or not tasks:
        raise Stop("Finish every task first. Not done: " + (", ".join(left) or "no tasks yet"))
    head = git("rev-parse", "HEAD")
    past = read_lines(FINAL_REVIEWS)
    if any(entry["commit"] == head for entry in past):
        raise Stop(f"This version was already reviewed: {DATA / 'final-review.md'}")
    today = time.strftime("%Y-%m-%d")
    if sum(entry["day"] == today for entry in past) >= config["final_reviews_per_day"]:
        raise Stop(f"The cap of {config['final_reviews_per_day']} final reviews per day is used.")
    if over_budget("final_review", config):
        raise Stop(over_budget("final_review", config))

    name = f"final-{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}"
    log = DATA / "logs" / f"{name}.log"
    with clean_copy(name, head) as copy:
        print("Checks running", flush=True)
        problem = run_checks(copy, log.with_suffix(".checks.log"), config)
        if problem:
            raise Stop("No review yet. " + problem)
        print(f"Final review running (log: {log})", flush=True)
        prompt = ((ROOT / "factory/final-reviewer.md").read_text() + "\n\n# The tasks\n\n"
                  + "\n\n".join(task["text"] for task in tasks.values()))
        code, said, outage = run_agent("final_review", copy, log, prompt, config)
    if outage:
        raise Stop(f"Claude couldn't run, so this doesn't count. Try again later:\n{said[-1500:]}")
    with open(FINAL_REVIEWS, "a") as out:
        out.write(json.dumps({"day": today, "commit": head}) + "\n")
    if code is None:
        raise Stop(f"The reviewer passed the {config['final_review_minutes']}-minute limit.")
    (DATA / "final-review.md").write_text(f"{said}\n\nReviewed version: {head[:8]}\n")
    print(said)
    if code or verdict(said) is None:
        raise Stop("The reviewer gave no clear PASS or FAIL. Read its answer above.")
    return verdict(said) == "PASS"


def run(only):
    lock, config, tasks = start()
    results = latest_results()

    if only:
        if only not in tasks:
            raise Stop(f"There is no task {only}.")
        if results.get(only, {}).get("result") == "done":
            raise Stop(f"Task {only} is already done. Write a new task for more changes.")
        return run_task(tasks[only], config)

    todo = [n for n in tasks if results.get(n, {}).get("result") != "done"]
    if not todo:
        print("Every task is done. Next: python3 factory/factory.py final-review")
        return True
    for number in todo[:config["tasks_per_run"]]:
        if results.get(number, {}).get("result") == "needs you":
            raise Stop(f"Task {number} needs you. Fix the cause, then: "
                       f"python3 factory/factory.py run {number}")
        if not run_task(tasks[number], config):
            return False  # later tasks may depend on this one
    left = len(todo) - config["tasks_per_run"]
    print(f"Stopped at the limit per run; {left} left." if left > 0
          else "Every task is done. Next: python3 factory/factory.py final-review")
    return True


def status():
    runs = load_history()
    results = latest_results()
    print(f"{'Task':<6}{'State':<11}{'Time':>7}{'Tries':>7}{'Needed you':>12}  Title")
    for number, task in load_tasks().items():
        mine = [r for r in runs if r["task"] == number]
        minutes = sum(r["seconds"] for r in mine) / 60
        state = results.get(number, {}).get("result", "todo")
        needed = sum(r["result"] == "needs you" for r in mine)
        print(f"{number:<6}{state:<11}{minutes:>6.1f}m{sum(r['tries'] for r in mine):>7}"
              f"{needed:>12}  {task['title']}")
    print(f"\nSpent today: ${spent_today():.2f} of ${load_config()['usd_per_day']:.2f} "
          "(at API prices; a Claude plan counts it against your usage limits instead)")
    for number, entry in results.items():
        if entry["result"] != "done":
            print(f"\nTask {number} {entry['result'].replace('paused', 'is paused')}: {entry['why']}")
            if entry["branch"]:
                print(f"Unfinished work is on branch {entry['branch']}")
    return True


def main():
    args = sys.argv[1:]
    try:
        if args == ["status"]:
            ok = status()
        elif args == ["final-review"]:
            ok = final_review()
        elif args[:1] == ["run"] and len(args) <= 2:
            ok = run(args[1] if len(args) == 2 else None)
        else:
            print(__doc__)
            return 2
    except Stop as problem:
        print(problem, file=sys.stderr)
        return 1
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

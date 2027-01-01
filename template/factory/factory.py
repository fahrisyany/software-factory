#!/usr/bin/env python3
"""The factory loop: task -> worker -> checks -> review if risky -> merge, all capped.

  python3 factory/factory.py plan        describe what you want, approve the tasks, and build them
  python3 factory/factory.py answer      answer a worker's question, and let it continue
  python3 factory/factory.py run 001     run one task (stage 1)
  python3 factory/factory.py run         run the next tasks in order (stage 2)
  python3 factory/factory.py ticket FILE      build a Jira ticket on its own branch, and push it
  python3 factory/factory.py final-review     review the whole app once every task is done
  python3 factory/factory.py setup web lean "App name" "What it does"   ready-made files, for planning by hand
  python3 factory/factory.py estimate   what the tasks left will probably cost
  python3 factory/factory.py status      show every task, its time and its tries

Only `ticket` pushes, and only its own branch. Work that doesn't pass is kept on its own git branch.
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
# Shared by every project of this user, for the monthly cap
MONTHLY = Path.home() / ".cache/software-factory/spending.jsonl"
PROTECTED = ("factory/", "tasks/")  # workers may not change their own rules
TEST_FILE = re.compile(r"(^|/)(tests?|e2e|__tests__)/|\.(test|spec)\.|(^|/)test_", re.I)
# Added lines in a test file that may switch tests off
SKIPS = re.compile(r"\.(only|skip|todo|fixme|failing)\b|\b(only|skip|todo)\s*:"
                   r"|\b(xit|xtest|xdescribe|fit|fdescribe)\s*\("
                   r"|@(pytest\.mark|unittest)\.\w|@skip|pytest\.skip|skipTest|\.Skip\w*\(", re.I)
# Well-known kinds of keys. These are always refused.
SECRET = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----|\b(AKIA|ASIA)[0-9A-Z]{16}\b"
                    r"|\bsk-[\w-]{32,}|\b[rs]k_live_\w{16,}|\bgh[pousr]_\w{36,}|\bgithub_pat_\w{22,}"
                    r"|\bglpat-[\w-]{20,}|\bxox[abprs]-[\w-]{10,}|\bAIza[\w-]{35}|\bnpm_\w{36}\b")
# Looks like a password written in the code. A reviewer decides.
MAYBE_SECRET = re.compile(r"(passw(or)?d|secret|api_?key|access_?token|private_?key)\w*[\"']?"
                          r"\s*[:=]\s*[\"'`][^\"'`\s]{12,}[\"'`]", re.I)
ENV_FILE = re.compile(r"(^|/)\.env(?!\.(example|sample|template|test)$)(\.[^/]+)?$", re.I)
# Made by tools, and long. Reviewers don't get these.
LOCK_FILES = ("package-lock.json", "yarn.lock", "pnpm-lock.yaml", "Cargo.lock", "uv.lock", "poetry.lock")
MAX_DIFF = 200_000  # characters; a bigger change is too big to review well
# The highest value config.json may set. Without one of these, the factory won't start.
CEILINGS = {"worker_minutes": 30, "reviewer_minutes": 15, "check_minutes": 15,
            "tries": 3, "total_tries": 6, "tasks_per_run": 10,
            "worker_usd": 5, "reviewer_usd": 2, "usd_per_day": 30,
            "final_review_minutes": 20, "final_review_usd": 5, "final_reviews_per_day": 3,
            "planner_minutes": 15, "planner_usd": 3, "planner_calls": 10}


class Stop(Exception):
    """The factory can't continue and needs the user."""


def git(*args, cwd=ROOT):
    done = subprocess.run(["git", *args], cwd=cwd, text=True, errors="replace", capture_output=True)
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
    level = config.get("budget")
    if level not in config.get("budgets", {}):
        raise Stop("config.json: budget must be one of: " + ", ".join(config.get("budgets", {})))
    # A setting next to "budget" wins over the same setting inside the chosen budget.
    config = {**config["budgets"][level], **config}
    for name, highest in CEILINGS.items():
        value = config.get(name)
        if type(value) not in (int, float) or not 0 < value <= highest:
            raise Stop(f"config.json: {name} must be above 0 and at most {highest}.")
    month = config.get("usd_per_month")
    if month is not None and (type(month) not in (int, float) or not 0 < month <= 1000):
        raise Stop("config.json: usd_per_month must be above 0 and at most 1000.")
    for name in ("tries", "total_tries", "tasks_per_run", "final_reviews_per_day",
                 "planner_calls"):
        if type(config[name]) is not int:
            raise Stop(f"config.json: {name} must be a whole number.")
    for name in ("worker", "reviewer", "planner"):
        if "{usd}" not in config.get(name, []):
            raise Stop(f"config.json: {name} needs a spending cap: --max-budget-usd {{usd}}")
        if "{model}" not in config[name]:
            raise Stop(f"config.json: {name} needs --model {{model}}, so the budget can set it.")
        if not shutil.which(config[name][0]):
            raise Stop(f"config.json: {name} uses '{config[name][0]}', which isn't installed.")
    if config.get("review") not in ("risky", "always"):
        raise Stop('config.json: review must be "risky" or "always".')
    if type(config.get("security_review")) is not bool:
        raise Stop("config.json: security_review must be true or false.")
    for name in ("worker_model", "risky_worker_model", "retry_model", "reviewer_model",
                 "final_model", "planner_model", "guess_task_usd", "guess_final_usd"):
        if not config.get(name):
            raise Stop(f"config.json: {name} is missing.")
    if needed("worker", config) > config["usd_per_day"]:
        raise Stop(f"config.json: usd_per_day must be at least ${needed('worker', config):.2f}, "
                   "enough for one worker, its review and the final review.")
    return config


def record_spending(usd):
    with open(SPENDING, "a") as out:
        out.write(json.dumps({"day": time.strftime("%Y-%m-%d"), "usd": usd}) + "\n")
    MONTHLY.parent.mkdir(parents=True, exist_ok=True)
    with open(MONTHLY, "a") as out:
        out.write(json.dumps({"month": this_month(), "usd": usd}) + "\n")


def this_month():
    return time.strftime("%Y-%m", time.gmtime())  # Copilot resets at 00:00 UTC on the 1st


def spent_this_month():
    return sum(e["usd"] for e in read_lines(MONTHLY) if e["month"] == this_month())


def spent_ever():
    return sum(entry["usd"] for entry in read_lines(SPENDING))


def spent_today():
    return sum(e["usd"] for e in read_lines(SPENDING) if e["day"] == time.strftime("%Y-%m-%d"))


def final_reserve(config):
    """What the final review may cost. It's kept aside, so the app never ends up unreviewed."""
    return config["final_review_usd"] * (2 if config["security_review"] else 1)


def needed(kind, config):
    """What must be left today before this kind of agent may start."""
    if kind == "final_review":
        return final_reserve(config)
    review_after = config["reviewer_usd"] if kind == "worker" else 0
    return config[f"{kind}_usd"] + review_after + final_reserve(config)


def over_budget(kind, config):
    """Why the next agent can't start, or an empty string."""
    month = config.get("usd_per_month")
    if month and spent_this_month() + needed(kind, config) > month:
        return (f"This month's spending cap is too close: ${spent_this_month():.2f} of ${month:.2f} "
                f"used in all projects, and the next {kind.replace('_', ' ')} needs "
                f"${needed(kind, config):.2f} free.")
    if spent_today() + needed(kind, config) <= config["usd_per_day"]:
        return ""
    return (f"Today's spending cap is too close: ${spent_today():.2f} of "
            f"${config['usd_per_day']:.2f} used, and the next {kind.replace('_', ' ')} needs "
            f"${needed(kind, config):.2f} free, including what is kept for the final review. "
            "Continue tomorrow, or change the budget in factory/config.json.")


def estimate(config, count):
    """What the next tasks will probably cost, as text."""
    past = [entry for entry in load_history() if "usd" in entry]
    done = sum(entry["result"] == "done" for entry in past)
    each, source = config["guess_task_usd"], "a first guess"
    if done:
        each = sum(entry["usd"] for entry in past) / done
        source = f"based on {done} finished here"
    final = config["guess_final_usd"]
    total = count * each + final
    left = config["usd_per_day"] - spent_today()
    text = (f"Estimate, {config['budget']} budget: {count} x ${each:.2f} per task ({source}) "
            f"+ ${final:.2f} final review = about ${total:.2f}. Left today: ${left:.2f}.")
    if total > left:
        text += "\nThat probably won't fit today. The factory stops in time; continue tomorrow."
    return text


def find_secrets(folder, names):
    """Files that hold a password or key. Never shows the secret itself."""
    found = []
    for name in names:
        path = folder / name
        if ENV_FILE.search(name):
            found.append(f"{name} (settings files with real values don't belong in git)")
        elif path.is_file() and not path.is_symlink() and path.stat().st_size < 2_000_000:
            for number, line in enumerate(path.read_text(errors="replace").splitlines(), 1):
                if SECRET.search(line):
                    found.append(f"{name} line {number}")
    return found


def latest_results():
    return {entry["task"]: entry for entry in load_history()}


def project_env(cwd):
    """The environment for workers and checks, with the Node version in .nvmrc if there is one."""
    env = dict(os.environ)
    if (Path(cwd) / ".nvmrc").exists():
        found = subprocess.run(["bash", "-c", 'source "$1" && printf %s "$PATH"', "-",
                                str(ROOT / "factory/use-node.sh")],
                               cwd=cwd, text=True, capture_output=True)
        if found.returncode:
            raise Stop(found.stderr.strip())
        env["PATH"] = found.stdout
    return env


def run_limited(argv, cwd, minutes, log, stdin=""):
    """Run a command, write its output to log, and stop it and its children on time.

    Returns the exit code, or None if it ran out of time.
    """
    with open(log, "w") as out:
        process = subprocess.Popen(argv, cwd=cwd, env=project_env(cwd), text=True, stdin=subprocess.PIPE,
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


def run_agent(kind, work, log, prompt, config, model):
    """Run a worker, reviewer or planner under its caps. Returns (exit code, what it said, outage).

    An outage is Claude failing to run, such as a usage limit or a lost connection.
    Reaching a cap is not an outage.
    """
    cap = config[f"{kind}_usd"]
    record_spending(cap)  # count the whole cap first, in case this is interrupted
    values = {"{usd}": str(cap), "{model}": model}
    command = config[kind if kind in ("worker", "planner") else "reviewer"]
    # {factory} is this project's own folder, never a worker's copy of it
    argv = [values.get(part, part.replace("{factory}", str(ROOT / "factory"))) for part in command]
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
            if data.get("structured_output") is not None:
                data["result"] = json.dumps(data["structured_output"], ensure_ascii=False)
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


def quoted(question):
    """A question the way it's written in a task file, so it can't be read as part of the task."""
    return "\n".join(("> " + line).rstrip() for line in question.splitlines())


def is_answered(task, entry):
    """Whether this result was a question, and its answer is in the task file now."""
    return bool(entry and entry.get("question") and quoted(entry["question"]) in task["text"])


def question_waiting():
    """The number of the first task that waits for an answer, or None."""
    results = latest_results()
    return next((n for n in load_tasks() if results.get(n, {}).get("question")), None)


def asks_for_review(task):
    return bool(re.search(r"^Review: *yes\b", task["text"], re.M | re.I))


def review_reasons(task, changed, work, base, config):
    """Why this change needs a review. An empty list means it doesn't."""
    reasons = []
    if config["review"] == "always":
        reasons.append("every task is reviewed")
    if asks_for_review(task):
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
        path = work / name
        if path.is_file() and MAYBE_SECRET.search(path.read_text(errors="replace")):
            reasons.append(f"{name} may hold a password or key")
    return reasons


def review(task, reasons, name, work, base, config):
    """One review of a change that passed its checks. Anything but a clear PASS blocks it."""
    diff = git("diff", "--cached", "--no-renames", base, "--", ".",
               *(f":(exclude,glob)**/{name}" for name in LOCK_FILES), cwd=work)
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
                                   prompt, config, config["reviewer_model"])
    if outage:
        return "paused", said[-1500:]
    if code is None:
        return "ask", f"The reviewer passed the {config['reviewer_minutes']}-minute limit."
    if code or verdict(said) is None:
        return "ask", f"The reviewer gave no clear PASS or FAIL (exit {code}):\n{said[-1500:]}"
    if verdict(said) == "FAIL":
        return "failed", "The reviewer refused it:\n" + said
    return "passed", ""


def attempt(task, number, work, base, config, feedback, model, note=""):
    """One try. Returns (result, explanation): passed, failed (may retry),
    ask (needs the user), question or paused (an outage, which doesn't count)."""
    log = DATA / "logs" / f"{work.name}-try{number}.log"
    prompt = (ROOT / "factory/worker.md").read_text() + "\n\n# Your task\n\n" + task["text"] + note
    if feedback:
        prompt += ("\n\n# Your last try failed\n\nYour earlier changes are still in this "
                   "folder. Fix the cause:\n\n" + feedback)
    print(f"  try {number}: {model} worker running (log: {log})", flush=True)
    code, said, outage = run_agent("worker", work, log, prompt, config, model)
    if outage:
        return "paused", said[-1500:]

    question = work / "QUESTION.md"
    if question.exists():
        text = question.read_text().strip()
        question.unlink()
        return "question", text or "The worker stopped to ask something, but didn't write what."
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
        secrets = find_secrets(copy, changed)
        problem = "" if secrets else run_checks(copy, log.with_suffix(".checks.log"), config)
    if secrets:
        return "failed", ("Remove these passwords or keys. In tests, use a fake value that doesn't "
                          "look like a real key: " + ", ".join(secrets))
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
    last = latest_results().get(task["number"])
    earlier = last["branch"] if is_answered(task, last) else None
    started, spent_before = time.time(), spent_ever()
    base = git("rev-parse", "HEAD")
    name = f"{task['number']}-{time.strftime('%Y%m%d-%H%M%S')}-{os.urandom(3).hex()}"
    branch = f"factory/{name}"
    work = copies_folder() / name
    git("worktree", "add", "-q", "-b", branch, str(work), base)

    print(f"Task {task['number']}: {task['title']}", flush=True)
    result, why, tries, note = "failed", "", 0, ""
    if earlier:
        try:
            git("cherry-pick", "--no-commit", earlier, cwd=work)
            note = ("\n\n# Continue your earlier work\n\nYour changes from before you asked are in this "
                    "folder. The user's answer is at the end of the task.")
        except Stop:  # the project changed too much since then
            git("reset", "-q", "--hard", base, cwd=work)
            earlier = None
    try:
        while result == "failed" and tries < allowed:
            if over_budget("worker", config):
                result, why = "ask", why + "\n" + over_budget("worker", config)
                break
            tries += 1
            model = config["worker_model"]
            if asks_for_review(task):
                model = config["risky_worker_model"]
            if used + tries > 1:
                model = config["retry_model"]
            result, why = attempt(task, tries, work, base, config, why, model, note)
            if result == "failed":
                print("  failed: " + why.splitlines()[0], flush=True)
    except KeyboardInterrupt:
        result, why = "ask", "You stopped it."
    if result == "paused":
        tries -= 1  # an outage is not the task's fault
    question = why if result == "question" else None
    if question:
        tries -= 1  # asking is better than guessing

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
    if earlier and (branch or result == "passed"):
        git("branch", "-q", "-D", earlier)  # its work is included in the new one

    state = {"passed": "done", "paused": "paused"}.get(result, "needs you")
    entry = {"task": task["number"], "result": state,
             "tries": tries, "seconds": round(time.time() - started),
             "usd": round(spent_ever() - spent_before, 4), "budget": config["budget"],
             "branch": branch,
             "why": why, "question": question, "finished": time.strftime("%Y-%m-%d %H:%M")}
    with open(HISTORY, "a") as out:
        out.write(json.dumps(entry) + "\n")
    if result == "passed":
        print(f"  done and merged in {entry['seconds']}s", flush=True)
        return True
    if result == "paused":
        print(f"  paused, and this try doesn't count. Claude couldn't run:\n{why}\n"
              "  Once that is solved, start the factory again.")
    elif question:
        print(f"  needs you: the worker has a question.\n\n{question}\n\n"
              "  Answer it with: python3 factory/factory.py answer")
    else:
        print(f"  needs you: {why}")
    if branch and not question:
        print(f"  unfinished work: git diff {base[:8]} {branch}")
    return False


def take_lock():
    """Make sure only one factory runs in this project. Keep the result, or close it to release."""
    (DATA / "logs").mkdir(parents=True, exist_ok=True)
    lock = open(DATA / "lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise Stop("The factory is already running in this project.")
    return lock


def tasks_left():
    results = latest_results()
    return [n for n in load_tasks() if results.get(n, {}).get("result") != "done"]


def start():
    """Shared start of every run. Returns (lock, config, tasks); keep the lock."""
    config = load_config()
    lock = take_lock()
    tasks = load_tasks()
    if git("status", "--porcelain"):
        raise Stop("Commit your changes first. Workers only see committed files.")
    return lock, config, tasks


def final_review():
    """One review of the whole app, after every task is done. Returns True for PASS."""
    lock, config, tasks = start()
    left = tasks_left()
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
    parts = [("Final review", "final-reviewer.md")]
    if config["security_review"]:
        parts.append(("Security review", "security-reviewer.md"))
    answers, unclear = [], []
    with clean_copy(name, head) as copy:
        print("Checks running", flush=True)
        problem = run_checks(copy, log.with_suffix(".checks.log"), config)
        secrets = find_secrets(copy, git("ls-files", "-z", cwd=copy).split("\0"))
        if secrets:
            problem = "Passwords or keys found: " + ", ".join(secrets)
        if problem:
            raise Stop("No review yet. " + problem)
        for title, instructions in parts:
            part_log = log.with_name(f"{name}-{title.split()[0].lower()}.log")
            print(f"{title} running (log: {part_log})", flush=True)
            prompt = ((ROOT / "factory" / instructions).read_text() + "\n\n# The tasks\n\n"
                      + "\n\n".join(task["text"] for task in tasks.values()))
            code, said, outage = run_agent("final_review", copy, part_log, prompt, config,
                                           config["final_model"])
            if outage:
                raise Stop("Claude couldn't run, so this doesn't count. Try again later:\n"
                           + said[-1500:])
            if code is None:
                said = f"Passed the {config['final_review_minutes']}-minute limit."
            if code != 0 or verdict(said) is None:
                unclear.append(title)
            answers.append((title, said))
    with open(FINAL_REVIEWS, "a") as out:
        out.write(json.dumps({"day": today, "commit": head}) + "\n")
    report = "\n\n".join(f"# {title}\n\n{said}" for title, said in answers)
    (DATA / "final-review.md").write_text(f"{report}\n\nReviewed version: {head[:8]}\n")
    print(report)
    if unclear:
        raise Stop("No clear PASS or FAIL from: " + ", ".join(unclear))
    return all(verdict(said) == "PASS" for _, said in answers)


def run(only):
    lock, config, tasks = start()
    results = latest_results()

    if only:
        if only not in tasks:
            raise Stop(f"There is no task {only}.")
        if results.get(only, {}).get("result") == "done":
            raise Stop(f"Task {only} is already done. Write a new task for more changes.")
        print(estimate(config, 1), flush=True)
        return run_task(tasks[only], config)

    todo = tasks_left()
    if not todo:
        print("Every task is done. Next: python3 factory/factory.py final-review")
        return True
    print(estimate(config, len(todo)), flush=True)
    for number in todo[:config["tasks_per_run"]]:
        waiting = results.get(number, {})
        if waiting.get("question") and not is_answered(tasks[number], waiting):
            raise Stop(f"Task {number} has a question. Answer it with: python3 factory/factory.py answer")
        if waiting.get("result") == "needs you" and not waiting.get("question"):
            raise Stop(f"Task {number} needs you. Fix the cause, then: "
                       f"python3 factory/factory.py run {number}")
        if not run_task(tasks[number], config):
            return False  # later tasks may depend on this one
    left = len(todo) - config["tasks_per_run"]
    print(f"Stopped at the limit per run; {left} left." if left > 0
          else "Every task is done. Next: python3 factory/factory.py final-review")
    return True


def ticket_task(text):
    """A pasted Jira ticket as a task: a title, and its acceptance criteria as "Done when"."""
    text = text.strip() + "\n"
    if not text.startswith("# "):
        text = "# " + text
    text, found = re.subn(r"^(?:#+ *|h\d\. *)?\*?(?:acceptance criteria|done when)\*? *:? *\*? *$",
                          "## Done when", text, count=1, flags=re.M | re.I)
    if found:
        head, criteria = text.split("## Done when", 1)
        criteria = re.sub(r"^ *(?:[*•]|\d+[.)]|#(?!#)) +", "- ", criteria, flags=re.M)
        text = head + "## Done when" + re.sub(r"\A\n{2,}", "\n", criteria)
    if not re.search(r"^## Done when\s*\n(?:(?!## ).*\n)*?- \S", text, re.M):
        raise Stop('The ticket needs an "Acceptance criteria" heading with a list under it.')
    return text


def next_number():
    """A task number no ticket branch or earlier run has used, as history is shared by branches."""
    names = [path.name for path in (ROOT / "tasks").glob("*.md")]
    for branch in git("for-each-ref", "--format=%(refname)", "refs/heads/ticket").splitlines():
        names += [Path(name).name for name in git("ls-tree", "--name-only", branch, "tasks/").splitlines()]
    used = [int(name[:3]) for name in names + list(latest_results()) if name[:3].isdigit()]
    return f"{max(used, default=0) + 1:03}"


def ticket(file):
    """Build one ticket on the branch ticket/<file name>, then push that branch for a pull request."""
    source = Path(file).expanduser()
    if not source.is_file():
        raise Stop(f"There is no file {file}.")
    text = ticket_task(source.read_text())
    slug = re.sub(r"[^a-z0-9]+", "-", source.stem.lower()).strip("-")[:40] or "ticket"
    branch = f"ticket/{slug}"
    lock = start()[0]
    current = git("branch", "--show-current")
    if current != branch:
        if git("branch", "--list", branch):
            git("checkout", "-q", branch)
        elif not current or current.startswith("ticket/"):
            raise Stop("Switch to your main branch first, so the new ticket starts from it.")
        else:
            git("checkout", "-q", "-b", branch)
            git("config", f"branch.{branch}.factorybase", current)

    path = next((ROOT / "tasks").glob(f"[0-9][0-9][0-9]-{slug}.md"), None)
    number = path.name[:3] if path else next_number()
    path = path or ROOT / f"tasks/{number}-{slug}.md"
    done = latest_results().get(number, {}).get("result") == "done"
    if not done:
        old = path.read_text() if path.exists() else ""
        answers = old[old.find("\n## Answer from the user"):] if "\n## Answer from the user" in old else ""
        path.write_text(text + answers)
        if git("status", "--porcelain"):
            git("add", "--", "tasks")
            git("commit", "-q", "-m", f"Ticket {source.stem}")
    lock.close()
    if not done and not run(number):
        print(f"\nYou're still on {branch}. After fixing the ticket file, run the same command again.")
        return False

    git("push", "-q", "-u", "origin", branch)
    base = git("config", "--default", "", f"branch.{branch}.factorybase")
    if base:
        git("checkout", "-q", base)
    print(f"\nPushed {branch}. Open a pull request for it.")
    return True


def show_estimate():
    print(estimate(load_config(), len(tasks_left())))
    return True


def status():
    config = load_config()
    runs = load_history()
    results = latest_results()
    print(f"{'Task':<6}{'State':<11}{'Time':>7}{'Tries':>7}{'Cost':>8}{'Needed you':>12}  Title")
    for number, task in load_tasks().items():
        mine = [r for r in runs if r["task"] == number]
        minutes = sum(r["seconds"] for r in mine) / 60
        state = results.get(number, {}).get("result", "todo")
        needed = sum(r["result"] == "needs you" for r in mine)
        print(f"{number:<6}{state:<11}{minutes:>6.1f}m{sum(r['tries'] for r in mine):>7}"
              f"{'$' + format(sum(r.get('usd', 0) for r in mine), '.2f'):>8}"
              f"{needed:>12}  {task['title']}")
    print(f"\nSpent today: ${spent_today():.2f} of ${config['usd_per_day']:.2f}, {config['budget']} budget "
          "(at API prices; a Claude plan counts it against your usage limits instead)")
    if config.get("usd_per_month"):
        print(f"This month, all projects: ${spent_this_month():.2f} of ${config['usd_per_month']:.2f}, "
              f"which is {spent_this_month() * 100:.0f} AI credits on Copilot")
    for number, entry in results.items():
        if entry["result"] != "done":
            print(f"\nTask {number} {entry['result'].replace('paused', 'is paused')}: {entry['why']}")
            if entry.get("question"):
                print("Answer it with: python3 factory/factory.py answer")
            if entry["branch"]:
                print(f"Unfinished work is on branch {entry['branch']}")
    return True


def main():
    args = sys.argv[1:]
    try:
        if args == ["status"]:
            ok = status()
        elif args == ["plan"]:
            import plan
            ok = plan.guided()
        elif args[:1] == ["answer"] and len(args) <= 2:
            import plan
            ok = plan.answer_and_build(*args[1:])
        elif args[:1] == ["setup"] and len(args) == 5:
            import plan
            ok = plan.setup(*args[1:])
        elif args == ["estimate"]:
            ok = show_estimate()
        elif args[:1] == ["ticket"] and len(args) == 2:
            ok = ticket(args[1])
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
    except KeyboardInterrupt:
        print("\nStopped.", file=sys.stderr)
        return 130
    return 0 if ok else 1


if __name__ == "__main__":
    sys.modules["factory"] = sys.modules["__main__"]  # plan.py uses this same module
    sys.exit(main())

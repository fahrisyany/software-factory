"""The guided setup: from an idea to approved tasks, and on to building them.

  python3 factory/factory.py plan

In a new project it also chooses the stack, the checks and the budget. Later, it plans what to add.
Nothing is committed or built until the user approves the plan.
"""
import json
import os
import re
import shutil
import subprocess
import time

import factory
from factory import DATA, ROOT, Stop

DRAFT = DATA / "plan.json"
KINDS = {"1": "web", "2": "cli", "3": "other"}
BUDGETS = {"1": "lean", "2": "standard", "3": "strict"}
# Programs that would let a worker skip the factory's rules
NOT_FOR_WORKERS = {"bash", "sh", "zsh", "sudo", "su", "env", "xargs", "eval", "exec", "rm", "git",
                   "gh", "curl", "wget", "ssh", "scp", "claude", "osascript"}


def ask(question):
    try:
        return input(question + "\n> ").strip()
    except EOFError:
        raise Stop("\nStopped. Continue with: python3 factory/factory.py plan")


def choose(question, allowed):
    while True:
        answer = ask(question).lower()
        if answer in allowed:
            return answer
        print("Type one of: " + ", ".join(allowed))


def ask_text(question):
    while True:
        answer = ask(question)
        if answer:
            return answer


def pick_node():
    """The Node version to use: an even one, 22.13 or newer. Odd ones are short-lived."""
    try:
        current = subprocess.run(["node", "-v"], text=True, capture_output=True).stdout.strip()
    except FileNotFoundError:
        current = ""
    nvm = factory.Path.home() / ".nvm/versions/node"
    installed = [path.name for path in nvm.iterdir()] if nvm.is_dir() else []

    def usable(name):
        match = re.fullmatch(r"v(\d+)\.(\d+)\.\d+", name)
        version = (int(match[1]), int(match[2])) if match else (0, 0)
        return version[0] if version >= (22, 13) and version[0] % 2 == 0 else 0

    major = usable(current) or max(map(usable, installed), default=0)
    if not major:
        raise Stop(f"This kind of app needs Node 22.13 or newer, in an even version such as 22 or 24 "
                   f"(found: {current or 'none'}).\nInstall it from https://nodejs.org, then run: "
                   "python3 factory/factory.py plan")
    return str(major)


def text_list():
    return {"type": "array", "items": {"type": "string"}}


def thing(**properties):
    return {"type": "object", "properties": properties, "required": list(properties),
            "additionalProperties": False}


def schema(new, kind):
    text = {"type": "string"}
    parts = {
        "questions": {"type": "array", "items": thing(question=text, options=text_list())},
        "tasks": {"type": "array", "items": thing(
            title=text, description=text, done_when=text_list(), not_included=text,
            review={"type": "boolean"})},
        "assumptions": text_list(), "left_out": text_list(),
    }
    if new:
        parts.update(name=text, product=text)
    if new and kind == "other":
        parts["tools"] = thing(stack=text, commands=text, check_script=text, try_script=text,
                               worker_programs=text_list(), git_ignore=text_list())
    return thing(**parts)


OTHER = """Nothing is set up yet, so the first task sets up the project, with the smallest working version
of every check. Also fill in `tools`:
- `stack`: languages, frameworks and versions. Prefer common, well-supported ones.
- `commands`: how to start, test and build, as a Markdown list.
- `check_script`: a bash script, run from the project folder after every task in a clean copy. It must
  start with `set -euo pipefail`, install what it needs, and run the type or syntax check, linter,
  tests and build, plus a check for known security problems in packages where the tools have one.
  Keep linters out of the `factory/` folder. It decides what gets merged, so every step must really fail when something is wrong.
- `try_script`: a bash script, run from the project folder, that starts the app for the user.
- `worker_programs`: names of the few programs a worker must run, such as `cargo` or `python3`. No
  shells, git, downloads or sudo.
- `git_ignore`: what these tools create that doesn't belong in git."""


def build_prompt(draft, new, config, existing, may_ask):
    """Everything the planner needs to know, as one text."""
    parts = [(ROOT / "factory/planner.md").read_text()]
    if new and draft["kind"] == "other":
        parts.append("# This project\n\n" + OTHER)
    elif new:
        preset = ROOT / "factory/presets" / draft["kind"]
        parts.append("# This project\n\nThe folder holds only the factory, so there is no app to read. "
                     "The stack and the rules below are fixed.\n\n" + (preset / "agents.md").read_text()
                     + "\n\nTask 001 is fixed too. Plan only what comes after it:\n\n"
                     + (preset / "task-001.md").read_text())
    else:
        parts.append("# This project\n\nThe app exists. Read `AGENTS.md` and the code that matters. "
                     "Plan only new tasks. These exist already:\n\n" + existing)
    parts.append(f"# Budget\n\n{config['budget']}: up to ${config['usd_per_day']} a day. A task costs "
                 f"about ${config['guess_task_usd']}.")
    parts.append("# The user's idea\n\n" + draft["idea"])
    if draft["answers"]:
        parts.append("# The user's answers\n\n" + "\n".join(draft["answers"]))
    if draft["plan"]:
        parts.append("# Your last plan\n\n" + json.dumps(draft["plan"], ensure_ascii=False))
    if draft["change"]:
        parts.append("# Change this in your last plan, and keep the rest\n\n" + draft["change"])
    parts.append("You may ask questions." if may_ask else "Don't ask questions now. Return the plan.")
    return "\n\n".join(parts)


def one_line(text):
    return " ".join(text.split())


def problem_with(plan, new, kind):
    """What makes this plan unusable, or an empty string."""
    if not 1 <= len(plan["tasks"]) <= 8:
        return "Plan between 1 and 8 tasks."
    for task in plan["tasks"]:
        if not one_line(task["title"]) or not any(one_line(item) for item in task["done_when"]):
            return "Every task needs a title and a done_when list."
        if re.search(r"^#", task["description"] + "\n" + task["not_included"], re.M):
            return "Don't use headings inside a task."
    if new and not one_line(plan["name"]):
        return "The app needs a name."
    if new and kind == "other":
        tools = plan["tools"]
        if "set -euo pipefail" not in tools["check_script"]:
            return "check_script must use: set -euo pipefail"
        for name in ("check_script", "try_script"):
            done = subprocess.run(["bash", "-n"], input=tools[name], text=True, capture_output=True)
            if done.returncode:
                return f"{name} is not valid bash: {done.stderr.strip()}"
        for program in tools["worker_programs"]:
            if not re.fullmatch(r"[A-Za-z0-9._+-]+", program) or program in NOT_FOR_WORKERS:
                return f"worker_programs may not contain {program}."
    return ""


def call_planner(draft, new, existing):
    """Run the planner until it returns a usable plan or questions, within its caps."""
    config = factory.load_config()
    if factory.over_budget("planner", config):
        raise Stop(factory.over_budget("planner", config))
    if draft["calls"] >= config["planner_calls"]:
        raise Stop(f"The planner has used all {config['planner_calls']} of its calls for this plan. "
                   "Edit the tasks yourself, or start a new plan.")
    draft["calls"] += 1
    may_ask = not draft["asked"] and not draft["plan"]
    config["planner"] = [json.dumps(schema(new, draft["kind"])) if part == "{schema}" else part
                         for part in config["planner"]]
    print("\nPlanning. This usually takes less than a minute...", flush=True)
    lock = factory.take_lock()
    try:
        log = DATA / "logs" / f"plan-{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}-{draft['calls']}.log"
        prompt = build_prompt(draft, new, config, existing, may_ask)
        code, said, _ = factory.run_agent("planner", ROOT, log, prompt, config, config["planner_model"])
    finally:
        lock.close()
    if code is None:
        raise Stop(f"The planner passed the {config['planner_minutes']}-minute limit. Try a smaller idea.")
    if code:
        raise Stop(f"The planner couldn't finish:\n{said[-1500:]}\n\n"
                   "Your answers are saved. Continue with: python3 factory/factory.py plan")
    try:
        answer = json.loads(said)
        questions = answer["questions"][:3] if may_ask else []
        problem = "" if questions else problem_with(answer, new, draft["kind"])
    except (ValueError, KeyError, TypeError):
        raise Stop(f"The planner's answer couldn't be read. Its log: {log}")
    if questions:
        return questions, None
    if problem:
        draft["plan"], draft["change"] = answer, problem
        print("  improving the plan: " + problem)
        return call_planner(draft, new, existing)
    return [], answer


def task_text(task):
    text = f"# {one_line(task['title'])}\n\n{task['description'].strip()}\n\n## Done when\n"
    text += "".join(f"- {one_line(item)}\n" for item in task["done_when"] if one_line(item))
    if task["review"]:
        text += "\nReview: yes\n"
    if task["not_included"].strip():
        text += f"\n## Not included\n{task['not_included'].strip()}\n"
    return text


def task_files(draft, new, first_number):
    """Every task of the plan as (file name, text), starting with the preset's setup task."""
    texts = [task_text(task) for task in draft["plan"]["tasks"]]
    if new and draft["kind"] != "other":
        setup = (ROOT / "factory/presets" / draft["kind"] / "task-001.md").read_text()
        texts.insert(0, setup.replace("{name}", one_line(draft["plan"]["name"])))
    files = []
    for number, text in enumerate(texts, first_number):
        title = text.splitlines()[0][2:]
        slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:40].strip("-") or "task"
        files.append((f"{number:03}-{slug}.md", text))
    return files


def show(draft, files, config, new):
    plan = draft["plan"]
    print()
    if new:
        print(f"{one_line(plan['name'])}: {one_line(plan['product'])}\n")
    for name, text in files:
        reviewed = "  (reviewed)" if re.search(r"^Review: yes$", text, re.M) else ""
        print(f"  {name[:3]}  {text.splitlines()[0][2:]}{reviewed}")
    for title, items in (("I assumed", plan["assumptions"]), ("Left out for now", plan["left_out"])):
        if items:
            print(f"\n{title}:")
            for item in items:
                print(f"  - {one_line(item)}")
    if new and draft["kind"] == "other":
        tools = plan["tools"]
        print(f"\nStack: {one_line(tools['stack'])}")
        print(f"Workers may run: {', '.join(tools['worker_programs']) or 'only the checks'}")
        print("\nChecks that decide what gets merged. Look at these before you approve:\n")
        print("    " + tools["check_script"].strip().replace("\n", "\n    "))
    print("\n" + factory.estimate(config, len(files)))


def use_preset(kind, node, name, product):
    """Put the ready-made stack, checks and rules of a web or command-line app in place."""
    preset = ROOT / "factory/presets" / kind
    (ROOT / "AGENTS.md").write_text(
        f"# {one_line(name)}\n\n## Product\n{product.strip()}\n\n"
        + (preset / "agents.md").read_text().replace("{node}", node))
    (ROOT / ".nvmrc").write_text(node + "\n")
    for script in ("check.sh", "try.sh"):
        shutil.copy(preset / script, ROOT / "factory" / script)


def setup(kind, budget, name, product):
    """For an agent that plans in a conversation: everything ready-made, without any questions."""
    if kind not in ("web", "cli") or budget not in BUDGETS.values() or not one_line(name) or not one_line(product):
        raise Stop('Usage: python3 factory/factory.py setup <web|cli> <lean|standard|strict> "App name" '
                   '"Who it is for and what it does"')
    if factory.load_tasks():
        raise Stop("This project already has tasks.")
    use_preset(kind, pick_node(), name, product)
    set_budget(budget)
    first = (ROOT / "factory/presets" / kind / "task-001.md").read_text()
    (ROOT / "tasks/001-set-up-the-project.md").write_text(first.replace("{name}", one_line(name)))
    print("Ready: AGENTS.md, factory/check.sh, factory/try.sh, .nvmrc, the budget, and task 001.\n"
          "Next: write the tasks from 002. Nothing is committed yet.")
    return True


def write_files(draft, new, files):
    """Write the approved plan into the project and commit it."""
    plan, home = draft["plan"], ROOT / "factory"
    if new:
        if draft["kind"] == "other":
            head = f"# {one_line(plan['name'])}\n\n## Product\n{plan['product'].strip()}\n\n"
            tools = plan["tools"]
            rules = (ROOT / "AGENTS.md").read_text().split("## Rules\n")[1]
            head += f"## Stack\n{tools['stack'].strip()}\n\n## Commands\n{tools['commands'].strip()}\n\n## Rules\n{rules}"
            (ROOT / "AGENTS.md").write_text(head)
            for name in ("check", "try"):
                script = tools[f"{name}_script"].strip() + "\n"
                if not script.startswith("#!"):
                    script = "#!/usr/bin/env bash\n" + script
                (home / f"{name}.sh").write_text(script)
            config = (home / "config.json").read_text()
            for rule in ("Bash({} *)", "--allow-tool=shell({}:*)"):  # Claude Code, Copilot CLI
                allowed = "".join(json.dumps(rule.format(name)) + ", " for name in tools["worker_programs"])
                config = config.replace(json.dumps(rule.format("npm")) + ", ", allowed)
            (home / "config.json").write_text(config)
            with open(ROOT / ".gitignore", "a") as out:
                out.writelines(one_line(line) + "\n" for line in tools["git_ignore"] if one_line(line))
        else:
            use_preset(draft["kind"], draft["node"], plan["name"], plan["product"])
    for name, text in files:
        (ROOT / "tasks" / name).write_text(text)
    factory.load_tasks()
    factory.git("add", "-A")
    factory.git("commit", "-q", "-m", "Plan: " + (one_line(plan["name"]) if new else one_line(draft["idea"])[:60]))
    DRAFT.unlink(missing_ok=True)


def set_budget(level):
    path = ROOT / "factory/config.json"
    path.write_text(re.sub(r'"budget": *"\w*"', f'"budget": "{level}"', path.read_text(), count=1))


def start_draft(new):
    """Ask what to build. Returns a new draft."""
    draft = {"kind": None, "node": None, "budget": None, "answers": [], "asked": False, "plan": None,
             "change": "", "calls": 0}
    draft["idea"] = ask_text("\nWhat do you want to build? A sentence or two is enough." if new
                             else "\nWhat do you want to add or change?")
    if new:
        draft["kind"] = KINDS[choose("\nWhat kind of app?\n  1) Web app\n  2) Command line\n  3) Something else",
                                     list(KINDS))]
        if draft["kind"] != "other":
            draft["node"] = pick_node()
        levels = json.loads((ROOT / "factory/config.json").read_text())["budgets"]
        names = {"lean": "small apps", "standard": "most apps", "strict": "logins, payments, personal data"}
        menu = "".join(f"\n  {key}) {name.capitalize()}: up to ${levels[name]['usd_per_day']} a day, for {names[name]}"
                       for key, name in BUDGETS.items())
        draft["budget"] = BUDGETS[choose("\nWhich budget? At API prices; a Claude plan counts it against "
                                         "your usage limits instead." + menu, list(BUDGETS))]
    return draft


def save(draft):
    DATA.mkdir(exist_ok=True)
    DRAFT.write_text(json.dumps(draft, ensure_ascii=False))


def make_plan(new, tasks):
    """Talk with the user until they approve a plan. Returns False if they stop."""
    existing = "\n\n".join(f"{n}: {task['text']}" for n, task in tasks.items())
    first_number = max(map(int, tasks), default=0) + 1
    draft = None
    if DRAFT.exists():
        saved = json.loads(DRAFT.read_text())
        if choose(f"\nContinue the plan you started? \"{one_line(saved['idea'])[:70]}\"  [y]es  [n]o", ["y", "n"]) == "y":
            draft = saved
            draft["calls"] = 0
    draft = draft or start_draft(new)
    if new:
        set_budget(draft["budget"])
    save(draft)
    while True:
        if not draft["plan"] or draft["change"]:
            questions, plan = call_planner(draft, new, existing)
            for item in questions:
                options = "".join(f"\n  {i}) {one_line(o)}" for i, o in enumerate(item["options"], 1))
                answer = ask_text(f"\n{one_line(item['question'])}{options}\n(Type a number or your own answer)")
                if answer.isdigit() and 1 <= int(answer) <= len(item["options"]):
                    answer = item["options"][int(answer) - 1]
                draft["answers"].append(f"- {one_line(item['question'])} {one_line(answer)}")
            draft["asked"] = True
            if plan:
                draft["plan"], draft["change"] = plan, ""
            save(draft)
            if not plan:
                continue
        files = task_files(draft, new, first_number)
        show(draft, files, factory.load_config(), new)
        action = choose("\n[a]pprove and build   [c]hange something   [v]iew details   [q]uit", ["a", "c", "v", "q"])
        if action == "a":
            write_files(draft, new, files)
            return True
        if action == "c":
            draft["change"] = ask_text("\nWhat should change?")
            save(draft)
        elif action == "v":
            print("\n" + "\n\n".join(f"--- {name} ---\n{text}" for name, text in files))
        else:
            print("\nNothing was built. Your plan is saved. Continue with: python3 factory/factory.py plan")
            return False


def try_app():
    print("\nStarting the app. Press Ctrl+C here when you're done.\n", flush=True)
    try:
        subprocess.run(["bash", str(ROOT / "factory/try.sh")], cwd=ROOT)
    except KeyboardInterrupt:
        pass


def what_next(question, actions):
    """Let the user try the app as often as they like. Returns their other choice."""
    while True:
        action = choose(question, ["t", *actions])
        if action != "t":
            return action
        try_app()


def answer(show=True, reply=""):
    """Ask the user a worker's question, save the answer in the task file, and commit it."""
    number = factory.question_waiting()
    if not number:
        raise Stop("No worker is waiting for an answer.")
    task, entry = factory.load_tasks()[number], factory.latest_results()[number]
    if factory.is_answered(task, entry):
        return number  # answered before, but the task hasn't run since
    if show:
        print(f"\nTask {number}, {task['title']}, has a question:\n\n{entry['question']}")
    reply = one_line(reply) or one_line(ask_text("\nYour answer? A number or your own words. The worker continues from "
                              "where it stopped.\n(Changes to factory/check.sh are yours to make: "
                              "edit it first if your answer needs one)"))
    lines = factory.git("status", "--porcelain").splitlines()
    changed = [line.split(maxsplit=1)[1] for line in lines]
    if changed == ["factory/check.sh"]:
        print("\nYou changed the checks:\n\n" + factory.git("diff", "HEAD", "--", "factory/check.sh"))
        if choose("\nSave this change too?  [y]es  [n]o", ["y", "n"]) == "n":
            raise Stop("Nothing was saved. Undo or finish your change, then answer again.")
    elif changed:
        raise Stop("Commit your other changes first, then answer again: " + ", ".join(changed))
    path = next((ROOT / "tasks").glob(f"{number}-*.md"))
    path.write_text(f"{path.read_text().rstrip()}\n\n## Answer from the user\n\n"
                    f"{factory.quoted(entry['question'])}\n\nAnswer: {reply}\n")
    factory.git("add", "--", "tasks", "factory/check.sh")
    factory.git("commit", "-q", "-m", f"Answer the question in task {number}")
    return number


def build(only=None, answering=False, reply=""):
    """Run tasks, and ask the user each time a worker has a question. Returns False if it stopped."""
    show = True
    while True:
        if answering:
            ok = factory.run(answer(show, reply))
        else:
            ok = factory.run(only)
        if ok:
            if not answering or only or not factory.tasks_left():
                return True
            answering = False  # the question is settled, so carry on with the rest
            continue
        if not factory.question_waiting() or reply:
            return False
        if choose("\n[a]nswer now   [q]uit", ["a", "q"]) == "q":
            return False
        answering, show = True, False  # the question was just printed


def answer_and_build(reply=""):
    first = factory.question_waiting()
    done = len(factory.load_tasks()) - len(factory.tasks_left())
    # The first task of a project stops afterwards, so the user can try the app.
    ok = build(only=first if done == 0 else None, answering=True, reply=reply)
    if ok and factory.tasks_left():
        print("\nTry the app: bash factory/try.sh\nThen continue with: python3 factory/factory.py run")
    return ok


def guided():
    factory.load_config()
    tasks = factory.load_tasks()
    new = not tasks
    # set_budget may have changed config.json in an earlier, unfinished plan
    dirty = factory.git("status", "--porcelain")
    if dirty and not (new and dirty.split() == ["M", "factory/config.json"]):
        raise Stop("Commit your changes first, then plan.")
    if not make_plan(new, tasks):
        return True
    print()
    if new:
        if not build(next(iter(factory.load_tasks()))):
            return False
        if len(factory.load_tasks()) > 1:
            print("\nThe first task is done. Try the app before the rest is built.")
            if what_next("\n[t]ry the app   [c]ontinue building   [q]uit", ["c", "q"]) == "q":
                print("\nContinue any time with: python3 factory/factory.py run")
                return True
    while factory.tasks_left():
        if not build():
            return False
        if factory.tasks_left() and choose("\nKeep building?  [y]es  [n]o", ["y", "n"]) == "n":
            print("\nContinue any time with: python3 factory/factory.py run")
            return True
    if what_next("\nEverything is built. [f]inal review   [t]ry the app   [q]uit", ["f", "q"]) == "f":
        passed = factory.final_review()
        print("\nThe report is saved in .factory/final-review.md.\n"
              "To fix or add something: python3 factory/factory.py plan")
        return passed
    print("\nRun the final review any time with: python3 factory/factory.py final-review")
    return True

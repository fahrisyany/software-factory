# Software factory

A starter template for building an app with AI workers in a loop:

    tasks/ -> factory.py -> worker -> checks -> review, if risky -> merged
                  ^                     |              |
                  +---- one retry ------+--------------+--> still failing: asks you

`factory.py` is a plain script, so time limits, retries and checks always apply. AI is used
for planning (you and Hermes) and for writing code (one fresh Claude Code worker per task).

## Start a project

    ~/software-factory/new-project.sh ~/my-app
    cd ~/my-app

1. Fill in `AGENTS.md`: what the app is and which tools it uses.
2. Put your real checks in `factory/check.sh`. Every task fails until you do.
3. Copy `tasks/EXAMPLE.md` to `tasks/001-something.md` and write your first task.
4. Commit: `git add -A && git commit -m "First task"`. Workers only see committed files.

Or open Hermes in the folder and say:
"Read factory/ORCHESTRATOR.md and help me plan this app."

## Run it

| Command | What it does |
|---|---|
| `python3 factory/factory.py run 001` | Stage 1: runs one task |
| `python3 factory/factory.py run` | Stage 2: runs the next tasks in order, up to 5 |
| `python3 factory/factory.py final-review` | Stage 3: reviews the whole app once every task is done |
| `python3 factory/factory.py status` | Shows time, tries and how often each task needed you |

Start with stage 1. Move to stage 2 when single tasks pass reliably.

## When a task needs you
The loop stops, because later tasks may depend on that one. `status` gives the reason, and the
unfinished work is kept on its own git branch. Usually the task needs to be clearer or smaller.
Edit it, commit, and run it again by number. The new try starts fresh.

## Gates
Nothing is merged without passing both:
1. **Checks:** `factory/check.sh`. Workers can't change it, or anything in `factory/` or `tasks/`.
   They run in a clean copy, so a file that git ignores can't make them pass.
2. **Review:** one read-only reviewer, only for risky changes: tasks with `Review: yes`, lines
   removed from existing tests, new `.only` or `.skip` style switches in tests, or files in `review_paths` such as `package.json`. An unclear
   answer stops the loop. Set `"review": "always"` to review every task.

The **final review** looks at the whole app and doesn't block anything by itself. Turn each
problem you want fixed into a new task. The result is saved in `.factory/final-review.md`.

## Caps (`factory/config.json`)
| Cap | Default | Highest allowed |
|---|---|---|
| Tries per run (`tries`) | 2 | 3 |
| Tries per task, ever (`total_tries`) | 4 | 6 |
| Tasks per run | 5 | 10 |
| Worker | 15 min, $2 | 30 min, $5 |
| Reviewer | 5 min, $0.50 | 15 min, $2 |
| Final review | 10 min, $2 | 20 min, $5 |
| Final reviews per day | 2 | 3 |
| Checks | 5 min | 15 min |
| Spending per day | $10 | $30 |

A failed review uses up a try. An outage, such as a usage limit or lost connection, doesn't: the
task is paused, and `run` picks it up again from the start. The factory refuses to start if a cap is missing or too high.
The dollars are API prices, used as a measure; on a Claude plan you aren't billed them, they
count against your usage limits. Claude checks its cap between steps, so one worker can go
slightly over. The daily cap is per project.

Change `sonnet` in `worker` or `reviewer` to use another model.

## Good to know
- Work that passes is merged into your current branch on this computer. Nothing is pushed.
- Workers may edit files, and run `npm` commands and `check.sh` without asking you. npm can
  run any program, and the worker's folder is a separate copy, not a locked sandbox. Only
  use tasks and packages you trust. For another language, change `Bash(npm *)`.
- Passing the checks doesn't prove the app is right. Try it yourself after each run.
- Workers run in the background, not in Herdr tabs. Their logs are in `.factory/logs/`.
- Each run uses your Claude plan's limits.

## Not included yet
Parallel workers (stage 4). Add them when these stages work well.

## Test the factory itself
`python3 tests/test_factory.py` uses fake workers, so it costs no Claude usage.

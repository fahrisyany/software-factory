# Software factory

A starter template for building an app with AI workers in a loop:

    tasks/ -> factory.py -> worker -> checks -> review, if needed -> merged
                  ^                     |              |
                  +---- one retry ------+--------------+--> still failing: asks you

`factory.py` is a plain script, so time limits, retries and checks always apply. AI is used
for planning (you and Hermes) and for writing code (one fresh Claude Code worker per task).

## Requirements
- **[Claude Code](https://code.claude.com/docs)**, signed in, with access to Sonnet. The `standard` and
  `strict` budgets also use Opus. Tested with version 2.1.358.
- **Python 3.9 or newer.** No extra Python packages.
- **git**, with your name and email set, and **bash**.
- **Your app's own tools**, such as Node for a web app.
- **Optional:** [Hermes Agent](https://github.com/NousResearch/hermes-agent), or another agent, to help you plan.

Tested only on macOS. Linux should work. Windows needs WSL, because the script uses Unix features.

    git clone https://github.com/fahrisyany/software-factory.git ~/software-factory

## Start a project

    ~/software-factory/new-project.sh ~/my-app
    cd ~/my-app

1. Fill in `AGENTS.md`: what the app is and which tools it uses.
2. Put your real checks in `factory/check.sh`. Every task fails until you do.
3. Choose a budget in `factory/config.json`: `lean`, `standard` or `strict` (see below).
4. Copy `tasks/EXAMPLE.md` to `tasks/001-something.md` and write your first task.
5. Commit: `git add -A && git commit -m "First task"`. Workers only see committed files.

Or open Hermes in the folder and say:
"Read factory/ORCHESTRATOR.md and help me plan this app."

## Run it

| Command | What it does |
|---|---|
| `python3 factory/factory.py estimate` | Shows what the tasks left will probably cost |
| `python3 factory/factory.py run 001` | Stage 1: runs one task |
| `python3 factory/factory.py run` | Stage 2: runs the next tasks in order, up to 5 |
| `python3 factory/factory.py final-review` | Stage 3: reviews the whole app once every task is done |
| `python3 factory/factory.py status` | Shows the time, tries and cost of each task, and how often it needed you |

Start with stage 1. Move to stage 2 when single tasks pass reliably.

## When a task needs you
The loop stops, because later tasks may depend on that one. `status` gives the reason, and the
unfinished work is kept on its own git branch. Usually the task needs to be clearer or smaller.
Edit it, commit, and run it again by number. The new try starts fresh.

## Choose a budget
Set `"budget"` in `factory/config.json` to one of these:

| | `lean` | `standard` (default) | `strict` |
|---|---|---|---|
| Good for | Small apps, tight limits | Most apps | Logins, payments, personal data |
| Spending per day | $3 | $10 | $20 |
| Worker | Sonnet | Sonnet | Sonnet; Opus for tasks with `Review: yes` |
| After a failed try | Sonnet | Opus | Opus |
| Task review | Risky changes, Sonnet | Risky changes, Sonnet | Every task, Opus |
| Final review | Sonnet | Opus | Opus, plus a separate security review |

**A smaller budget means fewer features, never weaker checks.** The free checks run the same way on
every budget. If the plan doesn't fit, leave out a feature.

- **Estimate:** `estimate` shows the probable cost before you start, and `run` shows it too. It starts
  as a guess from one small web app, then uses your own finished tasks.
- **Kept for the final review:** workers stop early enough each day to leave money for it. So a run can
  stop before the whole cap is used.
- **Not counted:** the planning agent (Hermes). Start a new session for each batch of tasks, because
  long conversations cost more with every message.

The dollars are API prices, used as a measure. On a Claude plan you aren't billed them; they
count against your usage limits. The levels are a starting point, so compare them using the
Cost and Tries columns in `status`.

## Gates
Nothing is merged without passing these:
1. **No passwords or keys:** always on. Well-known kinds of keys and `.env` files are refused. Anything
   that only looks like a password goes to the reviewer. It can't recognize every secret.
2. **Checks:** your `factory/check.sh`. Workers can't change it, or anything in `factory/` or `tasks/`.
   They run in a clean copy, so a file that git ignores can't make them pass. The example covers
   types, lint, tests, build, known security problems in packages, and a browser test.
3. **Review:** one read-only reviewer, for risky changes: tasks with `Review: yes`, lines removed from
   existing tests, new `.only` or `.skip` style switches in tests, possible passwords, or files in
   `review_paths` such as `package.json`. An unclear answer stops the loop.

The **final review** looks at the whole app and doesn't block anything by itself. Turn each
problem you want fixed into a new task. The result is saved in `.factory/final-review.md`.

None of this guarantees code without bugs or security holes. For an app with real logins or
payments, have a person check the security too.

## Caps (`factory/config.json`)
| Cap | Lean | Standard | Strict | Highest allowed |
|---|---|---|---|---|
| Spending per day | $3 | $10 | $20 | $30 |
| One worker | $0.80 | $2 | $3 | $5 |
| One task review | $0.25 | $0.50 | $1 | $2 |
| One final or security review | $0.50 | $2 | $2 | $5 |

| The same for every budget | Default | Highest allowed |
|---|---|---|
| Tries per run (`tries`) | 2 | 3 |
| Tries per task, ever (`total_tries`) | 4 | 6 |
| Tasks per run | 5 | 10 |
| Worker time | 15 min | 30 min |
| Task review time | 5 min | 15 min |
| Final review time, each | 10 min | 20 min |
| Final reviews per day | 2 | 3 |
| Checks | 5 min | 15 min |

- A failed review uses up a try. An outage, such as a usage limit or lost connection, doesn't: the
  task is paused, and `run` picks it up again from the start.
- The factory refuses to start if a cap is missing or too high.
- Claude checks its cap between steps, so one agent can go slightly over. The daily cap is per project.
- To change one setting for any budget, such as `"usd_per_day": 5`, put it next to `"budget"`. It wins
  over the level's own value.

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

Projects get their own copy of the factory. Changes here don't reach projects you already made.

## License
[MIT](LICENSE)

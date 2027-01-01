# Software factory

A starter template for building an app with AI workers in a loop:

    tasks/ -> factory.py -> worker -> checks -> review, if needed -> merged
                  ^                     |              |
                  +---- one retry ------+--------------+--> still failing: asks you

`factory.py` is a plain script, so time limits, retries and checks always apply. AI is used
for planning, for writing code (one fresh Claude Code worker per task) and for reviews.

## Requirements
- **[Claude Code](https://code.claude.com/docs)**, signed in, with access to Sonnet. The `standard` and
  `strict` budgets also use Opus. Tested with version 2.1.358.
- **Python 3.9 or newer.** No extra Python packages.
- **git**, with your name and email set, and **bash**.
- **Your app's own tools**, such as Node for a web app. With nvm, the right installed version is picked for you.
- **Optional:** [Hermes Agent](https://github.com/NousResearch/hermes-agent), or another agent, to help you plan.

Tested only on macOS. Linux should work. Windows needs WSL, because the script uses Unix features.

    git clone https://github.com/fahrisyany/software-factory.git ~/software-factory

## Start a project

    ~/software-factory/new-project.sh ~/my-app

Then just answer:
1. **What do you want to build?** A sentence or two.
2. **What kind of app?** Web app, command line, or something else.
3. **Which budget?** Lean, standard or strict (see below).

A planner asks up to three short questions if something is unclear, then shows the tasks, what it
assumed, what it left out and the probable cost. You can approve, ask for changes or read the details.
**Nothing is built until you approve.** After the first task it stops, so you can try the app before
the rest is built. If you quit, your plan is saved: `python3 factory/factory.py plan` continues it.

To add something later, run the same command in the project and describe it.

| Kind | You get | Needs |
|---|---|---|
| Web app | Vite, React, TypeScript, and tested checks including a real browser | Node 22.13 or newer, in an even version such as 22 or 24 |
| Command line | TypeScript, and tested checks | The same |
| Something else | The planner proposes the tools and the checks. **Read the checks before you approve:** they decide what gets merged | Whatever the plan lists |

### Without the guided setup
`new-project.sh --manual ~/my-app` only copies the template:
1. Fill in `AGENTS.md`: what the app is and which tools it uses.
2. Put your real checks in `factory/check.sh`, or copy them from `factory/presets/`. Every task fails
   until you do.
3. Choose a budget in `factory/config.json`.
4. Copy `tasks/EXAMPLE.md` to `tasks/001-something.md` and write your first task.
5. Commit: `git add -A && git commit -m "First task"`. Workers only see committed files.

For a web or command-line app, `python3 factory/factory.py setup web lean "My app" "What it does"` does steps 2 and 3,
the stack in step 1, and the first task. Use `cli` for command line, and any budget.

### With Hermes
If you use [Hermes Agent](https://github.com/NousResearch/hermes-agent), you can plan in a conversation.
Install the skill once:

    cp -R ~/software-factory/integrations/hermes/software-factory-app ~/.hermes/skills/

Then open a new Hermes session in any folder and say: "Build me a tip calculator with the software
factory." It creates the project, shows you the plan, runs the factory in the background, and brings you
the results and the workers' questions.

- The script enforces the caps, checks and reviews here too. But Hermes is only *told* to wait for your
  approval. In the guided setup, the program itself waits.
- Hermes' own usage isn't in the factory's caps.
- Hermes may ask permission for some steps, such as editing `AGENTS.md`.
- After updating the factory, run the same command again to update the skill.

### As a team in Herdr
In the [Herdr](https://herdr.dev) desktop app, `herdr/factory-space` opens a space with an Opus
orchestrator and a Planner, Builder, Tester and Reviewer, each a Claude Code session in its own tab:

    ln -s ~/software-factory/herdr/factory-space ~/.local/bin/factory-space
    factory-space ~/my-app

It works for new projects and for git repositories that already have code. There it asks about
uncommitted changes and a branch first, and runs your existing checks before planning.

You talk to the Orchestrator. Run the same command again to return to the space or restart a worker
that stopped. Models and permissions are in `herdr/team.json`, instructions in `herdr/roles/`.
This doesn't use `factory.py`, so **its spending caps, retry limits and merge gates don't apply**: the
orchestrator is only told to stop for your approval.

## GitHub Copilot
Workers can run with Copilot CLI instead of Claude Code:

    npm install -g @github/copilot && copilot login
    ~/software-factory/new-project.sh --copilot --existing ~/work-repo

Then put your real checks in `factory/check.sh`, check `AGENTS.md`, and commit. The factory's
dollar caps are AI credits there ($1 = 100 credits). `usd_per_month` (default 60, so 6,000 credits)
covers all your projects on this computer, but not your Copilot chat or code review.

## Jira tickets
Paste a ticket into a file outside the repository, such as `~/tickets/ABC-123.md`. It needs a title
on the first line and an "Acceptance criteria" heading with a list. From your main branch:

    python3 factory/factory.py ticket ~/tickets/ABC-123.md

It builds the ticket on `ticket/abc-123` and pushes that branch for a pull request. Nothing is
merged into your main branch. One ticket is one task, so split large ones.

## Run it

| Command | What it does |
|---|---|
| `python3 factory/factory.py plan` | Guided: plans new tasks with you, then builds them |
| `python3 factory/factory.py answer` | Shows a worker's question, saves your answer, and continues |
| `python3 factory/factory.py setup web lean "My app" "What it does"` | Ready-made files for planning by hand or with Hermes |
| `bash factory/try.sh` | Starts the app, if it was made with the guided setup |
| `python3 factory/factory.py estimate` | Shows what the tasks left will probably cost |
| `python3 factory/factory.py run 001` | Stage 1: runs one task |
| `python3 factory/factory.py run` | Stage 2: runs the next tasks in order, up to 5 |
| `python3 factory/factory.py final-review` | Stage 3: reviews the whole app once every task is done |
| `python3 factory/factory.py status` | Shows the time, tries and cost of each task, and how often it needed you |

Start with stage 1. Move to stage 2 when single tasks pass reliably.

## When a task needs you
**A worker has a question.** The guided setup shows it, and you answer with a number or your own words.
Otherwise, run `python3 factory/factory.py answer`. The answer is saved in the task file, the worker
continues from where it stopped, and then the rest is built. A question doesn't use up a try. If your
answer needs a change to `factory/check.sh`, make it before you answer: workers can't.

**A task failed twice, or reached a cap.**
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
| Planner | Sonnet | Opus | Opus |
| After a failed try | Sonnet | Opus | Opus |
| Task review | Risky changes, Sonnet | Risky changes, Sonnet | Every task, Opus |
| Final review | Sonnet | Opus | Opus, plus a separate security review |

**A smaller budget means fewer features, never weaker checks.** The free checks run the same way on
every budget. If the plan doesn't fit, leave out a feature.

- **Estimate:** `estimate` shows the probable cost before you start, and `run` shows it too. It starts
  as a guess from one small web app, then uses your own finished tasks.
- **Kept for the final review:** workers stop early enough each day to leave money for it. So a run can
  stop before the whole cap is used.
- **Planning counts too:** the guided planner has its own cap, and is part of the daily cap.
- **Not counted:** Hermes, or another agent you plan with. Start a new session for each batch of tasks, because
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
| One planner call | $0.50 | $1 | $1 | $3 |
| One worker | $0.80 | $2 | $3 | $5 |
| One task review | $0.25 | $0.50 | $1 | $2 |
| One final or security review | $0.50 | $2 | $2 | $5 |

| The same for every budget | Default | Highest allowed |
|---|---|---|
| Tries per run (`tries`) | 2 | 3 |
| Tries per task, ever (`total_tries`) | 4 | 6 |
| Tasks per run | 5 | 10 |
| Planner calls per plan | 6 | 10 |
| Planner time, each call | 5 min | 15 min |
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
- Work that passes is merged into your current branch on this computer. Only `ticket` pushes, and only its own branch.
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

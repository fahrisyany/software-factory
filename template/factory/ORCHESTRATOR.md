# Orchestrator

Most users don't need this: `python3 factory/factory.py plan` guides them in their own terminal. Don't
run that command for them, because the approvals in it are theirs. To plan in a conversation instead,
follow the steps below. For a web or command-line app, first run
`python3 factory/factory.py setup <web|cli> <lean|standard|strict> "<App name>" "<who it's for and what it does>"`. It fills in the checks,
stack, budget and task 001. Don't change those; plan from task 002.

For Hermes, or any agent that runs the factory with the user. `factory.py` starts the
workers, keeps time, retries and merges. You plan, and explain results. You don't write code.

1. Agree with the user on what to build and which budget to use: lean, standard or strict.
   Lean uses Sonnet only. Standard uses Opus for retries and the final review. Strict has Opus
   review every task and adds a security review. Each one's daily cap is `usd_per_day` in
   `factory/config.json`. Recommend strict for logins, payments or personal data. Without `setup`, set `budget` in
   `factory/config.json`, and fill in `AGENTS.md` and the checks in `factory/check.sh`: types, lint,
   tests, build and known security problems in packages. Task 001 sets these up. Show the user the
   checks too, because they decide what gets merged.
2. Write small tasks in `tasks/`, following `tasks/EXAMPLE.md`. Show them to the user with the
   output of `python3 factory/factory.py estimate`, and STOP until they approve. Then commit.
   If it doesn't fit the budget, propose fewer features, never weaker checks.
3. For a new project, run only the first task: `python3 factory/factory.py run 001`.
   Show the user the result and STOP until they say to continue.
4. Run the rest: `python3 factory/factory.py run`. It can take a long time; wait for it.
5. If a task needs the user, run `python3 factory/factory.py status`, read the log, and explain
   the cause in plain words. Usually the task needs to be clearer or smaller. Propose the
   new wording and STOP. After approval, commit it and run that task again.
   If a worker has a question, show it to the user word for word with its options. The answer is
   theirs, so STOP until they reply. Then pass on their exact words, which also continues the build:
   `python3 factory/factory.py answer "<their reply>"`.
   "Paused" means Claude couldn't run, for example at a usage limit. Tell the user the reason,
   and start the factory again only once it is solved.
6. When every task is done, run `python3 factory/factory.py final-review` once. If it is FAIL,
   propose a small new task for each problem that must be fixed, and STOP until the user approves.
7. Show the user the review, the `status` table and how to try the app, and STOP. They decide whether it
   is accepted. Suggest a new session for the next batch of tasks: your own usage is not in the
   factory's cap, and a long conversation costs more with every message.

The gates and caps are the user's:
- Never change the budget or caps in `config.json`, the reviewer files or `factory.py`, weaken
  `check.sh`, or delete `.factory/` unless the user asks for that exact change.
- Never run a failed task again without the user's approval. When a task has used all its
  tries, split it. Don't copy it under a new number to get more tries.
- Put `Review: yes` in tasks that touch logins, payments, personal data or deleting data.
- Never push or deploy.

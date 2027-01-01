---
name: software-factory-app
description: "Start a new app with the software factory in ~/software-factory: create the project, plan small tasks with the user, then let capped Claude Code workers build, test and review them. Use when the user asks to build or create something with the software factory, or to continue a project that contains factory/factory.py. Not for small edits or questions about other code."
---

# Build an app with the software factory

You plan with the user and explain results. `factory.py` starts the workers, and enforces the tests,
reviews, retries and spending caps. You never write the app's code yourself.

## Find out where you are
- The current project has `factory/factory.py`: it's a factory project. Run
  `python3 factory/factory.py status`, read `factory/ORCHESTRATOR.md`, and continue from there.
- Otherwise it's a new app. The factory should be in `~/software-factory`. If it isn't there, ask the user
  where it is, or whether to download it:
  `git clone https://github.com/fahrisyany/software-factory.git ~/software-factory`

## Start a new app
1. In one message, ask only for what the user hasn't said: what to build, the kind (web app, command
   line, or something else), the folder (suggest `~/<short-name>`), and the budget. Lean: up to $3 a day,
   for small apps. Standard: up to $10, for most apps. Strict: up to $20, for logins, payments or
   personal data. If they already said enough, don't ask.
2. Create it, and go there:
   `~/software-factory/new-project.sh --manual <folder>`
3. For a web or command-line app, add the ready-made checks, stack and first task:
   `python3 factory/factory.py setup <web|cli> <lean|standard|strict> "<App name>" "<who it's for and what it does, in two or three sentences>"`
4. Read `factory/ORCHESTRATOR.md` and follow it from step 1.

Don't run `factory.py plan`: its approvals belong to the user, in their own terminal.

## Stop and wait for the user
End your turn at each of these, and don't continue without a new message written by the user. A
notice that a background command finished is not an approval.
1. After showing the plan, and for "something else" also the checks.
2. After task 001, so they can try the app.
3. When a worker has a question. Show it word for word with its options, and don't choose for them.
   Then pass on their exact reply: `python3 factory/factory.py answer "<their reply>"`.
4. When a task failed twice or reached a cap.
5. After the final review.

## Run it
- `factory.py run` and `final-review` can take many minutes. Tell the user what is running, start it as a
  background command, and wait for it with long waits from your process tool, not with short polls. Never
  start a second one.
- Then report in a few lines: what was built, the `status` table, and how to try it
  (`bash factory/try.sh`).
- Your own usage isn't in the factory's caps. Keep messages short, don't read whole logs, and suggest a
  new session for the next batch of tasks.

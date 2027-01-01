## Stack
Node {node}, TypeScript (strict, compiled to `dist/` with `tsc`), ES modules, Vitest and ESLint. Use
Node's own features, such as `util.parseArgs`, before adding a package.

## Commands
| Command | What it does |
|---|---|
| `npm start -- <options>` | Runs the built command; run `npm run build` first |
| `npm run typecheck`, `npm run lint` | Check the code |
| `npm test` | Tests, once |
| `npm run build` | Builds to `dist/` |

## Rules
- Keep the code simple, and do only what the task asks.
- Keep logic in plain functions with unit tests. Keep the command-line part thin.
- Results go to standard output, errors to standard error. Exit 0 on success, and not 0 on an error.
- Errors say what went wrong and what to do, without a stack trace.
- Check all typed input and file contents. Never overwrite or delete a user's file without an
  explicit option. Never build shell commands from input.
- Never put passwords or keys in the code.
- Report what you ran and its real result.

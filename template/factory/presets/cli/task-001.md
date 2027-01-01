# Set up the project

Create the TypeScript command-line app in this folder, with the stack and commands in
`AGENTS.md`. Keep the existing files.

## Done when
- Every command in `AGENTS.md` works, and `package-lock.json` exists so `npm ci` works.
- `npm start -- --help` prints the name "{name}" and how to use it, and exits with 0.
- An unknown option prints a short error to standard error and exits with a code other than 0.
- Tests cover the help text and the unknown option.
- `bash factory/check.sh` passes.

## Not included
Any of the app's features.

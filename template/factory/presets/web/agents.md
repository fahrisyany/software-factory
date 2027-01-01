## Stack
Node {node}, Vite, React, TypeScript (strict), Vitest with React Testing Library, ESLint, and
`@playwright/test` with Chromium only. Data stays in the browser unless a task says otherwise. Don't
add another package unless the task needs it.

## Commands
| Command | What it does |
|---|---|
| `npm run dev` | Starts the app |
| `npm run typecheck`, `npm run lint` | Check the code |
| `npm test` | Unit and component tests, once |
| `npm run build` | Builds the app |
| `npm run test:e2e` | Browser tests; starts its own server on port 4317 |

## Rules
- Keep the code simple, and do only what the task asks.
- Keep logic in plain functions with unit tests. Keep browser tests few and short.
- Every input has a visible label, everything works by keyboard with a visible focus outline, and
  errors are announced to screen readers. No sideways scrolling at 375px wide.
- Plain design made for this app: no gradients, emoji or marketing text. Readable in light and dark mode.
- Check all typed and stored data before using it. Never insert it as raw HTML.
- Never put passwords or keys in the code.
- Report what you ran and its real result.

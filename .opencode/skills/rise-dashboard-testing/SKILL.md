---
name: rise-dashboard-testing
description: How to run and verify the RISE dashboard and API in a live session - dev servers, vitest, Playwright E2E for login, project onboarding, repo registration, monitoring, incident detail, and approval flows. Use when testing RISE frontend behavior, e2e, screenshots, or agent-browser sessions.
---

# RISE Dashboard & E2E Testing

## Test commands (from repo root)

```powershell
pnpm --filter rise-dashboard test        # vitest unit/interaction tests
pnpm --filter rise-dashboard test -- <pattern>   # one file: e.g. azure-palette
pnpm --filter rise-dashboard lint        # next lint (CI gate)
pnpm build                               # next build (CI gate)
poetry run pytest                        # API/agent unit suite (integration deselected by default)
```

## E2E harness

`apps/dashboard/e2e/` holds Playwright specs for flows (login, project onboarding/repo registration, monitoring, incident detail, approvals). Run with Playwright against a dev server. A `playwright-cli` skill exists in the repo (`.claude/skills/playwright-cli`) for scripted browser sessions.

## Live-run setup

```powershell
docker-compose up -d                     # postgres:16, redis:7, qdrant:1.9 (needed for integration/E2E paths)
poetry run alembic upgrade head
poetry run uvicorn apps.api.src.main:app --port 8000 --reload   # API on :8000
pnpm dev                                 # dashboard on :3000
```

For the long-running parts prefer the `pty_spawn` tool (from opencode-pty) or a detached process; the language servers are heavy.

## Playwright MCP usage guidance

- The `playwright` MCP server runs an isolated Chrome profile (no user sessions, no cookies). Good: E2E from a clean state.
- Useful tools: browser_navigate (`http://localhost:3000`), browser_snapshot (accessibility tree for assertions/navigation), browser_take_screenshot, browser_click/type.
- Test against the API's `.env`-based local config; RISE_TEST_MODE=1 disables JWT verification but is blocked outside local/test/dev/ci environments.

## Honest-results rules

- A test suite passing with telemetry unreachable is NOT a monitoring test pass - mark it so.
- Never fake an e2e pass: screenshot or it didn't happen for UI claims.

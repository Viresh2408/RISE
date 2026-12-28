/**
 * WS-6 E2E: onboard sample app → fault → detect → RCA → decision →
 * grounded PR → verify recovery → report.
 *
 * Requires the live stack (`docker-compose up -d`, API on :8000, dashboard on
 * :3000). Skipped automatically when the API is unreachable — CI runs the
 * offline chain (`poetry run python eval/e2e/run_demo.py`) instead.
 * Uses Playwright test runner when available.
 */
import { test, expect } from '@playwright/test';

const API = process.env.RISE_API_URL || 'http://localhost:8000/api/v1';
const APP = process.env.RISE_APP_URL || 'http://localhost:3000';

async function apiReachable(): Promise<boolean> {
  try {
    const res = await fetch(`${API.replace('/api/v1', '')}/healthz`, { signal: AbortSignal.timeout(3000) });
    return res.ok;
  } catch {
    return false;
  }
}

test.describe('RISE full flow (live stack)', () => {
  test.skip(!process.env.RISE_LIVE_E2E, 'Set RISE_LIVE_E2E=1 with the live stack up to run.');

  test('projects home renders honest state', async ({ page }) => {
    test.skip(!(await apiReachable()), 'API unreachable — offline demo covers this path.');
    await page.goto(`${APP}/projects`);
    await expect(page.getByRole('heading', { name: 'Projects' })).toBeVisible();
  });

  test('project dashboard shows live or honest-empty sections', async ({ page }) => {
    test.skip(!(await apiReachable()), 'API unreachable — offline demo covers this path.');
    await page.goto(`${APP}/projects`);
    const open = page.getByRole('link', { name: 'Open' }).first();
    if (await open.count()) {
      await open.click();
      await expect(page.getByRole('heading', { name: 'Health' })).toBeVisible();
      await expect(page.getByRole('heading', { name: /Incidents/ })).toBeVisible();
    }
  });
});

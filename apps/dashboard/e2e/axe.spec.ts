/**
 * R-2 Axe accessibility pass on the Azure palette (WS-5 close-out).
 *
 * The prior WCAG/axe pass ran against the old dark/cream/violet theme and is
 * invalid for the light Azure rebrand. This spec runs axe on every core
 * screen and confirms contrast — in particular white text on primary
 * `#155EEF` meets WCAG AA (>= 4.5:1).
 *
 * Live-gated like full-flow.spec.ts: requires the served stack
 * (`docker-compose up -d`, API on :8000, dashboard on :3000) plus
 * `RISE_LIVE_E2E=1` and an installed `@axe-core/playwright` runner.
 * Skipped automatically otherwise — CI runs the static contrast unit test
 * (`tests/azure-contrast.test.ts`) instead.
 */
import { test, expect } from '@playwright/test';

const APP = process.env.RISE_APP_URL || 'http://localhost:3000';

const CORE_ROUTES = [
  '/projects',
  '/projects/new',
  '/register',
  '/incidents',
  '/policies',
  '/knowledge',
  '/integrations',
  '/reports',
  '/auth/verify',
  '/auth/reset-password',
];

// Detail routes need real ids from the seeded stack; audit them only when supplied.
const seededProject = process.env.RISE_SEEDED_PROJECT_ID;
if (seededProject) {
  CORE_ROUTES.push(
    `/projects/${seededProject}/resources`,
    `/projects/${seededProject}/security`,
    `/projects/${seededProject}/insights`,
  );
}

const seededAlert = process.env.RISE_SEEDED_ALERT_ID;
if (seededAlert) {
  CORE_ROUTES.push(`/alerts/${seededAlert}`);
}

async function loadAxeRunner(): Promise<{
  AxeBuilder: new (args: { page: unknown }) => {
    withTags(tags: string[]): unknown;
    analyze(): Promise<{ violations: Array<{ id: string; impact?: string; description: string }> }>;
  };
} | null> {
  try {
    // Dynamic import so lint/build never hard-require the live-only runner.
    return (await import('@axe-core/playwright')) as unknown as {
      AxeBuilder: new (args: { page: unknown }) => {
        withTags(tags: string[]): unknown;
        analyze(): Promise<{ violations: Array<{ id: string; impact?: string; description: string }> }>;
      };
    };
  } catch {
    return null;
  }
}

test.describe('Azure palette axe pass (live stack)', () => {
  test.skip(!process.env.RISE_LIVE_E2E, 'Set RISE_LIVE_E2E=1 with the live stack up to run.');

  for (const route of CORE_ROUTES) {
    test(`axe: ${route} has no serious/critical violations`, async ({ page }) => {
      const axe = await loadAxeRunner();
      test.skip(!axe, '@axe-core/playwright not installed — static contrast test covers CI.');
      await page.goto(`${APP}${route}`);
      await expect(page.locator('body')).toBeVisible();
      const builder = new axe!.AxeBuilder({ page });
      const results = await (builder.withTags(['wcag2a', 'wcag2aa']) as unknown as {
        analyze(): Promise<{ violations: Array<{ id: string; impact?: string }> }>;
      }).analyze();
      const blocking = results.violations.filter(
        (v) => v.impact === 'serious' || v.impact === 'critical',
      );
      expect(blocking, JSON.stringify(blocking, null, 2)).toEqual([]);
    });
  }

  test('axe: white-on-primary #155EEF contrast is explicitly clean', async ({ page }) => {
    const axe = await loadAxeRunner();
    test.skip(!axe, '@axe-core/playwright not installed — static contrast test covers CI.');
    await page.goto(`${APP}/projects`);
    await expect(page.locator('body')).toBeVisible();
    const builder = new axe!.AxeBuilder({ page });
    const results = await (builder.withTags(['wcag2aa']) as unknown as {
      analyze(): Promise<{ violations: Array<{ id: string }> }>;
    }).analyze();
    const contrast = results.violations.filter((v) => v.id === 'color-contrast');
    expect(contrast, JSON.stringify(contrast, null, 2)).toEqual([]);
  });
});

import { describe, it, expect } from 'vitest';
import { AZURE_PALETTE } from '../components/rise/tokens';

/**
 * R-2 — static WCAG AA contrast guard for the Azure palette.
 *
 * Runs in CI (node env, no browser). The full axe browser pass lives in
 * `e2e/axe.spec.ts` (live-gated); this test pins the headline claim the plan
 * requires: white text on primary `#155EEF` >= 4.5:1, plus the other key
 * pairs recorded in `docs/implementation-plan.md`.
 */

function channelToLinear(c: number): number {
  const s = c / 255;
  return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
}

function luminance(hex: string): number {
  const h = hex.replace('#', '');
  const r = parseInt(h.slice(0, 2), 16);
  const g = parseInt(h.slice(2, 4), 16);
  const b = parseInt(h.slice(4, 6), 16);
  return 0.2126 * channelToLinear(r) + 0.7152 * channelToLinear(g) + 0.0722 * channelToLinear(b);
}

function contrastRatio(fg: string, bg: string): number {
  const l1 = luminance(fg);
  const l2 = luminance(bg);
  const [hi, lo] = l1 >= l2 ? [l1, l2] : [l2, l1];
  return (hi + 0.05) / (lo + 0.05);
}

describe('Azure palette WCAG AA contrast (static)', () => {
  it('white text on primary #155EEF meets AA (>= 4.5:1)', () => {
    const ratio = contrastRatio('#FFFFFF', AZURE_PALETTE.primary);
    expect(ratio).toBeGreaterThanOrEqual(4.5);
  });

  it('body text and status hues meet AA on page/card surfaces', () => {
    const pairs: Array<[string, string, string]> = [
      ['body text on page', AZURE_PALETTE.text, AZURE_PALETTE.pageBg],
      ['secondary text on card', AZURE_PALETTE.textSecondary, AZURE_PALETTE.card],
      ['success on card', AZURE_PALETTE.success, AZURE_PALETTE.card],
      ['warning on card', AZURE_PALETTE.warning, AZURE_PALETTE.card],
      ['critical on card', AZURE_PALETTE.critical, AZURE_PALETTE.card],
      ['info on card', AZURE_PALETTE.info, AZURE_PALETTE.card],
    ];
    for (const [label, fg, bg] of pairs) {
      expect(contrastRatio(fg, bg), label).toBeGreaterThanOrEqual(4.5);
    }
  });
});

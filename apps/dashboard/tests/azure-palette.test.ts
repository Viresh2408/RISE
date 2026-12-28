import { describe, it, expect } from 'vitest';
import { AZURE_PALETTE, PROJECT_STATUS_META } from '../components/rise/tokens';

/**
 * WS-5 — spec palette verbatim + project status honesty.
 * Guards the light Azure rebrand against drift from the Global Constraints hex values.
 */
describe('AZURE_PALETTE — spec verbatim', () => {
  it('matches every spec hex exactly', () => {
    expect(AZURE_PALETTE).toEqual({
      primary: '#155EEF',
      hover: '#1047C7',
      light: '#E8F0FE',
      teal: '#0F766E',
      pageBg: '#F8FAFC',
      card: '#FFFFFF',
      border: '#CBD5E1',
      text: '#0F172A',
      textSecondary: '#475569',
      success: '#15803D',
      warning: '#B45309',
      critical: '#B42318',
      info: '#0369A1',
      aiViolet: '#7C3AED',
    });
  });
});

describe('PROJECT_STATUS_META — no fabricated progress', () => {
  it('covers all four lifecycle states', () => {
    expect(Object.keys(PROJECT_STATUS_META).sort()).toEqual(
      ['archived', 'monitoring', 'onboarding', 'paused']);
  });
});

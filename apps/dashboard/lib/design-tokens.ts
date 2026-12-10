/**
 * RISE Design Tokens — canonical TypeScript mirror of the CSS custom properties
 * defined in `app/globals.css`.
 *
 * Source of truth for colors, spacing, elevation, radius, motion and border
 * values used across the RISE dashboard. Where a value must be resolved at
 * runtime by the browser (elevation shadows, which layer several rgba stops),
 * the token points at the CSS variable rather than duplicating the literal, so
 * a single edit in `globals.css` re-themes everything (including the scaffolded
 * "Day Mode" substrate override).
 */

export const colors = {
  // Brand (Light Azure)
  primary: '#155EEF',
  primaryHover: '#1047C7',
  primaryLight: '#E8F0FE',
  // Substrate / ink
  pageBackground: '#F8FAFC',
  card: '#FFFFFF',
  border: '#CBD5E1',
  text: '#0F172A',
  textSecondary: '#475569',
  // Human-attention
  warning: '#B45309',
  // Severity (SEV1 = most severe)
  sev1: '#B42318',
  sev2: '#B45309',
  sev3: '#0369A1',
  sev4: '#475569',
  // Semantic status
  statusApproved: '#15803D',
  statusPending: '#B45309',
  statusRejected: '#B42318',
} as const;

export const spacing = {
  base: 8,
  cardPaddingDesktop: 24,
  cardPaddingMobile: 16,
  buttonGap: 16,
  sectionPaddingDesktop: 64,
  sectionPaddingMobile: 40,
  badgeClearance: 8,
} as const;

/**
 * Light Azure substrate ladder. Higher index sits closer to the viewer and
 * pairs with a higher `elevation` level.
 */
export const surfaces = {
  base: '#F8FAFC',
  raised1: '#FFFFFF',
  raised2: '#E8F0FE',
  raised3: '#E2E8F0',
  raised4: '#CBD5E1',
} as const;

/**
 * Elevation 0–4. Each references the layered box-shadow CSS token (drop shadow
 * + inner top highlight) so surfaces read as dimensional under top-down light.
 * Consume in Tailwind via `shadow-elevation-{n}`.
 */
export const elevation = {
  0: 'var(--elevation-0)',
  1: 'var(--elevation-1)',
  2: 'var(--elevation-2)',
  3: 'var(--elevation-3)',
  4: 'var(--elevation-4)',
} as const;
export type ElevationLevel = 0 | 1 | 2 | 3 | 4;

/**
 * Canonical radius scale (CSS vars in :root). The pre-existing Tailwind
 * `borderRadius` keys are intentionally left untouched to avoid visual
 * regression on already-shipped pages; new primitives consume this scale via
 * `rounded-[var(--radius-*)]`.
 */
export const radius = {
  sm: '0.375rem',
  md: '0.5rem',
  lg: '0.75rem',
  xl: '1rem',
  '2xl': '1.25rem',
  full: '9999px',
} as const;

export const motion = {
  duration: { fast: '120ms', base: '200ms', moderate: '320ms', slow: '560ms' },
  ease: {
    standard: 'cubic-bezier(0.4, 0, 0.2, 1)',
    outExpo: 'cubic-bezier(0.16, 1, 0.3, 1)',
    spring: 'cubic-bezier(0.34, 1.56, 0.64, 1)',
  },
} as const;

export const borders = {
  subtle: 'rgba(15, 23, 42, 0.06)',
  DEFAULT: 'rgba(15, 23, 42, 0.12)',
  strong: 'rgba(21, 94, 239, 0.5)',
} as const;

/**
 * Confidence bands. RISE never shows more confidence than the evidence
 * supports: a null/undefined score renders as "Not computed", never a
 * fabricated default. See `components/rise/tokens.ts#resolveConfidence`.
 */
export const confidence = {
  highThreshold: 0.8,
  mediumThreshold: 0.5,
} as const;

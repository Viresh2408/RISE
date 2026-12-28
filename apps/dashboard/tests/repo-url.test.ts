import { describe, expect, it } from 'vitest';
import { clientUrlError } from '../lib/repo-url';

describe('clientUrlError (shared onboarding + retry-connect hint)', () => {
  it('accepts github.com https URLs and owner/repo shorthands', () => {
    expect(clientUrlError('https://github.com/acme/shop')).toBeNull();
    expect(clientUrlError('https://github.com/acme/shop.git')).toBeNull();
    expect(clientUrlError('acme/shop')).toBeNull();
  });

  it('rejects empty, ssh, and non-github input with actionable messages', () => {
    expect(clientUrlError('')).toMatch(/Enter a repository URL/);
    expect(clientUrlError('git@github.com:acme/shop.git')).toMatch(/SSH/);
    expect(clientUrlError('https://gitlab.com/acme/shop')).toMatch(/Only github\.com/);
    expect(clientUrlError('shop')).toMatch(/github\.com HTTPS URL/);
  });
});

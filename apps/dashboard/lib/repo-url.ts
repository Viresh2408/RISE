/** Shared client-side GitHub repo URL hint.
 *
 *  Mirror of the backend URL policy (apps/api/src/services/repo_urls.py):
 *  only github.com HTTPS URLs or owner/repo shorthands. The backend remains
 *  the source of truth — this is just an early, actionable hint. */
export function clientUrlError(raw: string): string | null {
  const value = raw.trim();
  if (!value) return 'Enter a repository URL.';
  if (/^(git@|ssh:\/\/|git:\/\/|ftp:\/\/|file:\/\/)/i.test(value)) {
    return 'SSH and other schemes are not supported. Use an https://github.com URL or owner/repo.';
  }
  const https = value.match(/^https:\/\/github\.com\/([^/\s]+)\/([^/\s]+?)(\.git)?\/?$/i);
  if (https) return null;
  if (/^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/.test(value)) return null;
  if (/^https?:\/\//i.test(value)) {
    return 'Only github.com repositories are supported. Use an https://github.com URL or owner/repo.';
  }
  return 'Enter a github.com HTTPS URL (https://github.com/owner/repo) or an owner/repo shorthand.';
}

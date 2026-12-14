'use client';

import React, { useState } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { Navbar } from '../../../components/navbar';
import { apiClient, ApiError } from '../../../lib/api-client';
import { useAuth } from '../../../lib/auth-context';

type Phase = 'idle' | 'creating' | 'connecting' | 'finalizing' | 'done';

const PHASE_LABELS: Record<Exclude<Phase, 'idle' | 'done'>, string> = {
  creating: 'Creating project record…',
  connecting: 'Validating repository access and starting initial scan…',
  finalizing: 'Finalizing monitoring…',
};

/** Mirror of the backend URL policy (apps/api/src/services/repo_urls.py):
 *  only github.com HTTPS URLs or owner/repo shorthands. The backend remains
 *  the source of truth — this is just an early, actionable hint. */
function clientUrlError(raw: string): string | null {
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

/** Suggest a project name from the repository segment, e.g. acme/shop → shop. */
function deriveName(raw: string): string {
  const value = raw.trim().replace(/\.git\/?$/i, '').replace(/\/+$/, '');
  const https = value.match(/^https:\/\/github\.com\/[^/\s]+\/([^/\s]+)$/i);
  if (https) return https[1];
  const short = value.match(/^[A-Za-z0-9_.-]+\/([A-Za-z0-9_.-]+)$/);
  if (short) return short[1];
  return '';
}

/** Optional live website / health endpoint. Must be an absolute http(s) URL;
 *  this is the target RISE polls for 5xx during monitoring. Empty is allowed. */
function clientWebsiteError(raw: string): string | null {
  const value = raw.trim();
  if (!value) return null;
  let parsed: URL;
  try {
    parsed = new URL(value);
  } catch {
    return 'Enter an absolute URL, e.g. https://shop.example.com/health.';
  }
  if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
    return 'Use an http:// or https:// URL.';
  }
  return null;
}

function errorMessage(err: unknown, fallback: string) {
  return err instanceof ApiError || err instanceof Error ? err.message : fallback;
}

export default function NewProjectRepositoryFirst() {
  const router = useRouter();
  const { session } = useAuth();
  const token = session?.token || '';

  const [repoUrl, setRepoUrl] = useState('');
  const [name, setName] = useState('');
  const [nameTouched, setNameTouched] = useState(false);
  const [environment, setEnvironment] = useState('production');
  const [description, setDescription] = useState('');
  const [websiteUrl, setWebsiteUrl] = useState('');
  const [phase, setPhase] = useState<Phase>('idle');
  const [fieldError, setFieldError] = useState<string | null>(null);
  const [websiteError, setWebsiteError] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [createdProjectId, setCreatedProjectId] = useState<string | null>(null);
  const [duplicateProjectId, setDuplicateProjectId] = useState<string | null>(null);

  const busy = phase !== 'idle' && phase !== 'done';

  function onRepoUrlChange(value: string) {
    setRepoUrl(value);
    if (fieldError) setFieldError(null);
    // Auto-derive the project name until the user edits it by hand.
    if (!nameTouched) {
      const derived = deriveName(value);
      if (derived) setName(derived);
    }
  }

  async function onSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;

    const urlError = clientUrlError(repoUrl);
    if (urlError) {
      setFieldError(urlError);
      return;
    }
    const siteError = clientWebsiteError(websiteUrl);
    if (siteError) {
      setWebsiteError(siteError);
      return;
    }
    const trimmedName = name.trim();
    if (!trimmedName) {
      setFieldError(null);
      setFormError('Enter a project name, or fix the repository URL so one can be derived.');
      return;
    }

    setFieldError(null);
    setWebsiteError(null);
    setFormError(null);
    setDuplicateProjectId(null);

    let projectId: string | null = null;
    try {
      // 1. Project record.
      setPhase('creating');
      const trimmedDescription = description.trim();
      const trimmedWebsite = websiteUrl.trim();
      const project = await apiClient.createProject(token, {
        name: trimmedName,
        environment,
        ...(trimmedDescription ? { description: trimmedDescription } : {}),
        ...(trimmedWebsite ? { website_url: trimmedWebsite } : {}),
      });
      projectId = project.id;
      setCreatedProjectId(projectId);

      // 2. Live access validation + registration + initial scan queue
      //    (single backend call; rejects duplicates with 409). Empty branch
      //    means auto-discover the repository's actual default branch —
      //    never assume "main".
      setPhase('connecting');
      await apiClient.connectProjectRepo(token, projectId, repoUrl.trim(), '');

      // 3. Monitoring status. The scan itself keeps running server-side and
      //    the project page polls its real status — registration success
      //    never implies the scan has finished.
      setPhase('finalizing');
      await apiClient.finalizeProject(token, projectId);

      setPhase('done');
      router.push(`/projects/${projectId}`);
    } catch (err) {
      if (err instanceof ApiError && err.code === 'REPO_ALREADY_REGISTERED') {
        const existing = (err.details?.project_id as string | undefined) || null;
        setDuplicateProjectId(existing);
      }
      setFormError(errorMessage(err, 'Registration failed.'));
      setPhase('idle');
    }
  }

  const inputClass =
    'mt-1 w-full rounded-lg border border-[#CBD5E1] px-3 py-2 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#155EEF] focus-visible:ring-offset-1';
  const primaryButtonClass =
    'rounded-lg bg-[#155EEF] px-4 py-2 text-sm font-medium text-white hover:bg-[#1047C7] disabled:opacity-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#155EEF] focus-visible:ring-offset-2';

  return (
    <div className="min-h-screen bg-[#F8FAFC] text-[#0F172A]">
      <Navbar />
      <main className="mx-auto max-w-2xl px-4 py-8">
        <h1 className="text-2xl font-semibold">Add repository</h1>
        <p className="mt-1 text-sm text-[#475569]">
          Connect a GitHub repository. RISE creates the project, validates access,
          and starts an automatic security scan with continuous monitoring.
        </p>

        <form
          onSubmit={(e) => void onSubmit(e)}
          noValidate
          className="mt-6 rounded-lg border border-[#CBD5E1] bg-white p-6"
          aria-labelledby="add-repo-heading"
        >
          <h2 id="add-repo-heading" className="font-medium">Repository details</h2>

          <label className="mt-4 block text-sm font-medium" htmlFor="repo-url">
            Repository URL
            <input
              id="repo-url"
              value={repoUrl}
              onChange={(event) => onRepoUrlChange(event.target.value)}
              className={`${inputClass} ${fieldError ? 'border-[#B42318]' : ''}`}
              placeholder="https://github.com/acme/shop"
              required
              autoComplete="url"
              aria-invalid={fieldError ? true : undefined}
              aria-describedby={fieldError ? 'repo-url-error' : 'repo-url-hint'}
            />
          </label>
          {fieldError ? (
            <p id="repo-url-error" className="mt-1 text-sm text-[#B42318]" role="alert">
              {fieldError}
            </p>
          ) : (
            <p id="repo-url-hint" className="mt-1 text-xs text-[#475569]">
              github.com HTTPS URL or owner/repo. Public repositories work immediately;
              private ones use the server-side integration — never paste tokens here.
            </p>
          )}

          <label className="mt-4 block text-sm font-medium" htmlFor="project-name">
            Project name
            <input
              id="project-name"
              value={name}
              onChange={(event) => { setName(event.target.value); setNameTouched(true); }}
              className={inputClass}
              placeholder="shop"
              required
              aria-describedby="project-name-hint"
            />
          </label>
          <p id="project-name-hint" className="mt-1 text-xs text-[#475569]">
            Suggested from the repository name — editable.
          </p>

          <div className="mt-4 grid gap-4 sm:grid-cols-2">
            <label className="block text-sm font-medium" htmlFor="environment">
              Environment
              <select id="environment" value={environment} onChange={(event) => setEnvironment(event.target.value)} className={inputClass}>
                <option value="production">production</option>
                <option value="staging">staging</option>
                <option value="development">development</option>
              </select>
            </label>
            <label className="block text-sm font-medium" htmlFor="description">
              Description <span className="font-normal text-[#475569]">(optional)</span>
              <input
                id="description"
                value={description}
                onChange={(event) => setDescription(event.target.value)}
                className={inputClass}
                placeholder="What this project runs or owns"
              />
            </label>
          </div>

          <label className="mt-4 block text-sm font-medium" htmlFor="website-url">
            Live website / health URL <span className="font-normal text-[#475569]">(optional)</span>
            <input
              id="website-url"
              value={websiteUrl}
              onChange={(event) => { setWebsiteUrl(event.target.value); if (websiteError) setWebsiteError(null); }}
              className={`${inputClass} ${websiteError ? 'border-[#B42318]' : ''}`}
              placeholder="https://shop.example.com/health"
              autoComplete="url"
              aria-invalid={websiteError ? true : undefined}
              aria-describedby={websiteError ? 'website-url-error' : 'website-url-hint'}
            />
          </label>
          {websiteError ? (
            <p id="website-url-error" className="mt-1 text-sm text-[#B42318]" role="alert">
              {websiteError}
            </p>
          ) : (
            <p id="website-url-hint" className="mt-1 text-xs text-[#475569]">
              The live endpoint RISE polls for 5xx while monitoring. Leave blank if the
              project has no running site.
            </p>
          )}

          {busy && (
            <div className="mt-4 rounded-lg bg-[#E8F0FE] p-4 text-sm text-[#155EEF]" role="status" aria-live="polite">
              <p className="font-medium">{PHASE_LABELS[phase as keyof typeof PHASE_LABELS] || 'Working…'}</p>
              <p className="mt-1 text-xs">
                The initial scan is queued server-side after registration and keeps running
                after you leave this page — track its real status on the project page.
              </p>
            </div>
          )}

          {formError && (
            <div className="mt-4 rounded-lg border border-[#B42318] bg-white p-4 text-sm text-[#B42318]" role="alert">
              <p>{formError}</p>
              {duplicateProjectId && (
                <p className="mt-2">
                  This repository is already registered.{' '}
                  <Link href={`/projects/${duplicateProjectId}`} className="font-medium underline">
                    Open the existing project
                  </Link>
                  .
                </p>
              )}
              {createdProjectId && !duplicateProjectId && (
                <p className="mt-2">
                  The project record was created but the repository was not connected.{' '}
                  <Link href={`/projects/${createdProjectId}`} className="font-medium underline">
                    Open the project
                  </Link>{' '}
                  to retry or adjust settings.
                </p>
              )}
            </div>
          )}

          <div className="mt-6 flex flex-wrap items-center gap-3">
            <button type="submit" disabled={busy || !repoUrl.trim()} className={primaryButtonClass}>
              {busy ? 'Adding repository…' : 'Add & Scan Repository'}
            </button>
            <Link href="/projects" className="rounded-lg border border-[#CBD5E1] px-4 py-2 text-sm hover:bg-[#E8F0FE]">
              Cancel
            </Link>
          </div>

          <p className="mt-4 text-xs text-[#475569]">
            Advanced configuration (deploy/health configs, alert rules, secret references)
            stays available on the project Settings page after onboarding.
          </p>
        </form>
      </main>
    </div>
  );
}

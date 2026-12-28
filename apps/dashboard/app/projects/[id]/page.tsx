'use client';

import React, { useState } from 'react';
import Link from 'next/link';
import { useParams } from 'next/navigation';
import { Navbar } from '../../../components/navbar';
import { EmptyState } from '../../../components/shared/EmptyState';
import { CardSkeleton } from '../../../components/shared/CardSkeleton';
import { useProject } from '../../../lib/use-project';
import { useAuth } from '../../../lib/auth-context';
import { apiClient, ApiError } from '../../../lib/api-client';
import { clientUrlError } from '../../../lib/repo-url';
import { Activity, AlertCircle, RefreshCw, Pause, Play, GitBranch } from 'lucide-react';

const STATE_LABELS: Record<string, string> = {
  not_configured: 'Not configured',
  validating_access: 'Validating access',
  queued_for_scan: 'Queued for scanning',
  scan_in_progress: 'Initial scan in progress',
  monitoring_active: 'Monitoring active',
  scan_completed: 'Scan completed',
  scan_failed: 'Scan failed',
  monitoring_paused: 'Monitoring paused',
  access_lost: 'Repository access lost',
};

function errorMessage(err: unknown, fallback: string) {
  return err instanceof ApiError || err instanceof Error ? err.message : fallback;
}

// External scanners that did not complete (unavailable/error/timeout) for a
// scan, from stats.scanner_status recorded by the scan runner. Surfaced so a
// builtin-only or partial scan never reads as a full clean scan. Scanners the
// operator explicitly disabled report "skipped" and are not degradation.
function degradedScanners(stats?: Record<string, any> | null): string[] {
  const scanners = stats?.scanner_status?.scanners;
  if (!scanners || typeof scanners !== 'object') return [];
  return Object.entries(scanners)
    .filter(([, e]: [string, any]) => e?.state && e.state !== 'ok' && e.state !== 'skipped')
    .map(([name, e]: [string, any]) => `${name} (${e.state})`);
}

export default function ProjectDashboard() {
  const params = useParams<{ id: string }>();
  const id = params.id;
  const { session } = useAuth();
  const token = session?.token || '';
  const { project, incidents, health, scans, findings, monitoring, loading, error, partialError, refresh } =
    useProject(id, token);
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [sevFilter, setSevFilter] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  // Connect/retry form (shown when no repo is connected — e.g. onboarding
  // failed partway and left this project without a repository).
  const [connectUrl, setConnectUrl] = useState('');
  const [connectError, setConnectError] = useState<string | null>(null);
  const [connecting, setConnecting] = useState(false);

  async function onConnectRepo(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (connecting) return;
    const urlError = clientUrlError(connectUrl);
    if (urlError) {
      setConnectError(urlError);
      return;
    }
    setConnectError(null);
    setConnecting(true);
    try {
      // Empty branch = auto-discover the repo's actual default branch.
      await apiClient.connectProjectRepo(token, id, connectUrl.trim(), '');
      await apiClient.finalizeProject(token, id);
      setConnectUrl('');
      await refresh();
    } catch (err) {
      setConnectError(errorMessage(err, 'Could not connect repository.'));
    } finally {
      setConnecting(false);
    }
  }

  const sectionLinks = [
    { slug: 'incidents', label: `Incidents (${incidents.length})`, href: `/projects/${id}#incidents` },
    { slug: 'scans', label: `Scans (${scans.length})`, href: `/projects/${id}#scans` },
    { slug: 'findings', label: `Findings (${findings.length})`, href: `/projects/${id}#findings` },
    { slug: 'services', label: 'Services', href: `/projects/${id}/services` },
    { slug: 'deployments', label: 'Deployments', href: `/projects/${id}/deployments` },
    { slug: 'metrics', label: 'Metrics', href: `/projects/${id}/metrics` },
    { slug: 'logs', label: 'Logs', href: `/projects/${id}/logs` },
    { slug: 'resources', label: 'Resources', href: `/projects/${id}/resources` },
    { slug: 'security', label: 'Security', href: `/projects/${id}/security` },
    { slug: 'insights', label: 'Insights', href: `/projects/${id}/insights` },
    { slug: 'settings', label: 'Settings', href: `/projects/${id}/settings` },
  ];

  async function runAction(fn: () => Promise<unknown>, fallback: string) {
    setBusy(true);
    setActionError(null);
    try {
      await fn();
      await refresh();
    } catch (err) {
      setActionError(errorMessage(err, fallback));
    } finally {
      setBusy(false);
    }
  }

  const filteredIncidents = incidents.filter((inc) => {
    if (sevFilter && inc.severity !== sevFilter) return false;
    if (statusFilter && inc.status !== statusFilter) return false;
    return true;
  });

  const openFindings = findings.filter((f) => f.status === 'open');
  const sevCounts: Record<string, number> = {};
  for (const f of openFindings) sevCounts[f.severity] = (sevCounts[f.severity] || 0) + 1;

  return (
    <div className="min-h-screen bg-[#F8FAFC] text-[#0F172A]">
      <Navbar />
      <main className="mx-auto max-w-5xl px-4 py-8">
        {loading ? <div className="grid gap-4"><CardSkeleton /></div>
          : error || !project ? (
            <div className="rounded-lg border border-[#CBD5E1] bg-white p-6" role="alert">
              <p className="font-medium">Could not load project</p>
              <p className="mt-1 text-sm text-[#475569]">{error}</p>
              <button onClick={() => void refresh()} className="mt-4 rounded-lg border border-[#CBD5E1] px-4 py-2 text-sm hover:bg-[#E8F0FE]">
                Retry
              </button>
            </div>
          ) : (
            <>
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <h1 className="text-2xl font-semibold">{project.name}</h1>
                  <p className="mt-1 text-sm text-[#475569]">{project.environment} · {project.status}</p>
                </div>
                <div className="flex flex-wrap gap-2">
                  <button
                    disabled={busy}
                    onClick={() => void runAction(() => apiClient.rescanProject(token, id), 'Rescan failed.')}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-[#155EEF] px-3 py-1.5 text-sm font-medium text-white hover:bg-[#1047C7] disabled:opacity-50"
                  >
                    <RefreshCw size={14} /> {busy ? 'Working…' : 'Rescan'}
                  </button>
                  {project.monitoring_enabled === false ? (
                    <button
                      disabled={busy}
                      onClick={() => void runAction(() => apiClient.resumeMonitoring(token, id), 'Resume failed.')}
                      className="inline-flex items-center gap-1.5 rounded-lg border border-[#CBD5E1] px-3 py-1.5 text-sm hover:bg-[#E8F0FE] disabled:opacity-50"
                    >
                      <Play size={14} /> Resume
                    </button>
                  ) : (
                    <button
                      disabled={busy}
                      onClick={() => void runAction(() => apiClient.pauseMonitoring(token, id), 'Pause failed.')}
                      className="inline-flex items-center gap-1.5 rounded-lg border border-[#CBD5E1] px-3 py-1.5 text-sm hover:bg-[#E8F0FE] disabled:opacity-50"
                    >
                      <Pause size={14} /> Pause
                    </button>
                  )}
                  <Link href="/projects" className="rounded-lg border border-[#CBD5E1] px-3 py-1.5 text-sm hover:bg-[#E8F0FE]">
                    All projects
                  </Link>
                </div>
              </div>

              {actionError && (
                <div className="mt-4 rounded-lg border border-[#B42318] bg-white p-4 text-sm text-[#B42318]" role="alert">
                  {actionError}
                </div>
              )}

              {partialError && (
                <div className="mt-4 rounded-lg border border-[#B45309] bg-white p-4 text-sm text-[#B45309]" role="alert">
                  {partialError} Displayed sections may be incomplete.
                </div>
              )}

              {monitoring && (
                <div className="mt-4 rounded-lg border border-[#CBD5E1] bg-white p-4 text-sm" role="status">
                  <span className="font-medium">{STATE_LABELS[monitoring.state] || monitoring.state}</span>
                  {monitoring.last_scan && (
                    <span className="ml-2 text-[#475569]">
                      Last scan {monitoring.last_scan.status}
                      {monitoring.last_scan.commit_sha ? ` · ${monitoring.last_scan.commit_sha.slice(0, 8)}` : ''}
                      {typeof monitoring.last_scan.findings_count === 'number' ? ` · ${monitoring.last_scan.findings_count} findings` : ''}
                      {degradedScanners(monitoring.last_scan.stats).length > 0 ? ` · scanners did not complete: ${degradedScanners(monitoring.last_scan.stats).join(', ')}` : ''}
                    </span>
                  )}
                  {monitoring.last_error && (
                    <span className="ml-2 text-[#B42318]">{monitoring.last_error}</span>
                  )}
                  {monitoring.consecutive_failures > 0 && (
                    <span className="ml-2 text-[#B45309]">{monitoring.consecutive_failures} consecutive failures</span>
                  )}
                </div>
              )}

              <nav className="mt-4 flex flex-wrap gap-2 text-sm" aria-label="Project sections">
                {sectionLinks.map(({ slug, label, href }) => (
                  <Link key={slug} href={href} className="rounded-lg border border-[#CBD5E1] bg-white px-3 py-1.5 hover:bg-[#E8F0FE]">
                    {label}
                  </Link>
                ))}
              </nav>

              <div className="mt-6 grid gap-4 md:grid-cols-2">
                <section className="rounded-lg border border-[#CBD5E1] bg-white p-5">
                  <h2 className="font-medium">Repository</h2>
                  {project.repo_url ? (
                    <p className="mt-2 flex items-center gap-1.5 text-sm">
                      <GitBranch size={14} />
                      <span className="break-all">{project.repo_url} <span className="text-[#475569]">({project.default_branch})</span></span>
                    </p>
                  ) : (
                    <div className="mt-2">
                      <p className="text-sm text-[#475569]">
                        No repo connected yet.{project.last_error ? ` Last attempt: ${project.last_error}` : ''}
                      </p>
                      <form onSubmit={onConnectRepo} className="mt-3 space-y-2">
                        <label htmlFor="connect-repo-url" className="block text-xs font-medium text-[#475569]">
                          Repository URL
                        </label>
                        <input
                          id="connect-repo-url"
                          type="text"
                          value={connectUrl}
                          onChange={(e) => { setConnectUrl(e.target.value); if (connectError) setConnectError(null); }}
                          placeholder="https://github.com/owner/repo or owner/repo"
                          className="w-full rounded-lg border border-[#CBD5E1] px-3 py-2 text-sm"
                        />
                        {connectError && (
                          <p className="text-sm text-[#B42318]" role="alert">{connectError}</p>
                        )}
                        <button
                          type="submit"
                          disabled={connecting || !connectUrl.trim()}
                          className="rounded-lg bg-[#155EEF] px-4 py-2 text-sm font-medium text-white disabled:opacity-50"
                        >
                          {connecting ? 'Connecting…' : 'Connect repository & scan'}
                        </button>
                      </form>
                    </div>
                  )}
                  {project.last_commit_sha && (
                    <p className="mt-1 font-mono text-xs text-[#475569]">HEAD {project.last_commit_sha.slice(0, 12)}</p>
                  )}
                  <h2 className="mt-6 font-medium">Health</h2>
                  {health ? (
                    <div className="mt-2 text-sm">
                      <span className={`inline-block rounded-full px-2.5 py-0.5 text-xs font-semibold ${health.status === 'healthy' ? 'bg-[#E8F0FE] text-[#15803D]' : health.status === 'unavailable' ? 'bg-[#E8F0FE] text-[#475569]' : 'bg-[#E8F0FE] text-[#B45309]'}`}>
                        {health.status}
                      </span>
                      <p className="mt-2 text-xs text-[#475569]">Captured {health.captured_at}</p>
                    </div>
                  ) : (
                    <EmptyState
                      icon={Activity}
                      theme="light"
                      title="No telemetry yet"
                      description="Health snapshots appear once the Prometheus stack scrapes this project. Nothing is synthesized meanwhile."
                    />
                  )}
                </section>

                <section id="incidents" className="rounded-lg border border-[#CBD5E1] bg-white p-5">
                  <div className="flex items-center justify-between gap-3">
                    <h2 className="font-medium">Project incidents ({filteredIncidents.length})</h2>
                    <div className="flex gap-1.5 text-xs">
                      <select aria-label="Filter by severity" value={sevFilter} onChange={(e) => setSevFilter(e.target.value)} className="rounded-lg border border-[#CBD5E1] px-2 py-1">
                        <option value="">All severities</option>
                        <option value="SEV1">SEV1</option>
                        <option value="SEV2">SEV2</option>
                        <option value="SEV3">SEV3</option>
                        <option value="SEV4">SEV4</option>
                      </select>
                      <select aria-label="Filter by status" value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)} className="rounded-lg border border-[#CBD5E1] px-2 py-1">
                        <option value="">All statuses</option>
                        <option value="open">open</option>
                        <option value="investigating">investigating</option>
                        <option value="awaiting_approval">awaiting approval</option>
                        <option value="resolved">resolved</option>
                      </select>
                    </div>
                  </div>
                  {Object.keys(sevCounts).length > 0 && (
                    <p className="mt-2 text-xs text-[#475569]">
                      Open by severity: {Object.entries(sevCounts).map(([s, n]) => `${s}: ${n}`).join(' · ')}
                    </p>
                  )}
                  {filteredIncidents.length === 0 ? (
                    <EmptyState
                      icon={AlertCircle}
                      theme="light"
                      title="No incidents for this project"
                      description="Detection opens incidents here from repository scans and live telemetry. Zero rows means zero detected — not missing data."
                    />
                  ) : (
                    <ul className="mt-3 space-y-2">
                      {filteredIncidents.slice(0, 10).map((inc) => (
                        <li key={inc.id} className="rounded-lg border border-[#CBD5E1] p-3 text-sm">
                          <Link href={`/incidents/${inc.id}`} className="font-medium text-[#155EEF] hover:underline">
                            {inc.title}
                          </Link>
                          <p className="mt-0.5 text-xs text-[#475569]">{inc.severity} · {inc.status}</p>
                        </li>
                      ))}
                    </ul>
                  )}
                </section>
              </div>

              <section id="scans" className="mt-4 rounded-lg border border-[#CBD5E1] bg-white p-5">
                <h2 className="font-medium">Scan history ({scans.length})</h2>
                {scans.length === 0 ? (
                  <p className="mt-2 text-sm text-[#475569]">No scans yet. Connect a repository to start the initial scan.</p>
                ) : (
                  <ul className="mt-3 space-y-2 text-sm">
                    {scans.slice(0, 10).map((s) => (
                      <li key={s.id} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[#CBD5E1] p-3">
                        <span>
                          <span className="font-medium">{s.trigger}</span>
                          {' · '}{s.status}
                          {s.commit_sha ? <span className="font-mono text-xs text-[#475569]"> · {s.commit_sha.slice(0, 8)}</span> : null}
                          {typeof s.findings_count === 'number' ? ` · ${s.findings_count} findings (${s.new_findings_count} new)` : null}
                        </span>
                        {degradedScanners(s.stats).length > 0 && (
                          <span className="text-xs text-[#B45309]">
                            Scanners did not complete: {degradedScanners(s.stats).join(', ')}
                          </span>
                        )}
                        {s.error && <span className="text-xs text-[#B42318]">{s.error}</span>}
                      </li>
                    ))}
                  </ul>
                )}
              </section>

              <section id="findings" className="mt-4 rounded-lg border border-[#CBD5E1] bg-white p-5">
                <h2 className="font-medium">Findings ({findings.length})</h2>
                {findings.length === 0 ? (
                  <p className="mt-2 text-sm text-[#475569]">No findings recorded for this repository.</p>
                ) : (
                  <ul className="mt-3 space-y-2 text-sm">
                    {findings.slice(0, 15).map((f) => (
                      <li key={f.id} className="rounded-lg border border-[#CBD5E1] p-3">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <span className="font-medium">{f.title}</span>
                          <span className="text-xs text-[#475569]">{f.severity} · {f.category} · {f.status}</span>
                        </div>
                        <p className="mt-1 text-xs text-[#475569]">
                          {f.file_path}{f.line_start ? `:${f.line_start}` : ''} · rule {f.rule_id}
                          {f.first_seen_at ? ` · first seen ${f.first_seen_at.slice(0, 10)}` : ''}
                        </p>
                        {f.incident_id && (
                          <Link href={`/incidents/${f.incident_id}`} className="mt-1 inline-block text-xs font-medium text-[#155EEF] hover:underline">
                            View incident
                          </Link>
                        )}
                      </li>
                    ))}
                  </ul>
                )}
              </section>
            </>
          )}
      </main>
    </div>
  );
}

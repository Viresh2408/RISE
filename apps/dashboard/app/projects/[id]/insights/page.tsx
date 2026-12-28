'use client';

import React, { useEffect, useState } from 'react';
import Link from 'next/link';
import { useParams } from 'next/navigation';
import { Navbar } from '../../../../components/navbar';
import { EmptyState } from '../../../../components/shared/EmptyState';
import { CardSkeleton } from '../../../../components/shared/CardSkeleton';
import { apiClient, ApiError } from '../../../../lib/api-client';
import { useAuth } from '../../../../lib/auth-context';
import type { IncidentDTO, ProjectNarrativeDTO } from '../../../../lib/types';
import { Lightbulb, RefreshCw, Sparkles } from 'lucide-react';

export default function ProjectInsights() {
  const { id } = useParams<{ id: string }>();
  const { session, hasRole } = useAuth();
  const [incidents, setIncidents] = useState<IncidentDTO[]>([]);
  const [alerts, setAlerts] = useState<{ state: string }[]>([]);
  const [findings, setFindings] = useState<{ severity: string }[]>([]);
  const [narrative, setNarrative] = useState<ProjectNarrativeDTO | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [generating, setGenerating] = useState(false);
  const [narrativeError, setNarrativeError] = useState<string | null>(null);

  useEffect(() => {
    (async () => {
      const token = session?.token || '';
      try {
        const [inc, al, fi] = await Promise.all([
          apiClient.listIncidents(token, { projectId: id }),
          apiClient.listProjectAlerts(token, id),
          apiClient.listSecurityFindings(token, id),
        ]);
        setIncidents(inc || []);
        setAlerts(al || []);
        setFindings(fi || []);
      } catch (err) {
        setError(err instanceof Error ? err.message : 'Could not load insights.');
      } finally {
        setLoading(false);
      }

      try {
        setNarrative(await apiClient.getProjectNarrative(token, id));
      } catch (err) {
        setNarrative(null);
        setNarrativeError(
          err instanceof ApiError ? err.message : 'Could not load the cached narrative.'
        );
      }
    })();
  }, [id, session?.token]);

  async function generate() {
    setGenerating(true);
    setNarrativeError(null);
    try {
      setNarrative(
        await apiClient.generateProjectNarrative(session?.token || '', id, true)
      );
    } catch (err) {
      setNarrativeError(
        err instanceof ApiError ? err.message : 'Could not generate the narrative.'
      );
    } finally {
      setGenerating(false);
    }
  }

  const byStatus: Record<string, number> = {};
  for (const i of incidents) byStatus[i.status] = (byStatus[i.status] || 0) + 1;
  const hasNarrative = Boolean(narrative?.narrative);

  return (
    <div className="min-h-screen bg-[#F8FAFC] text-[#0F172A]">
      <Navbar />
      <main className="mx-auto max-w-5xl px-4 py-8">
        <Link href={`/projects/${id}`} className="text-sm text-[#155EEF] hover:underline">
          &larr; Project
        </Link>
        <h1 className="mt-2 text-2xl font-semibold">Insights</h1>
        <p className="mt-1 text-sm text-[#475569]">
          Counts computed from live project rows. Narrative prose is cached and labeled with the
          evidence it was generated from.
        </p>
        {loading ? (
          <div className="mt-6 grid gap-4"><CardSkeleton /></div>
        ) : error ? (
          <div className="mt-6 rounded-lg border border-[#CBD5E1] bg-white p-6" role="alert">
            <p className="font-medium">Could not load insights</p>
            <p className="mt-1 text-sm text-[#475569]">{error}</p>
          </div>
        ) : (
          <>
            <section className="mt-6 rounded-lg border border-[#CBD5E1] bg-white p-5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <Sparkles size={16} className="text-[#155EEF]" />
                  <h2 className="font-medium">Narrative</h2>
                </div>
                {hasRole('engineer') && (
                  <button
                    onClick={() => void generate()}
                    disabled={generating}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-[#CBD5E1] px-3 py-1.5 text-xs font-medium hover:bg-[#E8F0FE] disabled:opacity-50"
                  >
                    <RefreshCw size={12} className={generating ? 'animate-spin' : ''} />
                    {generating ? 'Generating…' : hasNarrative ? 'Refresh' : 'Generate narrative'}
                  </button>
                )}
              </div>

              {narrativeError && (
                <p className="mt-3 rounded-lg border border-[#B42318] bg-[#FEE4E2] p-3 text-sm text-[#B42318]" role="alert">
                  {narrativeError}
                </p>
              )}

              {hasNarrative ? (
                <div className="mt-3 space-y-3 text-sm">
                  {narrative?.stale && (
                    <p className="rounded-lg border border-[#B45309] bg-[#FEF3C7] p-2.5 text-xs text-[#B45309]" role="status">
                      Telemetry changed since this narrative was generated. It may no longer reflect
                      the current project state.
                    </p>
                  )}
                  <p className="whitespace-pre-line text-[#0F172A]">{narrative?.narrative}</p>
                  {narrative && narrative.observations.length > 0 && (
                    <ul className="list-disc space-y-1 pl-5 text-[#475569]">
                      {narrative.observations.map((item, idx) => (
                        <li key={idx}>{item}</li>
                      ))}
                    </ul>
                  )}
                  <p className="text-xs text-[#475569]">
                    {narrative?.status === 'cached' ? 'Cached' : 'Generated'}
                    {narrative?.generated_at ? ` · ${narrative.generated_at}` : ''}
                    {' · evidence hash '}
                    <span className="font-mono">{narrative?.input_hash?.slice(0, 12)}</span>
                  </p>
                </div>
              ) : (
                <p className="mt-3 text-sm text-[#475569]">
                  No narrative is cached for this project yet.
                  {hasRole('engineer')
                    ? ' Generate one from the stored project evidence above.'
                    : ' Ask an engineer to generate one.'}
                </p>
              )}
            </section>

            {incidents.length === 0 && alerts.length === 0 && findings.length === 0 ? (
              <div className="mt-6">
                <EmptyState
                  icon={Lightbulb}
                  theme="light"
                  title="Nothing to summarize yet"
                  description="Insights build up as incidents, alerts, and findings accumulate."
                />
              </div>
            ) : (
              <div className="mt-6 grid gap-4 md:grid-cols-3">
                <section className="rounded-lg border border-[#CBD5E1] bg-white p-5 text-sm">
                  <h2 className="font-medium">Incidents by status</h2>
                  <ul className="mt-2 space-y-1 text-[#475569]">
                    {Object.entries(byStatus).map(([s, n]) => <li key={s}>{s}: {n}</li>)}
                  </ul>
                </section>
                <section className="rounded-lg border border-[#CBD5E1] bg-white p-5 text-sm">
                  <h2 className="font-medium">Firing alerts</h2>
                  <p className="mt-2 text-2xl font-semibold">{alerts.filter((a) => a.state === 'firing').length}</p>
                  <p className="text-xs text-[#475569]">{alerts.length} total alert records</p>
                </section>
                <section className="rounded-lg border border-[#CBD5E1] bg-white p-5 text-sm">
                  <h2 className="font-medium">Security findings</h2>
                  <p className="mt-2 text-2xl font-semibold">{findings.length}</p>
                  <p className="text-xs text-[#475569]">open finding records</p>
                </section>
              </div>
            )}
          </>
        )}
      </main>
    </div>
  );
}

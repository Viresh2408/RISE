'use client';

import React, { useEffect, useState } from 'react';
import Link from 'next/link';
import { useParams } from 'next/navigation';
import { Navbar } from '../../../../components/navbar';
import { EmptyState } from '../../../../components/shared/EmptyState';
import { CardSkeleton } from '../../../../components/shared/CardSkeleton';
import { apiClient } from '../../../../lib/api-client';
import { useAuth } from '../../../../lib/auth-context';
import type { IncidentDTO } from '../../../../lib/types';
import { Lightbulb } from 'lucide-react';

export default function ProjectInsights() {
  const { id } = useParams<{ id: string }>();
  const { session } = useAuth();
  const [incidents, setIncidents] = useState<IncidentDTO[]>([]);
  const [alerts, setAlerts] = useState<{ state: string }[]>([]);
  const [findings, setFindings] = useState<{ severity: string }[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    (async () => {
      try {
        const token = session?.token || '';
        const [inc, al, fi] = await Promise.all([
          apiClient.listIncidents(token, { projectId: id }),
          apiClient.listProjectAlerts(token, id),
          apiClient.listSecurityFindings(token, id),
        ]);
        setIncidents(inc || []); setAlerts(al || []); setFindings(fi || []);
      } catch (err) {
        setError(err instanceof Error ? err.message : 'Could not load insights.');
      } finally { setLoading(false); }
    })();
  }, [id, session?.token]);

  const byStatus: Record<string, number> = {};
  for (const i of incidents) byStatus[i.status] = (byStatus[i.status] || 0) + 1;

  return (
    <div className="min-h-screen bg-[#F8FAFC] text-[#0F172A]">
      <Navbar />
      <main className="mx-auto max-w-5xl px-4 py-8">
        <Link href={`/projects/${id}`} className="text-sm text-[#155EEF] hover:underline">← Project</Link>
        <h1 className="mt-2 text-2xl font-semibold">Insights</h1>
        <p className="mt-1 text-sm text-[#475569]">Counts computed from live project rows — never estimated.</p>
        {loading ? <div className="mt-6 grid gap-4"><CardSkeleton /></div>
          : error ? <div className="mt-6 rounded-lg border border-[#CBD5E1] bg-white p-6" role="alert"><p className="font-medium">Could not load insights</p><p className="mt-1 text-sm text-[#475569]">{error}</p></div>
          : incidents.length === 0 && alerts.length === 0 && findings.length === 0
            ? <div className="mt-6"><EmptyState icon={Lightbulb} theme="light" title="Nothing to summarize yet" description="Insights build up as incidents, alerts, and findings accumulate." /></div>
            : <div className="mt-6 grid gap-4 md:grid-cols-3">
              <section className="rounded-lg border border-[#CBD5E1] bg-white p-5 text-sm">
                <h2 className="font-medium">Incidents by status</h2>
                <ul className="mt-2 space-y-1 text-[#475569]">{Object.entries(byStatus).map(([s, n]) => <li key={s}>{s}: {n}</li>)}</ul>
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
            </div>}
      </main>
    </div>
  );
}

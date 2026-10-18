'use client';

import React, { useEffect, useState } from 'react';
import Link from 'next/link';
import { useParams } from 'next/navigation';
import { Navbar } from '../../../../components/navbar';
import { EmptyState } from '../../../../components/shared/EmptyState';
import { CardSkeleton } from '../../../../components/shared/CardSkeleton';
import { apiClient, ApiError } from '../../../../lib/api-client';
import { useAuth } from '../../../../lib/auth-context';
import { Activity } from 'lucide-react';

interface Snap { id: string; status: string; captured_at: string; summary: Record<string, any> }

export default function ProjectMetrics() {
  const { id } = useParams<{ id: string }>();
  const { session } = useAuth();
  const [items, setItems] = useState<Snap[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    (async () => {
      try {
        setItems(await apiClient.getHealthHistory(session?.token || '', id));
      } catch (err) {
        setItems([]);
        setError(err instanceof ApiError ? err.message : 'Could not load metrics.');
      } finally { setLoading(false); }
    })();
  }, [id, session?.token]);

  return (
    <div className="min-h-screen bg-[#F8FAFC] text-[#0F172A]">
      <Navbar />
      <main className="mx-auto max-w-5xl px-4 py-8">
        <Link href={`/projects/${id}`} className="text-sm text-[#155EEF] hover:underline">← Project</Link>
        <h1 className="mt-2 text-2xl font-semibold">Metrics</h1>
        <p className="mt-1 text-sm text-[#475569]">Health-snapshot aggregates from Prometheus read-through. Raw samples stay in Prometheus; nothing here is synthesized.</p>
        {loading ? <div className="mt-6 grid gap-4"><CardSkeleton /></div>
          : error ? <div className="mt-6 rounded-lg border border-[#CBD5E1] bg-white p-6" role="alert"><p className="font-medium">Could not load metrics</p><p className="mt-1 text-sm text-[#475569]">{error}</p></div>
          : items.length === 0 ? <div className="mt-6"><EmptyState icon={Activity} theme="light" title="No metrics yet" description="Snapshots appear once the telemetry stack scrapes this project." /></div>
          : <ul className="mt-6 grid gap-3">{items.map((s) => (
            <li key={s.id} className="rounded-lg border border-[#CBD5E1] bg-white p-4 text-sm">
              <span className="font-medium">{s.status}</span>
              <span className="ml-2 text-xs text-[#475569]">{s.captured_at}</span>
              {s.summary?.series_count !== undefined && <span className="ml-2 text-xs text-[#475569]">{s.summary.series_count} series</span>}
            </li>))}</ul>}
      </main>
    </div>
  );
}

'use client';

import React, { useState } from 'react';
import Link from 'next/link';
import { useParams } from 'next/navigation';
import { Navbar } from '../../../../components/navbar';
import { EmptyState } from '../../../../components/shared/EmptyState';
import { apiClient, ApiError } from '../../../../lib/api-client';
import { useAuth } from '../../../../lib/auth-context';
import { ScrollText } from 'lucide-react';

export default function ProjectLogs() {
  const { id } = useParams<{ id: string }>();
  const { session } = useAuth();
  const [query, setQuery] = useState('{job="rise"}');
  const [entries, setEntries] = useState<any[]>([]);
  const [unavailable, setUnavailable] = useState<string | null>(null);
  const [ran, setRan] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function run() {
    setBusy(true); setError(null);
    try {
      const res = await apiClient.queryProjectLogs(session?.token || '', id, query);
      setEntries(res.entries || []);
      setUnavailable(res.unavailable || null);
      setRan(true);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Log query failed.');
    } finally { setBusy(false); }
  }

  return (
    <div className="min-h-screen bg-[#F8FAFC] text-[#0F172A]">
      <Navbar />
      <main className="mx-auto max-w-5xl px-4 py-8">
        <Link href={`/projects/${id}`} className="text-sm text-[#155EEF] hover:underline">← Project</Link>
        <h1 className="mt-2 text-2xl font-semibold">Logs</h1>
        <p className="mt-1 text-sm text-[#475569]">Loki read-through. Raw logs stay in Loki; only query references cross the API.</p>
        <div className="mt-4 flex gap-2">
          <input value={query} onChange={(e) => setQuery(e.target.value)} className="w-full rounded-lg border border-[#CBD5E1] bg-white px-3 py-2 font-mono text-sm" aria-label="LogQL query" />
          <button disabled={busy} onClick={() => void run()} className="rounded-lg bg-[#155EEF] px-4 py-2 text-sm font-medium text-white hover:bg-[#1047C7] disabled:opacity-50">
            {busy ? 'Querying…' : 'Run'}
          </button>
        </div>
        {error && <div className="mt-4 rounded-lg border border-[#CBD5E1] bg-white p-4 text-sm" role="alert">{error}</div>}
        {unavailable && <div className="mt-4 rounded-lg border border-[#CBD5E1] bg-white p-4 text-sm text-[#475569]" role="status">Loki unavailable — {unavailable}. No logs fabricated.</div>}
        {ran && !unavailable && entries.length === 0 && <div className="mt-4"><EmptyState icon={ScrollText} theme="light" title="No log entries" description="The query ran and Loki returned nothing in range." /></div>}
        {entries.length > 0 && <pre className="mt-4 overflow-auto rounded-lg border border-[#CBD5E1] bg-white p-4 font-mono text-xs">{JSON.stringify(entries.slice(0, 20), null, 2)}</pre>}
      </main>
    </div>
  );
}

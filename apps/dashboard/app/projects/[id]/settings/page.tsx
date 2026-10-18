'use client';

import React, { useEffect, useState } from 'react';
import Link from 'next/link';
import { useParams } from 'next/navigation';
import { Navbar } from '../../../../components/navbar';
import { EmptyState } from '../../../../components/shared/EmptyState';
import { CardSkeleton } from '../../../../components/shared/CardSkeleton';
import { apiClient, ApiError } from '../../../../lib/api-client';
import { useAuth } from '../../../../lib/auth-context';
import { Settings2 } from 'lucide-react';

interface Rule { id: string; metric?: string; condition?: string; channel?: string; comparator?: string; threshold?: number; target?: string }
interface Sec { key: string; provider: string; reference: string }

export default function ProjectSettings() {
  const { id } = useParams<{ id: string }>();
  const { session } = useAuth();
  const token = session?.token || '';
  const [alertRules, setAlertRules] = useState<Rule[]>([]);
  const [notifRules, setNotifRules] = useState<Rule[]>([]);
  const [secrets, setSecrets] = useState<Sec[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [metric, setMetric] = useState('http_errors');
  const [threshold, setThreshold] = useState('5');

  async function load() {
    setLoading(true); setError(null);
    try {
      const [ar, nr, sec] = await Promise.all([
        apiClient.listAlertRules(token, id),
        apiClient.listNotificationRules(token, id),
        apiClient.listProjectSecrets(token, id),
      ]);
      setAlertRules(ar || []); setNotifRules(nr || []); setSecrets(sec || []);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Could not load settings.');
    } finally { setLoading(false); }
  }

  useEffect(() => { void load(); // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id]);

  async function addRule() {
    setFormError(null);
    try {
      await apiClient.createAlertRule(token, id, { metric, comparator: '>', threshold: Number(threshold) });
      await load();
    } catch (err) {
      setFormError(err instanceof ApiError ? err.message : 'Could not create rule.');
    }
  }

  return (
    <div className="min-h-screen bg-[#F8FAFC] text-[#0F172A]">
      <Navbar />
      <main className="mx-auto max-w-5xl px-4 py-8">
        <Link href={`/projects/${id}`} className="text-sm text-[#155EEF] hover:underline">← Project</Link>
        <h1 className="mt-2 flex items-center gap-2 text-2xl font-semibold"><Settings2 size={22} /> Settings</h1>
        {loading ? <div className="mt-6 grid gap-4"><CardSkeleton /></div>
          : error ? <div className="mt-6 rounded-lg border border-[#CBD5E1] bg-white p-6" role="alert"><p className="font-medium">Could not load settings</p><p className="mt-1 text-sm text-[#475569]">{error}</p></div>
          : <>
            <section className="mt-6 rounded-lg border border-[#CBD5E1] bg-white p-5">
              <h2 className="font-medium">Alert rules</h2>
              {alertRules.length === 0
                ? <div className="mt-3"><EmptyState icon={Settings2} theme="light" title="No alert rules" description="The detection loop has nothing to evaluate until you add one." /></div>
                : <ul className="mt-3 space-y-2 text-sm">{alertRules.map((r) => <li key={r.id} className="rounded-lg border border-[#CBD5E1] p-3">{r.metric} {r.comparator} {r.threshold}</li>)}</ul>}
              <div className="mt-4 flex flex-wrap gap-2">
                <input value={metric} onChange={(e) => setMetric(e.target.value)} className="rounded-lg border border-[#CBD5E1] px-3 py-2 text-sm" aria-label="Metric" />
                <input value={threshold} onChange={(e) => setThreshold(e.target.value)} className="w-28 rounded-lg border border-[#CBD5E1] px-3 py-2 text-sm" aria-label="Threshold" />
                <button onClick={() => void addRule()} className="rounded-lg bg-[#155EEF] px-4 py-2 text-sm font-medium text-white hover:bg-[#1047C7]">Add rule</button>
              </div>
              {formError && <p className="mt-2 text-sm text-[#B42318]" role="alert">{formError}</p>}
            </section>
            <section className="mt-4 rounded-lg border border-[#CBD5E1] bg-white p-5">
              <h2 className="font-medium">Notification rules ({notifRules.length})</h2>
              <ul className="mt-3 space-y-2 text-sm">{notifRules.map((r) => <li key={r.id} className="rounded-lg border border-[#CBD5E1] p-3">{r.condition} → {r.channel} {r.target}</li>)}</ul>
            </section>
            <section className="mt-4 rounded-lg border border-[#CBD5E1] bg-white p-5">
              <h2 className="font-medium">Secrets (references only)</h2>
              <p className="mt-1 text-xs text-[#475569]">RISE stores pointers — name, provider, ARN/vault-path — never values.</p>
              <ul className="mt-3 space-y-2 font-mono text-sm">{secrets.map((s) => <li key={s.key} className="rounded-lg border border-[#CBD5E1] p-3">{s.key} · {s.provider} · {s.reference}</li>)}</ul>
              {secrets.length === 0 && <p className="mt-3 text-sm text-[#475569]">No secret references registered.</p>}
            </section>
          </>}
      </main>
    </div>
  );
}

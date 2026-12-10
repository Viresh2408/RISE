'use client';

import React, { useEffect, useState } from 'react';
import Link from 'next/link';
import { useParams } from 'next/navigation';
import { Navbar } from '../../../components/navbar';
import { CardSkeleton } from '../../../components/shared/CardSkeleton';
import { apiClient, ApiError } from '../../../lib/api-client';
import { useAuth } from '../../../lib/auth-context';
import { BellRing } from 'lucide-react';

interface AlertDetail {
  id: string;
  project_id: string;
  project_name: string;
  rule_id: string;
  state: string;
  started_at: string;
  resolved_at: string | null;
  rule: {
    id: string;
    metric: string;
    comparator: string;
    threshold: number;
    duration_s: number;
    severity: string;
    active: boolean;
  };
}

const STATE_STYLES: Record<string, string> = {
  firing: 'bg-[#FEE4E2] text-[#B42318]',
  pending: 'bg-[#FEF3C7] text-[#B45309]',
  resolved: 'bg-[#DCFCE7] text-[#15803D]',
};

export default function AlertDetailPage() {
  const { alertId } = useParams<{ alertId: string }>();
  const { session } = useAuth();
  const [alert, setAlert] = useState<AlertDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    (async () => {
      try {
        setAlert(await apiClient.getAlert(session?.token || '', alertId));
      } catch (err) {
        setAlert(null);
        setError(err instanceof ApiError ? err.message : 'Could not load alert.');
      } finally {
        setLoading(false);
      }
    })();
  }, [alertId, session?.token]);

  return (
    <div className="min-h-screen bg-[#F8FAFC] text-[#0F172A]">
      <Navbar />
      <main className="mx-auto max-w-3xl px-4 py-8">
        <Link href="/incidents" className="text-sm text-[#155EEF] hover:underline">
          &larr; Incidents
        </Link>
        {loading ? (
          <div className="mt-6"><CardSkeleton /></div>
        ) : error || !alert ? (
          <div className="mt-6 rounded-lg border border-[#CBD5E1] bg-white p-6" role="alert">
            <div className="flex items-center gap-2 font-medium">
              <BellRing size={16} /> Alert not available
            </div>
            <p className="mt-1 text-sm text-[#475569]">{error || 'This alert could not be found in your tenant.'}</p>
          </div>
        ) : (
          <div className="mt-4 space-y-4">
            <div className="rounded-lg border border-[#CBD5E1] bg-white p-6">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h1 className="text-xl font-semibold">{alert.rule.metric}</h1>
                <span className={`rounded-full px-2.5 py-0.5 text-xs font-semibold ${STATE_STYLES[alert.state] || 'bg-[#E8F0FE] text-[#155EEF]'}`}>
                  {alert.state}
                </span>
              </div>
              <p className="mt-1 text-sm text-[#475569]">
                <Link href={`/projects/${alert.project_id}`} className="text-[#155EEF] hover:underline">
                  {alert.project_name}
                </Link>
                {' '}&middot; rule {alert.rule_id}
              </p>
              <dl className="mt-4 grid gap-3 text-sm sm:grid-cols-2">
                <div>
                  <dt className="text-xs uppercase tracking-wide text-[#475569]">Condition</dt>
                  <dd className="mt-0.5 font-mono">{alert.rule.metric} {alert.rule.comparator} {alert.rule.threshold}</dd>
                </div>
                <div>
                  <dt className="text-xs uppercase tracking-wide text-[#475569]">Severity</dt>
                  <dd className="mt-0.5">{alert.rule.severity}</dd>
                </div>
                <div>
                  <dt className="text-xs uppercase tracking-wide text-[#475569]">Sustained for</dt>
                  <dd className="mt-0.5">{alert.rule.duration_s}s</dd>
                </div>
                <div>
                  <dt className="text-xs uppercase tracking-wide text-[#475569]">Rule active</dt>
                  <dd className="mt-0.5">{alert.rule.active ? 'Yes' : 'No'}</dd>
                </div>
                <div>
                  <dt className="text-xs uppercase tracking-wide text-[#475569]">Started</dt>
                  <dd className="mt-0.5">{alert.started_at}</dd>
                </div>
                <div>
                  <dt className="text-xs uppercase tracking-wide text-[#475569]">Resolved</dt>
                  <dd className="mt-0.5">{alert.resolved_at || 'Not resolved'}</dd>
                </div>
              </dl>
            </div>
            <p className="text-xs text-[#475569]">
              This page shows the recorded alert and rule only. It does not infer impact or a root cause beyond stored evidence.
            </p>
          </div>
        )}
      </main>
    </div>
  );
}

'use client';

import React, { useEffect, useState } from 'react';
import Link from 'next/link';
import { useParams } from 'next/navigation';
import { Navbar } from '../../../../components/navbar';
import { EmptyState } from '../../../../components/shared/EmptyState';
import { CardSkeleton } from '../../../../components/shared/CardSkeleton';
import { apiClient, ApiError } from '../../../../lib/api-client';
import { useAuth } from '../../../../lib/auth-context';
import { ShieldAlert } from 'lucide-react';

interface Finding {
  id: string;
  severity: string;
  package: string | null;
  cve: string | null;
  runtime_impact: string | null;
  title: string | null;
  file_path: string | null;
  line_start: number | null;
  category: string | null;
  status: string | null;
}

// Scanners persist SEV1 (highest) .. SEV4; keep named severities for compat.
const SEVERITY_STYLES: Record<string, string> = {
  sev1: 'bg-[#FEE4E2] text-[#B42318]',
  sev2: 'bg-[#FEE4E2] text-[#B42318]',
  sev3: 'bg-[#FEF3C7] text-[#B45309]',
  sev4: 'bg-[#E8F0FE] text-[#0369A1]',
  critical: 'bg-[#FEE4E2] text-[#B42318]',
  high: 'bg-[#FEE4E2] text-[#B42318]',
  medium: 'bg-[#FEF3C7] text-[#B45309]',
  low: 'bg-[#E8F0FE] text-[#0369A1]',
};

export default function ProjectSecurity() {
  const { id } = useParams<{ id: string }>();
  const { session } = useAuth();
  const [findings, setFindings] = useState<Finding[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    (async () => {
      try {
        setFindings(await apiClient.listSecurityFindings(session?.token || '', id));
      } catch (err) {
        setFindings([]);
        setError(err instanceof ApiError ? err.message : 'Could not load security findings.');
      } finally {
        setLoading(false);
      }
    })();
  }, [id, session?.token]);

  return (
    <div className="min-h-screen bg-[#F8FAFC] text-[#0F172A]">
      <Navbar />
      <main className="mx-auto max-w-5xl px-4 py-8">
        <Link href={`/projects/${id}`} className="text-sm text-[#155EEF] hover:underline">
          &larr; Project
        </Link>
        <h1 className="mt-2 text-2xl font-semibold">Security</h1>
        <p className="mt-1 text-sm text-[#475569]">
          Vulnerability findings from repository scans. Runtime impact is shown only when it was observed.
        </p>
        {loading ? (
          <div className="mt-6 grid gap-4"><CardSkeleton /></div>
        ) : error ? (
          <div className="mt-6 rounded-lg border border-[#CBD5E1] bg-white p-6" role="alert">
            <p className="font-medium">Could not load security findings</p>
            <p className="mt-1 text-sm text-[#475569]">{error}</p>
          </div>
        ) : findings.length === 0 ? (
          <div className="mt-6">
            <EmptyState
              icon={ShieldAlert}
              theme="light"
              title="No security findings"
              description="Zero finding rows means none were detected in scanned dependencies — not that the data is unavailable."
            />
          </div>
        ) : (
          <ul className="mt-6 space-y-2 text-sm">
            {findings.map((finding) => (
              <li key={finding.id} className="rounded-lg border border-[#CBD5E1] bg-white p-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-medium">
                    {finding.title || finding.cve || 'Unidentified advisory'}
                    {finding.package ? <span className="ml-2 font-mono text-xs text-[#475569]">{finding.package}</span> : null}
                  </span>
                  <span className={`rounded-full px-2.5 py-0.5 text-xs font-semibold ${SEVERITY_STYLES[finding.severity?.toLowerCase()] || 'bg-[#E8F0FE] text-[#155EEF]'}`}>
                    {finding.severity}
                  </span>
                </div>
                {finding.file_path ? (
                  <p className="mt-1 font-mono text-xs text-[#475569]">
                    {finding.file_path}{finding.line_start ? `:${finding.line_start}` : ''}
                  </p>
                ) : null}
                {finding.status === 'pending_verification' ? (
                  <p className="mt-1 text-xs text-[#B45309]">
                    No longer detected in the latest scan — awaiting verification before resolution.
                  </p>
                ) : null}
                <p className="mt-1 text-xs text-[#475569]">
                  {finding.runtime_impact
                    ? `Runtime impact: ${finding.runtime_impact}`
                    : 'Runtime impact not observed — no evidence recorded.'}
                </p>
              </li>
            ))}
          </ul>
        )}
      </main>
    </div>
  );
}

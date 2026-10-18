'use client';

import React, { useCallback, useEffect, useState } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { Navbar } from '../../components/navbar';
import { EmptyState } from '../../components/shared/EmptyState';
import { CardSkeleton } from '../../components/shared/CardSkeleton';
import { ProjectSummaryDTO } from '../../lib/types';
import { apiClient, ApiError } from '../../lib/api-client';
import { useAuth } from '../../lib/auth-context';
import { FolderKanban, Plus } from 'lucide-react';

function statusBadge(p: ProjectSummaryDTO) {
  if (!p.repo_url) return { label: 'Not configured', cls: 'bg-[#F1F5F9] text-[#475569]' };
  if (p.monitoring_enabled === false) return { label: 'Monitoring paused', cls: 'bg-[#FEF3C7] text-[#92400E]' };
  const s = p.last_scan?.status || p.last_scan_status;
  if (s === 'in_progress') return { label: 'Scan in progress', cls: 'bg-[#E8F0FE] text-[#155EEF]' };
  if (s === 'queued') return { label: 'Queued for scanning', cls: 'bg-[#E8F0FE] text-[#155EEF]' };
  if (s === 'failed') return { label: 'Scan failed', cls: 'bg-[#FEE2E2] text-[#B42318]' };
  if (s === 'completed') return { label: 'Monitoring active', cls: 'bg-[#DCFCE7] text-[#15803D]' };
  return { label: 'Monitoring active', cls: 'bg-[#DCFCE7] text-[#15803D]' };
}

export default function ProjectsHome() {
  const router = useRouter();
  const { session } = useAuth();
  const [projects, setProjects] = useState<ProjectSummaryDTO[]>([]);
  const [loading, setLoading] = useState(true);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const fetchProjects = useCallback(async () => {
    setLoading(true);
    setErrorMsg(null);
    try {
      const data = await apiClient.listProjects(session?.token || '');
      setProjects(Array.isArray(data) ? data : []);
    } catch (err) {
      setProjects([]);
      setErrorMsg(err instanceof ApiError ? err.message : 'Could not load projects.');
    } finally {
      setLoading(false);
    }
  }, [session?.token]);

  useEffect(() => {
    void fetchProjects();
  }, [fetchProjects]);

  return (
    <div className="min-h-screen bg-[#F8FAFC] text-[#0F172A]">
      <Navbar />
      <main className="mx-auto max-w-5xl px-4 py-8">
        <div className="flex items-center justify-between">
          <div>
            <h1 className="text-2xl font-semibold">Projects</h1>
            <p className="mt-1 text-sm text-[#475569]">
              Add a repository to start an automatic security scan and continuous monitoring.
            </p>
          </div>
          <Link
            href="/projects/new"
            className="inline-flex items-center gap-2 rounded-lg bg-[#155EEF] px-4 py-2 text-sm font-medium text-white hover:bg-[#1047C7]"
          >
            <Plus size={16} /> Add Repository
          </Link>
        </div>

        {loading ? (
          <div className="mt-6 grid gap-4"><CardSkeleton /><CardSkeleton /></div>
        ) : errorMsg ? (
          <div className="mt-6 rounded-lg border border-[#CBD5E1] bg-white p-6" role="alert">
            <p className="font-medium">Could not load projects</p>
            <p className="mt-1 text-sm text-[#475569]">{errorMsg}</p>
            <button onClick={() => void fetchProjects()} className="mt-4 rounded-lg border border-[#CBD5E1] px-4 py-2 text-sm hover:bg-[#E8F0FE]">
              Retry
            </button>
          </div>
        ) : projects.length === 0 ? (
          <div className="mt-6">
            <EmptyState
              icon={FolderKanban}
              theme="light"
              title="No repositories yet"
              description="Add your first Git repository to start an automatic scan and continuous monitoring. No demo data is shown here."
              action={{ label: 'Add Repository', onClick: () => router.push('/projects/new') }}
            />
          </div>
        ) : (
          <ul className="mt-6 grid gap-4">
            {projects.map((p) => {
              const badge = statusBadge(p);
              return (
                <li key={p.id} className="rounded-lg border border-[#CBD5E1] bg-white p-5">
                  <div className="flex items-center justify-between gap-3">
                    <div className="min-w-0">
                      <Link href={`/projects/${p.id}`} className="font-medium text-[#155EEF] hover:underline">
                        {p.name}
                      </Link>
                      <p className="mt-1 truncate text-sm text-[#475569]">
                        {p.repo_url || 'No repository connected'} · {p.environment} · {p.status}
                      </p>
                      <div className="mt-2 flex flex-wrap items-center gap-2 text-xs">
                        <span className={`inline-block rounded-full px-2.5 py-0.5 font-semibold ${badge.cls}`}>
                          {badge.label}
                        </span>
                        {typeof p.open_incidents === 'number' && (
                          <span className="text-[#475569]">{p.open_incidents} open incidents</span>
                        )}
                        {p.last_scan?.commit_sha && (
                          <span className="font-mono text-[#475569]">
                            {p.last_scan.commit_sha.slice(0, 8)}
                          </span>
                        )}
                      </div>
                    </div>
                    <Link href={`/projects/${p.id}`} className="shrink-0 rounded-lg border border-[#CBD5E1] px-3 py-1.5 text-sm hover:bg-[#E8F0FE]">
                      Open
                    </Link>
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </main>
    </div>
  );
}

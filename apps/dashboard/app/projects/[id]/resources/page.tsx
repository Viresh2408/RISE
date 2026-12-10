'use client';

import React, { useEffect, useState } from 'react';
import Link from 'next/link';
import { useParams } from 'next/navigation';
import { Navbar } from '../../../../components/navbar';
import { EmptyState } from '../../../../components/shared/EmptyState';
import { CardSkeleton } from '../../../../components/shared/CardSkeleton';
import { apiClient, ApiError } from '../../../../lib/api-client';
import { useAuth } from '../../../../lib/auth-context';
import { Boxes } from 'lucide-react';

interface Resource {
  id: string;
  kind: string;
  name: string;
  status: string;
}

interface ProjectResources {
  compute: Resource[];
  kubernetes: Resource[];
}

const STATUS_STYLES: Record<string, string> = {
  running: 'bg-[#DCFCE7] text-[#15803D]',
  healthy: 'bg-[#DCFCE7] text-[#15803D]',
  stopped: 'bg-[#F1F5F9] text-[#475569]',
  unavailable: 'bg-[#FEF3C7] text-[#B45309]',
  error: 'bg-[#FEE4E2] text-[#B42318]',
};

function ResourceList({ title, resources }: { title: string; resources: Resource[] }) {
  return (
    <section className="rounded-lg border border-[#CBD5E1] bg-white p-5">
      <h2 className="font-medium">{title} ({resources.length})</h2>
      {resources.length === 0 ? (
        <p className="mt-2 text-sm text-[#475569]">No resources reported for this scope.</p>
      ) : (
        <ul className="mt-3 space-y-2 text-sm">
          {resources.map((resource) => (
            <li key={resource.id} className="rounded-lg border border-[#CBD5E1] p-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span>
                  <span className="font-medium">{resource.name}</span>
                  <span className="ml-2 font-mono text-xs text-[#475569]">{resource.kind}</span>
                </span>
                <span className={`rounded-full px-2.5 py-0.5 text-xs font-semibold ${STATUS_STYLES[resource.status] || 'bg-[#E8F0FE] text-[#155EEF]'}`}>
                  {resource.status}
                </span>
              </div>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

export default function ProjectResources() {
  const { id } = useParams<{ id: string }>();
  const { session } = useAuth();
  const [resources, setResources] = useState<ProjectResources | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    (async () => {
      try {
        setResources(await apiClient.getProjectResources(session?.token || '', id));
      } catch (err) {
        setResources(null);
        setError(err instanceof ApiError ? err.message : 'Could not load resources.');
      } finally {
        setLoading(false);
      }
    })();
  }, [id, session?.token]);

  const total = resources ? resources.compute.length + resources.kubernetes.length : 0;

  return (
    <div className="min-h-screen bg-[#F8FAFC] text-[#0F172A]">
      <Navbar />
      <main className="mx-auto max-w-5xl px-4 py-8">
        <Link href={`/projects/${id}`} className="text-sm text-[#155EEF] hover:underline">
          &larr; Project
        </Link>
        <h1 className="mt-2 text-2xl font-semibold">Resources</h1>
        <p className="mt-1 text-sm text-[#475569]">
          Discovered compute and Kubernetes resources, scoped to this project. Nothing is synthesized.
        </p>
        {loading ? (
          <div className="mt-6 grid gap-4"><CardSkeleton /></div>
        ) : error ? (
          <div className="mt-6 rounded-lg border border-[#CBD5E1] bg-white p-6" role="alert">
            <p className="font-medium">Could not load resources</p>
            <p className="mt-1 text-sm text-[#475569]">{error}</p>
          </div>
        ) : total === 0 ? (
          <div className="mt-6">
            <EmptyState
              icon={Boxes}
              theme="light"
              title="No resources discovered yet"
              description="Compute and Kubernetes resources appear once the project's telemetry is connected and scraped."
            />
          </div>
        ) : (
          <div className="mt-6 grid gap-4">
            <ResourceList title="Compute" resources={resources?.compute || []} />
            <ResourceList title="Kubernetes" resources={resources?.kubernetes || []} />
          </div>
        )}
      </main>
    </div>
  );
}

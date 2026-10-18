'use client';

import React, { useEffect, useState } from 'react';
import Link from 'next/link';
import { useParams } from 'next/navigation';
import { Navbar } from '../../../../components/navbar';
import { EmptyState } from '../../../../components/shared/EmptyState';
import { CardSkeleton } from '../../../../components/shared/CardSkeleton';
import { apiClient, ApiError } from '../../../../lib/api-client';
import { useAuth } from '../../../../lib/auth-context';
import { Server } from 'lucide-react';

interface Svc { id: string; name: string; environment: string; is_auto_created: boolean }

export default function ProjectServices() {
  const { id } = useParams<{ id: string }>();
  const { session } = useAuth();
  const [items, setItems] = useState<Svc[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    (async () => {
      try {
        setItems(await apiClient.listProjectServices(session?.token || '', id));
      } catch (err) {
        setItems([]);
        setError(err instanceof ApiError ? err.message : 'Could not load services.');
      } finally { setLoading(false); }
    })();
  }, [id, session?.token]);

  return (
    <div className="min-h-screen bg-[#F8FAFC] text-[#0F172A]">
      <Navbar />
      <main className="mx-auto max-w-5xl px-4 py-8">
        <Link href={`/projects/${id}`} className="text-sm text-[#155EEF] hover:underline">← Project</Link>
        <h1 className="mt-2 text-2xl font-semibold">Services</h1>
        {loading ? <div className="mt-6 grid gap-4"><CardSkeleton /></div>
          : error ? <div className="mt-6 rounded-lg border border-[#CBD5E1] bg-white p-6" role="alert"><p className="font-medium">Could not load services</p><p className="mt-1 text-sm text-[#475569]">{error}</p></div>
          : items.length === 0 ? <div className="mt-6"><EmptyState icon={Server} theme="light" title="No services yet" description="Services appear here once the project reports them. Nothing is invented." /></div>
          : <ul className="mt-6 grid gap-3">{items.map((s) => (
            <li key={s.id} className="rounded-lg border border-[#CBD5E1] bg-white p-4 text-sm">
              <span className="font-medium">{s.name}</span>
              <span className="ml-2 text-[#475569]">{s.environment}</span>
              {s.is_auto_created && <span className="ml-2 rounded-full bg-[#E8F0FE] px-2 py-0.5 text-xs text-[#B45309]">auto-created — review name</span>}
            </li>))}</ul>}
      </main>
    </div>
  );
}

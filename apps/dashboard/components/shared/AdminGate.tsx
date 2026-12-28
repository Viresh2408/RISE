'use client';

import React from 'react';
import Link from 'next/link';
import { useAuth } from '../../lib/auth-context';
import { Lock, ShieldAlert } from 'lucide-react';
import { CardSkeleton } from './CardSkeleton';
import { tx } from '../../lib/typography';

interface AdminGateProps {
  children: React.ReactNode;
}

export function AdminGate({ children }: AdminGateProps) {
  const { session, loading, hasRole } = useAuth();

  // Show skeleton during auth check
  if (loading) {
    return (
      <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-8 space-y-6">
        <CardSkeleton count={3} variant="policy" />
      </div>
    );
  }

  // Check for admin role
  const isAdmin = hasRole('admin');

  if (!session || !isAdmin) {
    return (
      <div className="min-h-[60vh] flex items-center justify-center px-4 py-12">
        <div className="max-w-md w-full rounded-xl border border-[#CBD5E1] bg-white p-8 text-center shadow-2xl">
          <div className="mx-auto flex h-14 w-14 items-center justify-center rounded-xl bg-[#E8F0FE] border border-[#155EEF] text-[#155EEF] mb-6">
            <Lock className="h-7 w-7" />
          </div>

          <h2 className={tx('sectionHeader', 'text-[#0F172A] normal-case text-xl mb-3 font-semibold')}>
            Admin Access Required
          </h2>

          <p className={tx('rcaProse', 'text-[#475569] text-sm mb-8')}>
            Your current role does not have permission to view or manage this section. Please contact your system administrator for access.
          </p>

          <Link
            href="/incidents"
            className="inline-flex items-center justify-center rounded-lg border border-[#155EEF] bg-[#E8F0FE] px-6 py-3 text-sm font-semibold text-[#0F172A] hover:bg-[#E8F0FE] transition-all duration-200"
          >
            Return to Incidents Console
          </Link>
        </div>
      </div>
    );
  }

  return <>{children}</>;
}

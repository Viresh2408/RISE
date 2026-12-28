import React from 'react';
import Link from 'next/link';
import { Shield, ArrowRight } from 'lucide-react';
import { tx } from '../lib/typography';

export default function NotFound() {
  return (
    <div className="min-h-screen bg-[#F8FAFC] text-[#0F172A] flex items-center justify-center p-4">
      <div className="max-w-md w-full rounded-xl border border-[#CBD5E1] bg-white p-8 text-center shadow-2xl space-y-6 overflow-hidden">
        <div className="mx-auto flex h-14 w-14 items-center justify-center rounded-xl bg-[#155EEF] text-white shadow-md">
          <Shield className="h-7 w-7" />
        </div>

        <div className={tx('metricNumeral', 'text-[#155EEF]')}>
          404
        </div>

        <div className="space-y-2">
          <h1 className={tx('sectionHeader', 'text-[#0F172A] normal-case text-xl font-semibold')}>
            Page Not Found
          </h1>
          <p className={tx('cardSummary', 'text-[#475569]')}>
            The route or incident resource you requested does not exist or has been decommissioned.
          </p>
        </div>

        <Link
          href="/incidents"
          className={tx(
            'ctaButton',
            'inline-flex items-center justify-center gap-2 rounded-lg bg-[#155EEF] px-6 py-3 text-xs text-white hover:bg-[#1047C7] transition-colors shadow-md w-full'
          )}
        >
          <span>Return to Incidents Console</span>
          <ArrowRight className="h-4 w-4" />
        </Link>
      </div>
    </div>
  );
}

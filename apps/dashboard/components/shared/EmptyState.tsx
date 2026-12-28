'use client';

import React from 'react';
import { LucideIcon } from 'lucide-react';
import { tx } from '../../lib/typography';

interface EmptyStateProps {
  icon: LucideIcon;
  title: string;
  description?: string;
  action?: {
    label: string;
    onClick: () => void;
  };
  theme?: 'dark' | 'light';
}

export function EmptyState({
  icon: Icon,
  title,
  description,
  action,
  theme = 'dark',
}: EmptyStateProps) {
  const isDark = theme === 'dark';

  return (
    <div
      className={`min-h-[240px] w-full rounded-xl border p-8 text-center flex flex-col items-center justify-center transition-colors ${
        isDark
          ? 'border-[#CBD5E1] bg-[#F8FAFC]/70'
          : 'border-[#CBD5E1] bg-[#F8FAFC]'
      }`}
    >
      <div
        className={`flex h-12 w-12 items-center justify-center rounded-xl mb-4 ${
          isDark
            ? 'bg-[#E8F0FE] border border-[#155EEF] text-[#155EEF]'
            : 'bg-[#E8F0FE] border border-[#155EEF] text-[#155EEF]'
        }`}
      >
        <Icon className="h-6 w-6" />
      </div>

      <h3
        className={tx(
          'cardTitle',
          isDark ? 'text-[#0F172A]' : 'text-[#0F172A]'
        )}
      >
        {title}
      </h3>

      {description && (
        <p
          className={tx(
            'cardSummary',
            `mt-1.5 max-w-sm ${isDark ? 'text-[#475569]' : 'text-[#475569]'}`
          )}
        >
          {description}
        </p>
      )}

      {action && (
        <button
          onClick={action.onClick}
          className="mt-5 inline-flex items-center gap-2 rounded-lg border border-[#155EEF] bg-[#E8F0FE] px-4 py-2 text-xs font-semibold text-[#155EEF] hover:bg-[#E8F0FE] transition-all duration-200"
        >
          {action.label}
        </button>
      )}
    </div>
  );
}

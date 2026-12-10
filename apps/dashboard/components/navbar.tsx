'use client';

import React, { useState } from 'react';
import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { useAuth } from '../lib/auth-context';
import {
  Shield,
  LogOut,
  User,
  Server,
  FolderGit2,
  Sparkles,
  LayoutDashboard,
  BarChart2,
  BookOpen,
  Lock,
  Plug,
  Menu,
  X,
} from 'lucide-react';
import { tx } from '../lib/typography';

export const NAV_LINKS = [
  { href: '/', label: 'Platform', icon: null, exact: true },
  { href: '/incidents', label: 'Incidents', icon: LayoutDashboard, exact: false },
  { href: '/reports', label: 'Reports', icon: BarChart2, exact: false },
  { href: '/knowledge', label: 'Knowledge', icon: BookOpen, exact: false },
  { href: '/policies', label: 'Policies', icon: Lock, exact: false },
  { href: '/projects', label: 'Projects', icon: FolderGit2, exact: false },
  { href: '/integrations', label: 'Integrations', icon: Plug, exact: false },
];

export function Navbar({ realtimeConnected }: { realtimeConnected?: boolean }) {
  const { session, logout } = useAuth();
  const pathname = usePathname();
  const [mobileOpen, setMobileOpen] = useState(false);

  const primaryRole = session?.roles?.[0] || 'viewer';

  // The live-status pill reflects a real connection signal only on screens that
  // actually track one (the incidents console passes it from a Supabase
  // subscription). When the prop is omitted the status is genuinely unknown
  // here, so we render a neutral "unavailable" state rather than defaulting to
  // a green "connected" claim the page never measured.
  const statusKnown = typeof realtimeConnected === 'boolean';

  const isActive = (href: string, exact: boolean) =>
    exact ? pathname === href : pathname.startsWith(href);

  return (
    <header className="sticky top-0 z-50 bg-white/90 backdrop-blur-md border-b border-[#E2E8F0]">
      <div className="mx-auto flex h-16 max-w-7xl items-center justify-between px-4 sm:px-6 lg:px-8">
        {/* Brand */}
        <div className="flex items-center space-x-6">
          <Link href="/" className="flex items-center space-x-3 group flex-shrink-0">
            <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-[#155EEF] text-[#0F172A] shadow-sm group-hover:bg-[#155EEF] transition-colors">
              <Shield className="h-5 w-5" />
            </div>
            <span className={tx('navLogo', 'text-[#0F172A]')}>
              RISE
            </span>
          </Link>

          {/* Desktop Nav Links */}
          <nav className="hidden lg:flex items-center space-x-1">
            {NAV_LINKS.map(({ href, label, icon: Icon, exact }) => {
              const active = isActive(href, exact);
              return (
                <Link
                  key={href}
                  href={href}
                  className={`flex items-center gap-1.5 px-3 py-1.5 rounded-lg transition-colors duration-150 ${tx(
                    'filterTab'
                  )} ${
                    active
                      ? 'bg-[#E8F0FE] text-[#155EEF] font-semibold border border-[#155EEF]'
                      : 'text-[#475569] hover:text-[#0F172A] hover:bg-[#F1F5F9]'
                  }`}
                >
                  {Icon && <Icon className="w-3.5 h-3.5" />}
                  <span>{label}</span>
                </Link>
              );
            })}
          </nav>
        </div>

        {/* Right side */}
        <div className="flex items-center space-x-4">
          {/* Live Status — desktop. Only shown when a real connection signal
              exists (the incidents console measures one); elsewhere the status
              is genuinely unknown, so we omit the pill entirely instead of
              surfacing a dangling "Live status —" placeholder. */}
          {statusKnown && (
            <div
              className="hidden xl:flex items-center gap-2 rounded-lg border border-[#E2E8F0] bg-white px-3 py-1.5"
              title={
                realtimeConnected
                  ? 'Realtime event stream connected'
                  : 'Realtime disconnected — falling back to polling'
              }
            >
              <span
                className={`h-2 w-2 flex-shrink-0 rounded-full ${
                  realtimeConnected ? 'bg-[#15803D] animate-pulse' : 'bg-[#B45309]'
                }`}
              />
              <span className={tx('badge', 'text-[#475569]')}>
                {realtimeConnected ? 'Live' : 'Polling'}
              </span>
            </div>
          )}

          {session ? (
            <>
              <div className="hidden sm:flex items-center space-x-3 border-r border-[#E2E8F0] pr-4 text-xs font-mono">
                <div className="flex items-center space-x-1.5 text-[#475569]">
                  <Server className="h-3.5 w-3.5 text-[#155EEF]" />
                  <span className="text-[#475569]">
                    {session.tenant_id ? `${session.tenant_id.substring(0, 8)}…` : 'dev-tenant'}
                  </span>
                </div>
                <div className="flex items-center space-x-1.5 rounded bg-[#E8F0FE] px-2.5 py-1 font-semibold text-[#155EEF] border border-[#155EEF]">
                  <User className="h-3.5 w-3.5 text-[#B45309]" />
                  <span className="capitalize">{primaryRole}</span>
                </div>
              </div>
              <button
                onClick={() => logout()}
                className="flex items-center space-x-1.5 rounded-lg border border-[#B42318] bg-[#FEE4E2] px-3 py-1.5 text-xs font-semibold text-[#B42318] hover:bg-[#FEE4E2] transition-colors"
              >
                <LogOut className="h-3.5 w-3.5" />
                <span className="hidden sm:inline">Sign Out</span>
              </button>
            </>
          ) : (
            <div className="flex items-center space-x-3">
              <Link
                href="/login"
                className={tx('filterTab', 'text-[#475569] hover:text-[#155EEF] transition-colors')}
              >
                Sign In
              </Link>
              <Link
                href="/incidents"
                className="flex items-center space-x-1.5 rounded-lg bg-[#B45309] px-4 py-1.5 text-xs font-semibold text-white hover:bg-[#92400E] transition-colors"
              >
                <Sparkles className="w-3.5 h-3.5" />
                <span>Console</span>
              </Link>
            </div>
          )}

          {/* Mobile hamburger */}
          <button
            className="lg:hidden text-[#475569] hover:text-[#0F172A] p-1"
            onClick={() => setMobileOpen(!mobileOpen)}
          >
            {mobileOpen ? <X className="w-5 h-5" /> : <Menu className="w-5 h-5" />}
          </button>
        </div>
      </div>

      {/* Mobile Menu */}
      {mobileOpen && (
        <div className="lg:hidden bg-[#F8FAFC] border-t border-[#E2E8F0] px-4 py-4 space-y-1">
          {NAV_LINKS.map(({ href, label, icon: Icon, exact }) => {
            const active = isActive(href, exact);
            return (
              <Link
                key={href}
                href={href}
                onClick={() => setMobileOpen(false)}
                className={`flex items-center gap-2 px-3 py-2.5 rounded-lg transition-colors ${tx(
                  'filterTab'
                )} ${
                  active
                    ? 'bg-[#E8F0FE] text-[#155EEF] font-semibold border border-[#155EEF]'
                    : 'text-[#475569] hover:text-[#0F172A] hover:bg-[#F1F5F9]'
                }`}
              >
                {Icon && <Icon className="w-4 h-4" />}
                <span>{label}</span>
              </Link>
            );
          })}
        </div>
      )}
    </header>
  );
}

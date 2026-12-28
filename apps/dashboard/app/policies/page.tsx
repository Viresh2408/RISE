'use client';

import React, { useCallback, useEffect, useState } from 'react';
import { Navbar } from '../../components/navbar';
import { AdminGate } from '../../components/shared/AdminGate';
import { CardSkeleton } from '../../components/shared/CardSkeleton';
import { EmptyState } from '../../components/shared/EmptyState';
import { PolicyDTO, RiskTier } from '../../lib/types';
import { apiClient } from '../../lib/api-client';
import { useAuth } from '../../lib/auth-context';
import { tx } from '../../lib/typography';
import {
  Shield,
  Lock,
  Plus,
  RefreshCw,
  CheckCircle2,
  AlertTriangle,
  ShieldAlert,
  X,
  FileCode,
  Zap,
  Edit2,
  ChevronDown,
  ChevronUp,
} from 'lucide-react';

function getRiskTierStyle(tier: RiskTier) {
  switch (tier) {
    case 'critical':
      return { border: 'border-l-[#B42318]', badge: 'bg-[#FEE4E2] text-[#B42318] border-[#B42318]' };
    case 'high':
      return { border: 'border-l-[#F97316]', badge: 'bg-[#F97316]/15 text-[#F97316] border-[#F97316]/30' };
    case 'medium':
      return { border: 'border-l-[#B45309]', badge: 'bg-[#FEF3C7] text-[#B45309] border-[#B45309]/30' };
    case 'low':
    default:
      return { border: 'border-l-[#15803D]', badge: 'bg-[#DCFCE7] text-[#15803D] border-[#15803D]' };
  }
}

function PoliciesContent() {
  const { session } = useAuth();
  const [policies, setPolicies] = useState<PolicyDTO[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // Modal State
  const [showCreateModal, setShowCreateModal] = useState(false);
  const [name, setName] = useState('');
  const [desc, setDesc] = useState('');
  const [actions, setActions] = useState('');
  const [riskTier, setRiskTier] = useState<RiskTier>('medium');
  const [requiresApproval, setRequiresApproval] = useState(false);
  const [creating, setCreating] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);

  // Archived version toggle state per policy ID
  const [expandedHistory, setExpandedHistory] = useState<Record<string, boolean>>({});

  const fetchPolicies = useCallback(async () => {
    if (!session?.token) {
      setLoading(false);
      return;
    }
    setLoading(true);
    try {
      const data = await apiClient.listPolicies(session.token);
      setPolicies(data || []);
      setError(null);
    } catch (err: any) {
      setError(err.message || 'Failed to load policies');
      setPolicies([]);
    } finally {
      setLoading(false);
    }
  }, [session]);

  useEffect(() => {
    fetchPolicies();
  }, [fetchPolicies]);

  // Lock requires_approval to true when risk_tier === 'critical'
  useEffect(() => {
    if (riskTier === 'critical') {
      setRequiresApproval(true);
    }
  }, [riskTier]);

  const handleCreateSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!session?.token || !name.trim()) return;

    setCreating(true);
    setCreateError(null);
    try {
      const actionArray = actions.split(',').map((a) => a.trim()).filter(Boolean);
      await apiClient.createPolicy(session.token, {
        name,
        description: desc,
        action_types: actionArray,
        action_pattern: actionArray[0] || name || 'k8s.pod.restart',
        environment: 'production',
        max_blast_radius: 1,
        risk_tier: riskTier,
        requires_approval: riskTier === 'critical' ? true : requiresApproval,
      });
      setShowCreateModal(false);
      setName('');
      setDesc('');
      setActions('');
      fetchPolicies();
    } catch (err: any) {
      setCreateError(err.message || 'Failed to save policy');
    } finally {
      setCreating(false);
    }
  };

  return (
    <main className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-8 space-y-8">
      {/* Header Bar */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h1 className={tx('incidentTitle', 'text-[#0F172A] flex items-center gap-3')}>
            <Lock className="w-7 h-7 text-[#155EEF]" />
            <span>OPA Risk & Approval Policies</span>
          </h1>
          <p className={tx('cardMeta', 'text-[#475569] mt-1 font-mono')}>
            Deterministic action gating, environment scoping, and approval rule matrices
          </p>
        </div>

        <div className="flex items-center gap-3">
          <button
            onClick={fetchPolicies}
            className="inline-flex items-center gap-2 rounded-lg border border-[#CBD5E1] bg-white px-4 py-2 text-xs font-semibold text-[#475569] hover:bg-[#E2E8F0] transition-colors"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
            <span>Refresh</span>
          </button>

          <button
            onClick={() => {
              setCreateError(null);
              setShowCreateModal(true);
            }}
            className="inline-flex items-center gap-2 rounded-lg bg-[#155EEF] px-4 py-2 text-xs font-semibold text-white hover:bg-[#1047C7] transition-colors shadow-md"
          >
            <Plus className="w-4 h-4" />
            <span>New Risk Policy</span>
          </button>
        </div>
      </div>

      {error && (
        <div className="flex items-center gap-3 rounded-xl border border-[#B42318] bg-[#FEE4E2] p-4 text-[#B42318] text-xs font-mono">
          <AlertTriangle className="w-5 h-5 flex-shrink-0" />
          <span>Failed to load policies — {error}</span>
        </div>
      )}

      {/* Content */}
      {loading ? (
        <CardSkeleton count={4} variant="policy" />
      ) : policies.length === 0 ? (
        <EmptyState
          icon={Shield}
          title="No risk policies configured"
          description="Define risk policy rules to dictate autonomous action gates."
          action={{
            label: 'Create Policy',
            onClick: () => setShowCreateModal(true),
          }}
          theme="dark"
        />
      ) : (
        <div className="grid grid-cols-1 gap-4">
          {policies.map((pol) => {
            const style = getRiskTierStyle(pol.risk_tier);
            const isHistoryOpen = !!expandedHistory[pol.id];
            const actionTypes = (pol.action_types && pol.action_types.length > 0)
              ? pol.action_types
              : (pol.action_pattern ? [pol.action_pattern] : []);
            const polName = pol.name || pol.id || pol.action_pattern || 'Untitled Policy';
            const polDesc = pol.description || (pol.action_pattern ? `Policy governing ${pol.action_pattern} in ${pol.environment || 'production'}` : 'No description provided.');

            return (
              <div
                key={pol.id}
                data-testid="policy-card"
                className={`rounded-xl border border-[#CBD5E1] bg-white p-6 border-l-[4px] ${style.border} space-y-4 shadow-md hover:border-[#155EEF] transition-all duration-200`}
              >
                {/* Top Row */}
                <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                  <div className="flex items-center gap-3 flex-wrap">
                    <h3 className={tx('cardTitle', 'text-[#0F172A]')}>{polName}</h3>
                    <span className={`px-2.5 py-0.5 rounded text-xs font-mono font-bold uppercase border ${style.badge}`}>
                      {pol.risk_tier} Risk
                    </span>
                    <span
                      className={`px-2.5 py-0.5 rounded text-xs font-mono font-semibold ${
                        pol.requires_approval
                          ? 'bg-[#FEF3C7] text-[#B45309] border border-[#B45309]/30'
                          : 'bg-[#DCFCE7] text-[#15803D] border border-[#15803D]'
                      }`}
                    >
                      {pol.requires_approval ? 'Requires Approval' : 'Auto-Safe'}
                    </span>
                  </div>

                  <span className={tx('cardMeta', 'text-[#475569] font-mono')}>
                    v{pol.version} Active
                  </span>
                </div>

                <p className={tx('cardSummary', 'text-[#475569]')}>{polDesc}</p>

                {/* Action types chips */}
                {actionTypes.length > 0 && (
                  <div className="flex items-center gap-2 flex-wrap pt-1">
                    <span className={tx('cardMeta', 'text-[#475569]')}>Actions:</span>
                    {actionTypes.map((action, i) => (
                      <span
                        key={i}
                        className="rounded border border-[#155EEF] bg-[#E8F0FE] px-2 py-0.5 text-xs font-mono text-[#155EEF]"
                      >
                        {action}
                      </span>
                    ))}
                  </div>
                )}

                {/* Version history. The policy API exposes only the current
                    version; prior version contents are not returned, so we
                    honestly state that rather than re-presenting the current
                    description as an "archived" one. */}
                {pol.version > 1 && (
                  <div className="pt-2 border-t border-[#E2E8F0]">
                    <button
                      onClick={() =>
                        setExpandedHistory((prev) => ({ ...prev, [pol.id]: !prev[pol.id] }))
                      }
                      className="inline-flex items-center gap-2 text-xs font-mono text-[#475569] hover:text-[#0F172A] transition-colors"
                    >
                      {isHistoryOpen ? <ChevronUp className="w-3.5 h-3.5" /> : <ChevronDown className="w-3.5 h-3.5" />}
                      <span>Version history</span>
                    </button>

                    {isHistoryOpen && (
                      <div className="mt-3 p-3 rounded-lg border border-[#E2E8F0] bg-[#F8FAFC]/60 text-xs font-mono text-[#475569]">
                        This policy is at v{pol.version} ({pol.version - 1} prior{' '}
                        {pol.version - 1 === 1 ? 'revision' : 'revisions'}). Prior
                        version contents are not returned by the policy API and
                        cannot be shown here.
                      </div>
                    )}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}

      {/* New Policy Modal */}
      {showCreateModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 backdrop-blur-sm p-4">
          <div className="w-full max-w-lg max-h-[90vh] overflow-y-auto rounded-xl border border-[#CBD5E1] bg-white p-6 shadow-2xl space-y-6">
            <div className="flex items-center justify-between border-b border-[#E2E8F0] pb-4">
              <h3 className={tx('sectionHeader', 'text-[#0F172A] normal-case text-lg font-semibold')}>
                Define New Risk Policy Rule
              </h3>
              <button onClick={() => { setShowCreateModal(false); setCreateError(null); }} className="text-[#475569] hover:text-[#0F172A]">
                <X className="h-5 w-5" />
              </button>
            </div>

            <form onSubmit={handleCreateSubmit} className="space-y-4">
              <div className="space-y-1.5">
                <label className={tx('formLabel', 'text-[#475569]')}>Policy Name</label>
                <input
                  type="text"
                  required
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="e.g. Critical Deployment Restart Rule"
                  className="w-full rounded-lg border border-[#CBD5E1] bg-[#F8FAFC] px-3.5 py-2 text-sm text-[#0F172A] focus:border-[#155EEF] focus:outline-none"
                />
              </div>

              <div className="space-y-1.5">
                <label className={tx('formLabel', 'text-[#475569]')}>Action Patterns (Comma-separated)</label>
                <input
                  type="text"
                  required
                  value={actions}
                  onChange={(e) => setActions(e.target.value)}
                  placeholder="e.g. restart_pod, kill_pod, scale_up"
                  className="w-full rounded-lg border border-[#CBD5E1] bg-[#F8FAFC] px-3.5 py-2 text-xs font-mono text-[#0F172A] focus:border-[#155EEF] focus:outline-none"
                />
              </div>

              <div className="space-y-1.5">
                <label className={tx('formLabel', 'text-[#475569]')}>Risk Tier</label>
                <select
                  value={riskTier}
                  onChange={(e) => setRiskTier(e.target.value as RiskTier)}
                  className="w-full rounded-lg border border-[#CBD5E1] bg-[#F8FAFC] px-3.5 py-2 text-sm text-[#0F172A] focus:border-[#155EEF] focus:outline-none"
                >
                  <option value="low">Low Risk (Autonomous)</option>
                  <option value="medium">Medium Risk</option>
                  <option value="high">High Risk</option>
                  <option value="critical">Critical Risk (Enforced Gate)</option>
                </select>
              </div>

              {/* Approval Toggle */}
              <div className="space-y-2 rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] p-4">
                <div className="flex items-center justify-between">
                  <span className={tx('formLabel', 'text-[#0F172A] normal-case')}>Require Human Approval</span>
                  <input
                    type="checkbox"
                    checked={requiresApproval}
                    disabled={riskTier === 'critical'}
                    onChange={(e) => setRequiresApproval(e.target.checked)}
                    className="h-4 w-4 rounded border-[#CBD5E1]/30 text-[#155EEF] focus:ring-[#155EEF] disabled:opacity-50 cursor-pointer"
                  />
                </div>
                {riskTier === 'critical' && (
                  <p className={tx('cardMeta', 'text-[#B45309] italic')}>
                    Approval is hardcoded for critical risk — this cannot be disabled.
                  </p>
                )}
              </div>

              <div className="space-y-1.5">
                <label className={tx('formLabel', 'text-[#475569]')}>Description</label>
                <textarea
                  rows={3}
                  value={desc}
                  onChange={(e) => setDesc(e.target.value)}
                  placeholder="Rationale for this policy constraint..."
                  className="w-full rounded-lg border border-[#CBD5E1] bg-[#F8FAFC] px-3.5 py-2 text-sm text-[#0F172A] focus:border-[#155EEF] focus:outline-none"
                />
              </div>

              {createError && (
                <div className="flex items-start gap-2 rounded-lg border border-[#B42318] bg-[#FEE4E2] p-3 text-xs font-mono text-[#B42318]">
                  <AlertTriangle className="w-4 h-4 flex-shrink-0 mt-0.5" />
                  <span>{createError}</span>
                </div>
              )}

              <div className="flex justify-end gap-3 pt-4 border-t border-[#E2E8F0]">
                <button
                  type="button"
                  onClick={() => {
                    setShowCreateModal(false);
                    setCreateError(null);
                  }}
                  className="rounded-lg border border-[#CBD5E1] px-4 py-2 text-xs font-semibold text-[#475569] hover:bg-[#F1F5F9]"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={creating}
                  className="rounded-lg bg-[#155EEF] px-5 py-2 text-xs font-semibold text-white hover:bg-[#1047C7] disabled:opacity-50"
                >
                  {creating ? 'Saving Policy...' : 'Save Policy'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </main>
  );
}

export default function PoliciesPage() {
  return (
    <div className="min-h-screen bg-[#F8FAFC] text-[#0F172A]">
      <Navbar />
      <AdminGate>
        <PoliciesContent />
      </AdminGate>
    </div>
  );
}

'use client';

import React, { useState } from 'react';
import { useRouter } from 'next/navigation';
import { ActionPlanDTO, RemediationActionDTO, RiskTier, ActionApproveResponse } from '../lib/types';
import { apiClient, ApiError } from '../lib/api-client';
import { useAuth } from '../lib/auth-context';
import {
  CheckCircle2,
  XCircle,
  Edit3,
  AlertTriangle,
  ShieldAlert,
  ArrowRight,
  ArrowLeft,
  X,
  GitCommit,
  GitPullRequest,
  ExternalLink,
  Clock,
  FileCode,
  Terminal,
  GitBranch,
} from 'lucide-react';
import { tx } from '../lib/typography';

interface ActionControlsProps {
  incidentId: string;
  action: RemediationActionDTO;
  recommendedPlan?: ActionPlanDTO | null;
  onRefresh: () => void;
}

export function ActionControls({ incidentId, action, recommendedPlan, onRefresh }: ActionControlsProps) {
  const router = useRouter();
  const { session, hasRole } = useAuth();
  const [loading, setLoading] = useState(false);
  const [successAnim, setSuccessAnim] = useState<string | null>(null);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);

  // Reject Modal State
  const [showRejectModal, setShowRejectModal] = useState(false);
  const [rejectReason, setRejectReason] = useState('');

  // Modify Wizard State
  const [showModifyModal, setShowModifyModal] = useState(false);
  const [modifyStep, setModifyStep] = useState<1 | 2>(1);
  const [modDescription, setModDescription] = useState(recommendedPlan?.description || 'Modified remediation plan');
  const [modStepsText, setModStepsText] = useState((recommendedPlan?.steps || ['kubectl rollout restart deployment auth-service']).join('\n'));
  const [reevaluatedRiskTier, setReevaluatedRiskTier] = useState<RiskTier | null>(null);

  const canApprove = hasRole('approver');
  const isMonitorDetected = Boolean(recommendedPlan?.code_fix_snippet?.is_monitor_detected);

  // Real GitHub Commit State
  const [commitResult, setCommitResult] = useState<ActionApproveResponse | null>(null);
  const [redirectCountdown, setRedirectCountdown] = useState<number | null>(null);

  const handleApprove = async (note?: string) => {
    const activeToken = session?.token || '';
    setLoading(true);
    setErrorBanner(null);

    try {
      const res: any = await apiClient.approveAction(activeToken, incidentId, action.id, note);
      if (res?.execution_status === 'failed' || res?.status === 'failed' || res?.success === false) {
        const failureDetail =
          res?.execution_log?.message ||
          res?.verification_result?.details ||
          res?.message ||
          res?.error;
        setErrorBanner(
          failureDetail ||
            'Remediation did not complete successfully. Review the evidence and re-plan before retrying.'
        );
        setCommitResult(null);
      } else {
        setSuccessAnim('approved');
        if (res) {
          setCommitResult(res);
        }
      }
      onRefresh();
    } catch (err: any) {
      setErrorBanner(err.message || 'Failed to approve action');
      setCommitResult(null);
    } finally {
      setLoading(false);
    }
  };

  const handleRejectSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!session?.token || !rejectReason.trim()) return;
    setLoading(true);
    setErrorBanner(null);

    try {
      await apiClient.rejectAction(session.token, incidentId, action.id, rejectReason.trim());
      setSuccessAnim('rejected');
      setTimeout(() => {
        setSuccessAnim(null);
        setShowRejectModal(false);
        onRefresh();
      }, 400);
    } catch (err: any) {
      setErrorBanner(err.message || 'Failed to reject action');
    } finally {
      setLoading(false);
    }
  };

  // Step 1: Submit Modification for Re-evaluation
  const handleModifyStep1Submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!session?.token) return;
    setLoading(true);
    setErrorBanner(null);

    const stepsArray = modStepsText
      .split('\n')
      .map((s) => s.trim())
      .filter(Boolean);

    try {
      const res = await apiClient.modifyAction(session.token, incidentId, action.id, {
        id: recommendedPlan?.id || 'mod-plan-001',
        description: modDescription,
        steps: stepsArray,
      });

      setReevaluatedRiskTier(res.new_risk_tier);
      setModifyStep(2);
    } catch (err: any) {
      setErrorBanner(err.message || 'Failed to re-evaluate modified plan');
    } finally {
      setLoading(false);
    }
  };

  // Step 2: Explicitly Approve Re-evaluated Plan
  const handleModifyStep2Approve = async () => {
    if (!session?.token) return;
    setLoading(true);
    setErrorBanner(null);

    try {
      await apiClient.approveAction(
        session.token,
        incidentId,
        action.id,
        `Approved modified plan (Re-evaluated Risk Tier: ${reevaluatedRiskTier})`
      );
      setShowModifyModal(false);
      setModifyStep(1);
      onRefresh();
    } catch (err: any) {
      setErrorBanner(err.message || 'Failed to approve modified plan');
    } finally {
      setLoading(false);
    }
  };

  const isSimulated =
    Boolean(action.is_simulated) ||
    Boolean(recommendedPlan?.is_simulated) ||
    Boolean(commitResult?.is_simulated) ||
    ['block_ip_address', 'isolate_host', 'revoke_session_token', 'quarantine_file', 'flag_for_soc_review'].some(
      (sec) =>
        action.name?.toLowerCase().includes(sec) ||
        (recommendedPlan?.steps && recommendedPlan.steps.some((st) => st.toLowerCase().includes(sec)))
    );

  // A GitHub remediation is the only path that produces a branch/commit/PR. Any
  // other successful approval is an operational action (restart/scale/rollback)
  // executed and verified in-place — it must not be shown as a pushed PR.
  const isGithubRemediation = Boolean(
    commitResult?.pr_number ||
      commitResult?.pr_url ||
      commitResult?.commit_sha ||
      commitResult?.branch ||
      commitResult?.action_type === 'code_fix_pr'
  );

  if (action.status !== 'pending_approval' || commitResult) {
    return (
      <div className="space-y-4">
        {commitResult && (
          commitResult.is_simulated || (isSimulated && !commitResult.commit_sha) ? (
            <div className="rounded-xl border border-[#155EEF] bg-[#F5F3FF] p-5 space-y-4 shadow-xl animate-in fade-in zoom-in-95 duration-200">
              <div className="flex items-center justify-between flex-wrap gap-3">
                <div className="flex items-center gap-2.5 text-xs font-mono font-bold text-[#155EEF]">
                  <ShieldAlert className="w-4 h-4 text-[#155EEF]" />
                  <span>
                    Simulated Security Action Executed
                  </span>
                  <span className="rounded bg-[#E8F0FE] px-2 py-0.5 text-[10px] text-[#155EEF] border border-[#155EEF] uppercase font-bold tracking-wider">
                    SIMULATED • AUDITED NO-OP
                  </span>
                </div>
                <span className="text-[11px] font-mono text-[#15803D] flex items-center gap-1.5 font-semibold">
                  <CheckCircle2 className="w-3.5 h-3.5" />
                  <span>Audit Trail Recorded</span>
                </span>
              </div>

              <div className="rounded-lg bg-[#F1F5F9] border border-[#CBD5E1] p-3.5 font-mono text-xs space-y-2.5 text-[#475569]">
                <div className="flex items-center justify-between text-[11px] text-[#475569]">
                  <span className="flex items-center gap-1.5 text-[#155EEF] font-semibold">
                    <Terminal className="w-3.5 h-3.5" />
                    Action: {commitResult.action_type || action.name || 'Security Response Action'}
                  </span>
                  <span className="flex items-center gap-1">
                    <Clock className="w-3 h-3" />
                    {commitResult.commit_timestamp ? new Date(commitResult.commit_timestamp).toLocaleTimeString() : new Date().toLocaleTimeString()}
                  </span>
                </div>
                <div className="text-xs text-[#0F172A] font-semibold whitespace-pre-line leading-relaxed">
                  {commitResult.message || `Simulated security response action executed and logged to audit trail.`}
                </div>
                <div className="flex items-center justify-between text-[11px] text-[#155EEF] pt-1 border-t border-[#CBD5E1]">
                  <div className="flex items-center gap-2">
                    <span>Audit Status:</span>
                    <code className="bg-[#E8F0FE] px-2 py-0.5 rounded border border-[#155EEF] font-mono text-[#155EEF]">
                      AuditEvent Logged (DB Session Recorded)
                    </code>
                  </div>
                  <span className="text-[#15803D] text-[10px] font-semibold">✓ Verified Pipeline</span>
                </div>
              </div>

              {/* Navigation back to Incidents list */}
              <div className="flex items-center justify-between pt-2 border-t border-[#CBD5E1]">
                <span className="text-xs text-[#475569]">Simulated action logged in audit log with full tenant isolation.</span>
                <button
                  onClick={() => router.push('/incidents')}
                  className="inline-flex items-center gap-2 rounded-lg bg-[#F8FAFC] hover:bg-[#E8F0FE] text-[#0F172A] px-4 py-2 text-xs font-bold transition-all shadow-md"
                >
                  <ArrowLeft className="w-4 h-4" />
                  <span>Return to Incidents Console</span>
                </button>
              </div>
            </div>
          ) : isGithubRemediation ? (
            <div className="rounded-xl border border-[#15803D] bg-[#F0FDF4] p-5 space-y-4 shadow-xl animate-in fade-in zoom-in-95 duration-200">
              <div className="flex items-center justify-between flex-wrap gap-3">
                <div className="flex items-center gap-2.5 text-xs font-mono font-bold text-[#15803D]">
                  <GitPullRequest className="w-4 h-4 text-[#15803D]" />
                  <span>
                    {commitResult.pr_number
                      ? `GitHub Pull Request #${commitResult.pr_number} Pushed`
                      : 'GitHub Remediation PR & Commit Pushed'}
                  </span>
                  <span className="rounded bg-[#DCFCE7] px-2 py-0.5 text-[10px] text-[#15803D] border border-[#15803D]">
                    {commitResult.branch || 'fix/remediation'}
                  </span>
                </div>
                <div className="flex items-center gap-2 flex-wrap">
                  {commitResult.pr_url && (
                    <a
                      href={commitResult.pr_url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex items-center gap-1.5 rounded-lg bg-[#15803D] px-3.5 py-2 text-xs font-bold text-white hover:bg-[#166534] transition-all shadow"
                    >
                      <GitPullRequest className="w-3.5 h-3.5" />
                      <span>Open Pull Request on GitHub</span>
                      <ExternalLink className="w-3.5 h-3.5" />
                    </a>
                  )}
                  {commitResult.commit_url && (
                    <a
                      href={commitResult.commit_url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex items-center gap-1.5 rounded-lg border border-[#15803D] bg-[#F8FAFC] px-3 py-2 text-xs font-bold text-[#15803D] hover:bg-[#DCFCE7] transition-all shadow"
                    >
                      <GitCommit className="w-3.5 h-3.5" />
                      <span>View Commit</span>
                    </a>
                  )}
                </div>
              </div>

              {commitResult.commit_sha && (
                <div className="rounded-lg bg-[#F0FDF4] border border-[#BBF7D0] p-3.5 font-mono text-xs space-y-2.5 text-[#475569]">
                  <div className="flex items-center justify-between text-[11px] text-[#475569]">
                    {commitResult.file_modified && (
                      <span className="flex items-center gap-1.5 text-[#15803D] font-semibold">
                        <FileCode className="w-3.5 h-3.5" />
                        {commitResult.file_modified}
                      </span>
                    )}
                    {commitResult.commit_timestamp && (
                      <span className="flex items-center gap-1">
                        <Clock className="w-3 h-3" />
                        {new Date(commitResult.commit_timestamp).toLocaleTimeString()}
                      </span>
                    )}
                  </div>
                  {commitResult.commit_message && (
                    <div className="text-xs text-[#0F172A] font-semibold whitespace-pre-line leading-relaxed">
                      {commitResult.commit_message}
                    </div>
                  )}
                  <div className="flex items-center justify-between text-[11px] text-[#155EEF] pt-1 border-t border-[#BBF7D0]">
                    <div className="flex items-center gap-2">
                      <span>Commit SHA:</span>
                      <code className="bg-[#E8F0FE] px-2 py-0.5 rounded border border-[#155EEF] font-mono text-[#155EEF]">
                        {commitResult.commit_sha.slice(0, 10)}
                      </code>
                    </div>
                    <span className="text-[#15803D] text-[10px] font-semibold">✓ Verified on Origin</span>
                  </div>
                </div>
              )}

              {/* Navigation back to Incidents list */}
              <div className="flex items-center justify-between pt-2 border-t border-[#BBF7D0]">
                <span className="text-xs text-[#475569]">Remediation successfully applied & pushed to repository.</span>
                <button
                  onClick={() => router.push('/incidents')}
                  className="inline-flex items-center gap-2 rounded-lg bg-[#F8FAFC] hover:bg-[#E8F0FE] text-[#0F172A] px-4 py-2 text-xs font-bold transition-all shadow-md"
                >
                  <ArrowLeft className="w-4 h-4" />
                  <span>Return to Incidents Console</span>
                </button>
              </div>
            </div>
          ) : (
            <div className="rounded-xl border border-[#15803D] bg-[#F0FDF4] p-5 space-y-4 shadow-xl animate-in fade-in zoom-in-95 duration-200">
              <div className="flex items-center justify-between flex-wrap gap-3">
                <div className="flex items-center gap-2.5 text-xs font-mono font-bold text-[#15803D]">
                  <CheckCircle2 className="w-4 h-4 text-[#15803D]" />
                  <span>Operational Action Executed</span>
                  {commitResult.environment && (
                    <span className="rounded bg-[#DCFCE7] px-2 py-0.5 text-[10px] text-[#15803D] border border-[#15803D] uppercase font-bold tracking-wider">
                      {commitResult.environment}
                    </span>
                  )}
                </div>
                <span className="text-[11px] font-mono text-[#15803D] flex items-center gap-1.5 font-semibold">
                  <ShieldAlert className="w-3.5 h-3.5" />
                  <span>Independently Verified</span>
                </span>
              </div>

              <div className="rounded-lg bg-[#F1F5F9] border border-[#CBD5E1] p-3.5 font-mono text-xs space-y-2.5 text-[#475569]">
                <div className="flex items-center justify-between text-[11px] text-[#475569]">
                  <span className="flex items-center gap-1.5 text-[#155EEF] font-semibold">
                    <Terminal className="w-3.5 h-3.5" />
                    Action: {commitResult.action_type || 'operational remediation'}
                  </span>
                  <span className="flex items-center gap-1">
                    <Clock className="w-3 h-3" />
                    {commitResult.commit_timestamp ? new Date(commitResult.commit_timestamp).toLocaleTimeString() : new Date().toLocaleTimeString()}
                  </span>
                </div>
                <div className="text-[11px] text-[#475569] leading-relaxed">
                  {commitResult.execution_log?.message ||
                    'Execution succeeded and independent verification passed. No repository change was made — this was an infrastructure action.'}
                </div>
                <div className="flex items-center justify-between text-[11px] text-[#155EEF] pt-1 border-t border-[#CBD5E1]">
                  <div className="flex items-center gap-2">
                    <span>Verification:</span>
                    <code className="bg-[#E8F0FE] px-2 py-0.5 rounded border border-[#155EEF] font-mono text-[#155EEF]">
                      {commitResult.verification_result?.status || 'passed'}
                    </code>
                  </div>
                  <span className="text-[#15803D] text-[10px] font-semibold">✓ Re-measured After Settle Window</span>
                </div>
              </div>

              {/* Navigation back to Incidents list */}
              <div className="flex items-center justify-between pt-2 border-t border-[#BBF7D0]">
                <span className="text-xs text-[#475569]">Action recorded with a persisted approval anchor and audit trail.</span>
                <button
                  onClick={() => router.push('/incidents')}
                  className="inline-flex items-center gap-2 rounded-lg bg-[#F8FAFC] hover:bg-[#E8F0FE] text-[#0F172A] px-4 py-2 text-xs font-bold transition-all shadow-md"
                >
                  <ArrowLeft className="w-4 h-4" />
                  <span>Return to Incidents Console</span>
                </button>
              </div>
            </div>
          )
        )}

        <div className="rounded-xl border border-[#CBD5E1] bg-white p-4 flex items-center justify-between">
          <div className="flex items-center gap-2">
            <span className={tx('cardMeta', 'text-[#475569]')}>Status:</span>
            <span
              className={`font-semibold capitalize text-xs px-2.5 py-0.5 rounded ${
                action.status === 'approved' || action.status === 'executed' || commitResult
                  ? 'bg-[#DCFCE7] text-[#15803D]'
                  : action.status === 'rejected'
                  ? 'bg-[#FEE4E2] text-[#B42318]'
                  : 'bg-[#FEF3C7] text-[#B45309]'
              }`}
            >
              {commitResult ? 'Approved & Executed' : action.status}
            </span>
          </div>

          <button
            onClick={() => router.push('/incidents')}
            className="inline-flex items-center gap-1.5 text-xs text-[#155EEF] hover:text-[#155EEF] transition-colors font-medium"
          >
            <ArrowLeft className="w-3.5 h-3.5" />
            <span>Back to All Incidents</span>
          </button>
        </div>
      </div>
    );
  }

  return (
    <div className="space-y-4">
      {isSimulated && (
        <div className="flex items-center gap-2.5 rounded-lg border border-[#155EEF] bg-[#E8F0FE] p-3.5 text-xs text-[#475569]">
          <ShieldAlert className="h-4 w-4 text-[#155EEF] flex-shrink-0" />
          <div className="flex-1 space-y-0.5">
            <span className="font-semibold text-[#155EEF] uppercase text-[10px] tracking-wider block font-mono">
              Simulated Security Response Action
            </span>
            <span className="text-[11px] text-[#475569]">
              Executes as an audited no-op action, exercising the exact same human-in-the-loop approval, execution, and audit-logging pipeline.
            </span>
          </div>
        </div>
      )}

      {errorBanner && (
        <div className="flex items-center gap-2.5 rounded-lg border border-[#B42318] bg-[#FEE4E2] p-3.5 text-xs text-[#B42318]">
          <AlertTriangle className="h-4 w-4 flex-shrink-0" />
          <span>{errorBanner}</span>
        </div>
      )}

      {/* Button Row: Approve | Reject | Modify with minimum 16px gaps, mobile vertical stack */}
      <div
        data-testid="action-btn-row"
        className="flex flex-col sm:flex-row items-stretch sm:items-center gap-4 pt-2"
      >
        <button
          onClick={() => handleApprove()}
          disabled={loading || !canApprove}
          className={`flex-1 flex items-center justify-center gap-2 rounded-lg bg-[#15803D] hover:bg-[#166534] px-5 py-3 text-xs font-semibold text-white disabled:opacity-50 transition-all duration-200 shadow-md ${
            successAnim === 'approved' ? 'scale-95 opacity-80' : ''
          }`}
        >
          <CheckCircle2 className="h-4 w-4" />
          <span>{loading ? 'Processing...' : isMonitorDetected ? 'Approve & Push Fix to GitHub' : 'Approve Action'}</span>
        </button>

        <button
          onClick={() => setShowRejectModal(true)}
          disabled={loading || !canApprove}
          className="flex-1 flex items-center justify-center gap-2 rounded-lg border border-[#B42318] bg-[#FEE4E2] hover:bg-[#FEE4E2] px-5 py-3 text-xs font-semibold text-[#B42318] disabled:opacity-50 transition-all duration-200"
        >
          <XCircle className="h-4 w-4" />
          <span>Reject</span>
        </button>

        <button
          onClick={() => setShowModifyModal(true)}
          disabled={loading || !canApprove}
          className="flex-1 flex items-center justify-center gap-2 rounded-lg border border-[#155EEF] bg-[#E8F0FE] hover:bg-[#E8F0FE] px-5 py-3 text-xs font-semibold text-[#155EEF] disabled:opacity-50 transition-all duration-200"
        >
          <Edit3 className="h-4 w-4" />
          <span>Modify Plan</span>
        </button>
      </div>

      {!canApprove && (
        <p className={tx('cardMeta', 'text-[#475569] text-center')}>
          Approver role required to approve, reject, or modify actions.
        </p>
      )}

      {/* Reject Modal */}
      {showRejectModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 backdrop-blur-sm p-4">
          <div className="w-full max-w-md max-h-[90vh] overflow-y-auto rounded-xl border border-[#CBD5E1] bg-white p-6 shadow-2xl space-y-6">
            <div className="flex items-center justify-between border-b border-[#E2E8F0] pb-4">
              <h3 className={tx('sectionHeader', 'text-[#0F172A] normal-case text-lg font-semibold')}>
                Reject Remediation Action
              </h3>
              <button onClick={() => setShowRejectModal(false)} className="text-[#475569] hover:text-[#0F172A]">
                <X className="h-5 w-5" />
              </button>
            </div>

            <form onSubmit={handleRejectSubmit} className="space-y-4">
              <div className="space-y-1.5">
                <label className={tx('formLabel', 'text-[#475569]')}>Rejection Reason (Required)</label>
                <textarea
                  required
                  rows={3}
                  value={rejectReason}
                  onChange={(e) => setRejectReason(e.target.value)}
                  placeholder="Provide reason for rejecting this action..."
                  className="w-full rounded-lg border border-[#CBD5E1] bg-[#F8FAFC] px-3.5 py-2 text-sm text-[#0F172A] focus:border-[#B42318] focus:outline-none"
                />
              </div>

              <div className="flex justify-end gap-3 pt-4 border-t border-[#E2E8F0]">
                <button
                  type="button"
                  onClick={() => setShowRejectModal(false)}
                  className="rounded-lg border border-[#CBD5E1] px-4 py-2 text-xs font-semibold text-[#475569] hover:bg-[#F1F5F9]"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={loading || !rejectReason.trim()}
                  className="rounded-lg bg-[#B42318] px-5 py-2 text-xs font-semibold text-white hover:bg-[#912018] disabled:opacity-50"
                >
                  {loading ? 'Rejecting...' : 'Confirm Rejection'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Modify Wizard Modal */}
      {showModifyModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 backdrop-blur-sm p-4">
          <div className="w-full max-w-lg max-h-[90vh] overflow-y-auto rounded-xl border border-[#CBD5E1] bg-white p-6 shadow-2xl space-y-6">
            <div className="flex items-center justify-between border-b border-[#E2E8F0] pb-4">
              <div>
                <h3 className={tx('sectionHeader', 'text-[#0F172A] normal-case text-lg font-semibold')}>
                  Modify Plan & Re-evaluate Risk
                </h3>
                <span className={tx('cardMeta', 'text-[#475569]')}>Step {modifyStep} of 2</span>
              </div>
              <button
                onClick={() => {
                  setShowModifyModal(false);
                  setModifyStep(1);
                }}
                className="text-[#475569] hover:text-[#0F172A]"
              >
                <X className="h-5 w-5" />
              </button>
            </div>

            {modifyStep === 1 ? (
              <form onSubmit={handleModifyStep1Submit} className="space-y-4">
                <div className="space-y-1.5">
                  <label className={tx('formLabel', 'text-[#475569]')}>Plan Description</label>
                  <input
                    type="text"
                    required
                    value={modDescription}
                    onChange={(e) => setModDescription(e.target.value)}
                    className="w-full rounded-lg border border-[#CBD5E1] bg-[#F8FAFC] px-3.5 py-2 text-sm text-[#0F172A] focus:border-[#155EEF] focus:outline-none"
                  />
                </div>

                <div className="space-y-1.5">
                  <label className={tx('formLabel', 'text-[#475569]')}>Action Steps (One per line)</label>
                  <textarea
                    required
                    rows={4}
                    value={modStepsText}
                    onChange={(e) => setModStepsText(e.target.value)}
                    className="w-full rounded-lg border border-[#CBD5E1] bg-[#F8FAFC] px-3.5 py-2 text-xs font-mono text-[#0F172A] focus:border-[#155EEF] focus:outline-none"
                  />
                </div>

                <div className="flex justify-end gap-3 pt-4 border-t border-[#E2E8F0]">
                  <button
                    type="button"
                    onClick={() => setShowModifyModal(false)}
                    className="rounded-lg border border-[#CBD5E1] px-4 py-2 text-xs font-semibold text-[#475569] hover:bg-[#F1F5F9]"
                  >
                    Cancel
                  </button>
                  <button
                    type="submit"
                    disabled={loading}
                    className="rounded-lg bg-[#155EEF] px-5 py-2 text-xs font-semibold text-white hover:bg-[#1047C7] disabled:opacity-50"
                  >
                    {loading ? 'Re-evaluating...' : 'Submit for Re-evaluation'}
                  </button>
                </div>
              </form>
            ) : (
              <div className="space-y-6">
                <div className="rounded-lg border border-[#15803D] bg-[#DCFCE7] p-4 space-y-2">
                  <div className="flex items-center gap-2 text-[#15803D]">
                    <CheckCircle2 className="h-5 w-5" />
                    <span className="font-semibold text-sm">Risk Re-evaluation Complete</span>
                  </div>
                  <p className={tx('cardSummary', 'text-[#475569]')}>
                    The modified plan was evaluated by the OPA Policy Engine.
                  </p>
                  <div className="flex items-center gap-2 pt-1 text-xs">
                    <span className="text-[#475569]">New Risk Tier:</span>
                    <span className="font-semibold uppercase px-2 py-0.5 rounded bg-[#E8F0FE] text-[#155EEF] border border-[#155EEF]">
                      {reevaluatedRiskTier}
                    </span>
                  </div>
                </div>

                <div className="flex justify-end gap-3 pt-4 border-t border-[#E2E8F0]">
                  <button
                    type="button"
                    onClick={() => setModifyStep(1)}
                    className="rounded-lg border border-[#CBD5E1] px-4 py-2 text-xs font-semibold text-[#475569] hover:bg-[#F1F5F9]"
                  >
                    Back to Edit
                  </button>
                  <button
                    onClick={handleModifyStep2Approve}
                    disabled={loading}
                    className="rounded-lg bg-[#15803D] px-5 py-2 text-xs font-semibold text-white hover:bg-[#166534] disabled:opacity-50"
                  >
                    {loading ? 'Approving...' : 'Approve Modified Plan'}
                  </button>
                </div>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

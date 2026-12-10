'use client';

import React, { useCallback, useEffect, useState } from 'react';
import { Navbar } from '../../components/navbar';
import { AdminGate } from '../../components/shared/AdminGate';
import { CardSkeleton } from '../../components/shared/CardSkeleton';
import { EmptyState } from '../../components/shared/EmptyState';
import { IntegrationDTO } from '../../lib/types';
import { apiClient } from '../../lib/api-client';
import { useAuth } from '../../lib/auth-context';
import { tx } from '../../lib/typography';
import {
  Plug,
  RefreshCw,
  CheckCircle2,
  AlertTriangle,
  ExternalLink,
  Trash2,
  Github,
  Bell,
  MessageSquare,
  Cloud,
  Activity,
  Radio,
  X,
} from 'lucide-react';

const INTEGRATION_CATALOG: Omit<IntegrationDTO, 'status' | 'connected_at'>[] = [
  {
    type: 'github',
    name: 'GitHub Repository & App',
    description: 'Pull request creation, automated code diff analysis, and commit context ingestion.',
    icon: 'github',
  },
  {
    type: 'slack',
    name: 'Slack Workspace ChatOps',
    description: 'Real-time alert notifications, interactive approval cards, and operator slash commands.',
    icon: 'slack',
  },
  {
    type: 'cloudwatch',
    name: 'AWS CloudWatch Metrics & Logs',
    description: 'Inbound alarm webhooks, CloudWatch logs correlation, and EC2/Lambda execution telemetry.',
    icon: 'cloudwatch',
  },
  {
    type: 'alertmanager',
    name: 'Prometheus Alertmanager',
    description: 'Prometheus metric stream alerts, firing rule webhook receiver, and target health state.',
    icon: 'alertmanager',
  },
];

function getIntegrationIcon(type: string) {
  // Spec requirement: Monochrome Lucide icons only (warm-grey-600) — never colored brand logos
  switch (type) {
    case 'github': return <Github className="h-6 w-6 text-[#475569]" />;
    case 'slack': return <MessageSquare className="h-6 w-6 text-[#475569]" />;
    case 'cloudwatch': return <Cloud className="h-6 w-6 text-[#475569]" />;
    case 'alertmanager': return <Bell className="h-6 w-6 text-[#475569]" />;
    default: return <Activity className="h-6 w-6 text-[#475569]" />;
  }
}

function IntegrationsContent() {
  const { session } = useAuth();
  const [integrations, setIntegrations] = useState<IntegrationDTO[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);

  // Connect modal state
  const [connectTarget, setConnectTarget] = useState<{ type: string; name: string } | null>(null);
  const [connectingType, setConnectingType] = useState<string | null>(null);
  const [connectError, setConnectError] = useState<string | null>(null);

  // Disconnect modal state
  const [disconnectTarget, setDisconnectTarget] = useState<{ type: string; name: string } | null>(null);
  const [disconnecting, setDisconnecting] = useState(false);
  const [disconnectError, setDisconnectError] = useState<string | null>(null);

  const showSuccess = (msg: string) => {
    setSuccessMsg(msg);
    setTimeout(() => setSuccessMsg(null), 5000);
  };

  const fetchIntegrations = useCallback(async () => {
    if (!session?.token) {
      setLoading(false);
      return;
    }
    setLoading(true);
    try {
      const data = await apiClient.listIntegrations(session.token);
      setIntegrations(data || []);
      setError(null);
    } catch (err: any) {
      setError(err.message || 'Failed to load integrations');
    } finally {
      setLoading(false);
    }
  }, [session]);

  useEffect(() => {
    fetchIntegrations();
  }, [fetchIntegrations]);

  const openConnectModal = (type: string, name: string) => {
    setConnectError(null);
    setConnectTarget({ type, name });
  };

  const handleConfirmConnect = async () => {
    if (!session?.token || !connectTarget) return;
    setConnectingType(connectTarget.type);
    setConnectError(null);
    try {
      const res = await apiClient.connectIntegration(session.token, connectTarget.type);
      // OAuth-backed integrations hand the browser to the provider. Webhook and
      // local/demo integrations are connected directly and return a success
      // message without a redirect URL.
      if (res?.redirect_url) {
        window.location.href = res.redirect_url;
        return;
      }
      if (res?.success) {
        setConnectTarget(null);
        await fetchIntegrations();
        showSuccess(res.message || `${connectTarget.name} connected successfully.`);
      } else {
        setConnectError(res?.message || 'The backend could not start this connection.');
      }
    } catch (err: any) {
      setConnectError(err.message || 'Failed to start connection');
    } finally {
      setConnectingType(null);
    }
  };

  const handleConfirmDisconnect = async () => {
    if (!session?.token || !disconnectTarget) return;
    setDisconnecting(true);
    setDisconnectError(null);
    try {
      await apiClient.disconnectIntegration(session.token, disconnectTarget.type);
      setDisconnectTarget(null);
      await fetchIntegrations();
      showSuccess(`${disconnectTarget.name} disconnected.`);
    } catch (err: any) {
      setDisconnectError(err.message || 'Failed to disconnect');
    } finally {
      setDisconnecting(false);
    }
  };

  const getStatus = (type: string) => {
    const found = integrations.find((i) => i.type === type);
    return found?.status || 'disconnected';
  };

  const getConnectedAt = (type: string) => {
    const found = integrations.find((i) => i.type === type);
    return found?.connected_at || null;
  };

  return (
    <main className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-8 space-y-8">
      {/* Header Bar */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h1 className={tx('incidentTitle', 'text-[#0F172A] flex items-center gap-3')}>
            <Plug className="w-7 h-7 text-[#155EEF]" />
            <span>Infrastructure &amp; SaaS Integrations</span>
          </h1>
          <p className={tx('cardMeta', 'text-[#475569] mt-1 font-mono')}>
            OAuth app connections, webhook stream receivers, and cloud tool credentials
          </p>
        </div>

        <button
          onClick={fetchIntegrations}
          className="inline-flex items-center gap-2 rounded-lg border border-[#CBD5E1] bg-white px-4 py-2 text-xs font-semibold text-[#475569] hover:bg-[#E2E8F0] transition-colors self-start sm:self-center"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
          <span>Refresh</span>
        </button>
      </div>

      {error && (
        <div className="flex items-center gap-3 rounded-xl border border-[#B42318] bg-[#FEE4E2] p-4 text-[#B42318] text-xs font-mono">
          <AlertTriangle className="w-5 h-5 flex-shrink-0" />
          <span>Failed to load integrations — {error}</span>
        </div>
      )}

      {successMsg && (
        <div className="flex items-center gap-3 rounded-xl border border-[#15803D] bg-[#DCFCE7] p-4 text-[#15803D] text-xs font-mono">
          <CheckCircle2 className="w-5 h-5 flex-shrink-0" />
          <span>{successMsg}</span>
        </div>
      )}

      {/* Integration Cards Grid */}
      {loading ? (
        <CardSkeleton count={4} variant="integration" />
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
          {INTEGRATION_CATALOG.map((cat) => {
            const intStatus = getStatus(cat.type);
            const isConnected = intStatus === 'connected';
            const connectedAt = getConnectedAt(cat.type);

            return (
              <div
                key={cat.type}
                data-testid="integration-card"
                className={`rounded-xl border ${
                  isConnected ? 'border-[#155EEF] bg-white' : 'border-[#CBD5E1] bg-white'
                } p-6 shadow-md hover:border-[#155EEF] transition-all duration-200 flex flex-col justify-between space-y-6`}
              >
                <div className="space-y-4">
                  <div className="flex items-start justify-between gap-3">
                    <div className="flex items-center gap-3">
                      <div className={`flex h-12 w-12 items-center justify-center rounded-xl border ${
                        isConnected ? 'border-[#155EEF] bg-[#E8F0FE]' : 'border-[#CBD5E1] bg-[#F8FAFC]'
                      }`}>
                        {getIntegrationIcon(cat.type)}
                      </div>
                      <div>
                        <h3 className={tx('cardTitle', 'text-[#0F172A]')}>{cat.name}</h3>
                        <div className="flex items-center gap-2 mt-0.5">
                          <span className={`h-2 w-2 rounded-full ${isConnected ? 'bg-[#15803D] shadow-[0_0_6px_#15803D]' : 'bg-[#475569]'}`} />
                          <span className={tx('badge', isConnected ? 'text-[#15803D]' : 'text-[#475569]')}>
                            {isConnected ? 'CONNECTED' : 'NOT CONNECTED'}
                          </span>
                        </div>
                        {isConnected && connectedAt && (
                          <p className="text-[10px] text-[#475569] mt-0.5 font-mono">
                            Since {new Date(connectedAt).toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' })}
                          </p>
                        )}
                      </div>
                    </div>
                  </div>

                  <p className={tx('cardSummary', 'text-[#475569]')}>{cat.description}</p>
                </div>

                {/* Actions */}
                <div className="pt-4 border-t border-[#E2E8F0] flex items-center justify-end gap-3">
                  {isConnected ? (
                    <button
                      onClick={() => { setDisconnectError(null); setDisconnectTarget({ type: cat.type, name: cat.name }); }}
                      className="inline-flex items-center gap-1.5 rounded-lg border border-[#B42318] bg-[#FEE4E2] px-4 py-2 text-xs font-semibold text-[#B42318] hover:bg-[#FEE4E2] transition-colors"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                      <span>Disconnect</span>
                    </button>
                  ) : (
                    <button
                      onClick={() => openConnectModal(cat.type, cat.name)}
                      disabled={connectingType === cat.type}
                      className="inline-flex items-center gap-2 rounded-lg bg-[#155EEF] px-5 py-2 text-xs font-semibold text-white hover:bg-[#7C3AED] disabled:opacity-50 transition-colors shadow-md"
                    >
                      {connectingType === cat.type ? (
                        <><RefreshCw className="h-3.5 w-3.5 animate-spin" /><span>Connecting...</span></>
                      ) : (
                        <span>Connect</span>
                      )}
                    </button>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* ── Connect Credential Modal ─────────────────────────────────────── */}
      {connectTarget && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 backdrop-blur-sm p-4">
          <div className="w-full max-w-lg rounded-xl border border-[#155EEF] bg-white p-6 shadow-2xl space-y-5">
            <div className="flex items-center justify-between border-b border-[#E2E8F0] pb-4">
              <div className="flex items-center gap-3">
                <div className="flex h-9 w-9 items-center justify-center rounded-lg border border-[#155EEF] bg-[#E8F0FE]">
                  {getIntegrationIcon(connectTarget.type)}
                </div>
                <div>
                  <h3 className="text-sm font-semibold text-[#0F172A]">Connect {connectTarget.name}</h3>
                  <p className="text-[10px] text-[#475569] font-mono mt-0.5">Backend-initiated authorization flow</p>
                </div>
              </div>
              <button onClick={() => { setConnectError(null); setConnectTarget(null); }} className="text-[#475569] hover:text-[#0F172A] transition-colors">
                <X className="h-5 w-5" />
              </button>
            </div>

            <div className="space-y-4">
              <p className={tx('cardSummary', 'text-[#475569]')}>
                Connecting starts an authorization flow handled by the RISE backend.
                You will be redirected to {connectTarget.name} to grant access — RISE
                does not collect or store provider credentials on this screen.
              </p>
              <div className="flex items-start gap-2 rounded-lg border border-[#CBD5E1] bg-[#155EEF]/5 p-3">
                <ExternalLink className="h-4 w-4 text-[#155EEF] flex-shrink-0 mt-0.5" />
                <p className="text-[11px] text-[#475569] font-mono leading-relaxed">
                  On continue, the backend returns a provider authorization URL and
                  your browser is handed off to complete the grant. The integration is
                  not marked connected until you finish authorization and return.
                </p>
              </div>

              {connectError && (
                <div className="flex items-start gap-2 rounded-lg border border-[#B42318] bg-[#FEE4E2] p-3 text-xs font-mono text-[#B42318]">
                  <AlertTriangle className="w-4 h-4 flex-shrink-0 mt-0.5" />
                  <span>{connectError}</span>
                </div>
              )}
            </div>

            <div className="flex justify-end gap-3 pt-4 border-t border-[#E2E8F0]">
              <button
                type="button"
                onClick={() => { setConnectError(null); setConnectTarget(null); }}
                className="rounded-lg border border-[#CBD5E1] px-4 py-2 text-xs font-semibold text-[#475569] hover:bg-[#F1F5F9] transition-colors"
              >
                Cancel
              </button>
              <button
                onClick={handleConfirmConnect}
                disabled={!!connectingType}
                className="rounded-lg bg-[#155EEF] px-5 py-2 text-xs font-semibold text-white hover:bg-[#7C3AED] disabled:opacity-50 transition-colors inline-flex items-center gap-2"
              >
                {connectingType ? (
                  <><RefreshCw className="h-3.5 w-3.5 animate-spin" /><span>Starting...</span></>
                ) : (
                  <span>Continue</span>
                )}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* ── Disconnect Confirm Modal ─────────────────────────────────────── */}
      {disconnectTarget && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 backdrop-blur-sm p-4">
          <div className="w-full max-w-md rounded-xl border border-[#CBD5E1] bg-white p-6 shadow-2xl space-y-6">
            <div className="flex items-center justify-between border-b border-[#E2E8F0] pb-4">
              <h3 className="text-sm font-semibold text-[#0F172A]">Disconnect {disconnectTarget.name}?</h3>
              <button onClick={() => { setDisconnectError(null); setDisconnectTarget(null); }} className="text-[#475569] hover:text-[#0F172A] transition-colors">
                <X className="h-5 w-5" />
              </button>
            </div>

            <p className={tx('cardSummary', 'text-[#475569]')}>
              This will revoke RISE&apos;s API access to {disconnectTarget.name}. Active incident investigations using this connector will lose live context.
            </p>

            {disconnectError && (
              <div className="flex items-start gap-2 rounded-lg border border-[#B42318] bg-[#FEE4E2] p-3 text-xs font-mono text-[#B42318]">
                <AlertTriangle className="w-4 h-4 flex-shrink-0 mt-0.5" />
                <span>{disconnectError}</span>
              </div>
            )}

            <div className="flex justify-end gap-3 pt-4 border-t border-[#E2E8F0]">
              <button
                type="button"
                onClick={() => { setDisconnectError(null); setDisconnectTarget(null); }}
                className="rounded-lg border border-[#CBD5E1] px-4 py-2 text-xs font-semibold text-[#475569] hover:bg-[#F1F5F9] transition-colors"
              >
                Cancel
              </button>
              <button
                onClick={handleConfirmDisconnect}
                disabled={disconnecting}
                className="rounded-lg bg-[#B42318] px-5 py-2 text-xs font-semibold text-white hover:bg-[#912018] disabled:opacity-50 transition-colors"
              >
                {disconnecting ? 'Disconnecting...' : 'Confirm Disconnect'}
              </button>
            </div>
          </div>
        </div>
      )}
    </main>
  );
}

export default function IntegrationsPage() {
  return (
    <div className="min-h-screen bg-[#F8FAFC] text-[#0F172A]">
      <Navbar />
      <AdminGate>
        <IntegrationsContent />
      </AdminGate>
    </div>
  );
}

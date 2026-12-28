import {
  ApiResponse,
  ActionApproveResponse,
  ActionModifyResponse,
  ActionRejectResponse,
  IncidentDTO,
  IncidentDetailDTO,
  KnowledgeDTO,
  PolicyDTO,
  MttrReportDTO,
  AutonomyReportDTO,
  IntegrationDTO,
  AgentRunDTO,
  AgentStepDTO,
  ProjectDTO,
  ProjectNarrativeDTO,
  ProjectSummaryDTO,
  SecretRefDTO,
} from './types';

// Keep browser requests same-origin. Next.js proxies this path to
// NEXT_PUBLIC_API_URL through next.config.js, avoiding CORS failures when the
// dashboard is accessed via a hostname other than the API's allow-list.
const API_BASE = '/api/v1';
const REQUEST_TIMEOUT_MS = 15_000;

export class ApiError extends Error {
  code: string;
  details?: Record<string, any>;
  status: number;

  constructor(message: string, code: string = 'UNKNOWN_ERROR', status: number = 500, details?: Record<string, any>) {
    super(message);
    this.name = 'ApiError';
    this.code = code;
    this.status = status;
    this.details = details;
  }
}

export interface ProjectReviewDTO {
  project: ProjectDTO;
  secrets: Array<Pick<SecretRefDTO, 'key' | 'provider' | 'reference'>>;
  steps_complete: {
    repo_connected: boolean;
    deploy_config: boolean;
    runtime_config: boolean;
    health_config: boolean;
  };
}

function stripHtmlToSnippet(html: string, maxLen = 300): string {
  // Extract <title> if present, then fall back to tag-stripped text.
  const titleMatch = html.match(/<title[^>]*>([^<]*)<\/title>/i);
  const title = titleMatch?.[1]?.trim() ?? '';
  const stripped = html
    .replace(/<script[^>]*>[\s\S]*?<\/script>/gi, ' ')
    .replace(/<style[^>]*>[\s\S]*?<\/style>/gi, ' ')
    .replace(/<[^>]+>/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();
  const body = stripped.slice(0, maxLen);
  return [title, body].filter(Boolean).join(' — ').slice(0, maxLen);
}

function friendlyHttpMessage(status: number, method: string, endpoint: string, snippet: string): string {
  const where = `${method} ${endpoint}`;
  const hint = snippet ? ` Details: ${snippet}` : '';
  if (status === 0) {
    return `Cannot reach the API (${where}). The backend may be down.${hint}`;
  }
  if (status === 401) {
    return `Not authenticated (${where}). Please sign in again.${hint}`;
  }
  if (status === 403) {
    return `Access denied (${where}). Your session may lack permission.${hint}`;
  }
  if (status === 404) {
    return `Not found (${where}). The resource may have been deleted.${hint}`;
  }
  if (status >= 500) {
    return (
      `The API is temporarily unavailable (${where} → HTTP ${status}). ` +
      `The server returned an HTML error page instead of JSON — the backend may have crashed ` +
      `or the dev proxy (NEXT_PUBLIC_API_URL) may be pointing at a stopped API. ` +
      `Check that the API is running and try again.${hint}`
    );
  }
  return `Request failed (${where} → HTTP ${status}). The server returned a non-JSON response.${hint}`;
}

function generateUUID(): string {
  if (typeof crypto !== 'undefined' && crypto.randomUUID) {
    return crypto.randomUUID();
  }
  return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, (c) => {
    const r = (Math.random() * 16) | 0;
    const v = c === 'x' ? r : (r & 0x3) | 0x8;
    return v.toString(16);
  });
}

async function request<T>(
  endpoint: string,
  options: RequestInit & { token?: string | null; idempotencyKey?: string } = {}
): Promise<T> {
  const { token, idempotencyKey, headers: customHeaders, ...fetchOpts } = options;

  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    ...(customHeaders as Record<string, string>),
  };

  // Resolve token: explicit token > stored session token > NEXT_PUBLIC_DEV_TOKEN
  const effectiveToken =
    token ||
    (typeof window !== 'undefined'
      ? (() => {
          try {
            const stored = localStorage.getItem('rise_session');
            if (stored) {
              const parsed = JSON.parse(stored);
              if (parsed?.token) return parsed.token;
            }
          } catch {}
          return process.env.NEXT_PUBLIC_DEV_TOKEN || null;
        })()
      : process.env.NEXT_PUBLIC_DEV_TOKEN || null);

  if (effectiveToken) {
    headers['Authorization'] = `Bearer ${effectiveToken}`;
  }

  if (idempotencyKey) {
    headers['Idempotency-Key'] = idempotencyKey;
  }

  // Always keep the request bounded. Some callers also provide a page-lifetime
  // AbortSignal (for example, the incident detail page), so the timeout signal
  // must be composed with that signal rather than silently ignored.
  const controller = new AbortController();
  const externalSignal = options.signal;
  const abortFromExternal = () => controller.abort();
  if (externalSignal) {
    if (externalSignal.aborted) {
      controller.abort();
    } else {
      externalSignal.addEventListener('abort', abortFromExternal, { once: true });
    }
  }
  const timeoutId = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);

  try {
    const method = (fetchOpts.method || 'GET').toUpperCase();
    const res = await fetch(`${API_BASE}${endpoint}`, {
      ...fetchOpts,
      signal: controller.signal,
      headers,
    });
    const status = typeof res.status === 'number' ? res.status : 0;
    const contentType =
      typeof res.headers?.get === 'function' ? (res.headers.get('content-type') ?? '') : '';

    let json: ApiResponse<T> | null = null;
    if (typeof res.text === 'function') {
      const text = await res.text();
      if (!text) {
        // Empty body (e.g. 204 No Content, or an empty 500 from a proxy).
        if (!res.ok) {
          throw new ApiError(
            friendlyHttpMessage(status, method, endpoint, ''),
            'HTTP_ERROR',
            status,
            { endpoint, method, contentType }
          );
        }
        return null as unknown as T;
      }
      try {
        json = JSON.parse(text) as ApiResponse<T>;
      } catch {
        // Non-JSON response (e.g. HTML 500 Internal Server Error page from
        // Next.js rewrite proxy when the API is down, or an upstream gateway).
        const snippet = stripHtmlToSnippet(text);
        if (!res.ok) {
          throw new ApiError(
            friendlyHttpMessage(status, method, endpoint, snippet),
            'HTTP_ERROR',
            status,
            { endpoint, method, contentType, snippet }
          );
        }
        throw new ApiError('Invalid response format from server', 'INVALID_JSON', status, {
          endpoint,
          method,
          contentType,
          snippet,
        });
      }
    } else if (typeof res.json === 'function') {
      try {
        json = await res.json();
      } catch {
        if (!res.ok) {
          throw new ApiError(
            friendlyHttpMessage(status, method, endpoint, ''),
            'HTTP_ERROR',
            status,
            { endpoint, method }
          );
        }
        throw new ApiError('Invalid response format from server', 'INVALID_JSON', status, {
          endpoint,
          method,
        });
      }
    }

    if (!res.ok || json?.error) {
      const error = json?.error || {
        code: 'HTTP_ERROR',
        message: friendlyHttpMessage(status, method, endpoint, ''),
      };
      throw new ApiError(error.message, error.code, status, error.details ?? { endpoint, method });
    }

    return (json?.data ?? (json as unknown as T)) as T;
  } catch (err) {
    if (controller.signal.aborted && !externalSignal?.aborted) {
      throw new ApiError(
        'The request took too long to complete. Please try again.',
        'REQUEST_TIMEOUT',
        408
      );
    }
    if (err instanceof TypeError && /fetch/i.test(err.message)) {
      throw new ApiError(
        'Unable to reach the API. Check that the API service is running and try again.',
        'NETWORK_ERROR',
        503
      );
    }
    throw err;
  } finally {
    clearTimeout(timeoutId);
    externalSignal?.removeEventListener('abort', abortFromExternal);
  }
}

export const apiClient = {
  // ── Auth ────────────────────────────────────────────────────────────
  getSession: (token: string) =>
    request<{ user_id: string; roles: string[]; tenant_id: string }>('/auth/session', {
      method: 'POST',
      token,
    }),

  // ── Incidents ───────────────────────────────────────────────────────
  listIncidents: async (token: string, params?: { status?: string; severity?: string; service?: string; projectId?: string }) => {
    const query = new URLSearchParams();
    if (params?.status) query.append('status', params.status);
    if (params?.severity) query.append('severity', params.severity);
    if (params?.service) query.append('service', params.service);
    if (params?.projectId) query.append('project_id', params.projectId);
    const qs = query.toString() ? `?${query.toString()}` : '';

    // Backend is the sole source of truth. Any error propagates so the UI can render a
    // real "cannot connect to API" state; an empty result renders a real empty state.
    // No hardcoded DEMO_INCIDENTS fallback and no client-side status fabrication.
    const realData = await request<IncidentDTO[]>(`/incidents${qs}`, { method: 'GET', token });
    const rawList = Array.isArray(realData) ? realData : [];

    const seenIds = new Set<string>();
    const deduplicated: IncidentDTO[] = [];
    for (const inc of rawList) {
      if (!seenIds.has(inc.id)) {
        seenIds.add(inc.id);
        deduplicated.push(inc);
      }
    }

    return deduplicated;
  },

  getIncidentDetail: async (token: string, incidentId: string) => {
    // Backend is the sole source of truth; on failure the error propagates so the UI
    // can surface a real error state instead of a fabricated DEMO_INCIDENT_DETAIL.
    return request<IncidentDetailDTO>(`/incidents/${incidentId}`, { method: 'GET', token });
  },

  createIncident: (
    token: string,
    data: { title: string; description: string; severity: string; affected_service: string }
  ) =>
    request<IncidentDTO>('/incidents', {
      method: 'POST',
      token,
      body: JSON.stringify(data),
    }),

  deleteIncident: (token: string, incidentId: string) =>
    request<{ deleted: boolean; incident_id: string }>(`/incidents/${incidentId}`, {
      method: 'DELETE',
      token,
    }),

  reinvestigateIncident: (token: string, incidentId: string) =>
    request<{ queued: boolean; agent_run_id: string }>(`/incidents/${incidentId}/reinvestigate`, {
      method: 'POST',
      token,
    }),

  addComment: (token: string, incidentId: string, text: string) =>
    request<{ id: string; text: string; created_at: string; author: string }>(`/incidents/${incidentId}/comment`, {
      method: 'POST',
      token,
      body: JSON.stringify({ text }),
    }),

  // ── Decisions & Actions ─────────────────────────────────────────────
  getDecision: (token: string, incidentId: string) =>
    request<any>(`/incidents/${incidentId}/decision`, { method: 'GET', token }),

  getActions: (token: string, incidentId: string) =>
    request<any[]>(`/incidents/${incidentId}/actions`, { method: 'GET', token }),

  approveAction: async (token: string, incidentId: string, actionId: string, note?: string, planHash?: string) => {
    const idempotencyKey = generateUUID();

    // No client-side fabrication: return exactly what the backend confirms. If the
    // backend is unreachable or returns an error, that error propagates so the UI can
    // surface a real failure state — never a fabricated "approved" / commit_sha success.
    return request<ActionApproveResponse>(`/incidents/${incidentId}/actions/${actionId}/approve`, {
      method: 'POST',
      token,
      idempotencyKey,
      body: JSON.stringify({ note, plan_hash: planHash }),
    });
  },

  rejectAction: (token: string, incidentId: string, actionId: string, reason: string) =>
    request<ActionRejectResponse>(`/incidents/${incidentId}/actions/${actionId}/reject`, {
      method: 'POST',
      token,
      idempotencyKey: generateUUID(),
      body: JSON.stringify({ reason }),
    }),

  modifyAction: (
    token: string,
    incidentId: string,
    actionId: string,
    modifiedPlan: { id: string; description: string; steps: string[] }
  ) =>
    request<ActionModifyResponse>(`/incidents/${incidentId}/actions/${actionId}/modify`, {
      method: 'POST',
      token,
      idempotencyKey: generateUUID(),
      body: JSON.stringify({ modified_plan: modifiedPlan }),
    }),

  // ── Root Cause & Impact ─────────────────────────────────────────────
  getRootCause: (token: string, incidentId: string) =>
    request<any>(`/incidents/${incidentId}/root-cause`, { method: 'GET', token }),

  getImpact: (token: string, incidentId: string) =>
    request<any>(`/incidents/${incidentId}/impact`, { method: 'GET', token }),

  getVerification: (token: string, incidentId: string) =>
    request<any>(`/incidents/${incidentId}/verification`, { method: 'GET', token }),

  // ── Agent Runs ──────────────────────────────────────────────────────
  listAgentRuns: (token: string, incidentId: string) =>
    request<AgentRunDTO[]>(`/incidents/${incidentId}/agent-runs`, { method: 'GET', token }),

  getAgentRunSteps: (token: string, agentRunId: string) =>
    request<AgentStepDTO[]>(`/agent-runs/${agentRunId}/steps`, { method: 'GET', token }),

  // ── Knowledge Base ──────────────────────────────────────────────────
  searchKnowledge: (token: string, params?: { q?: string; service?: string; tags?: string }) => {
    const query = new URLSearchParams();
    if (params?.q) query.append('q', params.q);
    if (params?.service) query.append('service', params.service);
    if (params?.tags) query.append('tags', params.tags);
    const qs = query.toString() ? `?${query.toString()}` : '';
    return request<KnowledgeDTO[]>(`/knowledge${qs}`, { method: 'GET', token });
  },

  createKnowledge: (token: string, data: { title: string; content: string; service?: string; tags?: string[] }) =>
    request<KnowledgeDTO>('/knowledge', {
      method: 'POST',
      token,
      body: JSON.stringify(data),
    }),

  // ── OPA Policies ────────────────────────────────────────────────────
  listPolicies: (token: string) =>
    request<PolicyDTO[]>('/policies', { method: 'GET', token }),

  createPolicy: (token: string, data: Partial<PolicyDTO>) =>
    request<PolicyDTO>('/policies', {
      method: 'POST',
      token,
      body: JSON.stringify(data),
    }),

  updatePolicy: (token: string, policyId: string, data: Partial<PolicyDTO>) =>
    request<PolicyDTO>(`/policies/${policyId}`, {
      method: 'PUT',
      token,
      body: JSON.stringify(data),
    }),

  // ── Reports ─────────────────────────────────────────────────────────
  getMttrReport: (token: string, params?: { from?: string; to?: string; service?: string }) => {
    const query = new URLSearchParams();
    if (params?.from) query.append('from', params.from);
    if (params?.to) query.append('to', params.to);
    if (params?.service) query.append('service', params.service);
    const qs = query.toString() ? `?${query.toString()}` : '';
    return request<MttrReportDTO>(`/reports/mttr${qs}`, { method: 'GET', token });
  },

  getAutonomyReport: (token: string, params?: { from?: string; to?: string }) => {
    const query = new URLSearchParams();
    if (params?.from) query.append('from', params.from);
    if (params?.to) query.append('to', params.to);
    const qs = query.toString() ? `?${query.toString()}` : '';
    return request<AutonomyReportDTO>(`/reports/autonomy${qs}`, { method: 'GET', token });
  },

  // ── Integrations ────────────────────────────────────────────────────
  listIntegrations: (token: string) =>
    request<IntegrationDTO[]>('/integrations', { method: 'GET', token }),

  connectIntegration: (token: string, type: string) =>
    request<{ redirect_url?: string | null; success: boolean; message?: string }>(
      `/integrations/${type}/connect`,
      { method: 'POST', token }
    ),

  disconnectIntegration: (token: string, type: string) =>
    request<void>(`/integrations/${type}`, { method: 'DELETE', token }),

  // ── Projects (WS-1/WS-5) ────────────────────────────────────────────
  // Backend is the sole source of truth; errors propagate so screens render
  // honest empty/error states — never demo data.
  listProjects: (token: string) =>
    request<ProjectSummaryDTO[]>('/projects', { method: 'GET', token }),

  getProject: (token: string, projectId: string) =>
    request<ProjectDTO>(`/projects/${projectId}`, { method: 'GET', token }),

  createProject: (token: string, data: { name: string; environment: string; description?: string; website_url?: string }) =>
    request<ProjectDTO>('/projects', { method: 'POST', token, body: JSON.stringify(data) }),

  connectProjectRepo: (token: string, projectId: string, repoUrl: string, defaultBranch = 'main') =>
    request<ProjectDTO>(`/projects/${projectId}/connect-repo`, {
      method: 'POST', token, body: JSON.stringify({ repo_url: repoUrl, default_branch: defaultBranch }),
    }),

  analyzeProject: (token: string, projectId: string) =>
    request<{ language: string | null; detected: string[]; manual_config_required: boolean }>(
      `/projects/${projectId}/analyze`, { method: 'POST', token }),

  updateProjectDeployConfig: (token: string, projectId: string, config: Record<string, unknown>) =>
    request<ProjectDTO>(`/projects/${projectId}/deploy-config`, {
      method: 'PUT', token, body: JSON.stringify({ config }),
    }),

  updateProjectRuntimeConfig: (token: string, projectId: string, config: Record<string, unknown>) =>
    request<ProjectDTO>(`/projects/${projectId}/runtime-config`, {
      method: 'PUT', token, body: JSON.stringify({ config }),
    }),

  updateProjectDependencies: (token: string, projectId: string, config: Record<string, unknown>) =>
    request<ProjectDTO>(`/projects/${projectId}/dependencies`, {
      method: 'PUT', token, body: JSON.stringify({ config }),
    }),

  updateProjectHealthConfig: (token: string, projectId: string, config: Record<string, unknown>) =>
    request<ProjectDTO>(`/projects/${projectId}/health-config`, {
      method: 'PUT', token, body: JSON.stringify({ config }),
    }),

  registerProjectSecret: (
    token: string,
    projectId: string,
    secret: { key: string; provider: string; reference: string }
  ) =>
    request<SecretRefDTO>(`/projects/${projectId}/secrets`, {
      method: 'POST', token, body: JSON.stringify(secret),
    }),

  getProjectReview: (token: string, projectId: string) =>
    request<ProjectReviewDTO>(`/projects/${projectId}/review`, { method: 'GET', token }),

  finalizeProject: (token: string, projectId: string) =>
    request<ProjectDTO>(`/projects/${projectId}/finalize`, { method: 'POST', token }),

  listProjectSecrets: (token: string, projectId: string) =>
    request<SecretRefDTO[]>(`/projects/${projectId}/secrets`, { method: 'GET', token }),

  getProjectHealth: (token: string, projectId: string) =>
    request<{ snapshot: { id: string; project_id: string; service_id: string | null; status: string; summary: Record<string, any>; captured_at: string } | null }>(
      `/projects/${projectId}/health`, { method: 'GET', token }),

  // ── Repository scanning + monitoring (Features A–F) ────────────────
  validateRepoAccess: (token: string, projectId: string, repoUrl: string, defaultBranch = 'main') =>
    request<{ ok: boolean; canonical_url: string; branch: string; commit_sha: string | null; default_branch: string; private: boolean }>(
      `/projects/${projectId}/validate-access`,
      { method: 'POST', token, body: JSON.stringify({ repo_url: repoUrl, default_branch: defaultBranch }) }),

  listRepoScans: (token: string, projectId: string) =>
    request<import('./types').RepoScanDTO[]>(`/projects/${projectId}/scans`, { method: 'GET', token }),

  getRepoScan: (token: string, projectId: string, scanId: string) =>
    request<import('./types').RepoScanDTO>(`/projects/${projectId}/scans/${scanId}`, { method: 'GET', token }),

  rescanProject: (token: string, projectId: string) =>
    request<import('./types').RepoScanDTO>(`/projects/${projectId}/rescan`, { method: 'POST', token }),

  pauseMonitoring: (token: string, projectId: string) =>
    request<import('./types').ProjectDTO>(`/projects/${projectId}/pause`, { method: 'POST', token }),

  resumeMonitoring: (token: string, projectId: string) =>
    request<import('./types').ProjectDTO>(`/projects/${projectId}/resume`, { method: 'POST', token }),

  disconnectRepo: (token: string, projectId: string) =>
    request<import('./types').ProjectDTO>(`/projects/${projectId}/disconnect`, { method: 'POST', token }),

  listRepoFindings: (token: string, projectId: string, params?: { severity?: string; category?: string; status?: string }) => {
    const query = new URLSearchParams();
    if (params?.severity) query.append('severity', params.severity);
    if (params?.category) query.append('category', params.category);
    if (params?.status) query.append('status', params.status);
    const qs = query.toString() ? `?${query.toString()}` : '';
    return request<import('./types').RepoFindingDTO[]>(`/projects/${projectId}/findings${qs}`, { method: 'GET', token });
  },

  getMonitoringStatus: (token: string, projectId: string) =>
    request<import('./types').MonitoringStatusDTO>(`/projects/${projectId}/monitoring`, { method: 'GET', token }),

  // ── Project breadth (honest empty/error states, never demo data) ──────
  listProjectServices: (token: string, projectId: string) =>
    request<{ id: string; name: string; environment: string; is_auto_created: boolean }[]>(
      `/projects/${projectId}/services`, { method: 'GET', token }),

  listProjectDeployments: (token: string, projectId: string) =>
    request<{ id: string; version: string; commit_sha: string | null; author: string | null; status: string; changed_files: string[]; started_at: string }[]>(
      `/projects/${projectId}/deployments`, { method: 'GET', token }),

  getProjectResources: (token: string, projectId: string) =>
    request<{ compute: { id: string; kind: string; name: string; status: string }[]; kubernetes: { id: string; kind: string; name: string; status: string }[] }>(
      `/projects/${projectId}/resources`, { method: 'GET', token }),

  listAlertRules: (token: string, projectId: string) =>
    request<{ id: string; metric: string; comparator: string; threshold: number; duration_s: number; severity: string; active: boolean }[]>(
      `/projects/${projectId}/alert-rules`, { method: 'GET', token }),

  createAlertRule: (token: string, projectId: string, data: { metric: string; comparator: string; threshold: number; duration_s?: number; severity?: string }) =>
    request<{ id: string }>(`/projects/${projectId}/alert-rules`, { method: 'POST', token, body: JSON.stringify(data) }),

  listProjectAlerts: (token: string, projectId: string) =>
    request<{ id: string; rule_id: string; state: string; started_at: string }[]>(
      `/projects/${projectId}/alerts`, { method: 'GET', token }),

  getAlert: (token: string, alertId: string) =>
    request<{
      id: string;
      project_id: string;
      project_name: string;
      rule_id: string;
      state: string;
      started_at: string;
      resolved_at: string | null;
      rule: {
        id: string;
        metric: string;
        comparator: string;
        threshold: number;
        duration_s: number;
        severity: string;
        active: boolean;
      };
    }>(`/alerts/${alertId}`, { method: 'GET', token }),

  getProjectNarrative: (token: string, projectId: string) =>
    request<ProjectNarrativeDTO>(
      `/projects/${projectId}/insights/narrative`, { method: 'GET', token }),

  generateProjectNarrative: (token: string, projectId: string, force = false) =>
    request<ProjectNarrativeDTO>(
      `/projects/${projectId}/insights/narrative${force ? '?force=true' : ''}`,
      { method: 'POST', token }),

  getHealthHistory: (token: string, projectId: string) =>
    request<{ id: string; status: string; summary: Record<string, any>; captured_at: string }[]>(
      `/projects/${projectId}/health-history`, { method: 'GET', token }),

  listSecurityFindings: (token: string, projectId: string) =>
    request<{
      id: string; severity: string; package: string | null; cve: string | null;
      runtime_impact: string | null; title: string | null; description?: string | null;
      category: string | null; rule_id?: string; file_path: string | null;
      line_start: number | null; status: string | null; incident_id?: string | null;
    }[]>(
      `/projects/${projectId}/security-findings`, { method: 'GET', token }),

  listNotificationRules: (token: string, projectId: string) =>
    request<{ id: string; condition: string; channel: string; target: string }[]>(
      `/projects/${projectId}/notification-rules`, { method: 'GET', token }),

  createNotificationRule: (token: string, projectId: string, data: { condition: string; channel: string; target: string }) =>
    request<{ id: string }>(`/projects/${projectId}/notification-rules`, { method: 'POST', token, body: JSON.stringify(data) }),

  queryProjectLogs: (token: string, projectId: string, query: string) =>
    request<{ query: string; entries: any[]; unavailable?: string }>(
      `/projects/${projectId}/logs?query=${encodeURIComponent(query)}`, { method: 'GET', token }),

  // ── GitHub File Preview ──────────────────────────────────────────────
  /**
   * Fetch the live GitHub file status for a monitor-detected bug pattern.
   * READ-ONLY — nothing is written to GitHub.
   */
  getGithubFilePreview: (token: string, filePath: string, patternId?: string | null, incidentId?: string | null) => {
    const query = new URLSearchParams({ file_path: filePath });
    if (patternId) query.append('pattern_id', patternId);
    if (incidentId) query.append('incident_id', incidentId);
    return request<{
      file_path: string;
      github_url: string;
      file_sha: string | null;
      ref: string;
      is_bug_present: boolean | null;
      is_fixed: boolean | null;
      pattern_id: string | null;
      pattern_title: string | null;
      pattern_description: string | null;
      current_content_snippet: string | null;
      proposed_diff: string | null;
      error?: string;
    }>(`/github/file-preview?${query.toString()}`, { method: 'GET', token });
  },
};

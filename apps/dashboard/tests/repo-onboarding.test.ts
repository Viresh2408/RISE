import { describe, it, expect, vi, afterEach } from 'vitest';
import { apiClient } from '../lib/api-client';

function mockJson(data: unknown) {
  return {
    ok: true,
    status: 200,
    headers: { get: () => 'application/json' },
    text: async () =>
      JSON.stringify({
        data,
        meta: { request_id: 'req-1', timestamp: new Date().toISOString() },
        error: null,
      }),
  } as unknown as Response;
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe('Repository onboarding API client', () => {
  it('validateRepoAccess posts repo_url to the validate-access endpoint', async () => {
    const spy = vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      mockJson({ ok: true, canonical_url: 'https://github.com/acme/shop', branch: 'main', commit_sha: 'abc123', default_branch: 'main', private: false })
    );
    const res = await apiClient.validateRepoAccess('tok', 'proj-1', 'https://github.com/acme/shop', 'main');
    expect(spy).toHaveBeenCalledTimes(1);
    const [url, opts] = spy.mock.calls[0];
    expect(url).toBe('/api/v1/projects/proj-1/validate-access');
    expect(opts?.body).toContain('acme');
    expect(res.ok).toBe(true);
    expect(res.commit_sha).toBe('abc123');
  });

  it('rescanProject posts to rescan and returns the queued scan', async () => {
    const spy = vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      mockJson({ id: 'scan-1', status: 'queued', trigger: 'manual' })
    );
    const res = await apiClient.rescanProject('tok', 'proj-1');
    expect(spy.mock.calls[0][0]).toBe('/api/v1/projects/proj-1/rescan');
    expect(res.status).toBe('queued');
  });

  it('pause/resume hit the monitoring endpoints', async () => {
    const spy = vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(mockJson({ id: 'proj-1', monitoring_enabled: false }))
      .mockResolvedValueOnce(mockJson({ id: 'proj-1', monitoring_enabled: true }));
    const paused = await apiClient.pauseMonitoring('tok', 'proj-1');
    const resumed = await apiClient.resumeMonitoring('tok', 'proj-1');
    expect(spy.mock.calls[0][0]).toBe('/api/v1/projects/proj-1/pause');
    expect(spy.mock.calls[1][0]).toBe('/api/v1/projects/proj-1/resume');
    expect(paused.monitoring_enabled).toBe(false);
    expect(resumed.monitoring_enabled).toBe(true);
  });

  it('listRepoFindings builds severity/category/status filters', async () => {
    const spy = vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(mockJson([]));
    await apiClient.listRepoFindings('tok', 'proj-1', { severity: 'SEV1', status: 'open' });
    const [url] = spy.mock.calls[0];
    expect(url).toContain('/api/v1/projects/proj-1/findings');
    expect(url).toContain('severity=SEV1');
    expect(url).toContain('status=open');
  });

  it('getMonitoringStatus returns state and severity breakdown', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      mockJson({ project_id: 'proj-1', state: 'monitoring_active', monitoring_enabled: true, open_incidents: 2, consecutive_failures: 0, severity_breakdown: { SEV2: 2 } })
    );
    const res = await apiClient.getMonitoringStatus('tok', 'proj-1');
    expect(res.state).toBe('monitoring_active');
    expect(res.severity_breakdown.SEV2).toBe(2);
  });

  it('listRepoScans returns scan history', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      mockJson([{ id: 's1', status: 'completed', trigger: 'initial', findings_count: 3, new_findings_count: 3 }])
    );
    const scans = await apiClient.listRepoScans('tok', 'proj-1');
    expect(scans).toHaveLength(1);
    expect(scans[0].status).toBe('completed');
  });

  it('surfaces backend validation errors without fabrication', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce({
      ok: false,
      status: 422,
      headers: { get: () => 'application/json' },
      text: async () =>
        JSON.stringify({
          data: null,
          meta: { request_id: 'r', timestamp: new Date().toISOString() },
          error: { code: 'REPO_URL_UNSUPPORTED_HOST', message: 'Only github.com repositories are supported', details: {} },
        }),
    } as unknown as Response);
    await expect(apiClient.validateRepoAccess('tok', 'proj-1', 'https://gitlab.com/a/b')).rejects.toMatchObject({
      code: 'REPO_URL_UNSUPPORTED_HOST',
    });
  });

  it('disconnectRepo posts to disconnect', async () => {
    const spy = vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      mockJson({ id: 'proj-1', repo_url: null })
    );
    const res = await apiClient.disconnectRepo('tok', 'proj-1');
    expect(spy.mock.calls[0][0]).toBe('/api/v1/projects/proj-1/disconnect');
    expect(res.repo_url).toBeNull();
  });
});

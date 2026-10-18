import { afterEach, describe, expect, it, vi } from 'vitest';
import { apiClient } from '../lib/api-client';

function ok(data: unknown): Response {
  return {
    ok: true,
    status: 200,
    json: async () => ({
      data,
      meta: { request_id: 'ws5-test', timestamp: new Date().toISOString() },
      error: null,
    }),
  } as Response;
}

describe('WS-5 project frontend API wiring', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('writes onboarding config, registers a reference, and reads the backend review', async () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockResolvedValue(ok({}));

    await apiClient.updateProjectDeployConfig('token', 'project-1', { manifest: 'deploy.yaml' });
    await apiClient.updateProjectRuntimeConfig('token', 'project-1', { service: 'api' });
    await apiClient.updateProjectDependencies('token', 'project-1', { database: 'postgres' });
    await apiClient.updateProjectHealthConfig('token', 'project-1', { prometheus_job: 'api' });
    await apiClient.registerProjectSecret('token', 'project-1', {
      key: 'DATABASE_URL',
      provider: 'vault',
      reference: 'secret/prod/api#DATABASE_URL',
    });
    await apiClient.getProjectReview('token', 'project-1');

    expect(fetchSpy).toHaveBeenCalledTimes(6);
    expect(fetchSpy.mock.calls.map(([url]) => url)).toEqual([
      '/api/v1/projects/project-1/deploy-config',
      '/api/v1/projects/project-1/runtime-config',
      '/api/v1/projects/project-1/dependencies',
      '/api/v1/projects/project-1/health-config',
      '/api/v1/projects/project-1/secrets',
      '/api/v1/projects/project-1/review',
    ]);

    const secretRequest = fetchSpy.mock.calls[4][1];
    expect(secretRequest?.method).toBe('POST');
    expect(secretRequest?.body).toBe(JSON.stringify({
      key: 'DATABASE_URL',
      provider: 'vault',
      reference: 'secret/prod/api#DATABASE_URL',
    }));
    expect(secretRequest?.body).not.toContain('value');
  });

  it('keeps the project scope on the existing incidents endpoint', async () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockResolvedValue(ok([]));

    await apiClient.listIncidents('token', { projectId: 'project-1' });

    expect(fetchSpy).toHaveBeenCalledWith(
      '/api/v1/incidents?project_id=project-1',
      expect.objectContaining({ method: 'GET' }),
    );
  });
});

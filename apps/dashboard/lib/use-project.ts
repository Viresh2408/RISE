'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { apiClient } from './api-client';
import type { IncidentDTO, MonitoringStatusDTO, ProjectDTO, RepoFindingDTO, RepoScanDTO } from './types';

export interface ProjectHealth {
  id: string;
  project_id: string;
  service_id: string | null;
  status: string;
  summary: Record<string, any>;
  captured_at: string;
}

/**
 * useProject(id) — the demo UI data layer (WS-5).
 * Backend is the sole source of truth; errors/empties propagate so screens
 * render honest states — never demo data.
 */
export function useProject(projectId: string, token: string) {
  const [project, setProject] = useState<ProjectDTO | null>(null);
  const [incidents, setIncidents] = useState<IncidentDTO[]>([]);
  const [health, setHealth] = useState<ProjectHealth | null>(null);
  const [scans, setScans] = useState<RepoScanDTO[]>([]);
  const [findings, setFindings] = useState<RepoFindingDTO[]>([]);
  const [monitoring, setMonitoring] = useState<MonitoringStatusDTO | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [partialError, setPartialError] = useState<string | null>(null);
  const pollTimer = useRef<ReturnType<typeof setInterval> | null>(null);

  const refresh = useCallback(async () => {
    if (!projectId) return;
    setLoading(true);
    setError(null);
    setPartialError(null);
    try {
      const [p, inc, h, sRes, fRes, mRes] = await Promise.all([
        apiClient.getProject(token, projectId),
        apiClient.listIncidents(token, { projectId }),
        apiClient.getProjectHealth(token, projectId),
        apiClient.listRepoScans(token, projectId).then(
          (val) => ({ ok: true as const, val }),
          (err) => ({ ok: false as const, err }),
        ),
        apiClient.listRepoFindings(token, projectId).then(
          (val) => ({ ok: true as const, val }),
          (err) => ({ ok: false as const, err }),
        ),
        apiClient.getMonitoringStatus(token, projectId).then(
          (val) => ({ ok: true as const, val }),
          (err) => ({ ok: false as const, err }),
        ),
      ]);
      setProject(p);
      setIncidents(Array.isArray(inc) ? inc : []);
      setHealth(h?.snapshot ?? null);
      const failures: string[] = [];
      if (sRes.ok) setScans(Array.isArray(sRes.val) ? sRes.val : []);
      else { setScans([]); failures.push('scans'); }
      if (fRes.ok) setFindings(Array.isArray(fRes.val) ? fRes.val : []);
      else { setFindings([]); failures.push('findings'); }
      if (mRes.ok) setMonitoring(mRes.val);
      else { setMonitoring(null); failures.push('monitoring status'); }
      if (failures.length > 0) {
        setPartialError(`Failed to load ${failures.join(', ')}.`);
      }
    } catch (err) {
      setProject(null);
      setIncidents([]);
      setHealth(null);
      setScans([]);
      setFindings([]);
      setMonitoring(null);
      setPartialError(null);
      setError(err instanceof Error ? err.message : 'Could not load project.');
    } finally {
      setLoading(false);
    }
  }, [projectId, token]);

  // Live updates: while a scan is queued/in-progress, refresh periodically.
  useEffect(() => {
    const active = scans.some((s) => s.status === 'queued' || s.status === 'in_progress');
    if (pollTimer.current) {
      clearInterval(pollTimer.current);
      pollTimer.current = null;
    }
    if (active && projectId && token) {
      pollTimer.current = setInterval(() => {
        void (async () => {
          try {
            const [s, m, f, inc] = await Promise.all([
              apiClient.listRepoScans(token, projectId),
              apiClient.getMonitoringStatus(token, projectId).catch(() => null),
              apiClient.listRepoFindings(token, projectId).catch(() => [] as RepoFindingDTO[]),
              apiClient.listIncidents(token, { projectId }),
            ]);
            setScans(Array.isArray(s) ? s : []);
            if (m) setMonitoring(m);
            setFindings(Array.isArray(f) ? f : []);
            setIncidents(Array.isArray(inc) ? inc : []);
          } catch {
            // Keep last-known state on transient failures.
          }
        })();
      }, 5000);
    }
    return () => {
      if (pollTimer.current) {
        clearInterval(pollTimer.current);
        pollTimer.current = null;
      }
    };
  }, [scans, projectId, token]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  return { project, incidents, health, scans, findings, monitoring, loading, error, partialError, refresh };
}

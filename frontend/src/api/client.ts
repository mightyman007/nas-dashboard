import type {
  AuditEntry,
  ContainerDetailResponse,
  ContainerSummary,
  Job,
  OsuJob,
  OsuStatus,
  Overview,
  PolicyMode,
  PolicyOverride,
  Settings,
  UiConfig,
} from './types';

const HOST_STORAGE_KEY = 'nas-dashboard-host';

export function getActiveHost(): string {
  try {
    return window.localStorage.getItem(HOST_STORAGE_KEY) ?? '';
  } catch {
    return '';
  }
}

export function setActiveHost(hostId: string): void {
  try {
    window.localStorage.setItem(HOST_STORAGE_KEY, hostId);
  } catch {
    // localStorage unavailable; default host remains active for this page.
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const activeHost = getActiveHost();
  const response = await fetch(path, {
    ...init,
    headers: {
      'Content-Type': 'application/json',
      ...(activeHost ? { 'X-Dashboard-Host': activeHost } : {}),
      ...(init?.headers ?? {}),
    },
  });
  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`;
    try {
      const data = (await response.json()) as { detail?: string };
      if (data.detail) {
        detail = data.detail;
      }
    } catch {
      // Keep HTTP status text.
    }
    throw new Error(detail);
  }
  return (await response.json()) as T;
}

export const api = {
  uiConfig: () => request<UiConfig>('/api/ui-config'),
  overview: () => request<Overview>('/api/overview'),
  refresh: () => request<{ ok: boolean; last_check: string | null }>('/api/refresh', { method: 'POST' }),
  containerDetail: (id: string) => request<ContainerDetailResponse>(`/api/containers/${encodeURIComponent(id)}`),
  logs: (id: string, tail: number) =>
    request<{ text: string; tail: number }>(
      `/api/containers/${encodeURIComponent(id)}/logs?tail=${tail}`,
    ),
  diagnostics: (id: string) =>
    request<{ text: string }>(`/api/containers/${encodeURIComponent(id)}/diagnostics`),
  action: (id: string, action: 'start' | 'stop' | 'restart') =>
    request<{ ok: boolean }>(`/api/containers/${encodeURIComponent(id)}/action`, {
      method: 'POST',
      body: JSON.stringify({ action }),
    }),
  updateContainer: (id: string) =>
    request<{ job_id: string; existing: boolean; job: Job }>(
      `/api/containers/${encodeURIComponent(id)}/update`,
      { method: 'POST' },
    ),
  updateStack: (project: string) =>
    request<{ jobs: { job_id?: string; existing?: boolean; error?: string; container?: string }[] }>(
      `/api/stacks/${encodeURIComponent(project)}/update`,
      { method: 'POST' },
    ),
  updateAll: () =>
    request<{ jobs: { job_id?: string; error?: string; container?: string }[] }>('/api/updates/apply-all', {
      method: 'POST',
    }),
  policies: () => request<{ overrides: PolicyOverride[] }>('/api/policies'),
  setPolicies: (updates: { scope: 'container' | 'stack'; key: string; mode: PolicyMode | null }[]) =>
    request<{ ok: boolean }>('/api/policies', {
      method: 'POST',
      body: JSON.stringify({ updates }),
    }),
  jobs: () => request<{ jobs: Job[] }>('/api/jobs'),
  job: (id: string) => request<{ job: Job }>(`/api/jobs/${encodeURIComponent(id)}`),
  settings: () => request<{ settings: Settings }>('/api/settings'),
  saveSettings: (settings: Partial<Settings>) =>
    request<{ settings: Settings }>('/api/settings', {
      method: 'PUT',
      body: JSON.stringify(settings),
    }),
  audit: () => request<{ audit: AuditEntry[] }>('/api/audit'),
  osuStatus: () => request<OsuStatus>('/api/osu/status'),
  osuBackup: () => request<{ job: OsuJob }>('/api/osu/backup', { method: 'POST' }),
  osuRestore: (snapshot: string) =>
    request<{ job: OsuJob }>('/api/osu/restore', {
      method: 'POST',
      body: JSON.stringify({ snapshot }),
    }),
};

export function websocketUrl(path: string): string {
  const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  const activeHost = getActiveHost();
  const separator = path.includes('?') ? '&' : '?';
  const hostParam = activeHost ? `${separator}host=${encodeURIComponent(activeHost)}` : '';
  return `${protocol}//${window.location.host}${path}${hostParam}`;
}

export function findContainer(overview: Overview | undefined, id: string): ContainerSummary | undefined {
  return overview?.containers.find((c) => c.id === id || c.name === id);
}

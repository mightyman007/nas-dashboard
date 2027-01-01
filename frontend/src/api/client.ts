import type {
  AuditEntry,
  ContainerDetailResponse,
  ContainerSummary,
  Job,
  MediaAutoApproveStatus,
  MediaDuplicate,
  MediaDuplicateSummary,
  MediaLog,
  MediaMissingSeries,
  MediaReview,
  MediaSettings,
  MediaReleaseFolder,
  MediaReleaseSeries,
  MediaReleaseSwapPreview,
  MediaSearchNowResult,
  PrefetchSimilarResult,
  MediaStatus,
  MediaVfsHealth,
  OsuJob,
  OsuStatus,
  Overview,
  PolicyMode,
  PolicyOverride,
  ResourcesResponse,
  Settings,
  SkillsHostsResponse,
  SkillsStatus,
  SkillsTroubleshootJob,
  UiConfig,
  ServiceStatusResponse,
  MediaUnrecognizedList,
  MediaUnrecognizedItem,
  MediaUnrecognizedSeries,
  MediaUnrecognizedEpisode,
  MediaFixEverythingResponse,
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

async function request<T>(path: string, init?: RequestInit, hostOverride?: string): Promise<T> {
  const activeHost = hostOverride ?? getActiveHost();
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
  serviceStatus: () => request<ServiceStatusResponse>('/api/services/status'),
  overview: () => request<Overview>('/api/overview'),
  resources: () => request<ResourcesResponse>('/api/resources'),
  // Skills Sync always shows a per-host view, independent of the global host selector.
  skillsStatus: () => request<SkillsStatus | SkillsHostsResponse>('/api/skills/status', undefined, 'all'),
  skillsTroubleshootStart: () =>
    request<{ job: SkillsTroubleshootJob }>('/api/skills/troubleshoot', { method: 'POST' }, ''),
  skillsTroubleshootJob: (id: string) =>
    request<{ job: SkillsTroubleshootJob }>(
      `/api/skills/troubleshoot/${encodeURIComponent(id)}`,
      undefined,
      '',
    ),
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
  mediaStatus: () => request<MediaStatus>('/api/media/status', undefined, 'pc'),
  mediaReleaseFolders: () =>
    request<{ folders: MediaReleaseFolder[] }>('/api/media/release-folders', undefined, 'pc'),
  mediaReleaseSeries: () =>
    request<{ series: MediaReleaseSeries[] }>('/api/media/release-series', undefined, 'pc'),
  mediaReleaseSwap: (folder: string, seriesId: number, dryRun = true) =>
    request<MediaReleaseSwapPreview>(
      '/api/media/release-swap',
      { method: 'POST', body: JSON.stringify({ folder, series_id: seriesId, dry_run: dryRun }) },
      'pc',
    ),
  mediaVfsHealth: () => request<MediaVfsHealth>('/api/media/vfs-health', undefined, 'pc'),
  mediaVfsRebuild: (clean = true) =>
    request<{ ok: boolean; clean: boolean; response: Record<string, unknown> }>(
      '/api/media/vfs/rebuild',
      { method: 'POST', body: JSON.stringify({ clean }) },
      'pc',
    ),
  mediaDuplicates: () =>
    request<{ duplicates: MediaDuplicate[]; total: number }>('/api/media/duplicates', undefined, 'pc'),
  mediaDuplicatesSummary: () =>
    request<MediaDuplicateSummary>('/api/media/duplicates/summary', undefined, 'pc'),
  mediaDuplicateAction: (fileId: number, action: 'delete' | 'remove_shoko' | 'ignore' | 'variation') =>
    request<{ ok: boolean; file_id: number; action: string; backup: string }>(
      '/api/media/duplicates/action',
      { method: 'POST', body: JSON.stringify({ file_id: fileId, action }) },
      'pc',
    ),
  mediaDuplicateActionBulk: (
    fileIds: number[],
    action: 'delete' | 'remove_shoko' | 'ignore' | 'variation' = 'delete',
  ) =>
    request<{ ok: boolean; done: number[]; errors: string[]; backup: string }>(
      '/api/media/duplicates/action-bulk',
      { method: 'POST', body: JSON.stringify({ file_ids: fileIds, action }) },
      'pc',
    ),
  mediaMissing: (includeSpecials: boolean) =>
    request<{ series: MediaMissingSeries[]; total: number }>(
      `/api/media/missing?include_specials=${includeSpecials ? 'true' : 'false'}`,
      undefined,
      'pc',
    ),
  mediaNyaaSearch: (payload: {
    series_id: number;
    episodes?: number[];
    include_batches?: boolean;
    min_seeders?: number;
  }) =>
    request<{ added: number; results: MediaReview[]; message?: string; searched_queries?: string[] }>(
      '/api/media/nyaa/search',
      { method: 'POST', body: JSON.stringify(payload) },
      'pc',
    ),
  mediaSearchNow: () =>
    request<MediaSearchNowResult>('/api/media/search-now', { method: 'POST' }, 'pc'),
  mediaPrefetchSimilar: () =>
    request<PrefetchSimilarResult>('/api/media/prefetch-similar', { method: 'POST' }, 'pc'),
  mediaAutoApproveRun: () =>
    request<Record<string, unknown>>('/api/media/auto-approve/run', { method: 'POST' }, 'pc'),
  mediaAutoApproveReset: () =>
    request<MediaAutoApproveStatus>('/api/media/auto-approve/reset', { method: 'POST' }, 'pc'),
  mediaUnrecognizedFix: () =>
    request<Record<string, unknown>>('/api/media/unrecognized/fix', { method: 'POST' }, 'pc'),
  mediaFixEverything: (dryRun: boolean) =>
    request<MediaFixEverythingResponse>(
      '/api/media/unrecognized/fix-everything',
      { method: 'POST', body: JSON.stringify({ dry_run: dryRun }) },
      'pc',
    ),
  mediaUnrecognized: () =>
    request<MediaUnrecognizedList>('/api/media/unrecognized', undefined, 'pc'),
  mediaUnrecognizedIgnore: (fileId: number) =>
    request<{ ok: boolean; file_id: number }>(
      `/api/media/unrecognized/${fileId}/ignore`,
      { method: 'POST' },
      'pc',
    ),
  mediaUnrecognizedPurgeMissing: (dryRun: boolean) =>
    request<{ ok?: boolean; dry_run?: boolean; total?: number; total_bytes?: number; items?: MediaUnrecognizedItem[]; removed?: number[]; errors?: unknown[] }>(
      '/api/media/unrecognized/purge-missing',
      { method: 'POST', body: JSON.stringify({ dry_run: dryRun }) },
      'pc',
    ),
  mediaUnrecognizedSeries: (query: string) =>
    request<{ series: MediaUnrecognizedSeries[] }>(
      `/api/media/unrecognized/series?q=${encodeURIComponent(query)}`,
      undefined,
      'pc',
    ),
  mediaUnrecognizedSeriesEpisodes: (seriesId: number) =>
    request<{ series_id: number; episodes: MediaUnrecognizedEpisode[] }>(
      `/api/media/unrecognized/series/${seriesId}/episodes`,
      undefined,
      'pc',
    ),
  mediaUnrecognizedLink: (fileId: number, episodeId: number) =>
    request<{ ok: boolean; file_id: number; episode_id: number }>(
      `/api/media/unrecognized/${fileId}/link`,
      { method: 'POST', body: JSON.stringify({ episode_id: episodeId }) },
      'pc',
    ),
  mediaReview: () => request<{ reviews: MediaReview[]; pending: number }>('/api/media/review', undefined, 'pc'),
  mediaApprove: (reviewId: string) =>
    request<{ review: MediaReview }>(
      `/api/media/review/${encodeURIComponent(reviewId)}/approve`,
      { method: 'POST' },
      'pc',
    ),
  mediaReject: (reviewId: string) =>
    request<{ review: MediaReview }>(
      `/api/media/review/${encodeURIComponent(reviewId)}/reject`,
      { method: 'POST' },
      'pc',
    ),
  mediaDesktopImport: () =>
    request<{
      ok: boolean;
      dry_run?: boolean;
      moved: { src: string; dest: string }[];
      duplicates: string[];
      unmatched: string[];
      errors: string[];
      error?: string;
    }>('/api/media/desktop/import', { method: 'POST', body: JSON.stringify({ dry_run: false }) }, 'pc'),
  mediaDesktopUndo: () =>
    request<{
      ok: boolean;
      undone: { src: string; dest: string }[];
      skipped: string[];
      errors: string[];
      message?: string;
    }>('/api/media/desktop/undo', { method: 'POST' }, 'pc'),
  mediaLogs: () => request<{ logs: MediaLog[] }>('/api/media/logs?limit=200', undefined, 'pc'),
  mediaSettings: () => request<{ settings: MediaSettings }>('/api/media/settings', undefined, 'pc'),
  mediaSaveSettings: (settings: Partial<MediaSettings>) =>
    request<{ settings: MediaSettings }>(
      '/api/media/settings',
      { method: 'PUT', body: JSON.stringify(settings) },
      'pc',
    ),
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

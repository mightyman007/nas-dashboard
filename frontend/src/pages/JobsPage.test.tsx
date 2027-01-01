import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { api, getActiveHost } from '../api/client';
import type { ContainerSummary, Job, Overview } from '../api/types';
import { ToastProvider } from '../components/ToastContext';
import { JobsPage } from './JobsPage';

vi.mock('../api/client', () => ({
  api: {
    overview: vi.fn(),
    jobs: vi.fn(),
    job: vi.fn(),
    updateContainer: vi.fn(),
  },
  getActiveHost: vi.fn(),
}));

function makeContainer(overrides: Partial<ContainerSummary> = {}): ContainerSummary {
  return {
    id: 'abc123',
    host_id: 'pc',
    host_label: 'PC',
    name: 'lidarr',
    project: 'homelab-media-pc',
    service: 'lidarr',
    image: 'lscr.io/linuxserver/lidarr:latest',
    image_id: 'sha256:old',
    version_label: '3.1.6.5079-ls54',
    state: 'running',
    running: true,
    health: 'healthy',
    status_text: 'Up 2 days',
    created_at: null,
    started_at: null,
    restart_count: 0,
    ports: [],
    policy: {
      mode: 'auto',
      default_mode: 'auto',
      source: 'default',
      note: 'Floating tag',
      workflow: 'generic',
      overridden: false,
    },
    update: {
      status: 'update_available',
      available: true,
      auto_ready: true,
      soak_pending: false,
      current_version: '3.1.6.5079-ls54',
      latest_version: null,
      local_digest: 'sha256:a41dc107e2ef71a8f6dd4dffb0e3d996dbdf1861203198f59b8a522953d1e77d',
      remote_digest: 'sha256:bf97a09d257a9b6545ffd6dc1d14ac9c1d87ad8a59e7ff18cc008ef20de9038a',
      checked_at: '2026-12-30T17:16:09Z',
      error: null,
      note: 'Floating tag — updates automatically in the maintenance window',
    },
    issue: {
      severity: 'ok',
      code: 'running',
      summary: 'Running',
      detail: '',
      suggested_actions: [],
      attention: false,
      inactive: false,
    },
    attention: false,
    inactive: false,
    compose: { working_dir: null, config_files: [] },
    ...overrides,
  };
}

function makeOverview(containers: ContainerSummary[]): Overview {
  return {
    generated_at: '2026-12-30T17:16:09Z',
    agent: { version: 'all' },
    checking: false,
    last_check: '2026-12-30T17:15:30Z',
    last_error: null,
    counts: { total: containers.length, updates_available: containers.filter((c) => c.update.available).length },
    settings: { auto_enabled: true, window_start: '03:00', window_end: '06:00', major_soak_days: 7 },
    containers,
    stacks: [],
    active_jobs: [],
  };
}

const failedJob: Job = {
  id: 'pc:3c5950db1848',
  host_id: 'pc',
  host_label: 'PC',
  kind: 'update',
  target: 'lidarr',
  title: 'Update lidarr',
  status: 'failed',
  created_at: '2026-12-30T11:00:14Z',
  started_at: '2026-12-30T11:00:14Z',
  finished_at: '2026-12-30T11:00:21Z',
  error: 'docker compose pull failed (rc=1)',
  result: null,
  output: 'pulling...',
};

function renderPage(): void {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <ToastProvider>
        <MemoryRouter>
          <JobsPage />
        </MemoryRouter>
      </ToastProvider>
    </QueryClientProvider>,
  );
}

describe('JobsPage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(getActiveHost).mockReturnValue('all');
    vi.mocked(api.jobs).mockResolvedValue({ jobs: [failedJob] });
    vi.mocked(api.updateContainer).mockResolvedValue({
      job_id: 'newjob',
      existing: false,
      job: failedJob,
    });
  });

  afterEach(() => {
    cleanup();
  });

  test('should list pending updates across hosts and apply only ready targets in All hosts', async () => {
    const ready = makeContainer();
    const soaking = makeContainer({
      id: 'pc:def456',
      name: 'soaking-app',
      project: 'other',
      update: {
        ...makeContainer().update,
        soak_pending: true,
        auto_ready: false,
        note: 'major soaking 1.0d of 7d',
      },
    });
    vi.mocked(api.overview).mockResolvedValue(makeOverview([ready, soaking]));

    renderPage();

    expect(await screen.findByText('lidarr')).toBeTruthy();
    expect(screen.getByText('soaking-app')).toBeTruthy();
    expect(screen.getByText(/1 ready/)).toBeTruthy();
    expect(screen.getAllByText('PC').length).toBeGreaterThan(0);
    expect(screen.getAllByText(/Update available/)).toHaveLength(2);

    fireEvent.click(screen.getByRole('button', { name: 'Apply all ready updates (1)' }));
    const dialog = screen.getByRole('dialog', { name: 'Apply 1 ready update(s)?' });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Queue 1 update(s)' }));

    await waitFor(() =>
      expect(api.updateContainer).toHaveBeenCalledTimes(1),
    );
    expect(api.updateContainer).toHaveBeenCalledWith('abc123');
  });

  test('should show host label and failure reason in job history', async () => {
    vi.mocked(api.overview).mockResolvedValue(makeOverview([makeContainer()]));

    renderPage();

    expect(await screen.findByText('Update lidarr')).toBeTruthy();
    expect(screen.getAllByText('PC').length).toBeGreaterThan(0);
    expect(screen.getByText('docker compose pull failed (rc=1)')).toBeTruthy();
  });
});

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { api } from '../api/client';
import type { SkillsHostStatus, SkillsStatus } from '../api/types';
import { SkillsPage } from './SkillsPage';

vi.mock('../api/client', () => ({
  api: {
    skillsStatus: vi.fn(),
    skillsTroubleshootStart: vi.fn(),
    skillsTroubleshootJob: vi.fn(),
  },
}));

function makeStatus(overrides: Partial<SkillsStatus> = {}): SkillsStatus {
  return {
    configured: true,
    repo_path: '/home/jpeezy/.claude/skills',
    opencode_dir: '/home/jpeezy/.config/opencode',
    status_file: '/home/jpeezy/.local/share/skills-sync/status.json',
    branch: 'main',
    commit: '5f37159abcdef',
    commit_short: '5f37159',
    commit_subject: 'opencode-go-usage: unify hy4-flash guard',
    commit_date: '2026-12-29T03:50:00Z',
    upstream: 'origin/main',
    ahead: 0,
    behind: 0,
    dirty_count: 0,
    dirty_files: [],
    last_sync: {
      timestamp: '2026-12-29T04:00:00Z',
      host: 'jpeezy',
      mode: 'pull',
      commit: '5f37159',
      checker_ok: true,
      checker_summary: 'OK: OpenCode plugins have no undefined references',
      model: 'opencode-go/hy4-flash',
    },
    plugins: [
      {
        name: 'opencode-go-usage/peak-model-switch.ts',
        install_path: '/home/jpeezy/.config/opencode/plugins/peak-model-switch/index.ts',
        repo_exists: true,
        installed: true,
        is_symlink: false,
        target: null,
        in_sync: true,
      },
      {
        name: 'opencode-go-usage/tui.tsx',
        install_path: '/home/jpeezy/.config/opencode/token-usage/tui.tsx',
        repo_exists: true,
        installed: true,
        is_symlink: true,
        target: '/home/jpeezy/.claude/skills/opencode-go-usage/tui.tsx',
        in_sync: true,
      },
    ],
    ...overrides,
  };
}

function renderPage(): void {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <SkillsPage />
    </QueryClientProvider>,
  );
}

describe('SkillsPage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  afterEach(() => {
    cleanup();
  });

  test('renders healthy repo and plugin status', async () => {
    vi.mocked(api.skillsStatus).mockResolvedValue(makeStatus());
    renderPage();
    expect(await screen.findByText('Skills Sync')).toBeTruthy();
    expect(await screen.findAllByText('In sync')).toHaveLength(3);
    expect(screen.getByText('Sync OK')).toBeTruthy();
    expect(screen.getByText('main')).toBeTruthy();
    expect(screen.getByText('5f37159')).toBeTruthy();
    expect(screen.getByText('opencode-go/hy4-flash')).toBeTruthy();
  });

  test('flags dirty repo and failed plugin check', async () => {
    vi.mocked(api.skillsStatus).mockResolvedValue(
      makeStatus({
        behind: 2,
        dirty_count: 1,
        dirty_files: [' M sync.sh'],
        last_sync: {
          timestamp: '2026-12-29T04:00:00Z',
          host: 'jpeezy',
          mode: 'auto',
          commit: '5f37159',
          checker_ok: false,
          checker_summary: "error TS2304: Cannot find name 'isGoDeepSeek'.",
          model: 'opencode-go/hy4-flash',
        },
      }),
    );
    renderPage();
    expect(await screen.findByText('Behind by 2')).toBeTruthy();
    expect(screen.getByText('Plugin check failed')).toBeTruthy();
    expect(screen.getByText(/Cannot find name/)).toBeTruthy();
    expect(screen.getByText(/Uncommitted changes \(1\)/)).toBeTruthy();
  });

  test('reports unconfigured host', async () => {
    vi.mocked(api.skillsStatus).mockResolvedValue(makeStatus({ configured: false }));
    renderPage();
    expect(await screen.findByText('Skills sync is not configured on this host.')).toBeTruthy();
  });

  test('renders per-host list for the All hosts view', async () => {
    const hosts: SkillsHostStatus[] = [
      { ...makeStatus(), id: 'nas', label: 'NAS', reachable: true },
      { ...makeStatus(), id: 'pc', label: 'PC', reachable: true },
    ];
    vi.mocked(api.skillsStatus).mockResolvedValue({ hosts });
    renderPage();
    expect(await screen.findByText(/NAS · Skills Sync/)).toBeTruthy();
    expect(screen.getByText(/PC · Skills Sync/)).toBeTruthy();
  });

  test('starts an agent troubleshooting job and displays its report', async () => {
    vi.mocked(api.skillsStatus).mockResolvedValue(makeStatus());
    vi.mocked(api.skillsTroubleshootStart).mockResolvedValue({
      job: {
        id: 'job123',
        status: 'running',
        started_at: '2026-12-29T22:00:00Z',
        finished_at: null,
        model: 'opencode-go/hy4-flash',
        output: '',
        error: null,
      },
    });
    vi.mocked(api.skillsTroubleshootJob).mockResolvedValue({
      job: {
        id: 'job123',
        status: 'success',
        started_at: '2026-12-29T22:00:00Z',
        finished_at: '2026-12-29T22:01:00Z',
        model: 'opencode-go/hy4-flash',
        output: 'Root cause: NAS agent unreachable at 100.75.25.33:8787',
        error: null,
      },
    });
    renderPage();
    await screen.findByText('Skills Sync');

    await userEvent.click(screen.getByRole('button', { name: 'Troubleshoot with agent' }));

    expect(api.skillsTroubleshootStart).toHaveBeenCalledTimes(1);
    expect(await screen.findByText('Agent troubleshooting')).toBeTruthy();
    expect(await screen.findByText(/NAS agent unreachable/)).toBeTruthy();
    await waitFor(() => expect(screen.getByText('Complete')).toBeTruthy());
  });
});

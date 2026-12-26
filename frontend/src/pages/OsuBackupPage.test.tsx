import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { api } from '../api/client';
import type { OsuJob, OsuSnapshot, OsuStatus } from '../api/types';
import { ToastProvider } from '../components/ToastContext';
import { OsuBackupPage } from './OsuBackupPage';

vi.mock('../api/client', () => ({
  api: {
    osuStatus: vi.fn(),
    osuBackup: vi.fn(),
    osuRestore: vi.fn(),
  },
}));

function makeSnapshot(overrides: Partial<OsuSnapshot> = {}): OsuSnapshot {
  return {
    name: 'osu-20261222-070000.tar.gz',
    size_bytes: 400 * 1024 * 1024,
    created_at: '2026-12-22T15:00:00+00:00',
    is_latest: true,
    ...overrides,
  };
}

function makeJob(overrides: Partial<OsuJob> = {}): OsuJob {
  return {
    id: 'job-1',
    action: 'backup',
    target: null,
    status: 'running',
    started_at: '2026-12-22T15:00:00+00:00',
    finished_at: null,
    output: '',
    error: null,
    ...overrides,
  };
}

function makeStatus(overrides: Partial<OsuStatus> = {}): OsuStatus {
  const latest = makeSnapshot();
  return {
    osu_running: false,
    data_dir: '/home/jpeezy/.local/share/osu',
    data_exists: true,
    data_size_bytes: 500 * 1024 * 1024,
    backup_dest: '/mnt/nas/hd backup/osu-backups',
    nas_available: true,
    snapshots: [latest, makeSnapshot({ name: 'osu-20261221-070000.tar.gz', is_latest: false })],
    latest: latest.name,
    last_backup: latest,
    retention_keep: 7,
    schedule: 'Daily at 07:05',
    script_available: true,
    job: null,
    ...overrides,
  };
}

function renderPage(): void {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <ToastProvider>
        <OsuBackupPage />
      </ToastProvider>
    </QueryClientProvider>,
  );
}

describe('OsuBackupPage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  afterEach(() => {
    cleanup();
  });

  test('should show status and snapshot list', async () => {
    // Precondition.
    vi.mocked(api.osuStatus).mockResolvedValue(makeStatus());

    // Under test.
    renderPage();

    // Postcondition.
    expect(await screen.findByRole('heading', { name: 'osu! Backups' })).toBeTruthy();
    expect(await screen.findByText(/Daily at 07:05/)).toBeTruthy();
    expect(screen.getByText('osu-20261222-070000.tar.gz')).toBeTruthy();
    expect(screen.getByText('osu-20261221-070000.tar.gz')).toBeTruthy();
    expect(screen.getByText('Latest')).toBeTruthy();
    expect(screen.getAllByRole('button', { name: 'Restore' })).toHaveLength(2);
    expect((screen.getByRole('button', { name: 'Back up now' }) as HTMLButtonElement).disabled).toBe(false);
  });

  test('should disable backup and restore while osu is running', async () => {
    // Precondition.
    vi.mocked(api.osuStatus).mockResolvedValue(makeStatus({ osu_running: true }));

    // Under test.
    renderPage();

    // Postcondition.
    expect(await screen.findByText(/osu! is running/)).toBeTruthy();
    const backupButton = screen.getByRole('button', { name: 'Back up now' }) as HTMLButtonElement;
    expect(backupButton.disabled).toBe(true);
    const restoreButtons = await screen.findAllByRole('button', { name: 'Restore' });
    for (const button of restoreButtons) {
      expect((button as HTMLButtonElement).disabled).toBe(true);
    }
  });

  test('should start a backup when clicking Back up now', async () => {
    // Precondition.
    vi.mocked(api.osuStatus).mockResolvedValue(makeStatus());
    vi.mocked(api.osuBackup).mockResolvedValue({ job: makeJob() });

    // Under test.
    renderPage();
    const backupButton = (await screen.findByRole('button', { name: 'Back up now' })) as HTMLButtonElement;
    await waitFor(() => expect(backupButton.disabled).toBe(false));
    fireEvent.click(backupButton);

    // Postcondition.
    await waitFor(() => expect(api.osuBackup).toHaveBeenCalledTimes(1));
  });

  test('should ask for confirmation before restoring a snapshot', async () => {
    // Precondition.
    vi.mocked(api.osuStatus).mockResolvedValue(makeStatus());
    vi.mocked(api.osuRestore).mockResolvedValue({ job: makeJob({ action: 'restore', target: 'osu-20261222-070000.tar.gz' }) });

    // Under test.
    renderPage();
    const restoreButtons = await screen.findAllByRole('button', { name: 'Restore' });
    fireEvent.click(restoreButtons[0]);

    // Postcondition: modal appears and only confirm triggers the restore API.
    const dialog = screen.getByRole('dialog', { name: 'Restore osu! backup' });
    expect(within(dialog).getByText(/restore-bak/)).toBeTruthy();
    expect(api.osuRestore).not.toHaveBeenCalled();

    fireEvent.click(within(dialog).getByRole('button', { name: 'Restore' }));
    await waitFor(() => expect(api.osuRestore).toHaveBeenCalledWith('osu-20261222-070000.tar.gz'));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  });

  test('should show an error banner when status cannot be loaded', async () => {
    // Precondition.
    vi.mocked(api.osuStatus).mockRejectedValue(new Error('agent down'));

    // Under test.
    renderPage();

    // Postcondition.
    expect(await screen.findByText(/Failed to load osu! backup status: agent down/)).toBeTruthy();
  });
});

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { api } from '../api/client';
import type { MediaDuplicate, MediaMissingSeries, MediaReview, MediaStatus, MediaVfsHealth } from '../api/types';
import { ToastProvider } from '../components/ToastContext';
import { MediaPage } from './MediaPage';

vi.mock('../api/client', () => ({
  api: {
    mediaStatus: vi.fn(),
    mediaDuplicates: vi.fn(),
    mediaVfsHealth: vi.fn(),
    mediaReleaseFolders: vi.fn(),
    mediaReleaseSeries: vi.fn(),
    mediaReleaseSwap: vi.fn(),
    mediaVfsRebuild: vi.fn(),
    mediaDuplicatesSummary: vi.fn(),
    mediaDuplicateAction: vi.fn(),
    mediaDuplicateActionBulk: vi.fn(),
    mediaMissing: vi.fn(),
    mediaNyaaSearch: vi.fn(),
    mediaSearchNow: vi.fn(),
    mediaPrefetchSimilar: vi.fn(),
    mediaReview: vi.fn(),
    mediaApprove: vi.fn(),
    mediaReject: vi.fn(),
    mediaLogs: vi.fn(),
    mediaDesktopImport: vi.fn(),
    mediaDesktopUndo: vi.fn(),
    mediaSettings: vi.fn(),
    mediaSaveSettings: vi.fn(),
    mediaAutoApproveRun: vi.fn(),
    mediaAutoApproveReset: vi.fn(),
    mediaUnrecognizedFix: vi.fn(),
    mediaUnrecognized: vi.fn(),
    mediaFixEverything: vi.fn(),
  },
}));

const status: MediaStatus = {
  anidb_ban: {
    http_banned: false,
    udp_banned: false,
    banned: false,
    paused: false,
    prefetch_held: false,
    checked_at: 1766760000,
    queue_waiting: 0,
    queue_blocked: 0,
    queue_total: 0,
  },
  shoko_db: '/shoko.db3',
  shoko_db_exists: true,
  library_root: '/anime',
  library_root_exists: true,
  staging_dir: '/anime/_downloads',
  staging_dir_exists: true,
  ugreen_anime_root: '/mnt/ugreen/media/hd backup/anime',
  ugreen_anime_root_exists: true,
  desktop_downloads_dir: '/mnt/ugreen/media/torrents/completed',
  desktop_downloads_dir_exists: true,
  qb_url: 'http://qbit:8080',
  qb: { ok: true, version: 'v5.3.1' },
  auto_approve: {
    enabled: true,
    dry_run: true,
    paused: false,
    failures: 0,
    approved_today: 0,
    day: '2026-12-30',
    daily_cap: 20,
    max_per_run: 5,
  },
  auto_fix: {
    enabled: true,
    dry_run: false,
    keep_english_audio: true,
    delete_duplicates: true,
    ignore_extras: true,
    last_summary: { linked: 3, ignored: 1, duplicates_removed: 2, duplicates_flagged: 0 },
  },
  settings: {
    auto_search: false,
    min_seeders: 1,
    include_batches: true,
    include_specials: false,
    qb_category: 'shoko-dashboard',
    desktop_auto_import: true,
    qb_auto_import: true,
    duplicate_alert_threshold: 5,
    auto_approve: true,
    auto_approve_dry_run: true,
    auto_approve_min_seeders: 5,
    auto_approve_trusted_only: true,
    auto_approve_batches: false,
    auto_approve_max_per_run: 5,
    auto_approve_daily_cap: 20,
    auto_approve_min_size_mb: 150,
    auto_approve_max_size_mb: 3000,
    auto_approve_min_free_gb: 50,
    auto_fix_unrecognized: true,
    auto_fix_dry_run: false,
    auto_fix_keep_english_audio: true,
    auto_fix_delete_duplicates: true,
    auto_fix_ignore_extras: true,
  },
};

const vfsHealth: MediaVfsHealth = {
  vfs_root: '/anime/!ShokoRelayVFS',
  vfs_root_exists: true,
  shoko_series_with_files: 2,
  series_with_links: 1,
  missing_count: 1,
  empty_count: 0,
  missing: [
    { series_id: 160, title: 'Jujutsu Kaisen (2023)', year: 2023, episode_count: 23, file_count: 23 },
  ],
  empty: [],
  vfs_series_dirs: 1,
  total_symlinks: 10,
  last_build: {
    path: '/cache/report',
    generated_at: '2026-12-26 13:34:36',
    series_processed: 2,
    links_created: 10,
    links_skipped: 0,
    errors: 0,
  },
};

const duplicate: MediaDuplicate = {
  file_id: 1,
  path: 'Show/Season 01/Show - S01E01.mkv',
  size_bytes: 1024,
  series_id: 1,
  series_title: 'Show',
  episode_key: 'S01E01',
  episode_number: 1,
  existing_files: [{ file_id: 2, path: 'Show/Season 01/Show - S01E01 BD.mkv', series_id: 1 }],
};

const missing: MediaMissingSeries = {
  series_id: 187,
  anidb_id: 18984,
  title: 'Sakamoto Days (2025)',
  year: 2025,
  end_date: '2025-09-16',
  missing_count: 2,
  missing_regular: [1, 2],
  missing_specials: [],
  missing_specials_count: 0,
  search_titles: ['SAKAMOTO DAYS'],
  target: { folder: 'Sakamoto Days (2025)', subdir: 'Season 01', library_root: '/anime' },
};

const review: MediaReview = {
  id: 'rev1',
  series_id: 187,
  series_title: 'Sakamoto Days (2025)',
  episode_key: '1',
  episode_numbers: [1],
  result_title: '[Group] Sakamoto Days S01E01 1080p Dual Audio',
  magnet: 'magnet:?xt=urn:btih:abc',
  torrent_url: 'https://nyaa.si/download/1.torrent',
  info_hash: 'abc',
  size_text: '1.2 GiB',
  size_bytes: 1288490188,
  seeders: 50,
  leechers: 2,
  trusted: false,
  is_batch: false,
  category: 'Anime - English-translated',
  published: '',
  status: 'pending_review',
  created_at: 1766760000,
};

function renderPage(): void {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <ToastProvider>
        <MediaPage />
      </ToastProvider>
    </QueryClientProvider>,
  );
}

describe('MediaPage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.mediaStatus).mockResolvedValue(status);
    vi.mocked(api.mediaUnrecognized).mockResolvedValue({ total: 0, total_bytes: 0, items: [] });
    vi.mocked(api.mediaDuplicates).mockResolvedValue({ duplicates: [duplicate], total: 1 });
    vi.mocked(api.mediaVfsHealth).mockResolvedValue(vfsHealth);
    vi.mocked(api.mediaReleaseFolders).mockResolvedValue({
      folders: [{ folder: 'New Show Release', video_count: 12 }],
    });
    vi.mocked(api.mediaReleaseSeries).mockResolvedValue({
      series: [{ series_id: 1, title: 'Show', linked_files: 12 }],
    });
    vi.mocked(api.mediaReleaseSwap).mockResolvedValue({
      ok: true,
      dry_run: true,
      folder: 'New Show Release',
      series_id: 1,
      series_title: 'Show',
      target: { folder: 'Show (2025)', subdir: 'Season 01', library_root: '/anime' },
      new_file_count: 12,
      mapped_count: 12,
      unmatched: [],
      duplicate_episode_numbers: {},
      old_file_count: 12,
      destination_conflicts: [],
    });
    vi.mocked(api.mediaVfsRebuild).mockResolvedValue({ ok: true, clean: true, response: {} });
    vi.mocked(api.mediaMissing).mockResolvedValue({ series: [missing], total: 1 });
    vi.mocked(api.mediaReview).mockResolvedValue({ reviews: [review], pending: 1 });
    vi.mocked(api.mediaLogs).mockResolvedValue({
      logs: [
        {
          id: 1,
          ts: 1766760000,
          level: 'error',
          action: 'approve_failed',
          target: 'rev1',
          message: 'qBittorrent add failed',
          detail: '{"failure_count": 1}',
        },
      ],
    });
    vi.mocked(api.mediaSettings).mockResolvedValue({ settings: status.settings });
    vi.mocked(api.mediaAutoApproveRun).mockResolvedValue({
      approved: 0, would_approve: 2, eligible: 2, dry_run: true, enabled: true,
    });
    vi.mocked(api.mediaAutoApproveReset).mockResolvedValue({
      enabled: true, dry_run: true, paused: false, failures: 0, approved_today: 0,
      day: '2026-12-30', daily_cap: 20, max_per_run: 5,
    });
    vi.mocked(api.mediaUnrecognizedFix).mockResolvedValue({
      linked: 1, ignored: 0, duplicates_removed: 0, duplicates_flagged: 0,
    });
  });

  afterEach(() => {
    cleanup();
  });

  test('should require confirmation before deleting a duplicate file', async () => {
    vi.mocked(api.mediaDuplicateAction).mockResolvedValue({
      ok: true,
      file_id: 1,
      action: 'delete',
      backup: '/shoko.db3.bak',
    });
    renderPage();

    expect(await screen.findByText('Show')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Delete from Shoko + disk' }));
    const dialog = screen.getByRole('dialog', { name: 'Delete from Shoko + disk' });
    expect(api.mediaDuplicateAction).not.toHaveBeenCalled();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Delete file' }));
    await waitFor(() => expect(api.mediaDuplicateAction).toHaveBeenCalledWith(1, 'delete'));
  });

  test('should search nyaa for missing completed series and route to review', async () => {
    vi.mocked(api.mediaNyaaSearch).mockResolvedValue({ added: 1, results: [review] });
    renderPage();

    fireEvent.click(await screen.findByRole('tab', { name: 'Missing from completed' }));
    expect(await screen.findByText('Sakamoto Days (2025)')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Search Nyaa' }));
    await waitFor(() =>
      expect(api.mediaNyaaSearch).toHaveBeenCalledWith(
        expect.objectContaining({ series_id: 187, episodes: [1, 2], include_batches: true }),
      ),
    );
    expect(await screen.findByRole('tab', { name: /Review Queue/ })).toBeTruthy();
  });

  test('should show auto-approval status and allow a manual dry-run check', async () => {
    renderPage();

    fireEvent.click(await screen.findByRole('tab', { name: 'Settings' }));
    expect(await screen.findByText('Auto-approval status')).toBeTruthy();
    expect(screen.getByText('Dry-run (log only)')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Run auto-approval check now' }));
    await waitFor(() => expect(api.mediaAutoApproveRun).toHaveBeenCalled());
    expect(await screen.findByText('Auto-fix unrecognized status')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Open Unrecognized tab → Fix everything now' }));
    expect(await screen.findByRole('tab', { name: 'Unrecognized', selected: true })).toBeTruthy();
  });

  test('should track Shoko VFS health and queue clean rebuild', async () => {
    renderPage();

    fireEvent.click(await screen.findByRole('tab', { name: /Shoko VFS/ }));
    expect(await screen.findByText('Jujutsu Kaisen (2023)')).toBeTruthy();
    expect(screen.getAllByText(/missing VFS dir/).length).toBeGreaterThan(0);
    expect(screen.getByText(/2026-12-26 13:34:36/)).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: 'Clean & rebuild VFS…' }));
    const dialog = screen.getByRole('dialog', { name: 'Clean & rebuild Shoko VFS' });
    expect(api.mediaVfsRebuild).not.toHaveBeenCalled();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Clean & rebuild' }));
    await waitFor(() => expect(api.mediaVfsRebuild).toHaveBeenCalledWith(true));
  });

  test('should preview and confirm replacing a release', async () => {
    renderPage();

    fireEvent.click(await screen.findByRole('tab', { name: 'Replace Release' }));
    await screen.findByRole('option', { name: /New Show Release/ });
    const folderSelect = screen.getByLabelText('New release folder');
    fireEvent.change(folderSelect, { target: { value: 'New Show Release' } });
    await screen.findByRole('option', { name: /#1, 12 linked files/ });
    const seriesSelect = screen.getByLabelText('Target Shoko series');
    fireEvent.change(seriesSelect, { target: { value: '1' } });
    fireEvent.click(screen.getByRole('button', { name: 'Preview swap' }));
    await waitFor(() => expect(api.mediaReleaseSwap).toHaveBeenCalledWith('New Show Release', 1, true));
    expect(await screen.findByText(/Preview: Show/)).toBeTruthy();

    vi.mocked(api.mediaReleaseSwap).mockResolvedValueOnce({
      ok: true,
      dry_run: false,
      folder: 'New Show Release',
      series_id: 1,
      series_title: 'Show',
      target: { folder: 'Show (2025)', subdir: 'Season 01', library_root: '/anime' },
      new_file_count: 12,
      mapped_count: 12,
      unmatched: [],
      duplicate_episode_numbers: {},
      old_file_count: 12,
      destination_conflicts: [],
      moved_new: [],
      moved_old: 12,
    });
    fireEvent.click(screen.getByRole('button', { name: 'Replace existing release' }));
    const dialog = screen.getByRole('dialog', { name: 'Replace existing release' });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Replace release' }));
    await waitFor(() => expect(api.mediaReleaseSwap).toHaveBeenCalledWith('New Show Release', 1, false));
  });

  test('should show troubleshooting logs', async () => {
    renderPage();

    fireEvent.click(await screen.findByRole('tab', { name: 'Logs' }));
    expect(await screen.findByText('qBittorrent add failed')).toBeTruthy();
    expect(screen.getByText('approve_failed')).toBeTruthy();
    expect(screen.getByText(/failure_count/)).toBeTruthy();
  });

  test('should select and bulk-delete duplicate files with confirmation', async () => {
    vi.mocked(api.mediaDuplicateActionBulk).mockResolvedValue({
      ok: true,
      done: [1],
      errors: [],
      backup: '/shoko.db3.bak',
    });
    renderPage();

    expect(await screen.findByText('Show')).toBeTruthy();
    fireEvent.click(screen.getByLabelText('Select duplicate Show/Season 01/Show - S01E01.mkv'));
    fireEvent.click(screen.getByRole('button', { name: 'Delete selected (1) from Shoko + disk' }));
    const dialog = screen.getByRole('dialog', { name: 'Delete selected duplicate files' });
    expect(api.mediaDuplicateActionBulk).not.toHaveBeenCalled();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Delete 1 file(s)' }));
    await waitFor(() => expect(api.mediaDuplicateActionBulk).toHaveBeenCalledWith([1], 'delete'));
  });

  test('should disable prefetch and show a banner during an AniDB ban', async () => {
    vi.mocked(api.mediaStatus).mockResolvedValue({
      ...status,
      anidb_ban: {
        ...status.anidb_ban,
        http_banned: true,
        banned: true,
        paused: true,
        queue_blocked: 9,
        http_ban_duration: '12:00:00',
      },
    });
    renderPage();

    expect(await screen.findByText(/AniDB HTTP ban active/)).toBeTruthy();
    expect((await screen.findByRole('button', { name: 'Prefetch similar' })).hasAttribute('disabled')).toBe(true);
    expect(screen.getByText(/9 blocked/)).toBeTruthy();
  });

  test('should run manual similar-anime prefetch from the Media header', async () => {
    vi.mocked(api.mediaPrefetchSimilar).mockResolvedValue({
      ok: true,
      queued: 2,
      returncode: 0,
    });
    renderPage();

    fireEvent.click(await screen.findByRole('button', { name: 'Prefetch similar' }));
    await waitFor(() => expect(api.mediaPrefetchSimilar).toHaveBeenCalledTimes(1));
    expect(await screen.findByText(/Prefetch similar metadata: queued 2/)).toBeTruthy();
  });

  test('should trigger search now for completed qbittorrent items and missing episodes', async () => {
    vi.mocked(api.mediaSearchNow).mockResolvedValue({
      ok: true,
      completions: { checked: 1, imported: 2 },
      desktop: { ok: true, moved: [], duplicates: [], unmatched: [], errors: [] },
      search: {
        searched: 3,
        added: 1,
        candidates: 2,
        series: [{ series_id: 187, title: 'Sakamoto Days (2025)', added: 1, results: 2 }],
        errors: [],
      },
    });
    renderPage();

    fireEvent.click(await screen.findByRole('button', { name: 'Search now' }));
    await waitFor(() => expect(api.mediaSearchNow).toHaveBeenCalledTimes(1));
    expect(await screen.findByText(/Search now: qB imported 2 file\(s\)/)).toBeTruthy();
    expect(await screen.findByRole('tab', { name: /Review Queue/ })).toBeTruthy();
  });

  test('should approve a pending torrent from the review queue', async () => {
    vi.mocked(api.mediaApprove).mockResolvedValue({ review: { ...review, status: 'downloading' } });
    renderPage();

    fireEvent.click(await screen.findByRole('tab', { name: /Review Queue/ }));
    expect(await screen.findByText('[Group] Sakamoto Days S01E01 1080p Dual Audio')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Approve & Download' }));
    await waitFor(() => expect(api.mediaApprove).toHaveBeenCalledWith('rev1'));
  });
});

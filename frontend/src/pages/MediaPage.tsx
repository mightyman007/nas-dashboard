import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useState } from 'react';
import { api } from '../api/client';
import type { MediaDuplicate, MediaMissingSeries, MediaReleaseSwapPreview, MediaReview, MediaSettings } from '../api/types';
import { Badge } from '../components/Badge';
import { Modal } from '../components/Modal';
import { MediaUnrecognizedPanel } from '../components/MediaUnrecognizedPanel';
import { useToast } from '../components/ToastContext';
import { formatBytes, type BadgeTone } from '../format';

type Tab = 'duplicates' | 'unrecognized' | 'vfs' | 'swap' | 'missing' | 'review' | 'search' | 'logs' | 'settings';
type DuplicateAction = 'delete' | 'remove_shoko' | 'ignore' | 'variation';
type SearchPayload = {
  series_id: number;
  episodes?: number[];
  include_batches?: boolean;
  min_seeders?: number;
};

function reviewTone(status: string): BadgeTone {
  if (status === 'imported') {
    return 'ok';
  }
  if (status === 'pending_review') {
    return 'info';
  }
  if (status === 'downloading' || status === 'completed') {
    return 'warn';
  }
  if (status === 'rejected') {
    return 'muted';
  }
  return 'danger';
}

function reviewLabel(status: string): string {
  return status.replace(/_/g, ' ');
}

function formatEpoch(ts?: number | null): string {
  if (!ts) {
    return '—';
  }
  return new Date(ts * 1000).toLocaleString();
}

function formatEpisodes(nums: number[]): string {
  if (nums.length === 0) {
    return '—';
  }
  if (nums.length > 18) {
    return `${nums[0]}–${nums[nums.length - 1]} (${nums.length} episodes)`;
  }
  return nums.join(', ');
}

function duplicateActionLabel(action: DuplicateAction): string {
  if (action === 'delete') {
    return 'Delete from Shoko + disk';
  }
  if (action === 'remove_shoko') {
    return 'Remove from Shoko only';
  }
  if (action === 'ignore') {
    return 'Ignore';
  }
  return 'Mark as variation';
}

function SettingsForm({
  initial,
  busy,
  onSave,
}: {
  initial: MediaSettings;
  busy: boolean;
  onSave: (settings: Partial<MediaSettings>) => void;
}): React.ReactElement {
  const [autoSearch, setAutoSearch] = useState(initial.auto_search);
  const [minSeeders, setMinSeeders] = useState(initial.min_seeders);
  const [includeBatches, setIncludeBatches] = useState(initial.include_batches);
  const [includeSpecials, setIncludeSpecials] = useState(initial.include_specials);
  const [qbCategory, setQbCategory] = useState(initial.qb_category);
  const [desktopAutoImport, setDesktopAutoImport] = useState(initial.desktop_auto_import);
  const [qbAutoImport, setQbAutoImport] = useState(initial.qb_auto_import);
  const [duplicateAlertThreshold, setDuplicateAlertThreshold] = useState(initial.duplicate_alert_threshold);
  const [autoApprove, setAutoApprove] = useState(initial.auto_approve);
  const [autoApproveDryRun, setAutoApproveDryRun] = useState(initial.auto_approve_dry_run);
  const [autoApproveMinSeeders, setAutoApproveMinSeeders] = useState(initial.auto_approve_min_seeders);
  const [autoApproveTrustedOnly, setAutoApproveTrustedOnly] = useState(initial.auto_approve_trusted_only);
  const [autoApproveBatches, setAutoApproveBatches] = useState(initial.auto_approve_batches);
  const [autoApproveMaxPerRun, setAutoApproveMaxPerRun] = useState(initial.auto_approve_max_per_run);
  const [autoApproveDailyCap, setAutoApproveDailyCap] = useState(initial.auto_approve_daily_cap);
  const [autoApproveMinSizeMb, setAutoApproveMinSizeMb] = useState(initial.auto_approve_min_size_mb);
  const [autoApproveMaxSizeMb, setAutoApproveMaxSizeMb] = useState(initial.auto_approve_max_size_mb);
  const [autoApproveMinFreeGb, setAutoApproveMinFreeGb] = useState(initial.auto_approve_min_free_gb);
  const [autoFixUnrecognized, setAutoFixUnrecognized] = useState(initial.auto_fix_unrecognized);
  const [autoFixDryRun, setAutoFixDryRun] = useState(initial.auto_fix_dry_run);
  const [autoFixKeepEnglish, setAutoFixKeepEnglish] = useState(initial.auto_fix_keep_english_audio);
  const [autoFixDeleteDups, setAutoFixDeleteDups] = useState(initial.auto_fix_delete_duplicates);
  const [autoFixIgnoreExtras, setAutoFixIgnoreExtras] = useState(initial.auto_fix_ignore_extras);

  return (
    <div className="media-settings-form">
      <label className="media-check">
        <input
          type="checkbox"
          checked={autoSearch}
          onChange={(event) => setAutoSearch(event.target.checked)}
        />
        <span>Auto-search Nyaa for missing episodes (results still require approval)</span>
      </label>
      <label className="media-check">
        <input
          type="checkbox"
          checked={includeBatches}
          onChange={(event) => setIncludeBatches(event.target.checked)}
        />
        <span>Include batch/complete releases in search results</span>
      </label>
      <label className="media-check">
        <input
          type="checkbox"
          checked={includeSpecials}
          onChange={(event) => setIncludeSpecials(event.target.checked)}
        />
        <span>Show specials-only gaps in completed-series audit</span>
      </label>
      <label className="media-check">
        <input
          type="checkbox"
          checked={desktopAutoImport}
          onChange={(event) => setDesktopAutoImport(event.target.checked)}
        />
        <span>Auto-import non-duplicate completed desktop qBittorrent downloads into anime library</span>
      </label>
      <label className="media-check">
        <input
          type="checkbox"
          checked={qbAutoImport}
          onChange={(event) => setQbAutoImport(event.target.checked)}
        />
        <span>Auto-import completed qBittorrent downloads and trigger Shoko scan/Plex refresh</span>
      </label>
      <label className="media-field">
        <span>Minimum seeders</span>
        <input
          type="number"
          min={0}
          value={minSeeders}
          onChange={(event) => setMinSeeders(Number(event.target.value) || 0)}
        />
      </label>
      <label className="media-field">
        <span>qBittorrent category</span>
        <input
          type="text"
          value={qbCategory}
          onChange={(event) => setQbCategory(event.target.value)}
        />
      </label>
      <label className="media-field">
        <span>Alert when duplicate count reaches</span>
        <input
          type="number"
          min={0}
          value={duplicateAlertThreshold}
          onChange={(event) => setDuplicateAlertThreshold(Number(event.target.value) || 0)}
        />
      </label>
      <div className="media-subhead">Auto-approve high-confidence Nyaa candidates</div>
      <p className="muted small">
        Only exact single-episode (or explicit full-gap batch) 1080p Dual/Multi-Audio releases pass.
        Start in dry-run mode to review “would auto-approve” log entries before enabling live approvals.
        Only candidates discovered after enabling are eligible; older pending items stay manual.
      </p>
      <label className="media-check">
        <input
          type="checkbox"
          checked={autoApprove}
          onChange={(event) => setAutoApprove(event.target.checked)}
        />
        <span>Enable auto-approval</span>
      </label>
      <label className="media-check">
        <input
          type="checkbox"
          checked={autoApproveDryRun}
          onChange={(event) => setAutoApproveDryRun(event.target.checked)}
        />
        <span>Dry-run only (log would-approve entries, do not send to qBittorrent)</span>
      </label>
      <label className="media-check">
        <input
          type="checkbox"
          checked={autoApproveTrustedOnly}
          onChange={(event) => setAutoApproveTrustedOnly(event.target.checked)}
        />
        <span>Trusted uploaders only</span>
      </label>
      <label className="media-check">
        <input
          type="checkbox"
          checked={autoApproveBatches}
          onChange={(event) => setAutoApproveBatches(event.target.checked)}
        />
        <span>Allow auto-approving batches that exactly cover all missing episodes</span>
      </label>
      <label className="media-field">
        <span>Minimum seeders for auto-approval</span>
        <input
          type="number"
          min={0}
          value={autoApproveMinSeeders}
          onChange={(event) => setAutoApproveMinSeeders(Number(event.target.value) || 0)}
        />
      </label>
      <label className="media-field">
        <span>Max approvals per run</span>
        <input
          type="number"
          min={1}
          value={autoApproveMaxPerRun}
          onChange={(event) => setAutoApproveMaxPerRun(Number(event.target.value) || 1)}
        />
      </label>
      <label className="media-field">
        <span>Daily approval cap</span>
        <input
          type="number"
          min={0}
          value={autoApproveDailyCap}
          onChange={(event) => setAutoApproveDailyCap(Number(event.target.value) || 0)}
        />
      </label>
      <label className="media-field">
        <span>Min size per episode (MB)</span>
        <input
          type="number"
          min={0}
          value={autoApproveMinSizeMb}
          onChange={(event) => setAutoApproveMinSizeMb(Number(event.target.value) || 0)}
        />
      </label>
      <label className="media-field">
        <span>Max size per episode (MB)</span>
        <input
          type="number"
          min={0}
          value={autoApproveMaxSizeMb}
          onChange={(event) => setAutoApproveMaxSizeMb(Number(event.target.value) || 0)}
        />
      </label>
      <label className="media-field">
        <span>Min free space on library volume (GB)</span>
        <input
          type="number"
          min={0}
          value={autoApproveMinFreeGb}
          onChange={(event) => setAutoApproveMinFreeGb(Number(event.target.value) || 0)}
        />
      </label>
      <div className="media-subhead">Auto-fix unrecognized files</div>
      <p className="muted small">
        Runs in the PC agent background loop: safely links unambiguous unrecognized files (including
        loose files matched by show title), ignores samples/extras, and resolves same-episode duplicates
        by keeping the English-audio copy with the higher quality (resolution, then bitrate). Shoko DB
        is backed up before any live change.
      </p>
      <label className="media-check">
        <input
          type="checkbox"
          checked={autoFixUnrecognized}
          onChange={(event) => setAutoFixUnrecognized(event.target.checked)}
        />
        <span>Enable auto-fix for unrecognized files</span>
      </label>
      <label className="media-check">
        <input
          type="checkbox"
          checked={autoFixDryRun}
          onChange={(event) => setAutoFixDryRun(event.target.checked)}
        />
        <span>Dry-run only (log would-link/ignore/remove actions, change nothing)</span>
      </label>
      <label className="media-check">
        <input
          type="checkbox"
          checked={autoFixKeepEnglish}
          onChange={(event) => setAutoFixKeepEnglish(event.target.checked)}
        />
        <span>Keep English-audio copies when resolving duplicates</span>
      </label>
      <label className="media-check">
        <input
          type="checkbox"
          checked={autoFixDeleteDups}
          onChange={(event) => setAutoFixDeleteDups(event.target.checked)}
        />
        <span>Delete duplicate records + files automatically (DB backup first)</span>
      </label>
      <label className="media-check">
        <input
          type="checkbox"
          checked={autoFixIgnoreExtras}
          onChange={(event) => setAutoFixIgnoreExtras(event.target.checked)}
        />
        <span>Auto-ignore samples, NCOP/NCED, menus and extras</span>
      </label>
      <div>
        <button
          type="button"
          className="btn btn-primary"
          disabled={busy}
          onClick={() =>
            onSave({
              auto_search: autoSearch,
              min_seeders: minSeeders,
              include_batches: includeBatches,
              include_specials: includeSpecials,
              qb_category: qbCategory,
              desktop_auto_import: desktopAutoImport,
              qb_auto_import: qbAutoImport,
              duplicate_alert_threshold: duplicateAlertThreshold,
              auto_approve: autoApprove,
              auto_approve_dry_run: autoApproveDryRun,
              auto_approve_min_seeders: autoApproveMinSeeders,
              auto_approve_trusted_only: autoApproveTrustedOnly,
              auto_approve_batches: autoApproveBatches,
              auto_approve_max_per_run: autoApproveMaxPerRun,
              auto_approve_daily_cap: autoApproveDailyCap,
              auto_approve_min_size_mb: autoApproveMinSizeMb,
              auto_approve_max_size_mb: autoApproveMaxSizeMb,
              auto_approve_min_free_gb: autoApproveMinFreeGb,
              auto_fix_unrecognized: autoFixUnrecognized,
              auto_fix_dry_run: autoFixDryRun,
              auto_fix_keep_english_audio: autoFixKeepEnglish,
              auto_fix_delete_duplicates: autoFixDeleteDups,
              auto_fix_ignore_extras: autoFixIgnoreExtras,
            })
          }
        >
          {busy ? 'Saving…' : 'Save media settings'}
        </button>
      </div>
    </div>
  );
}

export function MediaPage(): React.ReactElement {
  const queryClient = useQueryClient();
  const { pushToast } = useToast();
  const [tab, setTab] = useState<Tab>('duplicates');
  const [includeSpecials, setIncludeSpecials] = useState(false);
  const [dupConfirm, setDupConfirm] = useState<{ duplicate: MediaDuplicate; action: DuplicateAction } | null>(null);
  const [selectedDupIds, setSelectedDupIds] = useState<number[]>([]);
  const [dupBulkConfirm, setDupBulkConfirm] = useState(false);
  const [vfsConfirm, setVfsConfirm] = useState(false);
  const [swapFolder, setSwapFolder] = useState('');
  const [swapSeriesId, setSwapSeriesId] = useState('');
  const [swapPreview, setSwapPreview] = useState<MediaReleaseSwapPreview | null>(null);
  const [swapConfirm, setSwapConfirm] = useState(false);
  const [reviewFilter, setReviewFilter] = useState<'pending' | 'all'>('pending');
  const [searchSeriesId, setSearchSeriesId] = useState('');
  const [searchEpisodes, setSearchEpisodes] = useState('');
  const [searchIncludeBatches, setSearchIncludeBatches] = useState(true);

  const statusQuery = useQuery({
    queryKey: ['mediaStatus'],
    queryFn: api.mediaStatus,
    refetchInterval: 30000,
  });
  const vfsQuery = useQuery({
    queryKey: ['mediaVfsHealth'],
    queryFn: api.mediaVfsHealth,
    refetchInterval: 30000,
  });
  const releaseFoldersQuery = useQuery({
    queryKey: ['mediaReleaseFolders'],
    queryFn: api.mediaReleaseFolders,
    enabled: tab === 'swap',
  });
  const releaseSeriesQuery = useQuery({
    queryKey: ['mediaReleaseSeries'],
    queryFn: api.mediaReleaseSeries,
    enabled: tab === 'swap',
  });
  const duplicatesQuery = useQuery({
    queryKey: ['mediaDuplicates'],
    queryFn: api.mediaDuplicates,
    enabled: tab === 'duplicates',
    staleTime: 15000,
  });
  const missingQuery = useQuery({
    queryKey: ['mediaMissing', includeSpecials],
    queryFn: () => api.mediaMissing(includeSpecials),
    staleTime: 30000,
  });
  const reviewQuery = useQuery({
    queryKey: ['mediaReview'],
    queryFn: api.mediaReview,
    refetchInterval: (query) =>
      query.state.data?.reviews.some((r) => r.status === 'downloading' || r.status === 'completed')
        ? 3000
        : 10000,
  });
  const settingsQuery = useQuery({
    queryKey: ['mediaSettings'],
    queryFn: api.mediaSettings,
  });
  const logsQuery = useQuery({
    queryKey: ['mediaLogs'],
    queryFn: api.mediaLogs,
    enabled: tab === 'logs',
    refetchInterval: 10000,
  });

  useEffect(() => {
    if (!searchSeriesId && missingQuery.data?.series.length) {
      const first = missingQuery.data.series.find((s) => s.missing_regular.length > 0) ?? missingQuery.data.series[0];
      setSearchSeriesId(String(first.series_id));
      setSearchEpisodes(first.missing_regular.join(', '));
      setSearchIncludeBatches(settingsQuery.data?.settings.include_batches ?? true);
    }
  }, [missingQuery.data, searchSeriesId, settingsQuery.data]);

  const duplicateMutation = useMutation({
    mutationFn: ({ fileId, action }: { fileId: number; action: DuplicateAction }) =>
      api.mediaDuplicateAction(fileId, action),
    onSuccess: (res) => {
      pushToast(`Duplicate action applied (${res.action})`, 'ok');
      setDupConfirm(null);
      setSelectedDupIds((ids) => ids.filter((id) => id !== res.file_id));
      queryClient.invalidateQueries({ queryKey: ['mediaDuplicates'] });
      queryClient.invalidateQueries({ queryKey: ['mediaDuplicateSummary'] });
      queryClient.invalidateQueries({ queryKey: ['mediaStatus'] });
    },
    onError: (err: Error) => pushToast(`Duplicate action failed: ${err.message}`, 'danger'),
  });

  const duplicateBulkMutation = useMutation({
    mutationFn: (fileIds: number[]) => api.mediaDuplicateActionBulk(fileIds, 'delete'),
    onSuccess: (res) => {
      pushToast(
        `Deleted ${res.done.length} duplicate file(s) from Shoko + disk` +
          (res.errors.length ? ` (${res.errors.length} error(s))` : ''),
        res.errors.length ? 'danger' : 'ok',
      );
      setDupBulkConfirm(false);
      setSelectedDupIds([]);
      queryClient.invalidateQueries({ queryKey: ['mediaDuplicates'] });
      queryClient.invalidateQueries({ queryKey: ['mediaDuplicateSummary'] });
      queryClient.invalidateQueries({ queryKey: ['mediaMissing'] });
      queryClient.invalidateQueries({ queryKey: ['mediaStatus'] });
      queryClient.invalidateQueries({ queryKey: ['mediaLogs'] });
    },
    onError: (err: Error) => pushToast(`Bulk delete failed: ${err.message}`, 'danger'),
  });

  const swapPreviewMutation = useMutation({
    mutationFn: () => api.mediaReleaseSwap(swapFolder, Number(swapSeriesId), true),
    onSuccess: (preview) => setSwapPreview(preview),
    onError: (err: Error) => pushToast(`Swap preview failed: ${err.message}`, 'danger'),
  });

  const swapMutation = useMutation({
    mutationFn: () => api.mediaReleaseSwap(swapFolder, Number(swapSeriesId), false),
    onSuccess: (res) => {
      pushToast(
        `Replaced release for ${res.series_title}: moved ${res.moved_new?.length ?? 0} new, archived ${res.moved_old ?? 0} old`,
        res.delete_errors && res.delete_errors.length ? 'danger' : 'ok',
      );
      setSwapConfirm(false);
      setSwapPreview(null);
      queryClient.invalidateQueries({ queryKey: ['mediaLogs'] });
      queryClient.invalidateQueries({ queryKey: ['mediaDuplicates'] });
      queryClient.invalidateQueries({ queryKey: ['mediaMissing'] });
      queryClient.invalidateQueries({ queryKey: ['mediaStatus'] });
      queryClient.invalidateQueries({ queryKey: ['mediaVfsHealth'] });
    },
    onError: (err: Error) => pushToast(`Release swap failed: ${err.message}`, 'danger'),
  });

  const vfsRebuildMutation = useMutation({
    mutationFn: () => api.mediaVfsRebuild(true),
    onSuccess: () => {
      pushToast('Queued ShokoRelay clean VFS rebuild', 'ok');
      setVfsConfirm(false);
      queryClient.invalidateQueries({ queryKey: ['mediaVfsHealth'] });
      queryClient.invalidateQueries({ queryKey: ['mediaLogs'] });
    },
    onError: (err: Error) => pushToast(`VFS rebuild failed: ${err.message}`, 'danger'),
  });

  const searchMutation = useMutation({
    mutationFn: (payload: SearchPayload) => api.mediaNyaaSearch(payload),
    onSuccess: (res) => {
      pushToast(
        res.message ?? `${res.added} new candidates added to Review Queue (${res.results.length} total)`,
        res.added > 0 ? 'ok' : 'info',
      );
      queryClient.invalidateQueries({ queryKey: ['mediaReview'] });
      if (res.results.length > 0) {
        setReviewFilter('pending');
        setTab('review');
      }
    },
    onError: (err: Error) => pushToast(`Nyaa search failed: ${err.message}`, 'danger'),
  });

  const searchNowMutation = useMutation({
    mutationFn: api.mediaSearchNow,
    onSuccess: (res) => {
      const qbImported = res.completions?.imported ?? 0;
      const desktopMoved = res.desktop?.moved?.length ?? 0;
      const searched = res.search?.searched ?? 0;
      const added = res.search?.added ?? 0;
      const errorCount =
        (res.search?.errors?.length ?? 0) +
        (res.desktop?.errors?.length ?? 0) +
        (res.completions?.error ? 1 : 0);
      const parts = [
        `qB imported ${qbImported} file(s)`,
        `desktop moved ${desktopMoved}`,
        `searched ${searched} series`,
        `added ${added} candidate(s)`,
      ];
      pushToast(
        `Search now: ${parts.join(', ')}`,
        errorCount > 0 ? 'danger' : added > 0 || qbImported > 0 || desktopMoved > 0 ? 'ok' : 'info',
      );
      queryClient.invalidateQueries({ queryKey: ['mediaReview'] });
      queryClient.invalidateQueries({ queryKey: ['mediaMissing'] });
      queryClient.invalidateQueries({ queryKey: ['mediaLogs'] });
      queryClient.invalidateQueries({ queryKey: ['mediaDuplicates'] });
      queryClient.invalidateQueries({ queryKey: ['mediaStatus'] });
      queryClient.invalidateQueries({ queryKey: ['mediaVfsHealth'] });
      if (added > 0) {
        setReviewFilter('pending');
        setTab('review');
      }
    },
    onError: (err: Error) => pushToast(`Search now failed: ${err.message}`, 'danger'),
  });

  const prefetchMutation = useMutation({
    mutationFn: api.mediaPrefetchSimilar,
    onSuccess: (res) => {
      if (res.aborted === 'anidb_ban') {
        pushToast('AniDB ban active — similar-anime prefetch skipped', 'danger');
      } else if (!res.ok) {
        pushToast(`Prefetch failed: ${res.error ?? res.output ?? 'unknown error'}`, 'danger');
      } else {
        pushToast(`Prefetch similar metadata: queued ${res.queued} AniDB refresh(es)`, 'ok');
      }
      queryClient.invalidateQueries({ queryKey: ['mediaStatus'] });
      queryClient.invalidateQueries({ queryKey: ['mediaLogs'] });
    },
    onError: (err: Error) => pushToast(`Prefetch failed: ${err.message}`, 'danger'),
  });

  const approveMutation = useMutation({
    mutationFn: (reviewId: string) => api.mediaApprove(reviewId),
    onSuccess: () => {
      pushToast('Torrent sent to qBittorrent', 'ok');
      queryClient.invalidateQueries({ queryKey: ['mediaReview'] });
    },
    onError: (err: Error) => pushToast(`Approve failed: ${err.message}`, 'danger'),
  });

  const rejectMutation = useMutation({
    mutationFn: (reviewId: string) => api.mediaReject(reviewId),
    onSuccess: () => {
      pushToast('Candidate rejected', 'info');
      queryClient.invalidateQueries({ queryKey: ['mediaReview'] });
    },
    onError: (err: Error) => pushToast(`Reject failed: ${err.message}`, 'danger'),
  });

  const saveSettingsMutation = useMutation({
    mutationFn: (settings: Partial<MediaSettings>) => api.mediaSaveSettings(settings),
    onSuccess: () => {
      pushToast('Media settings saved', 'ok');
      queryClient.invalidateQueries({ queryKey: ['mediaSettings'] });
      queryClient.invalidateQueries({ queryKey: ['mediaStatus'] });
    },
    onError: (err: Error) => pushToast(`Save failed: ${err.message}`, 'danger'),
  });

  const autoApproveRunMutation = useMutation({
    mutationFn: api.mediaAutoApproveRun,
    onSuccess: (res) => {
      const approved = Number(res?.approved ?? 0);
      const would = Number(res?.would_approve ?? 0);
      pushToast(
        `Auto-approval: ${approved} approved, ${would} would approve` +
          (res?.paused ? ' (paused)' : '') +
          (res?.throttled ? ' (throttled)' : ''),
        res?.error ? 'danger' : 'info',
      );
      queryClient.invalidateQueries({ queryKey: ['mediaStatus'] });
      queryClient.invalidateQueries({ queryKey: ['mediaLogs'] });
      queryClient.invalidateQueries({ queryKey: ['mediaReview'] });
    },
    onError: (err: Error) => pushToast(`Auto-approval run failed: ${err.message}`, 'danger'),
  });

  const autoApproveResetMutation = useMutation({
    mutationFn: api.mediaAutoApproveReset,
    onSuccess: () => {
      pushToast('Auto-approval pause/failure state reset', 'ok');
      queryClient.invalidateQueries({ queryKey: ['mediaStatus'] });
    },
    onError: (err: Error) => pushToast(`Reset failed: ${err.message}`, 'danger'),
  });

  const unrecognizedFixMutation = useMutation({
    mutationFn: api.mediaUnrecognizedFix,
    onSuccess: (res) => {
      pushToast(
        `Auto-fix: linked ${Number(res?.linked ?? 0)}, ignored ${Number(res?.ignored ?? 0)}, ` +
          `removed duplicates ${Number(res?.duplicates_removed ?? 0)}`,
        res?.error ? 'danger' : 'ok',
      );
      queryClient.invalidateQueries({ queryKey: ['mediaStatus'] });
      queryClient.invalidateQueries({ queryKey: ['mediaLogs'] });
      queryClient.invalidateQueries({ queryKey: ['mediaDuplicates'] });
      queryClient.invalidateQueries({ queryKey: ['mediaDuplicatesSummary'] });
      queryClient.invalidateQueries({ queryKey: ['mediaVfsHealth'] });
    },
    onError: (err: Error) => pushToast(`Auto-fix failed: ${err.message}`, 'danger'),
  });

  const desktopImportMutation = useMutation({
    mutationFn: api.mediaDesktopImport,
    onSuccess: (res) => {
      if (!res.ok) {
        pushToast(res.error ?? 'Desktop import failed', 'danger');
        return;
      }
      pushToast(
        `Desktop import: moved ${res.moved.length}, skipped ${res.duplicates.length} duplicate(s), ` +
          `${res.unmatched.length} unmatched, ${res.errors.length} error(s)`,
        res.errors.length ? 'danger' : 'ok',
      );
      queryClient.invalidateQueries({ queryKey: ['mediaLogs'] });
      queryClient.invalidateQueries({ queryKey: ['mediaMissing'] });
      queryClient.invalidateQueries({ queryKey: ['mediaDuplicates'] });
      queryClient.invalidateQueries({ queryKey: ['mediaStatus'] });
    },
    onError: (err: Error) => pushToast(`Desktop import failed: ${err.message}`, 'danger'),
  });

  const desktopUndoMutation = useMutation({
    mutationFn: api.mediaDesktopUndo,
    onSuccess: (res) => {
      pushToast(
        res.message ?? `Undid ${res.undone.length} move(s), skipped ${res.skipped.length}`,
        res.errors.length ? 'danger' : 'ok',
      );
      queryClient.invalidateQueries({ queryKey: ['mediaLogs'] });
      queryClient.invalidateQueries({ queryKey: ['mediaMissing'] });
      queryClient.invalidateQueries({ queryKey: ['mediaDuplicates'] });
      queryClient.invalidateQueries({ queryKey: ['mediaStatus'] });
    },
    onError: (err: Error) => pushToast(`Undo failed: ${err.message}`, 'danger'),
  });

  function runSeriesSearch(series: MediaMissingSeries, includeBatches: boolean): void {
    searchMutation.mutate({
      series_id: series.series_id,
      episodes: series.missing_regular,
      include_batches: includeBatches,
      min_seeders: settingsQuery.data?.settings.min_seeders,
    });
  }

  function selectSearchSeries(value: string): void {
    setSearchSeriesId(value);
    const series = missingQuery.data?.series.find((s) => String(s.series_id) === value);
    setSearchEpisodes(series ? series.missing_regular.join(', ') : '');
  }

  function submitManualSearch(): void {
    const seriesId = Number(searchSeriesId);
    if (!seriesId) {
      pushToast('Select a series first', 'danger');
      return;
    }
    const episodes = searchEpisodes
      .split(/[,\s]+/)
      .map((part) => Number(part))
      .filter((n) => Number.isInteger(n) && n > 0);
    searchMutation.mutate({
      series_id: seriesId,
      episodes: episodes.length ? episodes : undefined,
      include_batches: searchIncludeBatches,
      min_seeders: settingsQuery.data?.settings.min_seeders,
    });
  }

  const status = statusQuery.data;
  const autoFixSummary = (status?.auto_fix?.last_summary ?? {}) as Record<string, unknown>;
  const vfs = vfsQuery.data;
  const missingSeries = missingQuery.data?.series ?? [];
  const reviews = reviewQuery.data?.reviews ?? [];
  const pendingCount = reviewQuery.data?.pending ?? 0;
  const visibleReviews =
    reviewFilter === 'pending'
      ? reviews.filter((r) => ['pending_review', 'downloading', 'completed', 'failed'].includes(r.status))
      : reviews;

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1>Media</h1>
          <p className="muted">Shoko duplicate cleanup, completed-series gaps, and review-gated Nyaa downloads.</p>
        </div>
        <div className="page-actions">
          <button
            type="button"
            className="btn btn-secondary"
            disabled={prefetchMutation.isPending || Boolean(status?.anidb_ban?.banned)}
            title="Incrementally prefetch similar anime metadata for recently added series (manual only, rate limited)"
            onClick={() => prefetchMutation.mutate()}
          >
            {prefetchMutation.isPending ? 'Prefetching…' : 'Prefetch similar'}
          </button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={searchNowMutation.isPending}
            title="Immediately process finished qBittorrent downloads and search Nyaa for all missing episodes"
            onClick={() => searchNowMutation.mutate()}
          >
            {searchNowMutation.isPending ? 'Searching…' : 'Search now'}
          </button>
          {status && (
            <>
              {status.anidb_ban?.banned && <Badge tone="danger">AniDB ban · paused</Badge>}
              <Badge tone={status.shoko_db_exists ? 'ok' : 'danger'}>Shoko DB</Badge>
              <Badge tone={status.qb.ok ? 'ok' : 'danger'}>
                qBittorrent {status.qb.ok ? status.qb.version ?? 'connected' : 'unavailable'}
              </Badge>
            </>
          )}
        </div>
      </div>

      {statusQuery.isError && (
        <div className="error-banner">
          Failed to load media status: {(statusQuery.error as Error).message}. Select the PC host in the top bar.
        </div>
      )}
      {status?.anidb_ban?.banned && (
        <div className="info-banner">
          AniDB {status.anidb_ban.http_banned && status.anidb_ban.udp_banned
            ? 'HTTP + UDP'
            : status.anidb_ban.http_banned ? 'HTTP' : 'UDP'}{' '}
          ban active
          {status.anidb_ban.http_ban_duration ? ` (${status.anidb_ban.http_ban_duration})` : ''} —{' '}
          {status.anidb_ban.paused
            ? `AniDB metadata jobs are paused (${status.anidb_ban.queue_blocked ?? 0} blocked) and will resume automatically when the ban clears.`
            : 'pausing AniDB jobs on the next check…'}{' '}
          Local scanning, VFS, and Plex remain active.
          {status.anidb_ban.stale && ' (Ban check failed — showing last known state.)'}
        </div>
      )}
      {status?.anidb_ban?.stale && !status.anidb_ban.banned && (
        <div className="error-banner">
          AniDB ban check failed: {status.anidb_ban.error ?? 'Shoko unreachable'}. Showing last known state.
        </div>
      )}

      <div className="media-tabs" role="tablist">
        {(
          [
            ['duplicates', `Duplicates${duplicatesQuery.data?.total ? ` (${duplicatesQuery.data.total})` : ''}`],
            ['unrecognized', 'Unrecognized'],
            ['vfs', `Shoko VFS${vfs && (vfs.missing_count > 0 || vfs.empty_count > 0) ? ` ⚠ ${vfs.missing_count + vfs.empty_count}` : ''}`],
            ['swap', 'Replace Release'],
            ['missing', 'Missing from completed'],
            ['review', `Review Queue${pendingCount ? ` (${pendingCount})` : ''}`],
            ['search', 'Search'],
            ['logs', 'Logs'],
            ['settings', 'Settings'],
          ] as [Tab, string][]
        ).map(([id, label]) => (
          <button
            key={id}
            type="button"
            role="tab"
            aria-selected={tab === id}
            className={`media-tab ${tab === id ? 'active' : ''}`}
            onClick={() => setTab(id)}
          >
            {label}
          </button>
        ))}
      </div>

      {tab === 'duplicates' && (
        <section className="media-section">
          <div className="panel media-summary">
            <div>
              <strong>{duplicatesQuery.data?.total ?? 0}</strong> duplicate episode candidate(s)
              {duplicatesQuery.data?.duplicates.length ? (
                <> · {formatBytes(duplicatesQuery.data.duplicates.reduce((sum, d) => sum + d.size_bytes, 0))}</>
              ) : null}
            </div>
            <div className="muted small">
              Review existing links carefully — some are season/numbering collisions rather than true duplicates.
              Nothing is deleted automatically.
            </div>
            {(duplicatesQuery.data?.duplicates.length ?? 0) > 0 && (
              <div className="media-actions">
                <label className="media-check">
                  <input
                    type="checkbox"
                    checked={
                      selectedDupIds.length > 0 &&
                      selectedDupIds.length === duplicatesQuery.data?.duplicates.length
                    }
                    onChange={(event) =>
                      setSelectedDupIds(
                        event.target.checked
                          ? (duplicatesQuery.data?.duplicates ?? []).map((d) => d.file_id)
                          : [],
                      )
                    }
                  />
                  <span>Select all</span>
                </label>
                <button
                  type="button"
                  className="btn btn-danger btn-small"
                  disabled={selectedDupIds.length === 0 || duplicateBulkMutation.isPending}
                  onClick={() => setDupBulkConfirm(true)}
                >
                  {duplicateBulkMutation.isPending
                    ? 'Deleting…'
                    : `Delete selected (${selectedDupIds.length}) from Shoko + disk`}
                </button>
              </div>
            )}
          </div>
          {duplicatesQuery.isError && (
            <div className="error-banner">Failed to load duplicates: {(duplicatesQuery.error as Error).message}</div>
          )}
          {duplicatesQuery.isLoading && <p className="muted">Loading duplicate audit…</p>}
          {duplicatesQuery.data && duplicatesQuery.data.duplicates.length === 0 && (
            <div className="empty-panel"><p className="muted">No duplicate episode files found.</p></div>
          )}
          <div className="media-list">
            {(duplicatesQuery.data?.duplicates ?? []).map((dup) => (
              <div className="media-card" key={dup.file_id}>
                <div className="media-card-head">
                  <div className="media-check">
                    <input
                      type="checkbox"
                      aria-label={`Select duplicate ${dup.path}`}
                      checked={selectedDupIds.includes(dup.file_id)}
                      onChange={(event) =>
                        setSelectedDupIds((ids) =>
                          event.target.checked
                            ? [...ids, dup.file_id]
                            : ids.filter((id) => id !== dup.file_id),
                        )
                      }
                    />
                    <div>
                      <strong>{dup.series_title}</strong> <Badge tone="info">{dup.episode_key}</Badge>
                    </div>
                  </div>
                  <span className="muted small">File #{dup.file_id} · {formatBytes(dup.size_bytes)}</span>
                </div>
                <div className="media-file-row">
                  <span className="media-label">Unrecognized duplicate</span>
                  <span className="mono small">{dup.path}</span>
                </div>
                <div className="media-file-row">
                  <span className="media-label">Already linked file(s)</span>
                  <div>
                    {dup.existing_files.map((ef) => (
                      <div className="mono small" key={`${dup.file_id}-${ef.file_id}`}>{ef.path}</div>
                    ))}
                  </div>
                </div>
                <div className="media-actions">
                  <button
                    type="button"
                    className="btn btn-danger btn-small"
                    disabled={duplicateMutation.isPending}
                    onClick={() => setDupConfirm({ duplicate: dup, action: 'delete' })}
                  >
                    Delete from Shoko + disk
                  </button>
                  <button
                    type="button"
                    className="btn btn-secondary btn-small"
                    disabled={duplicateMutation.isPending}
                    onClick={() => setDupConfirm({ duplicate: dup, action: 'remove_shoko' })}
                  >
                    Remove from Shoko only
                  </button>
                  <button
                    type="button"
                    className="btn btn-secondary btn-small"
                    disabled={duplicateMutation.isPending}
                    onClick={() => duplicateMutation.mutate({ fileId: dup.file_id, action: 'ignore' })}
                  >
                    Ignore
                  </button>
                  <button
                    type="button"
                    className="btn btn-secondary btn-small"
                    disabled={duplicateMutation.isPending}
                    onClick={() => duplicateMutation.mutate({ fileId: dup.file_id, action: 'variation' })}
                  >
                    Mark as variation
                  </button>
                </div>
              </div>
            ))}
          </div>
        </section>
      )}

      {tab === 'unrecognized' && <MediaUnrecognizedPanel />}

      {tab === 'vfs' && (
        <section className="media-section">
          <div className="panel media-summary">
            <div>
              <strong>{vfs?.series_with_links ?? '—'}</strong> / {vfs?.shoko_series_with_files ?? '—'} linked series have VFS links
              {vfs && (vfs.missing_count > 0 || vfs.empty_count > 0) && (
                <> · <Badge tone="danger">{vfs.missing_count} missing VFS dir(s)</Badge>{' '}
                  <Badge tone="warn">{vfs.empty_count} empty</Badge></>
              )}
              {vfs && vfs.missing_count === 0 && vfs.empty_count === 0 && vfs.vfs_root_exists && (
                <> · <Badge tone="ok">VFS healthy</Badge></>
              )}
            </div>
            <div className="media-actions">
              <button
                type="button"
                className="btn btn-secondary btn-small"
                onClick={() => queryClient.invalidateQueries({ queryKey: ['mediaVfsHealth'] })}
              >
                Refresh VFS audit
              </button>
              <button
                type="button"
                className="btn btn-primary btn-small"
                disabled={vfsRebuildMutation.isPending}
                onClick={() => setVfsConfirm(true)}
              >
                Clean &amp; rebuild VFS…
              </button>
            </div>
          </div>
          {vfsQuery.isError && (
            <div className="error-banner">Failed to load Shoko VFS health: {(vfsQuery.error as Error).message}</div>
          )}
          {vfsQuery.isLoading && <p className="muted">Auditing Shoko VFS links…</p>}
          {vfs && (
            <>
              <div className="panel">
                <div className="kv-grid">
                  <div>
                    <span className="kv-label">VFS root</span>
                    <span className="mono small">{vfs.vfs_root} {vfs.vfs_root_exists ? '' : '(not mounted)'}</span>
                  </div>
                  <div>
                    <span className="kv-label">Total VFS symlinks</span>
                    <span>{vfs.total_symlinks}</span>
                  </div>
                  <div>
                    <span className="kv-label">VFS series directories</span>
                    <span>{vfs.vfs_series_dirs}</span>
                  </div>
                  <div>
                    <span className="kv-label">Last VFS build report</span>
                    <span className="small">
                      {vfs.last_build?.generated_at ?? '—'}
                      {vfs.last_build?.series_processed != null && (
                        <> · {vfs.last_build.series_processed} series · {vfs.last_build.links_created ?? 0} links · {vfs.last_build.errors ?? 0} errors</>
                      )}
                    </span>
                  </div>
                </div>
                <p className="muted small">
                  ShokoRelay only refreshes VFS incrementally. Series added/linked after a build can be missing from
                  Plex until a clean rebuild runs. A clean rebuild removes and regenerates all VFS symlinks (~2–4 min).
                </p>
              </div>
              {vfs.missing.length === 0 && vfs.empty.length === 0 && (
                <div className="empty-panel"><p className="muted">All Shoko series with linked files have VFS links.</p></div>
              )}
              <div className="media-list">
                {vfs.missing.map((series) => (
                  <div className="media-card" key={`missing-${series.series_id}`}>
                    <div className="media-card-head">
                      <div>
                        <strong>{series.title}</strong>
                        {series.year && <span className="muted small"> · {series.year}</span>}
                        <span className="muted small"> · series #{series.series_id}</span>
                      </div>
                      <Badge tone="danger">missing VFS dir</Badge>
                    </div>
                    <div className="muted small">
                      {series.episode_count} linked episode(s), {series.file_count} file(s) in Shoko but no !ShokoRelayVFS/{series.series_id}
                    </div>
                  </div>
                ))}
                {vfs.empty.map((series) => (
                  <div className="media-card" key={`empty-${series.series_id}`}>
                    <div className="media-card-head">
                      <div>
                        <strong>{series.title}</strong>
                        {series.year && <span className="muted small"> · {series.year}</span>}
                        <span className="muted small"> · series #{series.series_id}</span>
                      </div>
                      <Badge tone="warn">empty VFS dir</Badge>
                    </div>
                    <div className="muted small">
                      {series.episode_count} linked episode(s) in Shoko but !ShokoRelayVFS/{series.series_id} has no symlinks
                    </div>
                  </div>
                ))}
              </div>
            </>
          )}
        </section>
      )}

      {tab === 'swap' && (
        <section className="media-section">
          <div className="panel media-form-panel">
            <div className="panel-header">Replace a show release with a new library folder</div>
            <p className="muted small">
              Use this when a new release folder was added next to an already-linked show. The existing linked files
              are moved to an excluded holding folder under _downloads (recoverable), old Shoko file records are
              removed after a DB backup, and the new files are moved into the canonical show/season layout and queued
              for Shoko autolinking + scan. Nothing is deleted immediately.
            </p>
            <div className="media-form-grid">
              <label className="media-field">
                <span>New release folder</span>
                <select
                  value={swapFolder}
                  onChange={(event) => {
                    setSwapFolder(event.target.value);
                    setSwapPreview(null);
                  }}
                >
                  <option value="">Select release folder…</option>
                  {(releaseFoldersQuery.data?.folders ?? []).map((f) => (
                    <option value={f.folder} key={f.folder}>
                      {f.folder} ({f.video_count} videos)
                    </option>
                  ))}
                </select>
              </label>
              <label className="media-field">
                <span>Target Shoko series</span>
                <select
                  value={swapSeriesId}
                  onChange={(event) => {
                    setSwapSeriesId(event.target.value);
                    setSwapPreview(null);
                  }}
                >
                  <option value="">Select series…</option>
                  {(releaseSeriesQuery.data?.series ?? []).map((s) => (
                    <option value={s.series_id} key={s.series_id}>
                      {s.title} (#{s.series_id}, {s.linked_files} linked files)
                    </option>
                  ))}
                </select>
              </label>
            </div>
            {releaseFoldersQuery.isError && (
              <div className="error-banner">Failed to load release folders: {(releaseFoldersQuery.error as Error).message}</div>
            )}
            {releaseSeriesQuery.isError && (
              <div className="error-banner">Failed to load series: {(releaseSeriesQuery.error as Error).message}</div>
            )}
            <div className="media-actions">
              <button
                type="button"
                className="btn btn-secondary"
                disabled={!swapFolder || !swapSeriesId || swapPreviewMutation.isPending}
                onClick={() => swapPreviewMutation.mutate()}
              >
                {swapPreviewMutation.isPending ? 'Checking…' : 'Preview swap'}
              </button>
              <button
                type="button"
                className="btn btn-primary"
                disabled={!swapPreview || swapPreview.mapped_count === 0 || swapMutation.isPending}
                onClick={() => setSwapConfirm(true)}
              >
                Replace existing release
              </button>
            </div>
          </div>
          {swapPreview && (
            <div className="panel">
              <div className="panel-header">
                Preview: {swapPreview.series_title} ← {swapPreview.folder}
              </div>
              <div className="media-meta-grid">
                <div>
                  <span className="media-label">New files</span>
                  <span>{swapPreview.new_file_count} files · {swapPreview.mapped_count} mapped</span>
                </div>
                <div>
                  <span className="media-label">Old linked files to archive</span>
                  <span>{swapPreview.old_file_count}</span>
                </div>
                <div>
                  <span className="media-label">Import target</span>
                  <span className="mono small">{swapPreview.target.folder}/{swapPreview.target.subdir}</span>
                </div>
                <div>
                  <span className="media-label">Problems</span>
                  <span>
                    {swapPreview.unmatched.length} unmatched · {Object.keys(swapPreview.duplicate_episode_numbers).length} duplicate episode number(s) · {swapPreview.destination_conflicts.length} destination conflict(s)
                  </span>
                </div>
              </div>
              {swapPreview.unmatched.length > 0 && (
                <details className="media-details">
                  <summary>Unmatched new files ({swapPreview.unmatched.length}) — fix names before swapping</summary>
                  {swapPreview.unmatched.slice(0, 50).map((p) => (
                    <div className="mono small" key={p}>{p}</div>
                  ))}
                </details>
              )}
              {Object.keys(swapPreview.duplicate_episode_numbers).length > 0 && (
                <div className="error-banner small">
                  Duplicate episode numbers: {Object.keys(swapPreview.duplicate_episode_numbers).slice(0, 20).join(', ')}
                </div>
              )}
              {swapPreview.destination_conflicts.length > 0 && (
                <div className="error-banner small">
                  Destination conflicts: {swapPreview.destination_conflicts.slice(0, 5).join(', ')}
                </div>
              )}
            </div>
          )}
        </section>
      )}

      {tab === 'missing' && (
        <section className="media-section">
          <div className="panel media-summary">
            <label className="media-check">
              <input
                type="checkbox"
                checked={includeSpecials}
                onChange={(event) => setIncludeSpecials(event.target.checked)}
              />
              <span>Include specials-only gaps</span>
            </label>
            <span className="muted small">{missingQuery.data?.total ?? 0} completed series with gaps</span>
          </div>
          {missingQuery.isError && (
            <div className="error-banner">Failed to load missing episodes: {(missingQuery.error as Error).message}</div>
          )}
          {missingQuery.isLoading && <p className="muted">Auditing completed series…</p>}
          <div className="media-list">
            {missingSeries.map((series) => (
              <div className="media-card" key={series.series_id}>
                <div className="media-card-head">
                  <div>
                    <strong>{series.title}</strong>
                    {series.year && <span className="muted small"> · {series.year}</span>}
                  </div>
                  <div className="media-badges">
                    {series.missing_regular.length > 0 && (
                      <Badge tone="warn">{series.missing_regular.length} missing regular</Badge>
                    )}
                    {series.missing_specials_count > 0 && (
                      <Badge tone="muted">{series.missing_specials_count} specials</Badge>
                    )}
                  </div>
                </div>
                <div className="media-meta-grid">
                  <div>
                    <span className="media-label">Missing regular</span>
                    <span>{formatEpisodes(series.missing_regular)}</span>
                  </div>
                  <div>
                    <span className="media-label">Import target</span>
                    <span className="mono small">{series.target.folder}/{series.target.subdir}</span>
                  </div>
                  <div>
                    <span className="media-label">Search titles</span>
                    <span className="small">{series.search_titles.join(' · ')}</span>
                  </div>
                </div>
                {series.missing_regular.length > 0 && (
                  <div className="media-actions">
                    <button
                      type="button"
                      className="btn btn-primary btn-small"
                      disabled={searchMutation.isPending}
                      onClick={() => runSeriesSearch(series, settingsQuery.data?.settings.include_batches ?? true)}
                    >
                      {searchMutation.isPending && searchMutation.variables?.series_id === series.series_id
                        ? 'Searching Nyaa…'
                        : 'Search Nyaa'}
                    </button>
                  </div>
                )}
              </div>
            ))}
          </div>
        </section>
      )}

      {tab === 'review' && (
        <section className="media-section">
          <div className="panel media-summary">
            <div>
              <strong>{pendingCount}</strong> awaiting review. No torrent is downloaded until you approve it.
            </div>
            <div className="media-actions">
              <button
                type="button"
                className={`btn btn-small ${reviewFilter === 'pending' ? 'btn-primary' : 'btn-secondary'}`}
                onClick={() => setReviewFilter('pending')}
              >
                Active / pending
              </button>
              <button
                type="button"
                className={`btn btn-small ${reviewFilter === 'all' ? 'btn-primary' : 'btn-secondary'}`}
                onClick={() => setReviewFilter('all')}
              >
                All history
              </button>
            </div>
          </div>
          {reviewQuery.isError && (
            <div className="error-banner">Failed to load review queue: {(reviewQuery.error as Error).message}</div>
          )}
          {visibleReviews.length === 0 && (
            <div className="empty-panel"><p className="muted">No torrents in this view.</p></div>
          )}
          <div className="media-list">
            {visibleReviews.map((review) => (
              <ReviewCard
                key={review.id}
                review={review}
                busy={approveMutation.isPending || rejectMutation.isPending}
                onApprove={() => approveMutation.mutate(review.id)}
                onReject={() => rejectMutation.mutate(review.id)}
              />
            ))}
          </div>
        </section>
      )}

      {tab === 'search' && (
        <section className="media-section">
          <div className="panel media-form-panel">
            <div className="panel-header">Manual Nyaa search</div>
            <p className="muted small">
              Results are filtered to 1080p Dual Audio / Multi-Audio and added to the Review Queue. Nothing downloads automatically.
            </p>
            <div className="media-form-grid">
              <label className="media-field">
                <span>Completed series with gaps</span>
                <select value={searchSeriesId} onChange={(event) => selectSearchSeries(event.target.value)}>
                  {missingQuery.data?.series.map((series) => (
                    <option value={series.series_id} key={series.series_id}>
                      {series.title} — missing {formatEpisodes(series.missing_regular)}
                    </option>
                  ))}
                </select>
              </label>
              <label className="media-field">
                <span>Episode numbers (comma separated, blank = all missing)</span>
                <input
                  type="text"
                  value={searchEpisodes}
                  onChange={(event) => setSearchEpisodes(event.target.value)}
                  placeholder="1, 2, 3"
                />
              </label>
              <label className="media-check">
                <input
                  type="checkbox"
                  checked={searchIncludeBatches}
                  onChange={(event) => setSearchIncludeBatches(event.target.checked)}
                />
                <span>Include batches</span>
              </label>
            </div>
            <div>
              <button
                type="button"
                className="btn btn-primary"
                disabled={searchMutation.isPending || !searchSeriesId}
                onClick={submitManualSearch}
              >
                {searchMutation.isPending ? 'Searching Nyaa…' : 'Search Nyaa (1080p + Dual/Multi Audio)'}
              </button>
            </div>
          </div>
        </section>
      )}

      {tab === 'logs' && (
        <section className="media-section">
          <div className="panel media-summary">
            <div>Recent media actions, Nyaa searches, qBittorrent responses, downloads, and import errors.</div>
            <button
              type="button"
              className="btn btn-secondary btn-small"
              onClick={() => queryClient.invalidateQueries({ queryKey: ['mediaLogs'] })}
            >
              Refresh logs
            </button>
          </div>
          {logsQuery.isError && (
            <div className="error-banner">Failed to load media logs: {(logsQuery.error as Error).message}</div>
          )}
          {logsQuery.isLoading && <p className="muted">Loading logs…</p>}
          {(logsQuery.data?.logs ?? []).length === 0 && !logsQuery.isLoading && (
            <div className="empty-panel"><p className="muted">No media logs yet.</p></div>
          )}
          <div className="media-log-list">
            {(logsQuery.data?.logs ?? []).map((log) => (
              <div className="media-log-row" key={log.id}>
                <div className="media-log-head">
                  <Badge tone={log.level === 'error' ? 'danger' : log.level === 'warn' ? 'warn' : 'info'}>
                    {log.level}
                  </Badge>
                  <span className="mono small">{log.action}</span>
                  {log.target && <span className="muted small">#{log.target}</span>}
                  <span className="muted small media-log-time">{formatEpoch(log.ts)}</span>
                </div>
                <div className="media-log-message">{log.message}</div>
                {log.detail && <pre className="log-output small-pre">{log.detail}</pre>}
              </div>
            ))}
          </div>
        </section>
      )}

      {tab === 'settings' && (
        <section className="media-section">
          {settingsQuery.isError && (
            <div className="error-banner">Failed to load media settings: {(settingsQuery.error as Error).message}</div>
          )}
          {settingsQuery.isLoading && <p className="muted">Loading media settings…</p>}
          {settingsQuery.data && (
            <div className="panel">
              <div className="panel-header">Media settings</div>
              <SettingsForm
                initial={settingsQuery.data.settings}
                busy={saveSettingsMutation.isPending}
                onSave={(next) => saveSettingsMutation.mutate(next)}
              />
            </div>
          )}
          {status?.auto_approve && (
            <div className="panel">
              <div className="panel-header">Auto-approval status</div>
              <div className="media-badges">
                <Badge tone={status.auto_approve.enabled ? 'ok' : 'muted'}>
                  {status.auto_approve.enabled ? 'Enabled' : 'Disabled'}
                </Badge>
                {status.auto_approve.enabled && (
                  <Badge tone={status.auto_approve.dry_run ? 'warn' : 'danger'}>
                    {status.auto_approve.dry_run ? 'Dry-run (log only)' : 'Live approvals'}
                  </Badge>
                )}
                {status.auto_approve.paused && <Badge tone="danger">Paused after failures</Badge>}
                <span className="muted small">
                  Approved today: {status.auto_approve.approved_today}
                  {status.auto_approve.daily_cap ? ` / ${status.auto_approve.daily_cap}` : ''}
                  {status.auto_approve.failures ? ` · consecutive failures: ${status.auto_approve.failures}` : ''}
                </span>
              </div>
              <div className="media-actions">
                <button
                  type="button"
                  className="btn btn-secondary"
                  disabled={autoApproveRunMutation.isPending}
                  onClick={() => autoApproveRunMutation.mutate()}
                >
                  {autoApproveRunMutation.isPending ? 'Running…' : 'Run auto-approval check now'}
                </button>
                <button
                  type="button"
                  className="btn btn-secondary"
                  disabled={autoApproveResetMutation.isPending}
                  onClick={() => autoApproveResetMutation.mutate()}
                >
                  {autoApproveResetMutation.isPending ? 'Resetting…' : 'Reset pause/failure state'}
                </button>
              </div>
            </div>
          )}
          {status?.auto_fix && (
            <div className="panel">
              <div className="panel-header">Auto-fix unrecognized status</div>
              <div className="media-badges">
                <Badge tone={status.auto_fix.enabled ? 'ok' : 'muted'}>
                  {status.auto_fix.enabled ? 'Enabled' : 'Disabled'}
                </Badge>
                {status.auto_fix.enabled && (
                  <Badge tone={status.auto_fix.dry_run ? 'warn' : 'danger'}>
                    {status.auto_fix.dry_run ? 'Dry-run (log only)' : 'Live changes'}
                  </Badge>
                )}
                <span className="muted small">
                  Last run: linked {Number(autoFixSummary.linked ?? 0)}, ignored{' '}
                  {Number(autoFixSummary.ignored ?? 0)}, removed duplicates{' '}
                  {Number(autoFixSummary.duplicates_removed ?? 0)}, flagged{' '}
                  {Number(autoFixSummary.duplicates_flagged ?? 0)}
                </span>
              </div>
              <div className="media-actions">
                <button
                  type="button"
                  className="btn btn-secondary"
                  disabled={unrecognizedFixMutation.isPending}
                  onClick={() => unrecognizedFixMutation.mutate()}
                >
                  {unrecognizedFixMutation.isPending ? 'Running…' : 'Run auto-fix now'}
                </button>
              </div>
            </div>
          )}
          {status && (
            <div className="panel">
              <div className="panel-header">Desktop qBittorrent import</div>
              <p className="muted small">
                Moves non-duplicate completed downloads from {status.desktop_downloads_dir} into{' '}
                {status.ugreen_anime_root}. Duplicate episodes already linked in Shoko are left in place and logged.
              </p>
              <div className="media-actions">
                <button
                  type="button"
                  className="btn btn-secondary"
                  disabled={desktopImportMutation.isPending}
                  onClick={() => desktopImportMutation.mutate()}
                >
                  {desktopImportMutation.isPending ? 'Scanning…' : 'Scan desktop completed folder now'}
                </button>
                <button
                  type="button"
                  className="btn btn-secondary"
                  disabled={desktopUndoMutation.isPending}
                  onClick={() => desktopUndoMutation.mutate()}
                >
                  {desktopUndoMutation.isPending ? 'Undoing…' : 'Undo last desktop import'}
                </button>
                <button
                  type="button"
                  className={`btn ${settingsQuery.data?.settings.desktop_auto_import ? 'btn-secondary' : 'btn-primary'}`}
                  disabled={saveSettingsMutation.isPending || !settingsQuery.data}
                  onClick={() =>
                    saveSettingsMutation.mutate({
                      desktop_auto_import: !(settingsQuery.data?.settings.desktop_auto_import ?? true),
                    })
                  }
                >
                  {settingsQuery.data?.settings.desktop_auto_import ? 'Pause auto-import' : 'Resume auto-import'}
                </button>
              </div>
            </div>
          )}
          {status && (
            <div className="panel">
              <div className="panel-header">Paths &amp; connections</div>
              <div className="kv-grid">
                <div>
                  <span className="kv-label">Shoko DB</span>
                  <span className="mono small">{status.shoko_db}</span>
                </div>
                <div>
                  <span className="kv-label">Anime library</span>
                  <span className="mono small">{status.library_root}</span>
                </div>
                <div>
                  <span className="kv-label">Staging / downloads</span>
                  <span className="mono small">{status.staging_dir}</span>
                </div>
                <div>
                  <span className="kv-label">Ugreen anime path</span>
                  <span className="mono small">{status.ugreen_anime_root}</span>
                </div>
                <div>
                  <span className="kv-label">Desktop qB completed</span>
                  <span className="mono small">{status.desktop_downloads_dir}</span>
                </div>
                <div>
                  <span className="kv-label">qBittorrent WebUI</span>
                  <span className="mono small">{status.qb_url}</span>
                </div>
              </div>
            </div>
          )}
        </section>
      )}

      {dupBulkConfirm && selectedDupIds.length > 0 && (
        <Modal
          title="Delete selected duplicate files"
          confirmLabel={`Delete ${selectedDupIds.length} file(s)`}
          confirmTone="danger"
          busy={duplicateBulkMutation.isPending}
          onCancel={() => setDupBulkConfirm(false)}
          onConfirm={() => duplicateBulkMutation.mutate(selectedDupIds)}
        >
          <p>
            Delete <strong>{selectedDupIds.length}</strong> selected duplicate file(s) from Shoko and the NAS?
            A Shoko DB backup will be taken first. This cannot be undone from the dashboard.
          </p>
          <p className="muted small">
            {formatBytes(
              (duplicatesQuery.data?.duplicates ?? [])
                .filter((d) => selectedDupIds.includes(d.file_id))
                .reduce((sum, d) => sum + d.size_bytes, 0),
            )}{' '}
            of NAS storage will be reclaimed.
          </p>
        </Modal>
      )}

      {swapConfirm && swapPreview && (
        <Modal
          title="Replace existing release"
          confirmLabel="Replace release"
          confirmTone="primary"
          busy={swapMutation.isPending}
          onCancel={() => setSwapConfirm(false)}
          onConfirm={() => swapMutation.mutate()}
        >
          <p>
            Replace the current files for <strong>{swapPreview.series_title}</strong> with{' '}
            <strong>{swapPreview.folder}</strong>?
          </p>
          <p>
            {swapPreview.old_file_count} old file(s) will be moved to an excluded holding folder under _downloads
            (not deleted), {swapPreview.mapped_count} new file(s) will be moved into{' '}
            <span className="mono small">{swapPreview.target.folder}/{swapPreview.target.subdir}</span>, and a Shoko
            DB backup will be created first. A Shoko scan/autolink will then run.
          </p>
        </Modal>
      )}

      {vfsConfirm && (
        <Modal
          title="Clean & rebuild Shoko VFS"
          confirmLabel="Clean & rebuild"
          confirmTone="primary"
          busy={vfsRebuildMutation.isPending}
          onCancel={() => setVfsConfirm(false)}
          onConfirm={() => vfsRebuildMutation.mutate()}
        >
          <p>
            This queues a <strong>clean full VFS rebuild</strong> in ShokoRelay. It deletes and recreates all
            !ShokoRelayVFS symlinks and may take several minutes. No media files are deleted.
          </p>
        </Modal>
      )}

      {dupConfirm && (
        <Modal
          title={duplicateActionLabel(dupConfirm.action)}
          confirmLabel={dupConfirm.action === 'delete' ? 'Delete file' : 'Confirm'}
          confirmTone={dupConfirm.action === 'delete' ? 'danger' : 'primary'}
          busy={duplicateMutation.isPending}
          onCancel={() => setDupConfirm(null)}
          onConfirm={() =>
            duplicateMutation.mutate({ fileId: dupConfirm.duplicate.file_id, action: dupConfirm.action })
          }
        >
          <p>
            <strong>{dupConfirm.duplicate.series_title}</strong> · {dupConfirm.duplicate.episode_key}
          </p>
          <p className="mono small">{dupConfirm.duplicate.path}</p>
          {dupConfirm.action === 'delete' ? (
            <p>This removes the file from Shoko and deletes it from disk. A Shoko DB backup is created first.</p>
          ) : (
            <p>This removes the record from Shoko but leaves the physical file on disk. A Shoko DB backup is created first.</p>
          )}
        </Modal>
      )}
    </div>
  );
}

function ReviewCard({
  review,
  busy,
  onApprove,
  onReject,
}: {
  review: MediaReview;
  busy: boolean;
  onApprove: () => void;
  onReject: () => void;
}): React.ReactElement {
  const canApprove = review.status === 'pending_review' || review.status === 'failed';
  const canReject = review.status === 'pending_review' || review.status === 'failed';
  const size = review.size_text || (review.size_bytes != null ? formatBytes(review.size_bytes) : '—');
  return (
    <div className="media-card">
      <div className="media-card-head">
        <div>
          <strong>{review.series_title}</strong>{' '}
          <Badge tone="info">{review.is_batch ? 'batch' : `ep ${review.episode_key}`}</Badge>{' '}
          {review.trusted && <Badge tone="ok">trusted</Badge>}
        </div>
        <div className="media-badges">
          <Badge tone={reviewTone(review.status)}>{reviewLabel(review.status)}</Badge>
          <span className="muted small">{formatEpoch(review.created_at)}</span>
        </div>
      </div>
      <div className="media-title">{review.result_title}</div>
      <div className="media-meta-grid">
        <div>
          <span className="media-label">Release</span>
          <span>{size} · {review.seeders} seeders · {review.leechers} leechers</span>
        </div>
        <div>
          <span className="media-label">Episode(s)</span>
          <span>{review.is_batch ? formatEpisodes(review.episode_numbers) : review.episode_key}</span>
        </div>
        <div>
          <span className="media-label">Links</span>
          <span className="media-links">
            {review.torrent_url && (
              <a href={review.torrent_url} target="_blank" rel="noreferrer">torrent</a>
            )}
            {review.magnet && (
              <a href={review.magnet} target="_blank" rel="noreferrer">magnet</a>
            )}
          </span>
        </div>
      </div>
      {review.status === 'downloading' && (
        <div className="media-meta-grid">
          <div>
            <span className="media-label">Progress</span>
            <span>{Math.round((review.progress ?? 0) * 100)}% · {review.torrent_state || 'downloading'}</span>
          </div>
        </div>
      )}
      {review.error && <div className="error-banner small">{review.error}</div>}
      {review.imported_paths && review.imported_paths.length > 0 && (
        <details className="media-details">
          <summary>Imported file(s) ({review.imported_paths.length})</summary>
          {review.imported_paths.map((p) => (
            <div className="mono small" key={p}>{p}</div>
          ))}
        </details>
      )}
      {(canApprove || canReject) && (
        <div className="media-actions">
          {canApprove && (
            <button
              type="button"
              className="btn btn-primary btn-small"
              disabled={busy || (!review.magnet && !review.torrent_url)}
              onClick={onApprove}
            >
              Approve &amp; Download
            </button>
          )}
          {canReject && (
            <button
              type="button"
              className="btn btn-secondary btn-small"
              disabled={busy}
              onClick={onReject}
            >
              Reject
            </button>
          )}
        </div>
      )}
    </div>
  );
}

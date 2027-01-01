import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useMemo, useState } from 'react';
import { api } from '../api/client';
import type {
  MediaFixEverythingNote,
  MediaFixEverythingReport,
  MediaFixEverythingResponse,
  MediaFixEverythingSummary,
  MediaUnrecognizedItem,
} from '../api/types';
import { Badge } from './Badge';
import { Modal } from './Modal';
import { useToast } from './ToastContext';
import { formatBytes } from '../format';

type Scope = 'all' | 'staging' | 'library';

interface LinkState {
  fileId: number;
  path: string;
}

function fixSummaryText(summary?: MediaFixEverythingSummary): string {
  const s = summary ?? {};
  return (
    `Purged ${Number(s.purged_missing ?? 0)} stale, ` +
    `ignored ${Number(s.ignored_staging ?? 0)} staging, ` +
    `linked ${Number(s.linked ?? 0)}, removed ${Number(s.duplicates_removed ?? 0)} duplicates, ` +
    `flagged ${Number(s.duplicates_flagged ?? 0)}`
  );
}

function downloadReport(report: MediaFixEverythingReport, format: 'json' | 'md'): void {
  const text =
    format === 'json'
      ? JSON.stringify(report, null, 2)
      : reportToMarkdown(report);
  const blob = new Blob([text], {
    type: format === 'json' ? 'application/json' : 'text/markdown',
  });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  const stamp = String(report.run_at ?? 'report').slice(0, 19).replace(/[:T]/g, '-');
  a.href = url;
  a.download = `fix-everything-report-${stamp}.${format}`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

function reportToMarkdown(report: MediaFixEverythingReport): string {
  const s = report.summary ?? {};
  const lines = [
    '# Fix everything report',
    '',
    `- Run at: ${report.run_at ?? '—'}`,
    `- Dry run: ${report.dry_run ? 'yes' : 'no'}`,
    `- Purged stale rows: ${Number(s.purged_missing ?? 0)}`,
    `- Ignored staging files: ${Number(s.ignored_staging ?? 0)}`,
    `- Linked files: ${Number(s.linked ?? 0)}`,
    `- Removed duplicates: ${Number(s.duplicates_removed ?? 0)}`,
    `- Flagged duplicates: ${Number(s.duplicates_flagged ?? 0)}`,
    `- Issues: ${Number(report.issue_count ?? 0)}`,
    '',
    '## Notes',
    '',
    ...(report.notes ?? []).map((n) => {
      const target = n.target ? ` (#${n.target})` : '';
      return `- **${n.level ?? 'info'}** \`${n.action ?? 'note'}\`${target}: ${n.message ?? ''}`;
    }),
  ];
  return lines.join('\n') + '\n';
}

function NotesList({ notes }: { notes: MediaFixEverythingNote[] }): React.ReactElement {
  if (!notes.length) {
    return <div className="muted small">No notes for this run.</div>;
  }
  return (
    <ul className="fix-report-notes">
      {notes.map((note, index) => {
        const level = note.level ?? 'info';
        return (
          <li key={`${note.ts ?? 'note'}-${index}`} className={`fix-report-note fix-note-${level}`}>
            <span className={`fix-note-level fix-note-level-${level}`}>{level}</span>
            <div>
              <div>{note.message ?? '(no message)'}</div>
              <div className="muted small mono">
                {note.action ?? 'note'}
                {note.target ? ` · ${note.target}` : ''}
              </div>
            </div>
          </li>
        );
      })}
    </ul>
  );
}

export function MediaUnrecognizedPanel(): React.ReactElement {
  const queryClient = useQueryClient();
  const { pushToast } = useToast();
  const [scope, setScope] = useState<Scope>('all');
  const [filter, setFilter] = useState('');
  const [selectedIds, setSelectedIds] = useState<number[]>([]);
  const [ignoreConfirm, setIgnoreConfirm] = useState(false);
  const [purgeConfirm, setPurgeConfirm] = useState(false);
  const [linkState, setLinkState] = useState<LinkState | null>(null);
  const [seriesQuery, setSeriesQuery] = useState('');
  const [seriesId, setSeriesId] = useState<number | null>(null);
  const [episodeId, setEpisodeId] = useState<number | null>(null);
  const [fixPreview, setFixPreview] = useState<MediaFixEverythingResponse | null>(null);

  const listQuery = useQuery({
    queryKey: ['mediaUnrecognized'],
    queryFn: api.mediaUnrecognized,
    refetchInterval: 30000,
  });
  const statusQuery = useQuery({
    queryKey: ['mediaStatus'],
    queryFn: api.mediaStatus,
    refetchInterval: 30000,
  });
  const report = statusQuery.data?.auto_fix?.last_report ?? null;

  const ignoreMutation = useMutation({
    mutationFn: (fileId: number) => api.mediaUnrecognizedIgnore(fileId),
    onSuccess: (res) => {
      pushToast(`Ignored file #${res.file_id}`, 'ok');
      setSelectedIds((ids) => ids.filter((id) => id !== res.file_id));
      void queryClient.invalidateQueries({ queryKey: ['mediaUnrecognized'] });
    },
    onError: (err: Error) => pushToast(`Ignore failed: ${err.message}`, 'danger'),
  });

  const ignoreBulkMutation = useMutation({
    mutationFn: async (fileIds: number[]) =>
      Promise.allSettled(fileIds.map((id) => api.mediaUnrecognizedIgnore(id))),
    onSuccess: (results) => {
      const ok = results.filter((r) => r.status === 'fulfilled').length;
      const failed = results.length - ok;
      pushToast(
        failed ? `Ignored ${ok} file(s), ${failed} failed` : `Ignored ${ok} file(s)`,
        failed ? 'danger' : 'ok',
      );
      setIgnoreConfirm(false);
      setSelectedIds([]);
      void queryClient.invalidateQueries({ queryKey: ['mediaUnrecognized'] });
    },
  });

  const purgeMutation = useMutation({
    mutationFn: () => api.mediaUnrecognizedPurgeMissing(false),
    onSuccess: (res) => {
      pushToast(
        `Purged ${res.removed?.length ?? 0} stale row(s)` +
          (res.errors?.length ? ` (${res.errors.length} error(s))` : ''),
        res.errors?.length ? 'danger' : 'ok',
      );
      setPurgeConfirm(false);
      void queryClient.invalidateQueries({ queryKey: ['mediaUnrecognized'] });
    },
    onError: (err: Error) => pushToast(`Purge failed: ${err.message}`, 'danger'),
  });

  const fixPreviewMutation = useMutation({
    mutationFn: () => api.mediaFixEverything(true),
    onSuccess: (res) => setFixPreview(res),
    onError: (err: Error) => pushToast(`Fix everything preview failed: ${err.message}`, 'danger'),
  });

  const fixApplyMutation = useMutation({
    mutationFn: () => api.mediaFixEverything(false),
    onSuccess: (res) => {
      pushToast(`Fix everything: ${fixSummaryText(res.summary)}`, res.summary?.purge_errors || res.summary?.staging_ignore_errors ? 'danger' : 'ok');
      setFixPreview(null);
      void queryClient.invalidateQueries({ queryKey: ['mediaUnrecognized'] });
      void queryClient.invalidateQueries({ queryKey: ['mediaStatus'] });
      void queryClient.invalidateQueries({ queryKey: ['mediaLogs'] });
      void queryClient.invalidateQueries({ queryKey: ['mediaDuplicates'] });
      void queryClient.invalidateQueries({ queryKey: ['mediaDuplicatesSummary'] });
    },
    onError: (err: Error) => pushToast(`Fix everything failed: ${err.message}`, 'danger'),
  });

  const seriesSearchMutation = useMutation({
    mutationFn: (query: string) => api.mediaUnrecognizedSeries(query),
    onError: (err: Error) => pushToast(`Series search failed: ${err.message}`, 'danger'),
  });

  const episodesQuery = useQuery({
    queryKey: ['mediaUnrecognizedSeriesEpisodes', seriesId],
    queryFn: () => api.mediaUnrecognizedSeriesEpisodes(Number(seriesId)),
    enabled: seriesId != null,
  });

  const linkMutation = useMutation({
    mutationFn: (episodeId: number) => api.mediaUnrecognizedLink(Number(linkState?.fileId), episodeId),
    onSuccess: (res) => {
      pushToast(`Linked file #${res.file_id} to episode #${res.episode_id}`, 'ok');
      setLinkState(null);
      setSeriesId(null);
      setEpisodeId(null);
      void queryClient.invalidateQueries({ queryKey: ['mediaUnrecognized'] });
    },
    onError: (err: Error) => pushToast(`Link failed: ${err.message}`, 'danger'),
  });

  const items = listQuery.data?.items ?? [];
  const filtered = useMemo(() => {
    const q = filter.trim().toLowerCase();
    return items.filter((item) => {
      if (scope === 'staging' && !item.is_staging) return false;
      if (scope === 'library' && item.is_staging) return false;
      if (q && !item.path.toLowerCase().includes(q)) return false;
      return true;
    });
  }, [items, scope, filter]);

  const stagingItems = items.filter((item) => item.is_staging);
  const missingItems = items.filter((item) => !item.exists);
  const totalBytes = items.reduce((sum, item) => sum + item.size, 0);
  const selectedCount = selectedIds.length;

  function doIgnore(item: MediaUnrecognizedItem): void {
    ignoreMutation.mutate(item.id);
  }

  return (
    <section className="media-section">
      <section className="panel media-summary">
        <div>
          <strong>{listQuery.data?.total ?? 0}</strong> unrecognized file(s) ·{' '}
          {stagingItems.length} staging · {items.length - stagingItems.length} library ·{' '}
          {missingItems.length} missing on disk · {formatBytes(totalBytes)}
        </div>
        <div className="muted small">
          Staging files are safe to ignore. Purging only affects rows whose file is gone from disk.
          Linking is for files that need a manual Shoko mapping.
        </div>
        <div className="media-actions">
          <button
            type="button"
            className="btn btn-primary btn-small"
            disabled={fixPreviewMutation.isPending || fixApplyMutation.isPending}
            onClick={() => fixPreviewMutation.mutate()}
          >
            {fixPreviewMutation.isPending
              ? 'Checking…'
              : fixApplyMutation.isPending
                ? 'Fixing…'
                : 'Fix everything now'}
          </button>
          <button
            type="button"
            className="btn btn-danger btn-small"
            disabled={missingItems.length === 0 || purgeMutation.isPending}
            onClick={() => setPurgeConfirm(true)}
          >
            {purgeMutation.isPending ? 'Purging…' : `Purge stale rows (${missingItems.length})`}
          </button>
          <button
            type="button"
            className="btn btn-danger btn-small"
            disabled={stagingItems.length === 0 || ignoreBulkMutation.isPending}
            onClick={() => setIgnoreConfirm(true)}
          >
            {ignoreBulkMutation.isPending ? 'Ignoring…' : `Ignore staging (${stagingItems.length})`}
          </button>
        </div>
      </section>

      <section className="panel media-summary">
        <input
          type="search"
          value={filter}
          onChange={(event) => setFilter(event.target.value)}
          placeholder="Filter paths…"
          aria-label="Filter unrecognized paths"
        />
        <div className="media-links">
          {(
            [
              ['all', `All (${items.length})`],
              ['staging', `Staging (${stagingItems.length})`],
              ['library', `Library (${items.length - stagingItems.length})`],
            ] as [Scope, string][]
          ).map(([id, label]) => (
            <button
              key={id}
              type="button"
              className={`media-tab ${scope === id ? 'active' : ''}`}
              onClick={() => setScope(id)}
            >
              {label}
            </button>
          ))}
        </div>
        {items.length > 0 && (
          <label className="media-check">
            <input
              type="checkbox"
              checked={selectedCount > 0 && selectedCount === filtered.length}
              onChange={(event) =>
                setSelectedIds(
                  event.target.checked
                    ? filtered.map((item) => item.id)
                    : [],
                )
              }
            />
            <span>Select shown ({filtered.length})</span>
          </label>
        )}
        {selectedCount > 0 && (
          <button
            type="button"
            className="btn btn-danger btn-small"
            disabled={ignoreBulkMutation.isPending}
            onClick={() => setIgnoreConfirm(true)}
          >
            Ignore selected ({selectedCount})
          </button>
        )}
      </section>

      {report && (
        <section className="panel media-summary fix-report-panel">
          <div className="media-card-head">
            <div>
              <strong>Last Fix everything report</strong>
              <div className="muted small">
                {report.run_at ? new Date(report.run_at).toLocaleString() : ''}
                {report.dry_run ? ' · preview' : ''}
              </div>
            </div>
            <div className="media-badges">
              <Badge tone={(report.issue_count ?? 0) > 0 ? 'danger' : 'ok'}>
                {(report.issue_count ?? 0) > 0
                  ? `${report.issue_count} issue(s)`
                  : 'No errors'}
              </Badge>
            </div>
          </div>
          <div className="media-badges">
            <Badge tone="info">Purged {Number(report.summary?.purged_missing ?? 0)} stale</Badge>
            <Badge tone="info">Ignored {Number(report.summary?.ignored_staging ?? 0)} staging</Badge>
            <Badge tone="ok">Linked {Number(report.summary?.linked ?? 0)}</Badge>
            <Badge tone="muted">
              Removed {Number(report.summary?.duplicates_removed ?? 0)} duplicates
            </Badge>
            <Badge tone="warn">Flagged {Number(report.summary?.duplicates_flagged ?? 0)}</Badge>
          </div>
          <NotesList notes={report.notes ?? []} />
          <div className="media-actions">
            <button
              type="button"
              className="btn btn-secondary btn-small"
              onClick={() => downloadReport(report, 'json')}
            >
              Download JSON
            </button>
            <button
              type="button"
              className="btn btn-secondary btn-small"
              onClick={() => downloadReport(report, 'md')}
            >
              Download Markdown
            </button>
          </div>
        </section>
      )}

      {listQuery.isError && (
        <div className="error-banner">
          Failed to load unrecognized files: {(listQuery.error as Error).message}
        </div>
      )}
      {!listQuery.isLoading && filtered.length === 0 && (
        <section className="panel empty-panel">No unrecognized files match this filter.</section>
      )}

      <section className="media-list">
        {filtered.map((item) => (
          <div key={item.id} className="panel media-card">
            <div className="media-card-head">
              <div className="media-card-title">
                <div>
                  <strong>#{item.id}</strong>
                  {item.ignored && <Badge tone="muted">ignored</Badge>}
                  {item.is_staging && <Badge tone="warn">staging</Badge>}
                  {!item.exists && <Badge tone="danger">missing on disk</Badge>}
                </div>
                <div className="muted small">{item.path}</div>
              </div>
              <div className="media-badges">
                <Badge tone="muted">{formatBytes(item.size)}</Badge>
              </div>
            </div>
            <div className="media-actions">
              {!item.ignored && (
                <button
                  type="button"
                  className="btn btn-secondary btn-small"
                  disabled={ignoreMutation.isPending}
                  onClick={() => doIgnore(item)}
                >
                  {ignoreMutation.isPending ? 'Ignoring…' : 'Ignore'}
                </button>
              )}
              <button
                type="button"
                className="btn btn-secondary btn-small"
                onClick={() => {
                  setLinkState({ fileId: item.id, path: item.path });
                  setSeriesQuery('');
                  setSeriesId(null);
                  setEpisodeId(null);
                }}
              >
                Link to episode
              </button>
            </div>
          </div>
        ))}
      </section>

      {fixPreview && (
        <Modal
          title="Fix everything?"
          confirmLabel="Apply fix"
          confirmTone="primary"
          busy={fixApplyMutation.isPending}
          onCancel={() => setFixPreview(null)}
          onConfirm={() => fixApplyMutation.mutate()}
        >
          <p>This will apply these changes in Shoko:</p>
          <ul>
            <li>Purge <strong>{Number(fixPreview.summary.purged_missing ?? 0)}</strong> stale row(s) missing from disk</li>
            <li>Ignore <strong>{Number(fixPreview.summary.ignored_staging ?? 0)}</strong> staging file(s)</li>
            <li>Ignore <strong>{Number(fixPreview.summary.ignored_extras ?? 0)}</strong> extra file(s)</li>
            <li>Link <strong>{Number(fixPreview.summary.linked ?? 0)}</strong> safe library file(s)</li>
            <li>Remove <strong>{Number(fixPreview.summary.duplicates_removed ?? 0)}</strong> duplicate(s)</li>
            <li>Flag <strong>{Number(fixPreview.summary.duplicates_flagged ?? 0)}</strong> ambiguous duplicate(s)</li>
          </ul>
          <p className="small">Shoko is backed up first. No real media files are deleted.</p>
          {(fixPreview.notes?.length ?? 0) > 0 && (
            <details>
              <summary>Preview notes ({fixPreview.notes.length})</summary>
              <NotesList notes={fixPreview.notes} />
            </details>
          )}
        </Modal>
      )}

      {ignoreConfirm && (
        <Modal
          title="Ignore unrecognized files?"
          confirmLabel={`Ignore ${selectedCount || stagingItems.length} file(s)`}
          confirmTone="danger"
          busy={ignoreBulkMutation.isPending}
          onCancel={() => setIgnoreConfirm(false)}
          onConfirm={() => ignoreBulkMutation.mutate(selectedIds.length ? selectedIds : stagingItems.map((item) => item.id))}
        >
          <p>
            This marks the file(s) as ignored in Shoko. The file stays on disk and Plex is not affected.
          </p>
        </Modal>
      )}

      {purgeConfirm && (
        <Modal
          title="Purge stale unrecognized rows?"
          confirmLabel="Purge stale rows"
          confirmTone="danger"
          busy={purgeMutation.isPending}
          onCancel={() => setPurgeConfirm(false)}
          onConfirm={() => purgeMutation.mutate()}
        >
          <p>
            This deletes Shoko rows whose file is no longer on disk. It will not touch live files.
            Shoko is backed up first.
          </p>
        </Modal>
      )}

      {linkState && (
        <Modal
          title={`Link file #${linkState.fileId} to an episode`}
          confirmLabel="Link to selected episode"
          confirmTone="primary"
          busy={linkMutation.isPending}
          onCancel={() => setLinkState(null)}
          onConfirm={() => episodeId != null && linkMutation.mutate(episodeId)}
        >
          <p className="muted small" style={{ wordBreak: 'break-all' }}>{linkState.path}</p>
          <div className="media-form-panel">
            <label className="media-check">
              <input
                type="search"
                value={seriesQuery}
                onChange={(event) => setSeriesQuery(event.target.value)}
                placeholder="Search Shoko series…"
                aria-label="Search Shoko series"
              />
            </label>
            <button
              type="button"
              className="btn btn-secondary btn-small"
              disabled={seriesSearchMutation.isPending || seriesQuery.trim().length < 2}
              onClick={() => seriesSearchMutation.mutate(seriesQuery.trim())}
            >
              {seriesSearchMutation.isPending ? 'Searching…' : 'Search series'}
            </button>
          </div>
          {seriesSearchMutation.data?.series.length ? (
            <div className="media-list">
              {seriesSearchMutation.data.series.map((series) => (
                <button
                  key={series.series_id}
                  type="button"
                  className={`media-tab ${seriesId === series.series_id ? 'active' : ''}`}
                  onClick={() => {
                    setSeriesId(series.series_id);
                    setEpisodeId(null);
                  }}
                >
                  {series.title}
                  {series.year ? ` (${series.year})` : ''} · AniDB {series.anidb_id}
                </button>
              ))}
            </div>
          ) : (
            <p className="muted small">Search for a series to pick an episode.</p>
          )}

          {seriesId != null && (
            <div className="media-list">
              <div className="muted small">Episodes</div>
              {(episodesQuery.data?.episodes ?? []).map((ep) => (
                <button
                  key={ep.episode_id}
                  type="button"
                  className={`media-tab ${episodeId === ep.episode_id ? 'active' : ''}`}
                  onClick={() => setEpisodeId(ep.episode_id)}
                >
                  {ep.type === 1 ? `EP ${ep.number}` : `Special ${ep.number}`}
                  {ep.title ? ` — ${ep.title}` : ''}
                </button>
              ))}
              {episodeId == null && <p className="muted small">Pick an episode to link.</p>}
            </div>
          )}
        </Modal>
      )}
    </section>
  );
}

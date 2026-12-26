import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { api } from '../api/client';
import type { OsuJob, OsuSnapshot } from '../api/types';
import { Badge } from '../components/Badge';
import { Modal } from '../components/Modal';
import { useToast } from '../components/ToastContext';
import { formatBytes, formatRelativeTime, formatTimestamp, type BadgeTone } from '../format';

function jobTone(job: OsuJob): BadgeTone {
  if (job.status === 'success') {
    return 'ok';
  }
  if (job.status === 'error') {
    return 'danger';
  }
  return 'info';
}

export function OsuBackupPage(): React.ReactElement {
  const queryClient = useQueryClient();
  const { pushToast } = useToast();
  const [restoreTarget, setRestoreTarget] = useState<OsuSnapshot | null>(null);

  const statusQuery = useQuery({
    queryKey: ['osuStatus'],
    queryFn: api.osuStatus,
    refetchInterval: (query) => (query.state.data?.job?.status === 'running' ? 1500 : 10000),
  });

  const backupMutation = useMutation({
    mutationFn: api.osuBackup,
    onSuccess: () => {
      pushToast('Backup started', 'info');
      queryClient.invalidateQueries({ queryKey: ['osuStatus'] });
    },
    onError: (err: Error) => pushToast(`Backup failed to start: ${err.message}`, 'danger'),
  });

  const restoreMutation = useMutation({
    mutationFn: (snapshot: string) => api.osuRestore(snapshot),
    onSuccess: () => {
      pushToast('Restore started', 'info');
      setRestoreTarget(null);
      queryClient.invalidateQueries({ queryKey: ['osuStatus'] });
    },
    onError: (err: Error) => pushToast(`Restore failed to start: ${err.message}`, 'danger'),
  });

  const status = statusQuery.data;
  const job = status?.job ?? null;
  const jobRunning = job?.status === 'running';
  const backupRunning = jobRunning && job?.action === 'backup';
  const blockedByOsu = status?.osu_running ?? false;
  const backupDisabled =
    !status ||
    jobRunning ||
    blockedByOsu ||
    !status.nas_available ||
    !status.script_available ||
    backupMutation.isPending;

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1>osu! Backups</h1>
          <p className="muted">Snapshot osu!lazer skins, settings and songs to the NAS.</p>
        </div>
        <div className="page-actions">
          <button
            type="button"
            className="btn btn-primary"
            onClick={() => backupMutation.mutate()}
            disabled={backupDisabled}
          >
            {backupRunning ? 'Backing up…' : 'Back up now'}
          </button>
        </div>
      </div>

      {statusQuery.isError && (
        <div className="error-banner">Failed to load osu! backup status: {(statusQuery.error as Error).message}</div>
      )}
      {statusQuery.isLoading && <p className="muted">Loading osu! backup status…</p>}

      {status && (
        <>
          {blockedByOsu && (
            <div className="info-banner">osu! is running. Close it before backing up or restoring.</div>
          )}
          {!status.nas_available && (
            <div className="error-banner">NAS backup folder is not available: {status.backup_dest}</div>
          )}
          {!status.script_available && (
            <div className="error-banner">Backup script is missing or not executable: ~/homelab-scripts/osu-backup.sh</div>
          )}

          <section className="panel">
            <div className="panel-header">Status</div>
            <div className="kv-grid">
              <div>
                <span className="kv-label">osu! data</span>
                <span>
                  {status.data_exists
                    ? `${formatBytes(status.data_size_bytes)} · ${status.data_dir}`
                    : `not found at ${status.data_dir}`}
                </span>
              </div>
              <div>
                <span className="kv-label">osu!</span>
                <div>
                  <Badge tone={blockedByOsu ? 'info' : 'ok'}>{blockedByOsu ? 'Running' : 'Closed'}</Badge>
                </div>
              </div>
              <div>
                <span className="kv-label">NAS backup folder</span>
                <div>
                  <Badge tone={status.nas_available ? 'ok' : 'danger'}>
                    {status.nas_available ? 'Available' : 'Unavailable'}
                  </Badge>
                </div>
              </div>
              <div>
                <span className="kv-label">Auto-backup</span>
                <span>
                  {status.schedule} · keep last {status.retention_keep}
                </span>
              </div>
              <div>
                <span className="kv-label">Last backup</span>
                <span>
                  {status.last_backup
                    ? `${formatRelativeTime(status.last_backup.created_at)} (${formatBytes(status.last_backup.size_bytes)})`
                    : 'Never'}
                </span>
              </div>
              <div>
                <span className="kv-label">Backup location</span>
                <span className="mono small">{status.backup_dest}</span>
              </div>
            </div>
          </section>

          {job && (
            <section className="panel">
              <div className="panel-header">Last operation</div>
              <div className="detail-sub">
                <Badge tone={jobTone(job)}>{job.status}</Badge>
                <span>{job.action === 'backup' ? 'Backup' : `Restore ${job.target ?? ''}`}</span>
                <span className="muted">started {formatRelativeTime(job.started_at)}</span>
              </div>
              {job.error && <div className="error-banner">{job.error}</div>}
              <pre className="log-output small-pre">{job.output || (jobRunning ? 'Working…' : '(no output)')}</pre>
            </section>
          )}

          <section className="panel">
            <div className="panel-header">Snapshots on NAS</div>
            {status.snapshots.length === 0 ? (
              <div className="empty-panel">
                <p className="muted">No snapshots yet. Click “Back up now” to create the first one.</p>
              </div>
            ) : (
              <div className="osu-snapshot-list">
                {status.snapshots.map((snapshot) => (
                  <div className="osu-snapshot-row" key={snapshot.name}>
                    <div className="osu-snapshot-info">
                      <span className="mono">{snapshot.name}</span>
                      <span className="muted small">
                        {formatTimestamp(snapshot.created_at)} · {formatBytes(snapshot.size_bytes)}
                      </span>
                    </div>
                    <div className="osu-snapshot-actions">
                      {snapshot.is_latest && <Badge tone="ok">Latest</Badge>}
                      <button
                        type="button"
                        className="btn btn-secondary btn-small"
                        onClick={() => setRestoreTarget(snapshot)}
                        disabled={jobRunning || blockedByOsu || restoreMutation.isPending}
                      >
                        Restore
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </section>
        </>
      )}

      {restoreTarget && (
        <Modal
          title="Restore osu! backup"
          confirmLabel="Restore"
          confirmTone="danger"
          busy={restoreMutation.isPending}
          onCancel={() => setRestoreTarget(null)}
          onConfirm={() => restoreMutation.mutate(restoreTarget.name)}
        >
          <p>
            Replace your current osu! data with <span className="mono">{restoreTarget.name}</span> (
            {formatBytes(restoreTarget.size_bytes)})?
          </p>
          <p>
            Your current <span className="mono">~/.local/share/osu</span> will be moved to a{' '}
            <span className="mono">.restore-bak-&lt;timestamp&gt;</span> folder first, so nothing is deleted.
          </p>
          <p>Make sure osu! is closed. A full restore can take a little while.</p>
        </Modal>
      )}
    </div>
  );
}
